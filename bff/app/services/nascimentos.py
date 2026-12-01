"""O dispositivo que NASCE no GS e desce para o meuWatt (guarda-chuva, fase 5, 30/11/2026). Até aqui o índice só
recebia: o meuWatt mandava a lista dele e cada posição ganhava um número. Agora o gerente da O&M cadastra no GS um
dispositivo que ainda não existe em sistema nenhum, e o meuWatt o BUSCA (o GS não chama ninguém):

1. o gerente cadastra (`criar`): nasce a linha em `gs_device_links`, já com o número (`gd`), SEM referência e fora das
   listas do índice (`dispositivos.todos_da_usina` não a mostra), e o pedido em `gs_device_nascimentos`, aguardando;
2. o servidor do meuWatt lê os que aguardam nas usinas ligadas a ele (`pendentes`), cria o registro dele e devolve o
   resultado (`resultado`): criado, com a referência (a linha ganha o `mw_ref`), ou recusado, com a frase de lá;
3. a lista inteira do meuWatt (`dispositivos.gravar`) traz a referência nova, que o GS agora conhece: a linha fica
   ativa, com o nome, o tipo e o pai que o meuWatt disser, como qualquer dispositivo.

Nesta fatia nascem só o medidor da fronteira (`medidor_ssu`) e a string (`TIPOS_LIBERADOS`): são os dois que o meuWatt
sabe REMOVER quando o cadastro sai errado. Os outros tipos são recusados no cadastro.

A guarda da foto (`seguram_a_foto`): enquanto a usina tem nascimento aguardando, a lista do meuWatt que traz uma
referência que o GS não conhece é recusada inteira. Sem isso, o dispositivo criado lá cujo resultado não chegou aqui
ganharia um SEGUNDO número pela lista. A usina sem nascimento aguardando não passa por nada disto.

Tudo atrás de `NASCIMENTOS` (padrão falso), também a guarda e o filtro das listas (`dispositivos.so_nascidos`):
desligado, nenhum caminho que já existia antes da fase 5 lê `gs_device_nascimentos`, e a migração dela pode até faltar.
Desligar depois de ligar solta a guarda e devolve às listas os números que não nasceram (ver `seguram_a_foto`).

O número cancelado não volta: a linha do dispositivo fica (sem referência, fora das listas) e o número não é de mais
ninguém.

O clique do gerente (cancelar, corrigir) e o resultado do meuWatt podem chegar no mesmo instante: os três leem o pedido
com a linha TRAVADA (`_travado`), e o segundo espera o primeiro confirmar e decide pelo que ficou gravado. Sem isso o
pedido terminava cancelado (ou aguardando de novo) com a referência já gravada.
"""
import ipaddress
import re
from datetime import UTC, datetime

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.plant import DeviceLink, Nascimento, PlantLink
from app.models.user import User

#: os tipos que nascem no GS nesta fatia. Liberar outro é mudança de código, junto com o caminho de remoção dele no
#: meuWatt
TIPOS_LIBERADOS = ("medidor_ssu", "string")
#: o sistema em que o dispositivo nasce, e a coluna da usina que diz que ela está ligada a ele
SISTEMAS = {"meuwatt": "mw_plant_slug"}
AGUARDANDO, CRIADO, RECUSADO, CANCELADO = "aguardando", "criado", "recusado", "cancelado"
ESTADOS = (AGUARDANDO, CRIADO, RECUSADO, CANCELADO)
#: o tipo em palavras, para as frases
_O = {"medidor_ssu": "o medidor da fronteira", "string": "a string"}
#: o maior número de entrada CC de um inversor no meuWatt (`STRING_NUMBER_MAX` de lá)
ENTRADA_MAX = 32
#: o maior número de módulos de uma string no meuWatt (`module_count` de lá, `commissioning/strings_schemas.py`)
MODULOS_MAX = 100


class Recusa(ValueError):
    """O pedido não serve: o `status` e a frase vão a quem pediu."""

    def __init__(self, status: int, frase: str):
        super().__init__(frase)
        self.status = status


