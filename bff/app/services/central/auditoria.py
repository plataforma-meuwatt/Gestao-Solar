"""A trilha da Central: só de acréscimo (trigger no Postgres) e encadeada por hash, por empresa.

`hash = sha256(hash_anterior + linha canônica)`. A única `(empresa_id, hash_anterior)` impede a bifurcação: duas
gravações ao mesmo tempo leem o mesmo fim da cadeia, a segunda bate na única, relê o fim e grava depois da primeira.
O dono do banco pode desligar o trigger e reescrever uma linha; aí `conferir` aponta onde a cadeia quebrou.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.central import CentralAuditoria
from app.models.user import User

INICIO = "0" * 64
ACOES = {"criou": "Criou", "editou": "Editou", "ligou": "Ligou", "desligou": "Desligou", "arquivou": "Arquivou",
         "testou": "Mandou um teste", "previa": "Pré-visualizou", "concedeu_permissao": "Concedeu a edição",
         "tirou_permissao": "Tirou a edição", "reenviou": "Reenviou",
         "gerou_link_telegram": "Gerou o link do Telegram", "ligou_telegram": "Ligou o Telegram",
         "desligou_telegram": "Desligou o Telegram"}


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _canonica(linha: dict) -> str:
    return json.dumps(linha, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _campos(a: CentralAuditoria) -> dict:
    return {"em": _utc(a.em).isoformat(), "empresa_id": a.empresa_id, "gatilho_id": a.gatilho_id, "acao": a.acao,
            "por_id": a.por_id, "por_nome": a.por_nome, "alvo_id": a.alvo_id, "motivo": a.motivo or "",
            "versao_antes_id": a.versao_antes_id, "versao_depois_id": a.versao_depois_id,
            "diferencas": a.diferencas, "ip": a.ip, "aparelho": a.aparelho}


def calcular(hash_anterior: str, a: CentralAuditoria) -> str:
    return hashlib.sha256((hash_anterior + _canonica(_campos(a))).encode()).hexdigest()


def _fim(db: Session, empresa_id: int) -> str:
    ultimo = db.scalar(select(CentralAuditoria.hash).where(CentralAuditoria.empresa_id == empresa_id)
                       .order_by(CentralAuditoria.id.desc()).limit(1))
    return ultimo or INICIO


def registrar(db: Session, *, empresa_id: int, acao: str, por: User | None, motivo: str = "",
              gatilho_id: int | None = None, alvo_id: int | None = None, versao_antes_id: int | None = None,
              versao_depois_id: int | None = None, diferencas: dict | None = None,
              request: Request | None = None) -> CentralAuditoria:
    """Acrescenta UMA linha na transação de quem chama (num savepoint: a corrida pela ponta da cadeia não desfaz o
    resto). Não faz commit."""
    if acao not in ACOES:
        raise ValueError(f"ação de auditoria desconhecida: {acao}")
    from app.services.acessos import _ip

    ip = _ip(request) if request is not None else None
    aparelho = ((request.headers.get("user-agent") or "")[:300] or None) if request is not None else None
    for _ in range(5):
        em = datetime.now(UTC)
        a = CentralAuditoria(em=em, empresa_id=empresa_id, gatilho_id=gatilho_id, acao=acao,
                             por_id=por.id if por else None, por_nome=(por.nome if por else "o sistema")[:160],
                             alvo_id=alvo_id, motivo=motivo or "", versao_antes_id=versao_antes_id,
                             versao_depois_id=versao_depois_id, diferencas=diferencas, ip=ip, aparelho=aparelho)
        anterior = _fim(db, empresa_id)
        a.hash_anterior = anterior
        a.hash = calcular(anterior, a)
        try:
            with db.begin_nested():
                db.add(a)
            return a
        except IntegrityError:
            continue                                       # outra gravação pegou a ponta: relê e tenta de novo
    raise RuntimeError("a auditoria da Central não conseguiu a ponta da cadeia em 5 tentativas")


def conferir(db: Session, empresa_id: int) -> dict:
    """Refaz a cadeia linha a linha. `integra` falso diz a primeira linha que não fecha e por quê."""
    anterior, n = INICIO, 0
    for a in db.scalars(select(CentralAuditoria).where(CentralAuditoria.empresa_id == empresa_id)
                        .order_by(CentralAuditoria.id)):
        n += 1
        if a.hash_anterior != anterior:
            return {"integra": False, "linhas": n, "quebra_id": a.id,
                    "motivo": f"a linha {a.id} não aponta a anterior (a cadeia foi cortada ou uma linha sumiu)"}
        if calcular(anterior, a) != a.hash:
            return {"integra": False, "linhas": n, "quebra_id": a.id,
                    "motivo": f"a linha {a.id} foi alterada depois de gravada (o conteúdo não bate com o hash)"}
        anterior = a.hash
    return {"integra": True, "linhas": n, "quebra_id": None, "motivo": None}
