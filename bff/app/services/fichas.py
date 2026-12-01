"""As fichas dos dispositivos (o plano do guarda-chuva, fase 6, 30/11/2026): o que CADA sistema sabe de cada posição do
índice (`gs_device_links`), num JSON pequeno de fatos. Ninguém pergunta a ninguém: cada sistema deixa a ficha dele no
GS, na rotina que já fala com a porta da máquina, e o GS guarda só a ÚLTIMA de cada sistema e serve todas juntas. O GS
não interpreta os fatos: confere a forma, recusa o que não pode viajar e devolve o que recebeu.

A regra, inteira (o contrato para quem grava e para quem lê está em `docs/CONTRATO_FICHAS.md`):

- **A ficha** tem `v`, `ref` (a referência de quem grava: a grafia padrão do meuWatt, `node:<N>` do meuPlano, ou `usina`
  para a ficha da usina), `generated_at`, `facts` (plano: texto curto, número, booleano ou nulo) e até 5 `links`.
  `removed: true` diz "deixei de acompanhar".
- **O que NUNCA viaja:** nome de pessoa, texto digitado, contato, endereço de rede e número comercial (energia, perda,
  disponibilidade). Um problema numa CHAVE derruba só aquela chave (volta em `avisos`); um problema na FICHA recusa só
  aquela ficha; o pedido responde 200 assim mesmo. Nem o `detalhe` nem os `avisos` repetem o valor recusado.
- **A ordem é a do `generated_at`, não a da chegada:** quem grava as fichas de uma usina trava primeiro a linha da volta
  (`gs_device_cards_sync`, uma por usina e sistema), e a linha da ficha só é regravada com
  `UPDATE … WHERE gerada_em <= :a_que_chegou`. A ficha mais velha que a guardada é recusada (`older_than_stored`).
- **O `rev`:** cada mudança (ficha nova, conteúdo diferente, remoção) tira um número do contador único
  (`gs_device_cards_rev`), na ordem do pedido. Quem lê guarda o último que viu e pede só o que veio depois. A mesma
  ficha de novo (`igual`) não gasta número.
- **A ficha do meuPlano fica presa ao NÓ** (`no_id`), não ao dispositivo: quem a liga à posição é a leitura, pelo nó
  que o dispositivo tem na hora. Trocar ou soltar um nó não toca em ficha nenhuma; a ficha do nó solto não é servida e
  volta sozinha quando o nó é ligado de novo.
- **A ficha vale enquanto a usina está ligada ao sistema que a gravou** (`mw_plant_slug`, `mp_usina_id`, `tv_codigo`).
  Desligada a usina daquele sistema (ou apontada para outra), ele não consegue mais regravar nem remover: as fichas e a
  volta dele deixam de ser servidas na LEITURA, sem apagar nada, e voltam como estavam quando a usina é ligada de novo.
- **Nada daqui mexe no índice:** estas funções nunca escrevem em `gs_device_links` nem em `gs_plant_links`.

Tudo nasce desligado (`FICHAS_GRAVAR`, `FICHAS_LER`).
"""
import hashlib
import json
import math
import re
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, insert, null, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.plant import DeviceCard, DeviceCardRev, DeviceCardSync, DeviceLink, PlantLink
from app.services import dispositivos

#: as versões da ficha que o GS lê
VERSOES = (1,)
#: o teto de uma ficha: os bytes de `{"facts":…, "links":…}`, as chaves, o texto de um fato e os links
TETO_BYTES = 4096
TETO_CHAVES = 40
TETO_TEXTO = 120
TETO_LINKS = 5
#: quantas usinas cabem num pulso
TETO_PULSO = 2000
#: o `generated_at` pode estar até isto à frente do relógio do GS (segundos)
FUTURO_S = 300
#: depois de quantos segundos sem a volta da rotina a ficha daquele sistema é velha (3 voltas); nulo = nunca (as do
#: TermoVision valem pela data do voo)
VENCE_S = {"meuwatt": 1800, "meuplano": 10800, "termovision": None}
#: o mesmo para o caminho rápido (o pulso), só de quem tem um
VENCE_EVENTO_S = {"meuplano": 180}
#: a limpeza: a ficha removida, a do dispositivo ausente e a do nó solto
PODA_REMOVIDAS = timedelta(days=30)
PODA_AUSENTES = timedelta(days=180)
PODA_SOLTAS = timedelta(days=30)
#: o que um link pode ser
RELS = ("device", "task", "map", "report")
#: a referência da ficha da usina, de qualquer sistema
USINA = "usina"
#: o campo da usina que guarda o id dela em cada sistema que tem ficha (o de `interno_sistemas.REFERENCIA`)
DA_USINA = {"meuwatt": "mw_plant_slug", "meuplano": "mp_usina_id", "termovision": "tv_codigo"}

#: as palavras que uma chave não pode ter (a chave partida no `_`): rede, segredo, pessoa, texto digitado, lugar
PROIBIDAS = frozenset((
    "ip host hostname port slave vpn password senha token secret cpf cnpj email phone telefone user usuario name nome "
    "note notes obs description descricao author autor assignee responsavel tecnico owner operator address endereco "
    "lat lon latitude longitude").split())
#: a guarda comercial: energia, perda, disponibilidade, receita e tarifa ficam no sistema de origem
COMERCIAL_FIM = ("_kwh", "_mwh")
COMERCIAL_INICIO = ("energy_", "loss_", "availability_", "revenue_", "tariff_")

