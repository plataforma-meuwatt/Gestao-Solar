"""oem-gs › Usinas › Equipamentos: o gerente diz qual nó do meuPlano é qual dispositivo do índice (fase 3, 2ª fatia,
27/11/2026).

O meuPlano não tem os inversores e os transformadores casados com o meuWatt, então a porta da máquina não ligou nenhum.
Aqui o GS mostra os dispositivos da usina (a árvore: o transformador com os inversores dele), os nós CANDIDATOS lidos na
hora do meuPlano com a conta da empresa, e uma SUGESTÃO por dispositivo, com o porquê (`services/sugestao_de_nos.py`).
A sugestão nunca se aplica sozinha: quem grava é a pessoa, com a mesma regra da porta da máquina
(`dispositivos.aplicar_nos`: um nó é uma posição só; a troca cabe num pedido), e cada mudança entra no histórico da
usina com quem fez.

- `GET /api/empresa/usinas/{id}/dispositivos`
- `PUT /api/empresa/usinas/{id}/dispositivos/nos`

Quem pode: o mesmo da tela Dados (o gerente da O&M da usina; `gestor_empresa_atual` + a usina no escopo da empresa).

As fichas (fase 6, 01/12/2026): com `FICHAS_LER` ligado, cada equipamento das duas respostas traz `fichas`, os sistemas
que têm ficha viva dele (uma consulta a mais por tela); a ficha se abre em `GET …/dispositivos/{gd}/ficha`
(`empresa_fichas.py`). Desligado, o campo nem vem (a resposta é a de antes) e nada é lido das tabelas das fichas. Só a
API: a tela ainda não o mostra.

O dispositivo que NASCE no GS (fase 5, 30/11/2026; só a API nesta fatia, ainda sem tela): o gerente cadastra o medidor
da fronteira ou a string que ainda não existe no meuWatt, e o meuWatt busca e cria (`services/nascimentos.py`).

- `GET /api/empresa/usinas/{id}/dispositivos/nascimentos`: os cadastros da usina, com o estado e a frase da recusa
- `POST /api/empresa/usinas/{id}/dispositivos/nascimentos`: cadastra (fica aguardando o meuWatt)
- `PUT /api/empresa/usinas/{id}/dispositivos/nascimentos/{gd}`: corrige o recusado, que volta a aguardar
- `DELETE /api/empresa/usinas/{id}/dispositivos/nascimentos/{gd}`: cancela o que ainda não nasceu

Tudo atrás de `NASCIMENTOS` (desligado: as quatro respondem 404).
"""
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_serializer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1.interno_sistemas import codigo, codigo_do_dispositivo
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import gestor_empresa_atual
from app.models.plant import DeviceLink, Nascimento, PlantLink
from app.models.user import User
from app.services import dados_da_usina, dispositivos, fichas, integracoes, nascimentos, sugestao_de_nos
from app.services import empresas as svc

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/empresa", tags=["empresa · O&M"])

#: os tipos de dispositivo que têm nó candidato no meuPlano (os outros aparecem na árvore, sem lista)
ROTULO_DO_TIPO = {"transformador": "Transformador", "inversor": "Inversor"}
#: os outros equipamentos do índice que a tela mostra, cada tipo no grupo dele. A pessoa também liga o nó deles (são
#: poucos e não há regra segura para casar sozinho); só a string fica de fora (centenas, ligadas pela rotina do meuPlano)
GRUPOS = {"rele": "Relés de proteção", "estacao": "Estações meteorológicas", "medidor_ssu": "Medidores da fronteira",
          "gateway": "Gateways"}
#: o tipo em palavras, para a frase da recusa ("o nó 9 não é um relé desta usina")
_UM = {"transformador": "um transformador", "inversor": "um inversor", "rele": "um relé", "estacao": "uma estação",
       "medidor_ssu": "um medidor de energia", "gateway": "um gateway"}


class NoOut(BaseModel):
    id: int
    #: o nome do nó, o código e onde fica na árvore, numa frase só; nulo quando o meuPlano não foi lido
    rotulo: str | None = None


class SugestaoOut(BaseModel):
    node_id: int
    #: numero (os dois lados têm os mesmos números) ou ordem (a ordem da árvore): a ordem é o palpite mais fraco
    base: str
    #: o porquê, em palavras ("pelo número", "pela ordem, entre os inversores de TR-01")
    motivo: str


