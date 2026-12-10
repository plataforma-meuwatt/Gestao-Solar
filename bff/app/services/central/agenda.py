"""Os horários de um gatilho, em Brasília, guardados em UTC.

Generaliza `automacoes.proxima_execucao` (uma hora por regra) para VÁRIAS horas por dia. O cálculo é sempre feito no
fuso das usinas (`core/datas.BRT`: a base IANA, ou UTC-3 fixo sem ela; o Brasil não tem horário de verão desde 2019)
e o resultado vai em UTC. `dias` segue a regra das automações: 0 = segunda … 6 = domingo, vazio = todos.
"""

from __future__ import annotations

from datetime import UTC, datetime, time as dtime, timedelta, tzinfo

from app.core.datas import BRT

#: O fuso que a versão grava (para dizer em que fuso foi pensada). Só este, por ora: as usinas são todas do Brasil.
FUSOS = ("America/Sao_Paulo",)


def _hora(texto: str) -> dtime:
    h, _, m = str(texto).partition(":")
    return dtime(int(h), int(m or 0))


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def proxima_hora(horarios: list[str], dias: list[int] | None, depois: datetime,
                 fuso: tzinfo = BRT) -> datetime | None:
    """O primeiro horário marcado ESTRITAMENTE depois de `depois` (em UTC). `None` sem horário válido."""
    if not horarios:
        return None
    horas = sorted({_hora(h) for h in horarios})
    validos = {d for d in (dias or []) if isinstance(d, int) and 0 <= d <= 6} or set(range(7))
    base = _utc(depois).astimezone(fuso)
    for k in range(0, 9):
        dia = base.date() + timedelta(days=k)
        if dia.weekday() not in validos:
            continue
        for h in horas:
            quando = datetime.combine(dia, h, tzinfo=fuso)
            if quando > base:
                return quando.astimezone(UTC)
    return None


def horarios_entre(horarios: list[str], dias: list[int] | None, desde: datetime, ate: datetime,
                   limite: int = 500) -> list[datetime]:
    """Todos os horários marcados em `[desde, ate]` (os dois inclusive), em UTC e em ordem. `desde` é um horário já
    agendado (o `proxima_em` do gatilho): entra se for marcado."""
    saida: list[datetime] = []
    desde, ate = _utc(desde), _utc(ate)
    atual = desde if _e_marcado(horarios, dias, desde) else proxima_hora(horarios, dias, desde)
    while atual is not None and atual <= ate and len(saida) < limite:
        saida.append(atual)
        atual = proxima_hora(horarios, dias, atual)
    return saida


def _e_marcado(horarios: list[str], dias: list[int] | None, quando: datetime) -> bool:
    local = _utc(quando).astimezone(BRT)
    validos = {d for d in (dias or []) if isinstance(d, int) and 0 <= d <= 6} or set(range(7))
    return (local.weekday() in validos and local.second == 0 and local.microsecond == 0
            and any(_hora(h) == local.time().replace(tzinfo=None) for h in horarios))
