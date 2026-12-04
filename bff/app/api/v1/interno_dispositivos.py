"""O índice de dispositivos pela porta da máquina (guarda-chuva, fase 2, 26/11/2026): o servidor do sistema manda, só
com a chave dele (`X-Sistema` + `X-Chave-Interna`, sem pessoa), a lista INTEIRA das posições de equipamento de uma
usina ligada a ele, e recebe de volta o número de cada uma no GS (`GD-000123`) para guardar ao lado do registro dele.

É a única ESCRITA que a chave faz sozinha, e é estreita de propósito: o sistema grava só as referências DELE de
dispositivo, só nas usinas ligadas a ele, nunca um dado da usina e nunca a referência de outro sistema. A regra da
lista (o que nasce, o que muda, o que fica ausente, o que recusa) está em `services/dispositivos.py`.

- `PUT /maquina/usinas/{gs}/dispositivos`: a lista inteira. Idempotente: a mesma lista de novo não muda nada.
- `GET /maquina/usinas/{gs}/dispositivos`: o que o GS guarda daquela usina para o sistema que chama, com os ausentes.

- `PUT /maquina/usinas/{gs}/dispositivos/nos`: o meuPlano liga os nós dele aos dispositivos que já existem (não cria
  dispositivo), pela referência padrão. Grava só a coluna DELE (`mp_node_id`).

- `PUT /maquina/usinas/{gs}/dispositivos/proprios`: o meuPlano manda a lista inteira dos dispositivos que NASCEM dele
  (03/12/2026): o equipamento de rede e de acesso que o meuWatt não cadastra (datalogger, computador, roteador,
  switch, modem). A posição é o nó; cada um ganha um número do GS, como os do meuWatt.

Quem manda a lista é só o meuWatt (transformadores e inversores); quem liga nós e manda os próprios é só o meuPlano; os
dois leem. Uma linha no Registro de acessos por sistema, usina e hora.

O dispositivo que NASCE no GS (fase 5, 30/11/2026; a regra em `services/nascimentos.py`): o meuWatt busca os que
aguardam e devolve o resultado, e a lista dele passa pela guarda da foto.

- `GET /maquina/dispositivos/nascimentos`: os que aguardam, nas usinas ligadas a quem chama.
- `PUT /maquina/dispositivos/nascimentos/{gd}`: criado (com a referência de lá) ou recusado (com a frase de lá).
- a guarda da foto, no `PUT …/dispositivos`: com nascimento aguardando na usina, a lista que traz referência que o GS
  não conhece é 409 com os números que aguardam, e nada é gravado.

As duas rotas e a guarda da foto ficam atrás de `NASCIMENTOS` (desligado: as rotas 503, e a guarda nem roda, sem ler a
tabela dos nascimentos: o `PUT …/dispositivos` é o de antes, letra por letra). Desligar depois de ligar solta a guarda
para o pedido que ficou aguardando (`nascimentos.seguram_a_foto`).
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.interno_sistemas import _NAO, NOMES, REFERENCIA, RefMeuWatt, codigo, codigo_do_dispositivo, sistema
from app.core.config import get_settings
from app.core.db import get_db
from app.models.plant import DeviceLink, PlantLink
from app.services import acessos, dados_da_usina, dispositivos, nascimentos

router = APIRouter(prefix="/api/v1/interno/maquina", tags=["interno · sistemas da família"])


class DispositivoIn(BaseModel):
    model_config = {"extra": "forbid"}
    #: a referência no sistema que manda, na grafia padrão (`trafo:41`, `inv:99`)
    ref: str = Field(max_length=60)
    tipo: str = Field(max_length=20)
    #: o rótulo que o sistema usa ("TR-01", "INV12")
    nome: str = Field(max_length=160)
    #: a referência do dispositivo acima, da MESMA lista (o transformador do inversor), ou nulo
    pai: str | None = Field(default=None, max_length=60)

    @field_validator("nome")
    @classmethod
    def _nome(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("o dispositivo precisa de um nome")
        return v


class ListaIn(BaseModel):
    model_config = {"extra": "forbid"}
    dispositivos: list[DispositivoIn] = Field(max_length=dispositivos.TETO)


class RefDoDispositivo(BaseModel):
    ref: str | int


class NoDoMeuPlano(BaseModel):
    node_id: int


class NoIn(BaseModel):
    model_config = {"extra": "forbid"}
    #: o dispositivo, pela referência padrão (`inv:99`, `trafo:41`)
    ref: str = Field(max_length=60)
    #: o `nodes.id` do meuPlano naquela posição; nulo desliga
    node_id: int | None = Field(ge=1, le=2_147_483_647)


class NosIn(BaseModel):
    model_config = {"extra": "forbid"}
    nos: list[NoIn] = Field(max_length=dispositivos.TETO)


class ProprioIn(BaseModel):
    model_config = {"extra": "forbid"}
    #: o `nodes.id` do meuPlano: é a posição do dispositivo
    node_id: int = Field(ge=1, le=2_147_483_647)
    #: um de `dispositivos.DO_MEUPLANO`
    tipo: str = Field(max_length=20)
    #: o rótulo que o meuPlano usa ("PC da sala de controle", "Roteador")
    nome: str = Field(max_length=160)

    @field_validator("nome")
    @classmethod
    def _nome(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("o dispositivo precisa de um nome")
        return v


class PropriosIn(BaseModel):
    model_config = {"extra": "forbid"}
    dispositivos: list[ProprioIn] = Field(max_length=dispositivos.TETO)


class DispositivoOut(BaseModel):
    #: o número do dispositivo no GS
    gd: int
    codigo: str
    tipo: str
    nome: str
    #: o `gd` do dispositivo acima, ou nulo
    pai: int | None
    #: falso = não veio na última lista (a linha fica, com o mesmo número)
    ativo: bool
    #: para o meuWatt, só a referência dele. Para o meuPlano, as duas: a do meuWatt (a chave comum, que ele mandou) e o
    #: nó dele, nulo quando a posição ainda não tem nó
    meuwatt: RefDoDispositivo | None = None
    meuplano: NoDoMeuPlano | None = None


class DispositivosOut(BaseModel):
    dispositivos: list[DispositivoOut]


class GravadosOut(DispositivosOut):
    #: o que ESTE pedido fez: os que ganharam número, os que mudaram (nome, tipo, pai, ou voltaram) e os que ficaram
    #: ausentes agora
    criados: int
    alterados: int
    ausentes: int


class NosLigadosOut(DispositivosOut):
    #: o que ESTE pedido fez: os dispositivos que ganharam (ou trocaram de) nó e os que perderam o nó
    ligados: int
    desligados: int
    #: as referências do pedido que não são de dispositivo desta usina (não é erro: ficam sem nó)
    sem_dispositivo: list[str]


def _usina(db: Session, request: Request, gs: int, abertos: tuple[str, ...], recusa: str) -> tuple[str, PlantLink]:
    """Quem chama (pela chave), que tem de ser um dos `abertos` (senão 403 com a `recusa`), e a usina, que tem de estar
    ligada a ELE. A que não existe e a que não é dele respondem igual (a porta não confirma o que existe)."""
    quem = sistema(request)
    if quem not in REFERENCIA:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este sistema usa as usinas do GS: não tem usina ligada a ele.")
    if quem not in abertos:
        raise HTTPException(status.HTTP_403_FORBIDDEN, recusa.format(nome=NOMES[quem]))
    usina = db.get(PlantLink, gs)
    if usina is None or getattr(usina, REFERENCIA[quem]) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NAO)
    return quem, usina


#: as recusas (403) de quem tem usina no GS mas não entra naquela rota
_AINDA_NAO = "O índice de dispositivos ainda não recebe do {nome}: por enquanto, só do meuWatt."
_SO_O_MEUPLANO = "Quem liga nós aos dispositivos é o meuPlano: o {nome} não tem nó a ligar."
_SO_DO_MEUPLANO = "Os dispositivos de rede e de acesso nascem do meuPlano: o {nome} manda os dele pela lista."


def _saida(db: Session, quem: str, usina: PlantLink) -> list[DispositivoOut]:
    """Para o meuWatt, os dispositivos com referência dele, e só ela. Para o meuPlano, TODOS os da usina (para ele
    guardar o número do GS em cada nó e ver o que ainda está sem nó), com a referência do meuWatt e o nó dele."""
    def comum(x: DeviceLink) -> dict:
        return dict(gd=x.id, codigo=codigo_do_dispositivo(x.id), tipo=x.tipo, nome=x.nome, pai=x.pai_id,
                    ativo=bool(x.ativo))
    if quem in dispositivos.LIGA_NOS:
        return [DispositivoOut(**comum(x), meuwatt=RefDoDispositivo(ref=x.mw_ref) if x.mw_ref else None,
                               meuplano=NoDoMeuPlano(node_id=x.mp_node_id) if x.mp_node_id is not None else None)
                for x in dispositivos.todos_da_usina(db, usina)]
    campo = dispositivos.REFERENCIA[quem]
    return [DispositivoOut(**comum(x), **{quem: RefDoDispositivo(ref=getattr(x, campo))})
            for x in dispositivos.da_usina(db, quem, usina)]


@router.get("/usinas/{gs}/dispositivos", response_model=DispositivosOut, response_model_exclude_unset=True)
def dispositivos_da_usina(gs: int, request: Request, db: Session = Depends(get_db)) -> DispositivosOut:
    quem, usina = _usina(db, request, gs, (*dispositivos.GRAFIA, *dispositivos.LIGA_NOS), _AINDA_NAO)
    acessos.registrar(db, request, acao="leitura", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} leu pela porta da máquina (só a chave, sem pessoa): os dispositivos da "
                             f"usina {codigo(usina.id)}")
    return DispositivosOut(dispositivos=_saida(db, quem, usina))


@router.put("/usinas/{gs}/dispositivos", response_model=GravadosOut, response_model_exclude_unset=True)
def gravar_dispositivos(gs: int, body: ListaIn, request: Request, db: Session = Depends(get_db)) -> GravadosOut:
    quem, usina = _usina(db, request, gs, tuple(dispositivos.GRAFIA), _AINDA_NAO)
    itens = [d.model_dump() for d in body.dispositivos]
    try:
        dispositivos.conferir(quem, itens)
    except dispositivos.ListaInvalida as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    # a guarda da foto: com nascimento aguardando nesta usina, a referência que o GS não conhece pode ser a do
    # dispositivo que nasceu lá e cujo resultado não chegou aqui; gravá-la daria a ele um segundo número. Só lê, e a
    # usina sem nascimento aguardando segue direto. Com `NASCIMENTOS` desligado não roda (não lê nada)
    abertos, novas = nascimentos.seguram_a_foto(db, quem, usina, [d["ref"] for d in itens])
    if abertos and novas:
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "mensagem": "Há dispositivo cadastrado no Gestão Solar esperando nascer nesta usina ("
                        + ", ".join(codigo_do_dispositivo(gd) for gd in abertos) + "), e a lista trouxe referência que "
                        "o GS não conhece (" + ", ".join(novas[:20]) + ("…" if len(novas) > 20 else "") + "): devolva "
                        "antes o resultado de cada nascimento. Nada foi gravado.",
            "nascimentos_abertos": abertos})
    acessos.registrar(db, request, acao="gravacao", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} gravou pela porta da máquina (só a chave, sem pessoa): os dispositivos da "
                             f"usina {codigo(usina.id)}")
    try:
        feito = dispositivos.gravar(db, quem, usina, itens)
        db.commit()
    except dispositivos.DeOutraUsina as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except IntegrityError:                                 # a mesma referência nasceu em outro pedido, agora
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outro pedido gravou os mesmos dispositivos agora: nada foi gravado, mande de novo.") from None
    return GravadosOut(dispositivos=_saida(db, quem, usina), **feito)


@router.put("/usinas/{gs}/dispositivos/nos", response_model=NosLigadosOut, response_model_exclude_unset=True)
def ligar_nos(gs: int, body: NosIn, request: Request, db: Session = Depends(get_db)) -> NosLigadosOut:
    """O meuPlano diz em qual dispositivo (pela referência padrão) está cada nó dele. Só mexe no que veio no pedido; o
    nó nulo desliga. Idempotente."""
    quem, usina = _usina(db, request, gs, dispositivos.LIGA_NOS, _SO_O_MEUPLANO)
    itens = [d.model_dump() for d in body.nos]
    try:
        dispositivos.conferir_nos(itens)
    except dispositivos.ListaInvalida as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    acessos.registrar(db, request, acao="gravacao", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} gravou pela porta da máquina (só a chave, sem pessoa): os nós dele nos "
                             f"dispositivos da usina {codigo(usina.id)}")
    try:
        feito = dispositivos.ligar_nos(db, usina, itens)
        db.commit()
    except dispositivos.NoDeOutro as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"O nó {exc.no} já está no dispositivo {codigo_do_dispositivo(exc.gd)}. Um nó é uma posição "
                            "só: desligue-o de lá no mesmo pedido. Nada foi gravado.") from exc
    except IntegrityError:                                 # o mesmo nó entrou por outro pedido, agora
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outro pedido ligou os mesmos nós agora: nada foi gravado, mande de novo.") from None
    return NosLigadosOut(dispositivos=_saida(db, quem, usina), **feito)


class PropriosOut(DispositivosOut):
    #: o que ESTE pedido fez: os que ganharam número, os que mudaram (nome, tipo, ou voltaram) e os que ficaram ausentes
    criados: int
    alterados: int
    ausentes: int
    #: os nós do pedido que já são a posição de um dispositivo de outro sistema nesta usina (não é erro: ficam como estão)
    ja_ligados: list[int]


@router.put("/usinas/{gs}/dispositivos/proprios", response_model=PropriosOut, response_model_exclude_unset=True)
def gravar_proprios(gs: int, body: PropriosIn, request: Request, db: Session = Depends(get_db)) -> PropriosOut:
    """O meuPlano manda a lista INTEIRA dos dispositivos da usina que nascem dele (o equipamento de rede e de acesso:
    datalogger, computador, roteador, switch, modem). A posição é o nó. Idempotente; o que não veio fica ausente."""
    quem, usina = _usina(db, request, gs, dispositivos.LIGA_NOS, _SO_DO_MEUPLANO)
    itens = [d.model_dump() for d in body.dispositivos]
    try:
        dispositivos.conferir_do_meuplano(itens)
    except dispositivos.ListaInvalida as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    acessos.registrar(db, request, acao="gravacao", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} gravou pela porta da máquina (só a chave, sem pessoa): os dispositivos "
                             f"que nascem dele na usina {codigo(usina.id)}")
    try:
        feito = dispositivos.gravar_do_meuplano(db, usina, itens)
        db.commit()
    except dispositivos.DeOutraUsina as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except IntegrityError:                                 # o mesmo nó entrou por outro pedido, agora
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outro pedido gravou os mesmos dispositivos agora: nada foi gravado, mande de novo.") from None
    return PropriosOut(dispositivos=_saida(db, quem, usina), **feito)


# --------------------------------------------------------------------------- o dispositivo que nasce no GS
#: a recusa (403) de quem tem usina no GS mas ainda não recebe dispositivo criado aqui
_SO_NASCE_NO_MEUWATT = "O Gestão Solar ainda não cria dispositivo no {nome}: por enquanto, só no meuWatt."
_DESLIGADOS = "O Gestão Solar ainda não cria dispositivo em outro sistema neste ambiente."


class UsinaDoNascimento(BaseModel):
    gs: int
    meuwatt: RefMeuWatt


class PaiDoNascimento(BaseModel):
    #: o número do pai no GS e a referência dele no meuWatt (o inversor da string)
    gd: int
    meuwatt: RefDoDispositivo


class NascimentoDaMaquina(BaseModel):
    #: o número que o dispositivo JÁ tem no GS: o sistema o guarda ao lado do registro que criar
    gd: int
    usina: UsinaDoNascimento
    tipo: str
    nome: str
    pai: PaiDoNascimento | None
    #: o que o tipo pede (`services/nascimentos.py`): o endereço e as constantes do medidor, a entrada da string
    atributos: dict


class NascimentosDaMaquina(BaseModel):
    #: este GS recusa a lista com referência desconhecida enquanto há nascimento aguardando (a guarda da foto). O
    #: sistema só processa nascimento de um GS que diga isto
    guarda_da_foto: Literal[True] = True
    nascimentos: list[NascimentoDaMaquina]


class ResultadoIn(BaseModel):
    model_config = {"extra": "forbid"}
    resultado: Literal["criado", "recusado"]
    #: no criado: a referência do registro que o sistema criou, na grafia padrão (`ssu:31`, `str:111:7`)
    ref: str | None = Field(default=None, min_length=1, max_length=60)
    #: no recusado: o status que a regra de lá deu (4xx) e a frase, que vai à tela do gerente como veio
    status: int | None = Field(default=None, ge=400, le=499)
    motivo: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _par(self) -> "ResultadoIn":
        if self.resultado == "criado" and (self.ref is None or self.status is not None or self.motivo is not None):
            raise ValueError("o criado vem com a ref, e só com ela")
        if self.resultado == "recusado" and (self.status is None or self.motivo is None or self.ref is not None):
            raise ValueError("o recusado vem com o status e o motivo, e só com eles")
        return self


class ResultadoOut(BaseModel):
    gd: int
    codigo: str
    #: como o pedido ficou no GS: criado ou recusado
    estado: str
    #: a referência do dispositivo no sistema; nula no recusado
    ref: str | None


def _quem_recebe(request: Request) -> str:
    """Quem chama (pela chave, 401), que tem de ser um sistema em que o GS cria dispositivo (403), e a parte ligada
    (`NASCIMENTOS`, 503). Nesta ordem."""
    quem = sistema(request)
    if quem not in REFERENCIA:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este sistema usa as usinas do GS: não tem usina ligada a ele.")
    if quem not in nascimentos.SISTEMAS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _SO_NASCE_NO_MEUWATT.format(nome=NOMES[quem]))
    if not get_settings().nascimentos:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _DESLIGADOS)
    return quem


@router.get("/dispositivos/nascimentos", response_model=NascimentosDaMaquina)
def nascimentos_que_aguardam(request: Request, db: Session = Depends(get_db)) -> NascimentosDaMaquina:
    """Os dispositivos cadastrados no GS que aguardam nascer no sistema que chama, só nas usinas ligadas a ele, na ordem
    do número. O recusado sai daqui até a pessoa corrigir; o cancelado e o criado não voltam."""
    quem = _quem_recebe(request)
    acessos.registrar(db, request, acao="leitura", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} leu pela porta da máquina (só a chave, sem pessoa): os dispositivos "
                             "cadastrados no GS que aguardam nascer nele")
    return NascimentosDaMaquina(nascimentos=[
        NascimentoDaMaquina(
            gd=d.id, usina=UsinaDoNascimento(gs=u.id, meuwatt=RefMeuWatt(slug=u.mw_plant_slug)), tipo=d.tipo,
            nome=d.nome, atributos=n.atributos,
            pai=PaiDoNascimento(gd=pai.id, meuwatt=RefDoDispositivo(ref=pai.mw_ref)) if pai is not None else None)
        for n, d, u, pai in nascimentos.pendentes(db, quem)])


@router.put("/dispositivos/nascimentos/{gd}", response_model=ResultadoOut)
def resultado_do_nascimento(gd: int, body: ResultadoIn, request: Request, db: Session = Depends(get_db)
                            ) -> ResultadoOut:
    """O que o sistema fez com o pedido. Criado: o dispositivo ganha a referência de lá (a mesma de novo é 200 sem
    mudar). Recusado: a frase fica para o gerente e o pedido sai da lista até ele corrigir. 404 para o número que não é
    de pedido do sistema que chama; 410 para o cancelado. Grava só a coluna DELE no dispositivo."""
    quem = _quem_recebe(request)
    try:
        feito = nascimentos.resultado(
            db, quem, gd, criado=body.ref if body.resultado == "criado" else None,
            recusa=(body.status, " ".join(body.motivo.split())) if body.resultado == "recusado" else None)
        if feito is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _NAO)
        pedido, linha, era = feito
        if era is not None:
            usina = db.get(PlantLink, pedido.plant_link_id)
            quem_e = f"{codigo_do_dispositivo(linha.id)} {linha.nome}: "
            dados_da_usina.historico(
                db, usina, "nascimento_de_dispositivo", quem_e + era,
                quem_e + (f"criado no {NOMES[quem]} ({linha.mw_ref})" if pedido.estado == nascimentos.CRIADO
                          else f"recusado pelo {NOMES[quem]} ({pedido.recusa_status}): {pedido.motivo}"),
                por=None, sistema=quem)
        db.commit()
    except nascimentos.Recusa as exc:
        db.rollback()
        raise HTTPException(exc.status, str(exc)) from exc
    except IntegrityError:                                 # a mesma referência entrou por outro pedido, agora
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outro pedido gravou a mesma referência agora: nada foi gravado, mande de novo.") from None
    if era is not None:
        acessos.registrar(db, request, acao="gravacao", sistema=quem, agrupar_s=3600,
                          motivo=f"{NOMES[quem]} gravou pela porta da máquina (só a chave, sem pessoa): o resultado dos "
                                 f"dispositivos cadastrados no GS, usina {codigo(pedido.plant_link_id)}")
    return ResultadoOut(gd=linha.id, codigo=codigo_do_dispositivo(linha.id), estado=pedido.estado, ref=linha.mw_ref)