class DispositivoOut(BaseModel):
    gd: int
    codigo: str
    tipo: str
    tipo_rotulo: str
    nome: str
    #: falso = não veio na última lista do meuWatt (a posição fica, com o mesmo número)
    ativo: bool
    #: o nó do meuPlano já gravado (confirmado)
    no: NoOut | None = None
    #: o nó que o GS propõe, só para o ativo ainda sem nó; nunca é gravado sem a pessoa salvar
    sugestao: SugestaoOut | None = None
    #: os dispositivos debaixo dele (os inversores do transformador)
    filhos: list["DispositivoOut"] = []
    #: só no inversor: as strings ativas debaixo dele no índice, e quantas já têm nó no meuPlano (ligadas pela rotina
    #: de lá; a tela só mostra a conta)
    strings: int = 0
    strings_ligadas: int = 0
    #: os sistemas que têm ficha viva deste dispositivo (`meuwatt`, `meuplano`, `termovision`; a ficha se abre em
    #: `GET …/dispositivos/{gd}/ficha`); `[]` = nenhum mandou ainda. Com as fichas desligadas (`FICHAS_LER`) a chave
    #: nem vem: a resposta é a de antes da fase 6, byte a byte (`_sem_fichas_desligadas`)
    fichas: list[str] | None = None

    @model_serializer(mode="wrap")
    def _fichas(self, handler):
        return _sem_fichas_desligadas(self, handler)


def _sem_fichas_desligadas(item, handler) -> dict:
    """O item como sempre; sem a chave `fichas` quando ela é nula (as fichas desligadas): o campo é da fase 6, e
    desligada a tela recebe exatamente o que recebia antes dela."""
    saida = handler(item)
    if item.fichas is None:
        saida.pop("fichas", None)
    return saida


class CandidatoOut(BaseModel):
    id: int
    codigo: str
    nome: str
    #: onde fica na árvore, sem a usina e sem o próprio nome ("Skid 1 > Inversores")
    local: str
    rotulo: str


class OutroOut(BaseModel):
    gd: int
    codigo: str
    nome: str
    ativo: bool
    #: o nome do transformador em que está, quando está em um (o relé e a estação); nulo = da usina
    debaixo_de: str | None = None
    #: o nó do meuPlano, quando a rotina de lá já o ligou
    no: NoOut | None = None
    #: como em `DispositivoOut.fichas`
    fichas: list[str] | None = None

    @model_serializer(mode="wrap")
    def _fichas(self, handler):
        return _sem_fichas_desligadas(self, handler)


class GrupoOut(BaseModel):
    tipo: str
    #: o nome do grupo na tela ("Relés de proteção")
    titulo: str
    itens: list[OutroOut]


class EquipamentosOut(BaseModel):
    usina_id: int
    usina_codigo: str
    usina_nome: str
    dispositivos: list[DispositivoOut]
    #: os nós do meuPlano que podem ser cada tipo de dispositivo: `{"transformador": [...], "inversor": [...]}`
    candidatos: dict[str, list[CandidatoOut]]
    #: falso = os nós não foram lidos agora (os dispositivos vêm assim mesmo, sem candidatos e sem sugestão)
    meuplano_lido: bool
    #: por que não (a frase vai à tela)
    aviso: str | None = None
    #: `ligados` e `total` contam só os transformadores e os inversores (os que a tela mostra)
    ligados: int
    total: int
    #: quantas strings ativas a usina tem no índice, e quantas já têm nó no meuPlano (elas não entram na lista: o nó
    #: de cada uma é ligado pela rotina do meuPlano, não pela pessoa)
    strings: int = 0
    strings_ligadas: int = 0
    #: os relés, as estações e os medidores da fronteira, cada tipo no grupo dele (o grupo vazio não vem). A pessoa
    #: liga o nó deles como o dos transformadores, com os candidatos de `candidatos[tipo]`; não há sugestão
    grupos: list[GrupoOut] = []


class NoDoDispositivoIn(BaseModel):
    model_config = {"extra": "forbid"}
    gd: int
    #: o nó do meuPlano naquela posição; nulo desliga
    node_id: int | None = Field(ge=1, le=2_147_483_647)


class NosIn(BaseModel):
    model_config = {"extra": "forbid"}
    nos: list[NoDoDispositivoIn] = Field(max_length=dispositivos.TETO)