class AtributosDoMedidor(BaseModel):
    """O que o meuWatt precisa para ler o medidor da fronteira. As três constantes não têm padrão: um valor de enfeite
    daria energia errada."""
    model_config = {"extra": "forbid"}
    #: a chave do modelo no meuWatt (`abs-cel-ssu`); quem confere se existe é o meuWatt
    modelo: str = Field(min_length=1, max_length=80)
    ip: str = Field(max_length=40)
    porta: int = Field(ge=1, le=65535)
    slave_id: int = Field(ge=1, le=247)
    #: finitas: o infinito (`1e999` no JSON) passa no "maior que zero" e sairia daqui para o meuWatt como nulo
    wh_por_pulso: float = Field(gt=0, allow_inf_nan=False)
    rtc: float = Field(gt=0, allow_inf_nan=False)
    rtp: float = Field(gt=0, allow_inf_nan=False)

    @field_validator("modelo")
    @classmethod
    def _modelo(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("informe o modelo")
        return v

    @field_validator("ip")
    @classmethod
    def _ip(cls, v: str) -> str:
        try:
            return str(ipaddress.IPv4Address(v.strip()))
        except ValueError:
            raise ValueError("não é um endereço IPv4") from None


class AtributosDaString(BaseModel):
    model_config = {"extra": "forbid"}
    #: o número da ENTRADA CC do inversor em que a string está ligada
    numero: int = Field(ge=1, le=ENTRADA_MAX)
    #: o módulo fotovoltaico, pelo id dele no catálogo do meuWatt (`pv_modules.id`); quem confere é o meuWatt
    modulo: str = Field(min_length=1, max_length=120)
    quantidade_modulos: int = Field(ge=1, le=MODULOS_MAX)

    @field_validator("modulo")
    @classmethod
    def _modulo(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("informe o módulo")
        return v


_ATRIBUTOS = {"medidor_ssu": AtributosDoMedidor, "string": AtributosDaString}


def conferir_atributos(tipo: str, atributos: dict) -> dict:
    """Os atributos do tipo, conferidos e normalizados (o IP sem espaço, o modelo aparado). 422 com o campo."""
    try:
        return _ATRIBUTOS[tipo](**atributos).model_dump()
    except ValidationError as exc:
        erro = exc.errors()[0]
        campo = ".".join(str(p) for p in erro["loc"]) or "atributos"
        if erro["type"] == "missing":
            raise Recusa(422, f"Falta {campo} para cadastrar {_O[tipo]}.") from None
        if erro["type"] == "extra_forbidden":
            raise Recusa(422, f"{campo}: {_O[tipo]} não tem este atributo.") from None
        raise Recusa(422, f"{campo}: valor inválido ({erro.get('input')!r}).") from None


def _vaga(pai: DeviceLink) -> str | None:
    """O número da vaga do inversor no meuWatt (`inv:<vaga>`), ou nulo quando ele não tem referência de lá."""
    achado = re.fullmatch(r"inv:(\d+)", pai.mw_ref or "")
    return achado.group(1) if achado else None


def _montar(db: Session, usina: PlantLink, tipo: str, nome: str | None, pai_gd: int | None, atributos: dict,
            *, menos: int | None = None) -> tuple[str, DeviceLink | None, dict]:
    """As regras do cadastro de um tipo: devolve o nome, o pai e os atributos como ficam. `menos` é o `gd` do próprio
    pedido, na edição (ele não é repetido dele mesmo)."""
    if tipo not in TIPOS_LIBERADOS:
        raise Recusa(422, f"O Gestão Solar ainda não cria {tipo} no meuWatt: cadastre no meuWatt. Por enquanto nascem "
                          "aqui só o medidor da fronteira (medidor_ssu) e a string (string).")
    if usina.mw_plant_slug is None:
        raise Recusa(409, "Esta usina não está ligada ao meuWatt: o dispositivo não tem onde nascer.")
    limpos = conferir_atributos(tipo, atributos)
    abertos = [(n, d) for n, d in db.execute(
        select(Nascimento, DeviceLink).join(DeviceLink, DeviceLink.id == Nascimento.device_link_id)
        .where(Nascimento.plant_link_id == usina.id, Nascimento.estado.in_((AGUARDANDO, RECUSADO)),
               DeviceLink.tipo == tipo)).all() if d.id != menos]
    if tipo == "medidor_ssu":
        if pai_gd is not None:
            raise Recusa(422, "O medidor da fronteira é da usina: não tem pai.")
        nome = " ".join((nome or "").split())
        if not nome:
            raise Recusa(422, "Falta nome para cadastrar o medidor da fronteira.")
        if len(nome) > 160:
            raise Recusa(422, "nome: no máximo 160 letras.")
        endereco = (limpos["ip"], limpos["porta"], limpos["slave_id"])
        for n, d in abertos:
            if (n.atributos.get("ip"), n.atributos.get("porta"), n.atributos.get("slave_id")) == endereco:
                raise Recusa(409, f"O endereço {endereco[0]}:{endereco[1]} slave {endereco[2]} já está no cadastro "
                                  f"{_codigo(d.id)} ({d.nome}), que ainda não nasceu no meuWatt.")
        return nome, None, limpos
    # a string: a entrada de UM inversor desta usina que o meuWatt já conhece
    if pai_gd is None:
        raise Recusa(422, "Informe o inversor da string.")
    pai = db.get(DeviceLink, pai_gd)
    if pai is None or pai.plant_link_id != usina.id:
        raise Recusa(404, "Equipamento não encontrado nesta usina")
    if pai.tipo != "inversor":
        raise Recusa(422, "O pai da string tem de ser um inversor.")
    vaga = _vaga(pai)
    if vaga is None:
        raise Recusa(409, f"O inversor {_codigo(pai.id)} ainda não existe no meuWatt: a string não tem onde nascer.")
    numero = limpos["numero"]
    ja = db.scalar(select(DeviceLink).where(DeviceLink.mw_ref == f"str:{vaga}:{numero}"))
    if ja is not None:
        raise Recusa(409, f"A entrada {numero} deste inversor já tem string no índice ({_codigo(ja.id)}"
                          + ("" if ja.ativo else ", ausente") + "). Se ela foi removida no meuWatt, cadastre-a de novo "
                          "lá: ela volta com o mesmo número.")
    for n, d in abertos:
        if d.pai_id == pai.id and n.atributos.get("numero") == numero:
            raise Recusa(409, f"A entrada {numero} deste inversor já está no cadastro {_codigo(d.id)}, que ainda não "
                              "nasceu no meuWatt.")
    # o nome da string é sempre este: depois de ligada, quem manda o nome é a lista do meuWatt, e é o que ela manda
    return f"String {numero}", pai, limpos


def _codigo(gd: int) -> str:
    return f"GD-{gd:06d}"


def criar(db: Session, usina: PlantLink, *, tipo: str, nome: str | None, pai_gd: int | None, atributos: dict,
          por: User | None) -> tuple[Nascimento, DeviceLink]:
    """O gerente cadastra o dispositivo que vai nascer no meuWatt. Nasce a linha do índice (o número), sem referência,
    e o pedido, aguardando. Não confirma: quem chama dá o commit."""
    nome, pai, limpos = _montar(db, usina, tipo, nome, pai_gd, atributos)
    agora = datetime.now(UTC)
    linha = DeviceLink(plant_link_id=usina.id, tipo=tipo, nome=nome, pai_id=pai.id if pai is not None else None,
                       ativo=False, criado_em=agora, atualizado_em=agora)
    db.add(linha)
    db.flush()                                             # o número do dispositivo
    pedido = Nascimento(device_link_id=linha.id, plant_link_id=usina.id, sistema="meuwatt", atributos=limpos,
                        estado=AGUARDANDO, pedido_por_id=por.id if por is not None else None, criado_em=agora,
                        atualizado_em=agora)
    db.add(pedido)
    db.flush()
    return pedido, linha


def _travado(consulta):
    """A leitura de quem vai DECIDIR pelo estado do pedido e gravar: trava a linha do pedido e a do dispositivo até o
    commit (`FOR UPDATE`; a usina, só lida, fica livre) e relê o que a sessão já tinha em memória. No Postgres, quem
    chega em segundo espera aqui e vê o que o primeiro confirmou. O SQLite dos testes não tem a trava de linha."""
    return consulta.with_for_update(of=(Nascimento, DeviceLink)).execution_options(populate_existing=True)


def da_usina_um(db: Session, usina: PlantLink, gd: int) -> tuple[Nascimento, DeviceLink]:
    """O pedido daquele número, nesta usina (404 quando não é dela), travado para quem vai mudá-lo (`_travado`)."""
    par = db.execute(_travado(
        select(Nascimento, DeviceLink).join(DeviceLink, DeviceLink.id == Nascimento.device_link_id)
        .where(Nascimento.device_link_id == gd, Nascimento.plant_link_id == usina.id))).first()
    if par is None:
        raise Recusa(404, "Cadastro não encontrado nesta usina")
    return par[0], par[1]


def da_usina(db: Session, usina: PlantLink) -> list[tuple[Nascimento, DeviceLink]]:
    """Todos os pedidos da usina, em qualquer estado, na ordem do número."""
    return [(n, d) for n, d in db.execute(
        select(Nascimento, DeviceLink).join(DeviceLink, DeviceLink.id == Nascimento.device_link_id)
        .where(Nascimento.plant_link_id == usina.id).order_by(DeviceLink.id)).all()]


def reenviar(db: Session, usina: PlantLink, gd: int, *, nome: str | None, pai_gd: int | None, atributos: dict
             ) -> tuple[Nascimento, DeviceLink]:
    """O pedido RECUSADO, corrigido pela pessoa, volta a aguardar (com o mesmo número). O tipo não muda. O que ainda
    aguarda não se edita (o meuWatt pode estar criando agora): cancele e cadastre de novo. Não confirma."""
    pedido, linha = da_usina_um(db, usina, gd)
    if pedido.estado != RECUSADO:
        raise Recusa(409, {AGUARDANDO: "Este cadastro está esperando o meuWatt: para mudar, cancele e cadastre de novo.",
                           CRIADO: "Este dispositivo já nasceu no meuWatt: mude lá.",
                           CANCELADO: "Este cadastro foi cancelado: cadastre de novo."}[pedido.estado])
    nome, pai, limpos = _montar(db, usina, linha.tipo, nome, pai_gd, atributos, menos=linha.id)
    agora = datetime.now(UTC)
    linha.nome, linha.pai_id, linha.atualizado_em = nome, pai.id if pai is not None else None, agora
    pedido.atributos, pedido.estado, pedido.recusa_status, pedido.motivo = limpos, AGUARDANDO, None, None
    pedido.atualizado_em = agora
    db.flush()
    return pedido, linha


def cancelar(db: Session, usina: PlantLink, gd: int, *, por: User | None) -> tuple[Nascimento, DeviceLink, bool]:
    """A pessoa desiste do que ainda não nasceu (aguardando ou recusado). O número não volta a ser de outro. O último
    valor diz se mudou agora (cancelar de novo não muda nada). Não confirma."""
    pedido, linha = da_usina_um(db, usina, gd)
    if pedido.estado == CANCELADO:
        return pedido, linha, False
    if pedido.estado == CRIADO:
        raise Recusa(409, f"Este dispositivo já nasceu no meuWatt ({linha.mw_ref}): para tirá-lo, remova lá.")
    pedido.estado, pedido.cancelado_por_id = CANCELADO, por.id if por is not None else None
    pedido.atualizado_em = datetime.now(UTC)
    db.flush()
    return pedido, linha, True


def pendentes(db: Session, quem: str) -> list[tuple[Nascimento, DeviceLink, PlantLink, DeviceLink | None]]:
    """Os que aguardam nas usinas ligadas ao sistema `quem`, na ordem do número: o pedido, o dispositivo, a usina e o
    pai (quando há)."""
    ligada = getattr(PlantLink, SISTEMAS[quem])
    linhas = db.execute(
        select(Nascimento, DeviceLink, PlantLink).join(DeviceLink, DeviceLink.id == Nascimento.device_link_id)
        .join(PlantLink, PlantLink.id == Nascimento.plant_link_id)
        .where(Nascimento.sistema == quem, Nascimento.estado == AGUARDANDO, ligada.isnot(None),
               DeviceLink.tipo.in_(TIPOS_LIBERADOS)).order_by(DeviceLink.id)).all()
    pais = {x.id: x for x in db.scalars(select(DeviceLink).where(
        DeviceLink.id.in_([d.pai_id for _, d, _ in linhas if d.pai_id is not None]))).all()} if linhas else {}
    return [(n, d, u, pais.get(d.pai_id)) for n, d, u in linhas]


def seguram_a_foto(db: Session, quem: str, usina: PlantLink, refs: list[str]) -> tuple[list[int], list[str]]:
    """A guarda da foto: os números dos nascimentos que AGUARDAM nesta usina e as referências da lista que o GS não
    conhece nela. A lista só é recusada quando há os dois. Só lê.

    Com `NASCIMENTOS` desligado a guarda NÃO roda (nem lê `gs_device_nascimentos`): o `PUT …/dispositivos` faz o que
    fazia antes da fase 5, letra por letra. Desligar a chave SOLTA a guarda: o pedido que ficou aguardando de quando ela
    estava ligada deixa de segurar a lista, e o dispositivo que o meuWatt criou por ele, se o resultado não chegou,
    entra pela lista com OUTRO número. Antes de desligar, cancele (ou espere o resultado de) cada pedido aguardando."""
    if quem not in SISTEMAS or not get_settings().nascimentos:
        return [], []
    abertos = list(db.scalars(select(Nascimento.device_link_id).where(
        Nascimento.plant_link_id == usina.id, Nascimento.sistema == quem, Nascimento.estado == AGUARDANDO)
        .order_by(Nascimento.device_link_id)).all())
    if not abertos:
        return [], []
    conhecidas = set(db.scalars(select(DeviceLink.mw_ref).where(DeviceLink.plant_link_id == usina.id,
                                                                DeviceLink.mw_ref.isnot(None))).all())
    return abertos, [r for r in refs if r not in conhecidas]


def _do_sistema(db: Session, quem: str, gd: int) -> tuple[Nascimento, DeviceLink] | None:
    """O pedido daquele número, se é do sistema que chama e de usina ligada a ele, travado (`_travado`)."""
    par = db.execute(_travado(
        select(Nascimento, DeviceLink, PlantLink).join(DeviceLink, DeviceLink.id == Nascimento.device_link_id)
        .join(PlantLink, PlantLink.id == Nascimento.plant_link_id)
        .where(Nascimento.device_link_id == gd, Nascimento.sistema == quem,
               getattr(PlantLink, SISTEMAS[quem]).isnot(None)))).first()
    return (par[0], par[1]) if par is not None else None


def _conferir_ref(db: Session, pedido: Nascimento, linha: DeviceLink, ref: str) -> None:
    """A referência que o meuWatt devolveu é a do tipo do pedido: `ssu:<número>` no medidor; na string, a entrada do
    inversor que o pedido disse (`str:<vaga do pai>:<numero>`)."""
    if linha.tipo == "medidor_ssu":
        if re.fullmatch(r"ssu:\d+", ref) is None:
            raise Recusa(422, f"A referência {ref!r} não serve: o medidor da fronteira é ssu:<número>.")
        return
    pai = db.get(DeviceLink, linha.pai_id) if linha.pai_id is not None else None
    vaga = _vaga(pai) if pai is not None else None
    esperada = f"str:{vaga if vaga is not None else '<vaga>'}:{pedido.atributos.get('numero')}"
    if ref != esperada and (vaga is not None or re.fullmatch(rf"str:\d+:{pedido.atributos.get('numero')}", ref) is None):
        raise Recusa(422, f"A referência {ref!r} não serve: a string deste cadastro é {esperada}.")


def resultado(db: Session, quem: str, gd: int, *, criado: str | None = None, recusa: tuple[int, str] | None = None
              ) -> tuple[Nascimento, DeviceLink, str | None] | None:
    """O que o sistema fez com o pedido: `criado` é a referência do registro dele (a linha ganha o `mw_ref`), `recusa`
    é o status e a frase. Nulo = o número não é de pedido dele (404). O último valor é o estado em que o pedido estava
    quando mudou agora, ou nulo: o mesmo resultado de novo não muda nada. Não confirma."""
    par = _do_sistema(db, quem, gd)
    if par is None:
        return None
    pedido, linha = par
    if pedido.estado == CANCELADO:
        raise Recusa(410, f"O cadastro {_codigo(gd)} foi cancelado no Gestão Solar.")
    agora, era = datetime.now(UTC), pedido.estado
    if criado is not None:
        if pedido.estado == CRIADO:
            if linha.mw_ref == criado:
                return pedido, linha, None
            raise Recusa(409, f"{_codigo(gd)} já nasceu como {linha.mw_ref}: não vira {criado}. Nada foi gravado.")
        _conferir_ref(db, pedido, linha, criado)
        dono = db.scalar(select(DeviceLink).where(DeviceLink.mw_ref == criado))
        if dono is not None:
            raise Recusa(409, f"A referência {criado} já é {_codigo(dono.id)} no GS: não pode ser também "
                              f"{_codigo(gd)}. Nada foi gravado.")
        linha.mw_ref, linha.atualizado_em = criado, agora
        pedido.estado, pedido.recusa_status, pedido.motivo, pedido.atualizado_em = CRIADO, None, None, agora
        db.flush()
        return pedido, linha, era
    status, motivo = recusa
    if pedido.estado == CRIADO:
        raise Recusa(409, f"{_codigo(gd)} já nasceu como {linha.mw_ref}: não pode ser recusado. Nada foi gravado.")
    if (pedido.estado, pedido.recusa_status, pedido.motivo) == (RECUSADO, status, motivo):
        return pedido, linha, None
    pedido.estado, pedido.recusa_status, pedido.motivo, pedido.atualizado_em = RECUSADO, status, motivo, agora
    db.flush()
    return pedido, linha, era
