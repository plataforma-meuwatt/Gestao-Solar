"""O "Status das usinas": os FATOS de cada usina com a hora de cada dado, e o texto pelo modelo da versão.

Cobre TODAS as usinas ativas do GS no escopo do gatilho (`gs_plant_links`), não só as do meuWatt: a que não tem o
meuWatt (só o meuPlano) entra numa linha "sem monitoramento". Lê com o token da EMPRESA (o gatilho é dela e tem vários
destinatários); cada destinatário recebe só as usinas do recorte dele (`assistente_geracao.usinas_do_bot`).

Três perguntas por usina, cada uma com régua (plano §6.2):

* **gerando?** — dado mais velho que `frescor_min` (ou ausente) é "sem dado desde HH:MM": NUNCA afirma ligada ou
  parada. Fora da janela solar, "fora da janela solar". Na janela: a soma da potência dos inversores que comunicam;
  todos parados (`down` do detector ou `fault`) ou abaixo de 1 kW = PARADA;
* **relés lendo?** — só os de proteção (sem `is_temperature_relay`, sem modelo `abs*`: a régua de
  `assistente_geracao.reles`), pela tela Leituras do meuWatt (`comm`: ok, no_comm, unknown; o «já sei» de lá não conta
  como problema). Sem a tela Leituras, a reserva do diagnóstico (`diagnostico._da_reserva`), e a mensagem diz isso;
* **inversores comunicando** — dos não ignorados, comunica quem tem leitura fresca e não está em
  `communication_error`; à noite o inversor que dorme não é "caído".

Falhou a leitura: ⚪ "não consegui ler (motivo)". Todas falharam: a mensagem sai assim mesmo, dizendo que não leu — o
silêncio seria lido como "tudo normal".
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.datas import BRT
from app.models.plant import PlantLink
from app.services.central import modelo_texto

ORDEM = {"vermelho": 0, "amarelo": 1, "branco": 2, "verde": 3}
FONTE = "meuWatt (Leituras e Monitoramento)"
PARADA_KW = 1.0


@dataclass
class Fatos:
    usina_id: int
    nome: str
    estado: str                       # vermelho | amarelo | branco | verde | sem_monitoramento
    resumo: str
    leitura_em: datetime | None = None
    problemas: list[str] = field(default_factory=list)
    prova: dict = field(default_factory=dict)
    falhou_leitura: str | None = None


def _ts(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    if not v:
        return None
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def hora(dt: datetime | None) -> str:
    return dt.astimezone(BRT).strftime("%H:%M") if dt else "—"


def _hora_ou_dia(dt: datetime | None, agora: datetime) -> str:
    if dt is None:
        return "—"
    local = dt.astimezone(BRT)
    return local.strftime("%H:%M" if local.date() == agora.astimezone(BRT).date() else "%d/%m %H:%M")


def _kw(w: float) -> str:
    v = round(w / 1000.0, 1)
    return f"{v:,.1f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _lista(nomes: list[str]) -> str:
    """Todos os nomes, inteiros (⛔ texto nunca é cortado: a mensagem não tem onde "ver o resto")."""
    return ", ".join(nomes)


def _motivo(e: BaseException | None) -> str:
    """A falha em UMA frase curta e inteira, sem URL nem texto cru da exceção (A1 da revisão de 10/12/2026: o
    `str(e)` do httpx leva o endereço do upstream e, fatiado, saía cortado no meio da palavra)."""
    import httpx

    if e is None:
        return "o meuWatt respondeu vazio"
    if isinstance(e, httpx.HTTPStatusError):
        st = e.response.status_code
        if st in (401, 403):
            return f"o meuWatt recusou a conta da empresa (erro {st})"
        if st == 404:
            return "o meuWatt não conhece esta usina (erro 404)"
        return f"o meuWatt respondeu erro {st}"
    if isinstance(e, httpx.TimeoutException):
        return "o meuWatt não respondeu a tempo"
    if isinstance(e, (httpx.ConnectError, httpx.NetworkError)):
        return "não consegui falar com o meuWatt"
    if isinstance(e, RuntimeError) and "oem-gs" in str(e) and "http" not in str(e):
        return str(e).rstrip(".")                         # a frase da integração ("ainda não conectou a conta…")
    return "o meuWatt deu um erro inesperado"


def _por_motivo(pares: list[tuple[str, str]]) -> list[str]:
    """[(usina, motivo)] → "Tietê, Ibitinga: o meuWatt respondeu erro 500" (o motivo repetido aparece uma vez)."""
    juntos: dict[str, list[str]] = {}
    for usina, motivo in pares:
        juntos.setdefault(motivo, []).append(usina)
    return [f"{', '.join(us)}: {m}" for m, us in juntos.items()]


def avaliar(usina: PlantLink, mon: Any, leit: Any, agora: datetime, frescor: timedelta) -> Fatos:
    """Os fatos de UMA usina a partir das duas leituras (o valor, ou a exceção de quando falhou). Função pura."""
    from app.services import diagnostico

    f = Fatos(usina.id, usina.nome, "verde", "")
    if isinstance(mon, BaseException) or not isinstance(mon, dict):
        motivo = _motivo(mon if isinstance(mon, BaseException) else None)
        f.estado, f.resumo, f.falhou_leitura = "branco", f"não consegui ler: {motivo}", motivo
        f.prova = {"monitoramento": f"falhou: {motivo}"}
        return f
    data_at = _ts(mon.get("data_at"))
    f.leitura_em = data_at
    f.prova = {"data_at": data_at.isoformat() if data_at else None, "janela_solar": mon.get("in_solar_window")}
    if data_at is None or agora - data_at > frescor:
        f.estado = "branco"
        f.resumo = f"sem dado desde {_hora_ou_dia(data_at, agora)}" if data_at else "sem dado"
        f.problemas.append("o meuWatt não tem dado novo; não sei dizer se gera")
        return f
    janela = mon.get("in_solar_window", True) is not False
    invs = [i for i in mon.get("inverters") or [] if isinstance(i, dict) and not i.get("ignored")]

    def fresco(i: dict) -> bool:
        t = _ts(i.get("timestamp"))
        return t is not None and agora - t <= frescor

    st = lambda i: str(i.get("status") or "").lower()                      # noqa: E731
    comunicam = [i for i in invs if fresco(i) and st(i) != "communication_error"]
    caidos = [i for i in invs if i not in comunicam and (janela or st(i) != "bedtime")]
    parados = [i for i in comunicam if st(i) != "bedtime" and (i.get("down") is True or st(i) == "fault")]
    potencia = sum(float(i.get("active_power") or 0) for i in comunicam)
    f.prova.update({"inversores": len(invs), "comunicam": len(comunicam), "parados": len(parados),
                    "potencia_w": potencia,
                    "inversores_hora": {str(i.get("name")): i.get("timestamp") for i in invs}})
    if not janela:
        f.resumo = "fora da janela solar"
    elif invs and not comunicam:
        f.estado, f.resumo = "branco", "inversores sem comunicação"
        f.problemas.append("nenhum inversor comunica; não sei dizer se gera")
    elif comunicam and (len(parados) == len(comunicam) or potencia / 1000.0 < PARADA_KW):
        f.estado, f.resumo = "vermelho", "PARADA"
        f.problemas.append(f"{_kw(potencia)} kW na janela solar")
    elif parados or caidos:
        f.estado = "amarelo"
        f.resumo = f"{len(comunicam) - len(parados)} de {len(invs)} inversores gerando · {_kw(potencia)} kW"
    else:
        f.resumo = f"gerando {_kw(potencia)} kW"
    if parados and f.estado != "vermelho":
        f.problemas.append(f"parado(s): {_lista([str(i.get('name')) for i in parados])}")
    if caidos and f.estado != "branco":
        f.problemas.append("sem comunicar: " + _lista([
            f"{i.get('name')} (desde {_hora_ou_dia(_ts(i.get('last_read_at') or i.get('timestamp')), agora)})"
            for i in caidos]))
        if f.estado == "verde":
            f.estado = "amarelo"

    # os relés de PROTEÇÃO, pela tela Leituras (ou pela reserva, dizendo)
    protecao = [r for r in mon.get("relays") or [] if isinstance(r, dict)
                and not r.get("is_temperature_relay") and not str(r.get("model") or "").lower().startswith("abs")]
    if protecao:
        reserva = isinstance(leit, BaseException) or not isinstance(leit, dict)
        lidos = {} if reserva else {x.get("relay_id"): x for x in leit.get("relays") or []}
        mudos, nao_conferidos, conhecidos = [], [], []
        for r in protecao:
            x = lidos.get(r.get("relay_db_id"))
            if x is None:
                x = diagnostico._da_reserva(r, mon.get("read_evidence") != "unavailable", agora)
            comm = next((y for y in x.get("readings") or [] if y.get("key") == "comm"), {})
            nome = str(r.get("name") or x.get("name") or "relé")
            if (comm.get("mark") or {}).get("ignored"):
                conhecidos.append(nome)
            elif comm.get("status") == "no_comm":
                ultima = _ts(comm.get("last_valid_at") or x.get("last_read_at"))
                mudos.append(f"{nome} sem leitura há {int((agora - ultima).total_seconds() // 60)} min" if ultima
                             else f"{nome} sem leitura")
            elif comm.get("status") != "ok":
                nao_conferidos.append(nome)
        f.prova["reles"] = {"fonte": "reserva (monitoramento)" if reserva else "Leituras", "sem_leitura": mudos,
                            "nao_conferidos": nao_conferidos, "conhecidos": conhecidos}
        if reserva:
            f.prova["reles"]["motivo"] = _motivo(leit) if isinstance(leit, BaseException) else "sem resposta"
            if not nao_conferidos:                       # B1: a mensagem diz que os relés vieram pela reserva
                f.problemas.append("relés lidos pela reserva (a tela Leituras não respondeu)")
        if mudos:
            f.problemas.append("relés: " + _lista(mudos))
        if nao_conferidos:
            f.problemas.append("relés não conferidos agora: " + _lista(nao_conferidos)
                               + (" (a tela Leituras não respondeu; li pela reserva)" if reserva else ""))
        if (mudos or nao_conferidos) and f.estado == "verde":
            f.estado = "amarelo"
            if not janela:
                f.resumo = "fora da janela solar; relés pedem atenção"
    return f


async def ler(db: Session, empresa_id: int, usinas: list[PlantLink], agora: datetime,
              frescor: timedelta) -> dict[int, Fatos]:
    """Lê TODAS as usinas do escopo (uma vez por horário: quem chama guarda), em paralelo, com a conta da empresa."""
    from app.services import integracoes

    saida: dict[int, Fatos] = {}
    com_mw = [u for u in usinas if u.mw_plant_slug]
    for u in usinas:
        if not u.mw_plant_slug:
            saida[u.id] = Fatos(u.id, u.nome, "sem_monitoramento", "sem monitoramento",
                                prova={"monitoramento": "a usina não está ligada ao meuWatt"})
    if not com_mw:
        return saida
    try:
        mw = await integracoes.cliente_meuwatt(db, empresa_id)
    except Exception as e:                                 # noqa: BLE001 — sem a conta da empresa: ninguém lê
        for u in com_mw:
            saida[u.id] = avaliar(u, e, None, agora, frescor)
        return saida

    async def uma(u: PlantLink) -> Fatos:
        mon, leit = await asyncio.gather(mw.monitoramento_atual(u.mw_plant_slug), mw.leituras(u.mw_plant_slug),
                                         return_exceptions=True)
        return avaliar(u, mon, leit, agora, frescor)

    for f in await asyncio.gather(*(uma(u) for u in com_mw)):
        saida[f.usina_id] = f
    return saida


def compor(modelo: dict, fatos: list[Fatos], agendado: datetime, consulta: datetime,
           atrasado: bool) -> tuple[str, dict, dict]:
    """(texto, prova, valores do modelo da Meta). Problemas primeiro (🔴, 🟡, ⚪), as boas numa linha só."""
    ic = modelo["icones"]
    r = modelo_texto.render
    local = agendado.astimezone(BRT)
    atraso = f" · saiu {hora(consulta)}, atrasou" if atrasado else ""
    linhas = [r(modelo["cabecalho"], {"hora": local.strftime("%H:%M"), "data": local.strftime("%d/%m"),
                                      "atraso": atraso})]
    monit = sorted([f for f in fatos if f.estado != "sem_monitoramento"], key=lambda f: (ORDEM[f.estado], f.nome))
    sem = sorted([f for f in fatos if f.estado == "sem_monitoramento"], key=lambda f: f.nome)
    falhas = [f for f in monit if f.falhou_leitura]
    if monit and len(falhas) == len(monit):
        motivos = {f.falhou_leitura for f in falhas}
        motivo = (next(iter(motivos)) if len(motivos) == 1
                  else "; ".join(_por_motivo([(f.nome, f.falhou_leitura) for f in falhas])))
        linhas.append(r(modelo["falha_total"], {"icone": ic["branco"], "hora": hora(consulta), "motivo": motivo}))
    elif monit and all(f.estado == "verde" for f in monit):
        horas = sorted(f.leitura_em for f in monit if f.leitura_em)
        leituras = (hora(horas[0]) if horas[0] == horas[-1] or hora(horas[0]) == hora(horas[-1])
                    else f"{hora(horas[0])}–{hora(horas[-1])}") if horas else "—"
        linhas.append(r(modelo["tudo_normal"], {"icone": ic["verde"], "n_usinas": len(monit), "leituras": leituras}))
    else:
        for f in monit:
            if f.estado != "verde":
                linhas.append(r(modelo["linha_usina"], {"icone": ic[f.estado], "usina": f.nome, "resumo": f.resumo,
                                                        "leitura_hora": _hora_ou_dia(f.leitura_em, consulta)}))
        boas = [r(modelo["linha_ok_agrupada"], {"icone": ic["verde"], "usina": f.nome}) for f in monit
                if f.estado == "verde"]
        if boas:
            linhas.append(modelo["separador_ok"].join(boas))
    if sem:
        linhas.append(r(modelo["linha_sem_monitoramento"], {"icone": ic["branco"],
                                                             "usinas": ", ".join(f.nome for f in sem)}))
    problemas = [(f.nome, p) for f in monit for p in f.problemas]
    if problemas and not (monit and len(falhas) == len(monit)):
        linhas += ["", modelo["titulo_problemas"]]
        linhas += [r(modelo["linha_problema"], {"usina": n, "problema": p}) for n, p in problemas]
    linhas += ["", r(modelo["rodape"], {"fonte": FONTE, "consulta": hora(consulta)})]
    conta = {e: sum(1 for f in monit if f.estado == e) for e in ORDEM}
    resumo_meta = (f"{conta['vermelho']} parada(s), {conta['amarelo']} pedem atenção, {conta['branco']} sem dado, "
                   f"{conta['verde']} ok" + (f", {len(sem)} sem monitoramento" if sem else ""))
    meta = {"hora": local.strftime("%H:%M"), "data": local.strftime("%d/%m"), "resumo_meta": resumo_meta,
            "n_usinas": str(len(fatos)), "n_problemas": str(len(problemas))}
    prova = {"consulta": consulta.isoformat(), "usinas": {
        f.nome: {"estado": f.estado, "leitura_em": f.leitura_em.isoformat() if f.leitura_em else None,
                 "resumo": f.resumo, **f.prova} for f in fatos}, "meta": meta}
    return "\n".join(linhas), prova, meta