def _usina(db: Session, gerente: User, usina_id: int) -> PlantLink:
    link = db.scalar(svc.no_escopo(select(PlantLink).where(PlantLink.id == usina_id), PlantLink.empresa_id, gerente))
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usina não encontrada nesta empresa")
    return link


async def _nos_do_meuplano(db: Session, gerente: User, usina: PlantLink) -> tuple[list[dict] | None, str | None]:
    """Os nós da usina no meuPlano, lidos com a conta DA EMPRESA; ou nulo e o porquê."""
    if usina.mp_usina_id is None:
        return None, "Esta usina não está ligada ao meuPlano: não há nós para ligar."
    try:
        cliente = await integracoes.cliente_meuplano(db, svc.empresa_exigida(gerente))
        nos = await cliente.nos_da_usina(usina.mp_usina_id)
    except RuntimeError as exc:                            # a empresa sem a conta do meuPlano: a frase já é para a tela
        if type(exc) is RuntimeError:
            return None, str(exc)
        log.warning("equipamentos: meuPlano sem leitura para a usina %s (%s)", usina.id, type(exc).__name__)
        return None, "O meuPlano não respondeu agora: os nós para escolher não vieram. Tente de novo em instantes."
    except Exception as exc:  # noqa: BLE001 — a tela abre com o meuPlano fora
        log.warning("equipamentos: meuPlano sem leitura para a usina %s (%s)", usina.id, type(exc).__name__)
        return None, "O meuPlano não respondeu agora: os nós para escolher não vieram. Tente de novo em instantes."
    return [n for n in nos if isinstance(n, dict) and isinstance(n.get("id"), int)], None


def _local(no: dict) -> str:
    partes = [p.strip() for p in str(no.get("path") or "").split(">") if p.strip()]
    return " > ".join(partes[1:-1])


def _rotulo(no: dict) -> str:
    return " · ".join(p for p in (str(no.get("display_name") or ""), str(no.get("code") or ""), _local(no)) if p)


def _fichas_de(db: Session, usina: PlantLink, todas: list[DeviceLink]) -> dict[int, list[str]] | None:
    """Quem tem ficha de cada dispositivo (`fichas.sistemas_por_dispositivo`), ou nulo com as fichas desligadas: aí
    nada é lido das tabelas delas. A leitura das fichas que falha (a migração delas não rodou) não derruba a tela: o
    campo não vem, como desligado, e fica no log."""
    if not get_settings().fichas_ler:
        return None
    try:
        return fichas.sistemas_por_dispositivo(db, usina, todas)
    except SQLAlchemyError:
        db.rollback()
        log.warning("equipamentos: as fichas da usina %s não foram lidas", usina.id, exc_info=True)
        return None


