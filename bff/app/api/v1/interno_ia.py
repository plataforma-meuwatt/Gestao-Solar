"""A porta do consumidor da Origem da IA (o `bot-filtro`). Contrato: `docs/CONTRATO_ORIGEM_DA_IA.md`.

Autenticação por consumidor, em dados e revogável: `X-Consumidor` + `X-Chave-Consumidor`. Desconhecido, chave errada
ou revogado = 401 com a MESMA frase. Nenhuma resposta leva chave de ponte nem token Claude.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.models.ia_origem import IaConsumidor, IaPerfil
from app.services import ia_origem as svc

router = APIRouter(prefix="/api/v1/interno/ia", tags=["interno-ia"])


def consumidor(request: Request, db: Session = Depends(get_db)) -> IaConsumidor:
    c = svc.autenticar(db, request.headers.get("x-consumidor"), request.headers.get("x-chave-consumidor"))
    if c is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, svc.CHAVE_INVALIDA)
    return c


@router.get("/origem")
def origem(request: Request, c: IaConsumidor = Depends(consumidor), db: Session = Depends(get_db)):
    e = svc.escolha_ativa(db)
    if e is None:
        return JSONResponse({"detail": svc.SEM_ESCOLHA}, status_code=503, headers={"Cache-Control": "no-store"})
    c.ultima_leitura_em = datetime.now(UTC)
    c.ultima_versao_lida = e.id
    db.commit()
    etag = f'"v{e.id}"'
    cabecalhos = {"ETag": etag, "Cache-Control": "no-store"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=cabecalhos)
    p = db.get(IaPerfil, e.para_perfil_id)
    return JSONResponse({"perfil": p.nome, "endereco": p.endereco, "versao": e.id, "atualizado_em": svc._z(e.em),
                         "cache_s": svc.config_vigente(db).cache_s}, headers=cabecalhos)


@router.get("/perfis")
def perfis(request: Request, c: IaConsumidor = Depends(consumidor), db: Session = Depends(get_db)):
    v = svc.versao_dos_perfis(db)
    etag = f'"p{v}"'
    cabecalhos = {"ETag": etag, "Cache-Control": "no-store"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=cabecalhos)
    return JSONResponse({"perfis": [{"perfil": p.nome, "endereco": p.endereco} for p in svc.perfis_vivos(db)],
                         "versao_perfis": v}, headers=cabecalhos)


class SondaIn(BaseModel):
    perfil: str = Field(max_length=60)
    endereco: str = Field(max_length=255)
    ok: bool
    http: int | None = None
    ms: int | None = Field(default=None, ge=0)
    erro: Literal["sem_resposta", "http_401", "http_4xx", "http_5xx", "sem_chave", "resposta_invalida"] | None = None


class NoticiaIn(BaseModel):
    sondas: list[SondaIn] = Field(max_length=50)
    versao_aplicada: int | None = None
    erros_5xx_ultimo_min: int | None = None


@router.post("/saude", status_code=202)
async def saude(corpo: NoticiaIn, c: IaConsumidor = Depends(consumidor), db: Session = Depends(get_db)):
    sondas = [svc.Sonda(**s.model_dump()) for s in corpo.sondas]
    versao, ignoradas, avisos = svc.receber_noticia(db, c, sondas, corpo.versao_aplicada)
    for texto, alvo in avisos:
        await svc.avisar(db, texto, alvo)
    return {"versao_atual": versao, "ignoradas": ignoradas}
