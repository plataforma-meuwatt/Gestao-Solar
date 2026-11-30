"""As fichas dos dispositivos pela porta da máquina (guarda-chuva, fase 6, 30/11/2026): o servidor de cada sistema, só
com a chave dele (`X-Sistema` + `X-Chave-Interna`, sem pessoa), deixa no GS o que ele sabe de cada dispositivo das
usinas ligadas a ele, e lê o que os OUTROS deixaram. O GS guarda a última ficha de cada sistema e não interpreta os
fatos. A regra (o que é recusado, a ordem, o `rev`) está em `services/fichas.py`; o contrato, em
`docs/CONTRATO_FICHAS.md`.

- `PUT /maquina/usinas/{gs}/fichas`: um lote de fichas da usina (até 500). Cada ficha tem a resposta dela; o pedido
  responde 200 mesmo com todas recusadas. O lote vazio marca a volta do sistema.
- `PUT /maquina/fichas/pulso`: o caminho rápido diz "estou vivo" para várias usinas de uma vez.
- `GET /maquina/fichas/revisoes`: o cursor da frota (o `rev`, o `indice_em` e as voltas de cada usina), com `ETag`.
- `GET /maquina/usinas/{gs}/fichas`: as fichas de uma usina, inteiras ou só o que mudou depois de um `rev`.

Tudo nasce desligado: `FICHAS_GRAVAR` falso fecha os dois `PUT` (503) e `FICHAS_LER` falso fecha os dois `GET` (503).

A ficha não gravada não mexe no índice: estas rotas não dividem código, tabela escrita nem trava com as de
`interno_dispositivos.py`, e nunca escrevem em `gs_device_links` nem em `gs_plant_links`.

O corpo dos `PUT` é lido à mão (sem modelo do Pydantic), para o teto de bytes valer ANTES de qualquer leitura do JSON e
para a chave errada responder 401 antes de o corpo ser olhado.
"""
import hashlib
import json
import logging
import random
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.v1 import interno_dispositivos
from app.api.v1.interno_sistemas import NOMES, REFERENCIA, codigo
from app.api.v1.interno_sistemas import sistema as _da_chave
from app.core.config import get_settings
from app.core.db import get_db
from app.services import acessos, fichas

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interno/maquina", tags=["interno · sistemas da família"])

_DESLIGADAS = "As fichas ainda não estão ligadas."
_FORA_DO_FORMATO = "Corpo fora do formato das fichas."
#: o filtro `sistema=` da leitura: um dos que têm usina ligada no GS (os nomes vêm da porta dos sistemas)
_UM_SISTEMA = Literal[tuple(REFERENCIA)]
#: o teto do corpo do pulso (2000 números cabem com folga)
_TETO_DO_PULSO = 64_000


def _quem(request: Request, *, grava: bool) -> str:
    """Quem chama, pela chave (401), que tem de ter usina no GS (403), poder gravar ficha quando a rota grava (403), e
    a parte ligada (503). Nesta ordem."""
    quem = _da_chave(request)
    if quem not in REFERENCIA:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este sistema usa as usinas do GS: não tem usina ligada a ele.")
    if grava and quem not in fichas.sistemas_que_gravam():
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"As fichas ainda não recebem do {NOMES[quem]}.")
    s = get_settings()
    if not (s.fichas_gravar if grava else s.fichas_ler):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _DESLIGADAS)
    return quem


async def _corpo(request: Request, teto: int) -> dict:
    """O corpo do pedido, lido à mão com o teto: sem `Content-Length` 411, acima do teto 413 (pelo cabeçalho ou pela
    conta dos bytes que chegam), e o que não é um objeto JSON 422."""
    dito = request.headers.get("content-length")
    if dito is None:
        raise HTTPException(status.HTTP_411_LENGTH_REQUIRED, "Mande o Content-Length.")
    if not (dito.isascii() and dito.isdigit()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, _FORA_DO_FORMATO)
    grande = HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Pedido grande demais para as fichas.")
    if int(dito) > teto:
        raise grande
    pedacos, lidos = [], 0
    async for pedaco in request.stream():
        lidos += len(pedaco)
        if lidos > teto:
            raise grande
        pedacos.append(pedaco)
    try:
        corpo = json.loads(b"".join(pedacos))
    except (ValueError, RecursionError):
        corpo = None
    if not isinstance(corpo, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, _FORA_DO_FORMATO)
    return corpo


def _gravar(db: Session, request: Request, quem: str, gs: int, brutos: list, evento: bool) -> dict:
    _, usina = interno_dispositivos._usina(db, request, gs, tuple(REFERENCIA), "")
    # ANTES da transação das fichas: o registro confirma na hora
    acessos.registrar(db, request, acao="gravacao", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} gravou pela porta da máquina (só a chave, sem pessoa): as fichas dos "
                             f"dispositivos da usina {codigo(usina.id)}")
    try:
        feito = fichas.gravar(db, quem, usina, brutos, evento)
        db.commit()
    except fichas.SemContador:
        db.rollback()
        log.error("fichas: gs_device_cards_rev sem a linha do contador (a migração 7f1c93ab52de não rodou?)")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "As fichas não estão prontas neste servidor (migração).") from None
    except IntegrityError:                                 # a mesma ficha nasceu em outro pedido, agora
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Outro pedido gravou as mesmas fichas agora: nada foi gravado, mande de novo.") from None
    if random.random() < 0.005:                            # noqa: S311 — limpeza, não segurança
        try:
            fichas.podar(db)
        except Exception:                                  # noqa: BLE001 — a limpeza nunca derruba a gravação
            db.rollback()
            log.warning("fichas: a limpeza falhou", exc_info=True)
    return feito