def _montar(usina: PlantLink, todas: list[DeviceLink], nos: list[dict] | None, aviso: str | None,
            com_ficha: dict[int, list[str]] | None = None) -> EquipamentosOut:
    # a tela é dos transformadores e dos inversores: as strings (centenas por usina) só entram na conta de cada
    # inversor, tirada do índice. Quem liga o nó delas é a rotina do meuPlano (`PUT …/dispositivos/nos`)
    linhas = [x for x in todas if x.tipo in sugestao_de_nos.TIPO_DO_NO]
    strings = [x for x in todas if x.tipo == "string" and x.ativo]
    do_pai: dict[int | None, list[DeviceLink]] = {}
    for s in strings:
        do_pai.setdefault(s.pai_id, []).append(s)
    por_no = {n["id"]: n for n in nos or []}
    planos = [{"gd": x.id, "tipo": x.tipo, "nome": x.nome, "pai": x.pai_id, "ativo": bool(x.ativo),
               "node_id": x.mp_node_id} for x in linhas]
    sugestoes = sugestao_de_nos.sugerir(planos, nos) if nos else {}
    saida = {x.id: DispositivoOut(
        gd=x.id, codigo=codigo_do_dispositivo(x.id), tipo=x.tipo, tipo_rotulo=ROTULO_DO_TIPO.get(x.tipo, x.tipo),
        nome=x.nome, ativo=bool(x.ativo),
        no=NoOut(id=x.mp_node_id, rotulo=_rotulo(por_no[x.mp_node_id]) if x.mp_node_id in por_no else None)
        if x.mp_node_id is not None else None,
        sugestao=SugestaoOut(**sugestoes[x.id]) if x.id in sugestoes else None,
        strings=len(do_pai.get(x.id, [])),
        strings_ligadas=sum(1 for s in do_pai.get(x.id, []) if s.mp_node_id is not None),
        fichas=com_ficha.get(x.id, []) if com_ficha is not None else None) for x in linhas}
    raizes = []
    for x in linhas:                                       # a árvore: quem tem pai nesta usina vai debaixo dele
        (saida[x.pai_id].filhos if x.pai_id in saida else raizes).append(saida[x.id])
    nome_de = {x.id: x.nome for x in todas}
    grupos = [GrupoOut(tipo=tipo, titulo=titulo, itens=[OutroOut(
        gd=x.id, codigo=codigo_do_dispositivo(x.id), nome=x.nome, ativo=bool(x.ativo), debaixo_de=nome_de.get(x.pai_id),
        no=NoOut(id=x.mp_node_id, rotulo=_rotulo(por_no[x.mp_node_id]) if x.mp_node_id in por_no else None)
        if x.mp_node_id is not None else None,
        fichas=com_ficha.get(x.id, []) if com_ficha is not None else None)
        for x in todas if x.tipo == tipo]) for tipo, titulo in GRUPOS.items()]
    return EquipamentosOut(
        usina_id=usina.id, usina_codigo=codigo(usina.id), usina_nome=usina.nome, dispositivos=raizes,
        candidatos={tipo: [CandidatoOut(id=n["id"], codigo=str(n.get("code") or ""),
                                        nome=str(n.get("display_name") or ""), local=_local(n), rotulo=_rotulo(n))
                           for n in sugestao_de_nos.candidatos(nos or [], tipo)] for tipo in sugestao_de_nos.TIPOS_DO_NO},
        meuplano_lido=nos is not None, aviso=aviso,
        ligados=sum(1 for x in linhas if x.mp_node_id is not None), total=len(linhas),
        strings=len(strings), strings_ligadas=sum(1 for s in strings if s.mp_node_id is not None),
        grupos=[g for g in grupos if g.itens])


@router.get("/usinas/{usina_id}/dispositivos", response_model=EquipamentosOut)
async def equipamentos_da_usina(usina_id: int, db: Session = Depends(get_db),
                                gerente: User = Depends(gestor_empresa_atual)) -> EquipamentosOut:
    """Os dispositivos da usina no índice (a árvore), o nó do meuPlano de cada um, os nós candidatos lidos agora e a
    sugestão do GS. Sem o meuPlano, os dispositivos vêm assim mesmo, com o `aviso`."""
    usina = _usina(db, gerente, usina_id)
    nos, aviso = await _nos_do_meuplano(db, gerente, usina)
    todas = dispositivos.todos_da_usina(db, usina)
    return _montar(usina, todas, nos, aviso, _fichas_de(db, usina, todas))


def _no_em_palavras(no: int | None, por_no: dict[int, dict]) -> str:
    if no is None:
        return "sem nó"
    return f"nó {no}" + (f" ({por_no[no].get('display_name')})" if no in por_no and por_no[no].get("display_name") else "")