_CAMPOS = frozenset(("v", "system", "ref", "gd", "generated_at", "facts", "links", "removed"))
_CHAVE = re.compile(r"[a-z][a-z0-9_]{0,47}")
_NO = re.compile(r"node:([1-9]\d{0,9})")
_GD = re.compile(r"GD-(\d{1,9})")
#: ISO 8601 com fuso. O `generated_at` vem sempre com os segundos; o fato `*_at` pode vir sem
_QUANDO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})")
_QUANDO_DO_FATO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})")
_DIA = re.compile(r"\d{4}-\d{2}-\d{2}")
_OCTETO = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
#: o que um texto não pode trazer: dado de pessoa (e-mail, CPF e CNPJ formatados, telefone com DDD ou +55) e endereço
#: (http). A sequência de dígitos sem formato passa (é número de série)
_PESSOA = (re.compile(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", re.IGNORECASE),
           re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}"),
           re.compile(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"),
           re.compile(r"(\+55\s?\(?\d{2}\)?|\(\d{2}\))\s?9?\d{4}-?\d{4}"))
_ENDERECO_WEB = re.compile(r"https?://", re.IGNORECASE)
_IPV4 = re.compile(rf"(?<!\d){_OCTETO}(?:\.{_OCTETO}){{3}}(?!\d)")
#: a chave que pode trazer quatro números com ponto sem ser endereço de rede
_VERSAO = ("_version", "_firmware")

#: a frase de cada recusa (`{ref}` só entra depois de a referência passar pela grafia)
DETALHES = {
    "bad_envelope": "A ficha não está no formato (campos: v, ref, generated_at, facts, links, gd, system, removed).",
    "unsupported_version": "Versão de ficha que o GS não lê: use v 1.",
    "wrong_system": "O campo system não é o do sistema desta chave.",
    "bad_ref": "A referência não está na grafia deste sistema.",
    "duplicate_ref": "A referência {ref} veio mais de uma vez: nenhuma foi gravada.",
    "unknown_device": "A referência {ref} não é de dispositivo desta usina.",
    "gd_mismatch": "O gd mandado não é o do dispositivo de {ref}.",
    "bad_generated_at": "generated_at tem de ser ISO 8601 com fuso.",
    "generated_at_future": "generated_at está mais de 5 minutos à frente do relógio do GS.",
    "older_than_stored": "O GS já guarda uma ficha mais nova de {ref}.",
    "bad_links": "links fora do formato (até 5, cada um com rel, title e url https).",
    "too_many_keys": "Mais de 40 fatos numa ficha.",
    "too_large": "A ficha passa de 4096 bytes.",
    "personal_data": "Um link traz dado de pessoa ou de rede.",
}


class SemContador(RuntimeError):
    """A linha do contador (`gs_device_cards_rev`, id 1) não existe: a migração não rodou neste servidor (503)."""


def sistemas_que_gravam() -> tuple[str, ...]:
    """Quem pode gravar ficha (`FICHAS_SISTEMAS`), entre os que têm usina ligada no GS. Lido na hora."""
    nomes = (s.strip().lower() for s in get_settings().fichas_sistemas.split(","))
    return tuple(s for s in nomes if s in DA_USINA)


def _utc(quando: datetime) -> datetime:
    """Com fuso, em UTC (o SQLite dos testes devolve sem fuso: o que sai do banco é UTC)."""
    return (quando if quando.tzinfo else quando.replace(tzinfo=UTC)).astimezone(UTC)


def iso(quando: datetime | None, *, precisao: str = "auto") -> str | None:
    """O instante em UTC, com `Z`."""
    return None if quando is None else _utc(quando).isoformat(timespec=precisao).replace("+00:00", "Z")


def resumo(v: int, fatos: dict, links: list) -> str:
    """O sha256 do conteúdo, em forma canônica: a mesma ficha de novo tem o mesmo resumo."""
    texto = json.dumps({"v": v, "facts": fatos, "links": links}, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# ── a conferência de UMA ficha (pura: sem banco) ──────────────────────────────────────────────────────────────────────

def _e_inteiro(valor) -> bool:
    return type(valor) is int                              # o booleano é `int` no Python: aqui não é


def _dado_no_texto(texto: str, chave: str | None = None, *, enderecos_web: bool = True) -> str | None:
    """`personal_data`, `network_data` ou nada. `chave` é a do fato (a que termina em `_version`/`_firmware` pode ter
    quatro números com ponto); o link passa sem chave."""
    if any(p.search(texto) for p in _PESSOA):
        return "personal_data"
    if enderecos_web and _ENDERECO_WEB.search(texto):
        return "personal_data"
    if not (chave or "").endswith(_VERSAO) and _IPV4.search(texto):
        return "network_data"
    return None


def _defeito_da_chave(chave) -> str | None:
    if not isinstance(chave, str) or _CHAVE.fullmatch(chave) is None:
        return "bad_key"
    if PROIBIDAS.intersection(chave.split("_")):
        return "forbidden_key"
    if chave.endswith(COMERCIAL_FIM) or chave.startswith(COMERCIAL_INICIO):
        return "forbidden_key"
    return None


def _defeito_do_valor(chave: str, valor) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, bool):
        return "bad_value" if chave.endswith(("_at", "_date", "_count")) else None
    if isinstance(valor, int | float):
        if not math.isfinite(valor) or abs(valor) >= 2 ** 53:
            return "bad_value"
        if chave.endswith("_count"):
            return None if _e_inteiro(valor) and valor >= 0 else "bad_value"
        return "bad_value" if chave.endswith(("_at", "_date")) else None
    if not isinstance(valor, str) or len(valor) > TETO_TEXTO:
        return "bad_value"
    if chave.endswith("_count"):
        return "bad_value"
    if chave.endswith("_at"):
        if _QUANDO_DO_FATO.fullmatch(valor) is None:
            return "bad_value"
        try:
            datetime.fromisoformat(valor.replace("Z", "+00:00"))
        except ValueError:
            return "bad_value"
        return None
    if chave.endswith("_date"):
        if _DIA.fullmatch(valor) is None:
            return "bad_value"
        try:
            date.fromisoformat(valor)
        except ValueError:
            return "bad_value"
        return None
    return _dado_no_texto(valor, chave)


def _defeito_dos_links(links) -> str | None:
    if not isinstance(links, list) or len(links) > TETO_LINKS:
        return "bad_links"
    for link in links:
        if not isinstance(link, dict) or set(link) != {"rel", "title", "url"}:
            return "bad_links"
        rel, titulo, url = link["rel"], link["title"], link["url"]
        if not isinstance(rel, str) or rel not in RELS:
            return "bad_links"
        if not isinstance(titulo, str) or not 1 <= len(titulo) <= 80:
            return "bad_links"
        if (not isinstance(url, str) or not url.startswith("https://") or len(url) > 300 or "@" in url
                or any(ord(c) < 0x21 for c in url)):
            return "bad_links"
    for link in links:
        if _dado_no_texto(link["title"]) or _dado_no_texto(link["url"], enderecos_web=False):
            return "personal_data"
    return None


def conferir(quem: str, bruto, agora: datetime) -> dict:
    """UMA ficha, como chegou. Devolve `{"ok": False, "ref", "motivo"}` (a ficha é recusada) ou a ficha limpa:
    `{"ok": True, "ref", "gd", "v", "gerada_em", "removida", "fatos", "links", "avisos", "no_id"}`, com as chaves
    ruins já fora de `fatos` e listadas em `avisos`. O primeiro defeito achado decide o motivo. Pura: não lê o banco."""
    def nao(motivo: str, ref: str | None = None) -> dict:
        return {"ok": False, "ref": ref, "motivo": motivo}

    if not isinstance(bruto, dict):
        return nao("bad_envelope")
    ref = bruto.get("ref")
    if not isinstance(ref, str) or not 1 <= len(ref) <= 60:
        return nao("bad_envelope")
    if not _CAMPOS.issuperset(bruto):
        return nao("bad_envelope", ref)
    v = bruto.get("v")
    if not _e_inteiro(v):
        return nao("bad_envelope", ref)
    if v not in VERSOES:
        return nao("unsupported_version", ref)
    if "system" in bruto and bruto["system"] != quem:
        return nao("wrong_system", ref)

    no_id = None
    if ref != USINA:
        if quem == "meuplano":
            achado = _NO.fullmatch(ref)
            if achado is None or int(achado.group(1)) > 2_147_483_647:
                return nao("bad_ref", ref)
            no_id = int(achado.group(1))
        elif dispositivos._padrao(dispositivos.GRAFIA["meuwatt"]).fullmatch(ref) is None:
            return nao("bad_ref", ref)

    gd = bruto.get("gd")
    if gd is not None:
        if isinstance(gd, str) and _GD.fullmatch(gd):
            gd = int(gd[3:])
        elif not (_e_inteiro(gd) and gd > 0):
            return nao("bad_envelope", ref)
        if ref == USINA:
            return nao("gd_mismatch", ref)

    texto = bruto.get("generated_at")
    if not isinstance(texto, str) or _QUANDO.fullmatch(texto) is None:
        return nao("bad_generated_at", ref)
    try:
        gerada_em = datetime.fromisoformat(texto.replace("Z", "+00:00")).astimezone(UTC)
    except (ValueError, OverflowError):
        return nao("bad_generated_at", ref)
    if gerada_em > _utc(agora) + timedelta(seconds=FUTURO_S):
        return nao("generated_at_future", ref)

    limpa = {"ok": True, "ref": ref, "gd": gd, "v": v, "gerada_em": gerada_em, "removida": False, "fatos": {},
             "links": [], "avisos": [], "no_id": no_id}
    if "removed" in bruto:
        if not isinstance(bruto["removed"], bool):
            return nao("bad_envelope", ref)
        if bruto["removed"]:
            if "facts" in bruto or "links" in bruto:
                return nao("bad_envelope", ref)
            return {**limpa, "removida": True}

    fatos = bruto.get("facts")
    if not isinstance(fatos, dict):
        return nao("bad_envelope", ref)
    if len(fatos) > TETO_CHAVES:
        return nao("too_many_keys", ref)
    links = bruto.get("links", [])
    defeito = _defeito_dos_links(links)
    if defeito:
        return nao(defeito, ref)
    for chave, valor in fatos.items():
        defeito = _defeito_da_chave(chave) or _defeito_do_valor(chave, valor)
        if defeito:
            # a chave ruim volta como veio só quando é uma chave bem escrita: o resto pode ser texto de alguém
            limpa["avisos"].append({"chave": chave if defeito != "bad_key" else str(chave)[:48], "motivo": defeito})
        else:
            limpa["fatos"][chave] = valor
    limpa["links"] = [dict(rel=x["rel"], title=x["title"], url=x["url"]) for x in links]
    cabe = json.dumps({"facts": limpa["fatos"], "links": limpa["links"]}, separators=(",", ":"), ensure_ascii=False)
    if len(cabe.encode("utf-8")) > TETO_BYTES:
        return nao("too_large", ref)
    return limpa


# ── a gravação ────────────────────────────────────────────────────────────────────────────────────────────────────────

_FICHAS = DeviceCard.__table__
_VOLTAS = DeviceCardSync.__table__
_CONTADOR = DeviceCardRev.__table__
_DISPOSITIVOS = DeviceLink.__table__


def _insert(db: Session):
    """O `INSERT` do banco em uso, que sabe "se já existe, deixa" (`on_conflict_do_nothing`)."""
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as do_banco
    else:
        from sqlalchemy.dialects.sqlite import insert as do_banco
    return do_banco


def _alvo_da_trava(plant_id: int, sistema: str):
    """A linha da volta daquela usina e sistema, `FOR UPDATE` (o SQLite dos testes ignora a trava)."""
    return (select(_VOLTAS.c.plant_link_id)
            .where(_VOLTAS.c.plant_link_id == plant_id, _VOLTAS.c.sistema == sistema).with_for_update())


def _travar(db: Session, plant_id: int, sistema: str) -> None:
    """Trava a linha da volta (nasce aqui, se faltar). Daqui até o commit nenhuma outra gravação das fichas daquela
    usina por aquele sistema anda: é o que põe em fila a conferência "a guardada é mais nova?"."""
    alvo = _alvo_da_trava(plant_id, sistema)
    if db.execute(alvo).first() is None:
        db.execute(_insert(db)(_VOLTAS).values(plant_link_id=plant_id, sistema=sistema).on_conflict_do_nothing())
        db.execute(alvo)


def _guardadas(db: Session, plant_id: int, sistema: str, refs: list[str]) -> dict:
    """As fichas que o GS já guarda daquelas referências, por referência. Só colunas (nenhum objeto do ORM fica na
    memória da sessão)."""
    if not refs:
        return {}
    linhas = db.execute(
        select(_FICHAS.c.id, _FICHAS.c.ref, _FICHAS.c.gerada_em, _FICHAS.c.resumo, _FICHAS.c.removida,
               _FICHAS.c.device_link_id, _FICHAS.c.no_id)
        .where(_FICHAS.c.plant_link_id == plant_id, _FICHAS.c.sistema == sistema, _FICHAS.c.ref.in_(refs))).all()
    return {x.ref: x for x in linhas}


def _dos_dispositivos(db: Session, quem: str, plant_id: int, fichas: list[dict]) -> dict[str, int]:
    """O dispositivo de cada referência, só entre os DESTA usina (o ausente também). A do meuPlano é o nó."""
    if quem == "meuplano":
        nos = sorted({f["no_id"] for f in fichas if f["no_id"] is not None})
        if not nos:
            return {}
        linhas = db.execute(select(_DISPOSITIVOS.c.id, _DISPOSITIVOS.c.mp_node_id).where(
            _DISPOSITIVOS.c.plant_link_id == plant_id, _DISPOSITIVOS.c.mp_node_id.in_(nos))).all()
        return {f"node:{x.mp_node_id}": x.id for x in linhas}
    refs = sorted({f["ref"] for f in fichas if f["ref"] != USINA})
    if not refs:
        return {}
    linhas = db.execute(select(_DISPOSITIVOS.c.id, _DISPOSITIVOS.c.mw_ref).where(
        _DISPOSITIVOS.c.plant_link_id == plant_id, _DISPOSITIVOS.c.mw_ref.in_(refs))).all()
    return {x.mw_ref: x.id for x in linhas}


def gravar(db: Session, quem: str, usina: PlantLink, brutos: list, evento: bool, agora: datetime | None = None) -> dict:
    """Aplica um lote de fichas do sistema `quem` na usina. Cada ficha tem a resposta dela, na ordem em que veio:
    `aceita` (mudou; ganha `rev`), `igual` (o mesmo conteúdo), `removida` ou `recusada` (com o `motivo`). A referência
    que não veio fica como está. Marca a volta do sistema (a da rotina, ou a do caminho rápido quando `evento`), mesmo
    com o lote vazio. Não confirma: quem chama dá o commit."""
    agora = _utc(agora or datetime.now(UTC))
    plant_id = usina.id
    _travar(db, plant_id, quem)                            # SEMPRE a primeira instrução: a fila é aqui

    fichas = [conferir(quem, b, agora) for b in brutos]
    vezes: dict[str, int] = {}
    for f in fichas:
        if f["ok"]:
            vezes[f["ref"]] = vezes.get(f["ref"], 0) + 1
    for f in fichas:
        if f["ok"] and vezes[f["ref"]] > 1:
            f.update(ok=False, motivo="duplicate_ref")

    boas = [f for f in fichas if f["ok"]]
    donos = _dos_dispositivos(db, quem, plant_id, boas)
    for f in boas:
        f["dono"] = None if f["ref"] == USINA else donos.get(f["ref"])
        if f["ref"] != USINA and f["dono"] is None:
            f.update(ok=False, motivo="unknown_device")
        elif f["gd"] is not None and f["gd"] != f["dono"]:
            f.update(ok=False, motivo="gd_mismatch")

    boas = [f for f in boas if f["ok"]]
    guardadas = _guardadas(db, plant_id, quem, [f["ref"] for f in boas])
    for f in boas:                                         # o que cada uma É, contra o que está guardado
        tem = guardadas.get(f["ref"])
        f["linha"] = tem.id if tem is not None else None
        # no dispositivo fica a ficha do meuWatt e a do TermoVision; a do meuPlano fica no nó
        f["device_link_id"] = f["dono"] if quem != "meuplano" else None
        if tem is not None and _utc(tem.gerada_em) > f["gerada_em"]:
            f.update(ok=False, motivo="older_than_stored")
        elif f["removida"]:
            f["status"] = "removida" if tem is not None and not tem.removida else "igual"
        else:
            f["resumo"] = resumo(f["v"], f["fatos"], f["links"])
            mesma = (tem is not None and not tem.removida and tem.resumo == f["resumo"]
                     and tem.device_link_id == f["device_link_id"])
            f["status"] = "igual" if mesma else "aceita"

    mudam = [f for f in boas if f["ok"] and f["status"] != "igual"]
    if mudam:
        # o contador é a última trava, e fica presa só até o commit: a ordem do commit é a ordem do `rev`
        feito = db.execute(update(_CONTADOR).where(_CONTADOR.c.id == 1).values(rev=_CONTADOR.c.rev + len(mudam)))
        if feito.rowcount == 0:
            raise SemContador("gs_device_cards_rev sem a linha 1")
        primeiro = db.execute(select(_CONTADOR.c.rev).where(_CONTADOR.c.id == 1)).scalar_one() - len(mudam) + 1
        for i, f in enumerate(mudam):
            f["rev"] = primeiro + i

    novas = []
    for f in boas:
        if not f["ok"]:
            continue
        g = f["gerada_em"]
        if f["status"] == "igual":
            valores = dict(recebida_em=agora, gerada_em=g)
        elif f["status"] == "removida":
            valores = dict(fatos=null(), links=null(), resumo="", removida=True, gerada_em=g, recebida_em=agora,
                           mudou_em=agora, rev=f["rev"])
        else:
            valores = dict(fatos=f["fatos"], links=f["links"], resumo=f["resumo"], v=f["v"], gerada_em=g,
                           recebida_em=agora, mudou_em=agora, device_link_id=f["device_link_id"], no_id=f["no_id"],
                           removida=False, rev=f["rev"])
        if f["linha"] is None:
            if f["status"] == "aceita":
                novas.append(dict(plant_link_id=plant_id, sistema=quem, ref=f["ref"], **valores))
            continue                                       # remover o que o GS não guarda: nada a fazer
        # a guarda da ordem NO BANCO: se outra gravação pôs uma mais nova depois da leitura acima, esta não entra
        feito = db.execute(update(_FICHAS).where(_FICHAS.c.id == f["linha"], _FICHAS.c.gerada_em <= g).values(**valores))
        if feito.rowcount == 0:
            f.update(ok=False, motivo="older_than_stored")  # o `rev` dela fica sem uso (o contador tem buracos)
    if novas:
        db.execute(insert(_FICHAS), novas)
    db.execute(update(_VOLTAS).where(_VOLTAS.c.plant_link_id == plant_id, _VOLTAS.c.sistema == quem)
               .values(**{"ultimo_evento_em" if evento else "ultima_volta_em": agora}))

    resultados, conta = [], {"aceita": 0, "igual": 0, "removida": 0, "recusada": 0}
    for f in fichas:
        if not f["ok"]:
            passou = f["motivo"] in ("duplicate_ref", "unknown_device", "gd_mismatch", "older_than_stored")
            conta["recusada"] += 1
            resultados.append({"ref": f["ref"], "gd": f.get("dono"), "status": "recusada", "motivo": f["motivo"],
                               "detalhe": DETALHES[f["motivo"]].format(ref=f["ref"] if passou else "")})
            continue
        conta[f["status"]] += 1
        r = {"ref": f["ref"], "gd": f["dono"], "status": f["status"]}
        if f["status"] != "igual":
            r["rev"] = f["rev"]
        if f["avisos"]:
            r["avisos"] = f["avisos"]
        resultados.append(r)
    return {"resultados": resultados, "aceitas": conta["aceita"], "iguais": conta["igual"],
            "removidas": conta["removida"], "recusadas": conta["recusada"], "versoes": list(VERSOES)}


def pulsar(db: Session, quem: str, gs_ids: list[int], agora: datetime | None = None) -> dict:
    """O pulso do caminho rápido: "estou vivo e não devo ficha nenhuma destas usinas". Marca `ultimo_evento_em` nas
    usinas do pedido ligadas a `quem`; as outras voltam em `ignoradas`, sem erro. Não confirma."""
    agora = _utc(agora or datetime.now(UTC))
    pedidas = sorted(set(gs_ids))
    cabem = [i for i in pedidas if 1 <= i <= 2_147_483_647]
    ligadas = sorted(db.scalars(select(PlantLink.id).where(
        PlantLink.id.in_(cabem), getattr(PlantLink, DA_USINA[quem]).isnot(None))).all()) if cabem else []
    if ligadas:
        db.execute(_insert(db)(_VOLTAS).values([dict(plant_link_id=i, sistema=quem) for i in ligadas])
                   .on_conflict_do_nothing())
        db.execute(update(_VOLTAS).where(_VOLTAS.c.plant_link_id.in_(ligadas), _VOLTAS.c.sistema == quem)
                   .values(ultimo_evento_em=agora))
    return {"usinas": ligadas, "ignoradas": [i for i in pedidas if i not in set(ligadas)],
            "lido_em": iso(agora, precisao="seconds")}


# ── a leitura da máquina ──────────────────────────────────────────────────────────────────────────────────────────────

def _ligados(usina) -> list[str]:
    """Os sistemas a que a usina está ligada AGORA (`usina` é a `PlantLink` ou uma linha com as colunas de
    `DA_USINA`). A ficha e a volta de um sistema que não está aqui não são servidas: a usina foi desligada dele (ou
    apontada para outra), ele responde 404 na porta e não tem mais como atualizar nem remover o que deixou."""
    return [s for s, coluna in DA_USINA.items() if getattr(usina, coluna) is not None]


def voltas(db: Session, plant_ids: list[int], menos: str | None = None) -> dict[int, dict]:
    """A volta de cada sistema em cada usina: `{usina: {sistema: {...}}}`. Não diz "vencida": quem lê faz a conta com
    o `lido_em` e o relógio dele. `menos` tira o sistema que pergunta."""
    saida: dict[int, dict] = {i: {} for i in plant_ids}
    if not plant_ids:
        return saida
    consulta = select(_VOLTAS).where(_VOLTAS.c.plant_link_id.in_(plant_ids))
    if menos is not None:
        consulta = consulta.where(_VOLTAS.c.sistema != menos)
    # a volta do sistema de que a usina foi desligada não é servida: para quem lê, ele não acompanha mais esta usina
    ligados = {u.id: _ligados(u) for u in db.execute(
        select(PlantLink.id, *(getattr(PlantLink, coluna) for coluna in DA_USINA.values()))
        .where(PlantLink.id.in_(plant_ids))).all()}
    for x in db.execute(consulta.order_by(_VOLTAS.c.plant_link_id, _VOLTAS.c.sistema)).all():
        if x.sistema not in ligados.get(x.plant_link_id, ()):
            continue
        volta = {"ultima_volta_em": iso(x.ultima_volta_em), "vence_s": VENCE_S.get(x.sistema)}
        if x.sistema in VENCE_EVENTO_S:
            volta |= {"ultimo_evento_em": iso(x.ultimo_evento_em), "vence_evento_s": VENCE_EVENTO_S[x.sistema]}
        saida[x.plant_link_id][x.sistema] = volta
    return saida


def revisoes(db: Session, quem: str) -> list[dict]:
    """O cursor da frota para o sistema `quem`: de cada usina ligada a ele, o maior `rev` das fichas DOS OUTROS (a
    removida conta), quando o índice de dispositivos mudou por último (`indice_em`; nulo sem dispositivo) e as voltas
    dos outros sistemas."""
    from app.api.v1.interno_sistemas import codigo

    ids = list(db.scalars(select(PlantLink.id).where(getattr(PlantLink, DA_USINA[quem]).isnot(None))
                          .order_by(PlantLink.id)).all())
    if not ids:
        return []
    revs = dict(db.execute(select(_FICHAS.c.plant_link_id, func.max(_FICHAS.c.rev))
                           .where(_FICHAS.c.sistema != quem, _FICHAS.c.plant_link_id.in_(ids))
                           .group_by(_FICHAS.c.plant_link_id)).all())
    indices = dict(db.execute(select(DeviceLink.plant_link_id, func.max(DeviceLink.atualizado_em))
                              .where(DeviceLink.plant_link_id.in_(ids)).group_by(DeviceLink.plant_link_id)).all())
    das_usinas = voltas(db, ids, menos=quem)
    return [{"gs": i, "codigo": codigo(i), "rev": int(revs.get(i) or 0),
             "indice_em": iso(indices.get(i), precisao="microseconds"), "voltas": das_usinas[i]} for i in ids]


def envelope(linha, device) -> dict:
    """A ficha como é servida, montada das colunas: o que o sistema mandou, com o `system` e o `gd` postos pelo GS."""
    from app.api.v1.interno_sistemas import codigo_do_dispositivo

    return {"v": linha.v, "system": linha.sistema, "ref": linha.ref,
            "gd": codigo_do_dispositivo(device.id) if device is not None else None,
            "generated_at": iso(linha.gerada_em), "facts": linha.fatos or {}, "links": linha.links or []}


def da_usina(db: Session, usina: PlantLink, quem: str, de: str, sistema: str | None, desde_rev: int | None,
             limite: int) -> dict:
    """As fichas de uma usina para o sistema `quem`. Sem `desde_rev`, a leitura INTEIRA (só as vivas); com ele, o que
    mudou depois (também as removidas). `de` = `outros` deixa de fora as do próprio sistema. Cada ficha vem com o
    dispositivo a que pertence AGORA: a do meuPlano é ligada pelo nó; a do nó solto fica fora da leitura inteira e,
    na parcial, vem como removida, sem dispositivo. A ficha do sistema de que a usina foi DESLIGADA fica fora da
    leitura inteira e, na parcial, vem como removida (no dispositivo dela, sem a ficha); ligada de novo, volta como
    estava."""
    from app.api.v1.interno_sistemas import codigo, codigo_do_dispositivo

    ligados = _ligados(usina)
    consulta = select(_FICHAS).where(_FICHAS.c.plant_link_id == usina.id)
    if de != "todas":
        consulta = consulta.where(_FICHAS.c.sistema != quem)
    if sistema is not None:
        consulta = consulta.where(_FICHAS.c.sistema == sistema)
    if desde_rev is not None:
        consulta = consulta.where(_FICHAS.c.rev > desde_rev)
    else:
        consulta = consulta.where(_FICHAS.c.removida.is_(False), _FICHAS.c.sistema.in_(ligados))
    linhas = db.execute(consulta.order_by(_FICHAS.c.rev).limit(limite + 1)).all()   # UMA instrução: nada é pulado
    mais = len(linhas) > limite
    linhas = linhas[:limite]
    # o cursor é o da última linha LIDA (mesmo a que ficar de fora por estar solta): sempre anda, nunca passa do lido
    rev_ate = linhas[-1].rev if linhas else (desde_rev if desde_rev is not None else 0)

    dos_ids = {x.device_link_id for x in linhas if x.device_link_id is not None}
    dos_nos = {x.no_id for x in linhas if x.no_id is not None}
    por_id, por_no = {}, {}
    if dos_ids or dos_nos:
        for d in db.scalars(select(DeviceLink).where(
                DeviceLink.plant_link_id == usina.id,
                or_(DeviceLink.id.in_(dos_ids), DeviceLink.mp_node_id.in_(dos_nos)))).all():
            por_id[d.id] = d
            if d.mp_node_id is not None:
                por_no[d.mp_node_id] = d

    fichas = []
    for x in linhas:
        fora = bool(x.removida) or x.sistema not in ligados    # a do sistema desligado da usina: como removida
        comum = {"sistema": x.sistema, "rev": x.rev, "removida": fora,
                 "recebida_em": iso(x.recebida_em), "mudou_em": iso(x.mudou_em)}
        if x.device_link_id is None and x.no_id is None:   # a ficha da usina
            fichas.append({"gd": None, "codigo": None, "tipo": USINA, "ativo": True, **comum,
                           "ficha": None if fora else envelope(x, None)})
            continue
        d = por_no.get(x.no_id) if x.no_id is not None else por_id.get(x.device_link_id)
        if d is None:                                      # o nó não está em dispositivo nenhum desta usina agora
            if desde_rev is not None:
                fichas.append({"gd": None, "codigo": None, "tipo": None, "ativo": None, "meuwatt": None,
                               **comum, "removida": True, "ficha": None})
            continue
        item = {"gd": d.id, "codigo": codigo_do_dispositivo(d.id), "tipo": d.tipo, "ativo": bool(d.ativo),
                "meuwatt": {"ref": d.mw_ref} if d.mw_ref else None}
        if quem == "meuplano":
            item["meuplano"] = {"node_id": d.mp_node_id} if d.mp_node_id is not None else None
        fichas.append({**item, **comum, "ficha": None if fora else envelope(x, d)})
    return {"usina": {"gs": usina.id, "codigo": codigo(usina.id)}, "fichas": fichas, "rev_ate": rev_ate, "mais": mais,
            "voltas": voltas(db, [usina.id], menos=quem if de != "todas" else None)[usina.id]}


# ── a leitura da equipe (oem-gs e técnico) ────────────────────────────────────────────────────────────────────────────

def _velha(quando: datetime | None, limite_s: int | None, agora: datetime) -> bool:
    """Sem limite nunca é velha; sem volta nenhuma, ou com a volta além do limite, é."""
    if limite_s is None:
        return False
    return quando is None or (agora - _utc(quando)).total_seconds() > limite_s


def do_dispositivo(db: Session, usina: PlantLink, linha: DeviceLink, agora: datetime | None = None) -> dict:
    """Tudo o que se sabe de um dispositivo, para a pessoa da O&M: a identidade (do GS, lida agora), as fichas vivas
    de cada sistema, as fichas da usina e quem ainda não mandou ficha. Sem dono, endereço nem coordenada da usina.
    `stale` = a rotina daquele sistema não deu a volta no prazo; `event_stale` = o caminho rápido dele não pulsou.
    Só entram as fichas dos sistemas a que a usina está ligada agora."""
    from app.api.v1.interno_sistemas import codigo, codigo_do_dispositivo

    agora = _utc(agora or datetime.now(UTC))
    pai = db.get(DeviceLink, linha.pai_id) if linha.pai_id is not None else None
    filhos = db.scalar(select(func.count()).select_from(DeviceLink)
                       .where(DeviceLink.pai_id == linha.id, DeviceLink.ativo.is_(True),
                              DeviceLink.id.notin_(dispositivos.sem_nascer()))) or 0
    do_no = _FICHAS.c.device_link_id == linha.id
    if linha.mp_node_id is not None:
        do_no = or_(do_no, _FICHAS.c.no_id == linha.mp_node_id)
    vivas = (_FICHAS.c.plant_link_id == usina.id, _FICHAS.c.removida.is_(False),
             _FICHAS.c.sistema.in_(_ligados(usina)))
    dele = db.execute(select(_FICHAS).where(*vivas, do_no).order_by(_FICHAS.c.sistema)).all()
    da_planta = db.execute(select(_FICHAS).where(*vivas, _FICHAS.c.ref == USINA).order_by(_FICHAS.c.sistema)).all()
    volta = {x.sistema: x for x in db.execute(select(_VOLTAS).where(_VOLTAS.c.plant_link_id == usina.id)).all()}

    def cartao(x, device) -> dict:
        v = volta.get(x.sistema)
        rapido = x.sistema in VENCE_EVENTO_S
        return {"system": x.sistema, "received_at": iso(x.recebida_em), "changed_at": iso(x.mudou_em),
                "stale": _velha(v.ultima_volta_em if v else None, VENCE_S.get(x.sistema), agora),
                "last_sync_at": iso(v.ultima_volta_em) if v else None,
                "last_event_at": iso(v.ultimo_evento_em) if v and rapido else None,
                "event_stale": _velha(v.ultimo_evento_em if v else None, VENCE_EVENTO_S[x.sistema], agora)
                if rapido else None,
                "card": envelope(x, device)}

    com_ficha = {x.sistema for x in dele}
    return {
        "gd": linha.id, "codigo": codigo_do_dispositivo(linha.id), "kind": linha.tipo, "label": linha.nome,
        "plant": {"gs": usina.id, "codigo": codigo(usina.id), "nome": usina.nome, "cidade": usina.cidade,
                  "uf": usina.uf, "kwp": usina.kwp,
                  "meuwatt": {"slug": usina.mw_plant_slug} if usina.mw_plant_slug else None,
                  "meuplano": {"id": usina.mp_usina_id} if usina.mp_usina_id is not None else None,
                  "termovision": {"codigo": usina.tv_codigo} if usina.tv_codigo else None},
        "parent": {"gd": pai.id, "codigo": codigo_do_dispositivo(pai.id), "label": pai.nome} if pai is not None else None,
        "children_count": int(filhos),
        "present": bool(linha.ativo), "absent_since_at": iso(linha.ausente_desde),
        "refs": {"meuwatt": {"ref": linha.mw_ref} if linha.mw_ref else None,
                 "meuplano": {"node_id": linha.mp_node_id} if linha.mp_node_id is not None else None,
                 "termovision": {"ref": linha.tv_ref} if linha.tv_ref else None},
        "created_at": iso(linha.criado_em), "updated_at": iso(linha.atualizado_em),
        "cards": [cartao(x, linha) for x in dele],
        "plant_cards": [cartao(x, None) for x in da_planta],
        "no_card_from": [s for s in sistemas_que_gravam() if s not in com_ficha],
    }


def sistemas_por_dispositivo(db: Session, usina: PlantLink, linhas: list[DeviceLink]) -> dict[int, list[str]]:
    """Quais sistemas têm ficha viva de cada dispositivo de `linhas`, para a tela Equipamentos marcar quem tem ficha
    (o gerente abre a ficha pela rota da equipe). A mesma regra de `do_dispositivo`, numa consulta só para a usina:
    a ficha do meuWatt e a do TermoVision pelo dispositivo, a do meuPlano pelo nó dele; só os sistemas a que a usina
    está ligada agora; a removida e a da usina não contam. O dispositivo sem ficha nenhuma não aparece."""
    por_no = {x.mp_node_id: x.id for x in linhas if x.mp_node_id is not None}
    gds = {x.id for x in linhas}
    achadas = db.execute(select(_FICHAS.c.sistema, _FICHAS.c.device_link_id, _FICHAS.c.no_id).where(
        _FICHAS.c.plant_link_id == usina.id, _FICHAS.c.removida.is_(False), _FICHAS.c.ref != USINA,
        _FICHAS.c.sistema.in_(_ligados(usina)))).all()
    saida: dict[int, set[str]] = {}
    for x in achadas:
        gd = por_no.get(x.no_id) if x.no_id is not None else x.device_link_id
        if gd in gds:
            saida.setdefault(gd, set()).add(x.sistema)
    return {gd: sorted(sistemas) for gd, sistemas in saida.items()}


# ── a limpeza ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def podar(db: Session, agora: datetime | None = None) -> None:
    """Apaga o que não serve mais a ninguém: a ficha removida há mais de 30 dias, a de dispositivo ausente há mais de
    180 e a do meuPlano de nó solto que não chega há mais de 30. Não avisa: a leitura inteira de quem lê absorve.
    Confirma sozinha (roda depois do commit da gravação, de vez em quando)."""
    agora = _utc(agora or datetime.now(UTC))
    ha_muito = (DeviceLink.ativo.is_(False), DeviceLink.ausente_desde < agora - PODA_AUSENTES)
    db.execute(delete(_FICHAS).where(_FICHAS.c.removida.is_(True), _FICHAS.c.mudou_em < agora - PODA_REMOVIDAS))
    db.execute(delete(_FICHAS).where(or_(
        _FICHAS.c.device_link_id.in_(select(DeviceLink.id).where(*ha_muito)),
        _FICHAS.c.no_id.in_(select(DeviceLink.mp_node_id).where(*ha_muito, DeviceLink.mp_node_id.isnot(None))))))
    db.execute(delete(_FICHAS).where(
        _FICHAS.c.no_id.isnot(None), _FICHAS.c.recebida_em < agora - PODA_SOLTAS,
        _FICHAS.c.no_id.notin_(select(DeviceLink.mp_node_id).where(DeviceLink.mp_node_id.isnot(None)))))
    db.commit()