@router.put("/usinas/{gs}/fichas", response_model=None)
async def gravar_fichas(gs: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """Um lote de fichas do sistema que chama, numa usina ligada a ele: `{"fichas": [...], "evento": false}`. Cada
    ficha tem o resultado dela (`aceita`, `igual`, `removida` ou `recusada`), na ordem em que veio; a referência que
    não veio fica como está. `evento` verdadeiro é o caminho rápido (marca `ultimo_evento_em`, não a volta)."""
    quem = _quem(request, grava=True)
    s = get_settings()
    corpo = await _corpo(request, s.fichas_teto_corpo)
    brutos, evento = corpo.get("fichas"), corpo.get("evento", False)
    if (not {"fichas", "evento"}.issuperset(corpo) or not isinstance(brutos, list) or len(brutos) > s.fichas_teto_lote
            or not all(isinstance(b, dict) for b in brutos) or not isinstance(evento, bool)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, _FORA_DO_FORMATO)
    return await run_in_threadpool(_gravar, db, request, quem, gs, brutos, evento)


def _pulsar(db: Session, quem: str, ids: list[int]) -> dict:
    feito = fichas.pulsar(db, quem, ids)
    db.commit()
    return feito


@router.put("/fichas/pulso", response_model=None)
async def pulso_das_fichas(request: Request, db: Session = Depends(get_db)) -> dict:
    """O pulso do caminho rápido: `{"usinas": [6, 4]}` marca `ultimo_evento_em` nas usinas ligadas a quem chama; as
    outras voltam em `ignoradas`. Não lê nem grava dado de dispositivo: não entra no Registro de acessos."""
    quem = _quem(request, grava=True)
    corpo = await _corpo(request, _TETO_DO_PULSO)
    ids = corpo.get("usinas")
    if (set(corpo) != {"usinas"} or not isinstance(ids, list) or len(ids) > fichas.TETO_PULSO
            or not all(type(i) is int for i in ids)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, _FORA_DO_FORMATO)
    return await run_in_threadpool(_pulsar, db, quem, ids)


@router.get("/fichas/revisoes", response_model=None)
def revisoes_das_fichas(request: Request, db: Session = Depends(get_db)) -> Response:
    """O cursor da frota: de cada usina ligada a quem chama, o maior `rev` das fichas dos outros sistemas, o
    `indice_em` e as voltas. Quem lê só busca as fichas da usina quando o `rev` passou do que ele guarda ou o
    `indice_em` mudou. `If-None-Match` com o `ETag` de antes: 304, sem corpo."""
    quem = _quem(request, grava=False)
    acessos.registrar(db, request, acao="leitura", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} leu pela porta da máquina (só a chave, sem pessoa): as revisões das fichas")
    lido_em = fichas.iso(datetime.now(UTC), precisao="seconds")   # ANTES de ler: o que mudar durante volta na próxima
    usinas = fichas.revisoes(db, quem)
    marca = json.dumps({"usinas": usinas}, sort_keys=True, separators=(",", ":"))
    etag = f'W/"{hashlib.sha256(marca.encode("utf-8")).hexdigest()[:8]}"'
    if (request.headers.get("if-none-match") or "").strip() == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return JSONResponse({"usinas": usinas, "lido_em": lido_em}, headers={"ETag": etag})


@router.get("/usinas/{gs}/fichas", response_model=None)
def fichas_da_usina(gs: int, request: Request, db: Session = Depends(get_db),
                    desde_rev: int | None = Query(None, ge=0),
                    de: Literal["outros", "todas"] = "outros",
                    sistema: _UM_SISTEMA | None = None,
                    limite: int = Query(1000, ge=1, le=2000)) -> dict:
    """As fichas de uma usina ligada a quem chama. Sem `desde_rev`, a leitura inteira (só as vivas); com ele, o que
    mudou depois, também as removidas. `de=outros` (o padrão) deixa de fora as do próprio sistema. `mais` verdadeiro:
    chame de novo com `desde_rev` = `rev_ate`."""
    quem = _quem(request, grava=False)
    _, usina = interno_dispositivos._usina(db, request, gs, tuple(REFERENCIA), "")
    acessos.registrar(db, request, acao="leitura", sistema=quem, agrupar_s=3600,
                      motivo=f"{NOMES[quem]} leu pela porta da máquina (só a chave, sem pessoa): as fichas dos "
                             f"dispositivos da usina {codigo(usina.id)}")
    lido_em = fichas.iso(datetime.now(UTC), precisao="seconds")
    return {**fichas.da_usina(db, usina, quem, de, sistema, desde_rev, limite), "lido_em": lido_em}