@router.put("/usinas/{usina_id}/dispositivos/nos", response_model=EquipamentosOut)
async def gravar_nos_da_usina(usina_id: int, body: NosIn, db: Session = Depends(get_db),
                              gerente: User = Depends(gestor_empresa_atual)) -> EquipamentosOut:
    """A pessoa confirma o nó de cada dispositivo que veio no pedido (nulo desliga); o que não veio fica como está.
    O nó tem de ser desta usina no meuPlano e do tipo do dispositivo. Devolve a tela de novo."""
    usina = _usina(db, gerente, usina_id)
    linhas = {x.id: x for x in dispositivos.todos_da_usina(db, usina)}
    gds = [d.gd for d in body.nos]
    nos_pedidos = [d.node_id for d in body.nos if d.node_id is not None]
    if len(set(gds)) != len(gds):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "O mesmo equipamento veio mais de uma vez.")
    if len(set(nos_pedidos)) != len(nos_pedidos):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "O mesmo nó foi escolhido para mais de um equipamento: um nó é "
                                                         "uma posição só.")
    if any(gd not in linhas for gd in gds):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Equipamento não encontrado nesta usina")
    if any(linhas[gd].tipo not in sugestao_de_nos.TIPOS_DO_NO for gd in gds):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "As strings não se ligam aqui: o nó de cada uma é ligado pelo meuPlano, sozinho. Nada foi "
                            "gravado.")
    nos, aviso = await _nos_do_meuplano(db, gerente, usina)
    por_no = {n["id"]: n for n in nos or []}
    pedido = {linhas[d.gd]: d.node_id for d in body.nos}
    for linha, no in pedido.items():                       # o nó novo é conferido contra o meuPlano; desligar não precisa
        if no is None or no == linha.mp_node_id:
            continue
        if nos is None:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                (aviso or "O meuPlano não respondeu agora.") + " Nada foi gravado.")
        if por_no.get(no, {}).get("type_code") not in sugestao_de_nos.TIPOS_DO_NO[linha.tipo]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"O nó {no} não é {_UM[linha.tipo]} desta usina no meuPlano. Nada foi gravado.")
    antes = {linha: linha.mp_node_id for linha in pedido}
    try:
        dispositivos.aplicar_nos(db, pedido)
        for linha, era in antes.items():                   # quem mudou o quê: no histórico da usina, como os dados dela
            if linha.mp_node_id != era:
                quem = f"{codigo_do_dispositivo(linha.id)} {linha.nome}: "
                dados_da_usina.historico(db, usina, "no_do_dispositivo", quem + _no_em_palavras(era, por_no),
                                         quem + _no_em_palavras(linha.mp_node_id, por_no), por=gerente, sistema="gs")
        db.commit()
    except dispositivos.NoDeOutro as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"O nó {exc.no} já está no equipamento {codigo_do_dispositivo(exc.gd)}. Um nó é uma posição "
                            "só: tire-o de lá no mesmo salvar. Nada foi gravado.") from exc
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outra pessoa ligou os mesmos nós agora: nada foi gravado. Abra de novo e confira.") from None
    todas = dispositivos.todos_da_usina(db, usina)
    return _montar(usina, todas, nos, aviso, _fichas_de(db, usina, todas))


# --------------------------------------------------------------------------- o dispositivo que nasce no GS
class NascimentoIn(BaseModel):
    model_config = {"extra": "forbid"}
    #: `medidor_ssu` ou `string` (`nascimentos.TIPOS_LIBERADOS`); os outros tipos são recusados
    tipo: str = Field(max_length=20)
    #: o nome do medidor. Na string não se escolhe: é sempre "String <numero>"
    nome: str | None = Field(default=None, max_length=160)
    #: o `gd` do inversor da string; no medidor, nulo (é da usina). O teto é o da coluna (o número maior nem chega
    #: ao banco)
    pai: int | None = Field(default=None, ge=1, le=2_147_483_647)
    #: o que o tipo pede: `{modelo, ip, porta, slave_id, wh_por_pulso, rtc, rtp}` no medidor;
    #: `{numero, modulo, quantidade_modulos}` na string
    atributos: dict


class NascimentoCorrigidoIn(BaseModel):
    model_config = {"extra": "forbid"}
    nome: str | None = Field(default=None, max_length=160)
    pai: int | None = Field(default=None, ge=1, le=2_147_483_647)
    atributos: dict


class NascimentoOut(BaseModel):
    #: o número do dispositivo no GS, que ele já tem antes de nascer no meuWatt
    gd: int
    codigo: str
    tipo: str
    nome: str
    #: o `gd` do pai (o inversor da string), ou nulo
    pai: int | None
    atributos: dict
    #: aguardando (o meuWatt ainda não buscou), criado, recusado (com `motivo`) ou cancelado
    estado: str
    #: a referência no meuWatt, depois de criado (`ssu:31`, `str:111:7`)
    ref: str | None
    #: só no recusado: a frase do meuWatt, como veio, e o status que ele deu
    motivo: str | None
    recusa_status: int | None
    criado_em: datetime
    atualizado_em: datetime


class NascimentosOut(BaseModel):
    nascimentos: list[NascimentoOut]


def _nascimento(pedido: Nascimento, linha: DeviceLink) -> NascimentoOut:
    return NascimentoOut(gd=linha.id, codigo=codigo_do_dispositivo(linha.id), tipo=linha.tipo, nome=linha.nome,
                         pai=linha.pai_id, atributos=pedido.atributos, estado=pedido.estado, ref=linha.mw_ref,
                         motivo=pedido.motivo, recusa_status=pedido.recusa_status, criado_em=pedido.criado_em,
                         atualizado_em=pedido.atualizado_em)


def _nascimentos_ligados() -> None:
    """`NASCIMENTOS` desligado: as rotas do dispositivo que nasce no GS não existem para a equipe (404)."""
    if not get_settings().nascimentos:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")


def _no_historico(db: Session, usina: PlantLink, linha: DeviceLink, antes: str | None, depois: str, gerente: User
                  ) -> None:
    quem = f"{codigo_do_dispositivo(linha.id)} {linha.nome}: "
    dados_da_usina.historico(db, usina, "nascimento_de_dispositivo", quem + antes if antes else None, quem + depois,
                             por=gerente, sistema="gs")


@router.get("/usinas/{usina_id}/dispositivos/nascimentos", response_model=NascimentosOut)
def nascimentos_da_usina(usina_id: int, db: Session = Depends(get_db),
                         gerente: User = Depends(gestor_empresa_atual)) -> NascimentosOut:
    """Os dispositivos cadastrados no GS para nascer no meuWatt, em qualquer estado, na ordem do número."""
    _nascimentos_ligados()
    usina = _usina(db, gerente, usina_id)
    return NascimentosOut(nascimentos=[_nascimento(n, d) for n, d in nascimentos.da_usina(db, usina)])


@router.post("/usinas/{usina_id}/dispositivos/nascimentos", response_model=NascimentoOut,
             status_code=status.HTTP_201_CREATED)
def cadastrar_nascimento(usina_id: int, body: NascimentoIn, db: Session = Depends(get_db),
                         gerente: User = Depends(gestor_empresa_atual)) -> NascimentoOut:
    """O gerente cadastra o medidor da fronteira ou a string que ainda não existe no meuWatt. O dispositivo ganha o
    número do GS na hora e fica aguardando: o meuWatt busca, cria e devolve a referência (ou a recusa, com a frase)."""
    _nascimentos_ligados()
    usina = _usina(db, gerente, usina_id)
    try:
        pedido, linha = nascimentos.criar(db, usina, tipo=body.tipo, nome=body.nome, pai_gd=body.pai,
                                          atributos=body.atributos, por=gerente)
        _no_historico(db, usina, linha, None, "cadastrado no GS, aguardando nascer no meuWatt", gerente)
        db.commit()
    except nascimentos.Recusa as exc:
        db.rollback()
        raise HTTPException(exc.status, str(exc)) from exc
    return _nascimento(pedido, linha)


@router.put("/usinas/{usina_id}/dispositivos/nascimentos/{gd}", response_model=NascimentoOut)
def corrigir_nascimento(usina_id: int, gd: int, body: NascimentoCorrigidoIn, db: Session = Depends(get_db),
                        gerente: User = Depends(gestor_empresa_atual)) -> NascimentoOut:
    """O cadastro que o meuWatt recusou, corrigido, volta a aguardar com o mesmo número. O tipo não muda."""
    _nascimentos_ligados()
    usina = _usina(db, gerente, usina_id)
    try:
        pedido, linha = nascimentos.reenviar(db, usina, gd, nome=body.nome, pai_gd=body.pai, atributos=body.atributos)
        _no_historico(db, usina, linha, "recusado pelo meuWatt", "corrigido, aguardando nascer no meuWatt", gerente)
        db.commit()
    except nascimentos.Recusa as exc:
        db.rollback()
        raise HTTPException(exc.status, str(exc)) from exc
    return _nascimento(pedido, linha)


@router.delete("/usinas/{usina_id}/dispositivos/nascimentos/{gd}", response_model=NascimentoOut)
def cancelar_nascimento(usina_id: int, gd: int, db: Session = Depends(get_db),
                        gerente: User = Depends(gestor_empresa_atual)) -> NascimentoOut:
    """Cancela o que ainda não nasceu (aguardando ou recusado). O número não volta a ser de outro dispositivo.
    Cancelar de novo é 200 sem mudar; o que já nasceu é 409 (remove-se no meuWatt)."""
    _nascimentos_ligados()
    usina = _usina(db, gerente, usina_id)
    try:
        era = nascimentos.da_usina_um(db, usina, gd)[0].estado
        pedido, linha, mudou = nascimentos.cancelar(db, usina, gd, por=gerente)
        if mudou:
            _no_historico(db, usina, linha, era, "cancelado", gerente)
        db.commit()
    except nascimentos.Recusa as exc:
        db.rollback()
        raise HTTPException(exc.status, str(exc)) from exc
    return _nascimento(pedido, linha)
