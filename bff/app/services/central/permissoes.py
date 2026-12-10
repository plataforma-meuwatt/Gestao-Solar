"""Quem da empresa EDITA a Central de notificações.

O padrão das áreas do painel (`services/areas_painel.py`): um CATÁLOGO em código, ausência de linha = ausência de
acesso, chave fora do catálogo estoura na importação da guarda (`core/security.exige_permissao_empresa`). A diferença:
as áreas são do STAFF da plataforma; esta é de uma conta DENTRO de uma empresa (o oem-gs não tem área por pessoa: todo
gerente abre tudo). Ver é de qualquer gerente da empresa; editar, só de quem tem a linha.

Quem concede é o ADMINISTRADOR DA PLATAFORMA (adm-gs): quem dá o poder não é quem o usa, e o gerente não se concede.
Conceder e tirar vão à auditoria da Central e ao Registro de acessos (`gs_acessos`).
"""

from __future__ import annotations

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.central import CentralPermissao
from app.models.user import User

CATALOGO = {"central.editar": "Editar a Central de notificações"}
CHAVES = set(CATALOGO)


def pode(db: Session, usuario: User, empresa_id: int, chave: str = "central.editar") -> bool:
    if chave not in CHAVES:
        raise ValueError(f"Permissão desconhecida: {chave!r}")
    return db.scalar(select(CentralPermissao.id).where(
        CentralPermissao.user_id == usuario.id, CentralPermissao.empresa_id == empresa_id,
        CentralPermissao.chave == chave)) is not None


def quem_tem(db: Session, empresa_id: int, chave: str = "central.editar") -> set[int]:
    return set(db.scalars(select(CentralPermissao.user_id).where(CentralPermissao.empresa_id == empresa_id,
                                                                 CentralPermissao.chave == chave)).all())


def definir(db: Session, alvo: User, empresa_id: int, concedida: bool, por: User, motivo: str,
            request: Request | None = None, chave: str = "central.editar") -> bool:
    """Concede ou tira. Devolve se mudou. Faz commit (e grava no Registro de acessos depois dele)."""
    from app.services import acessos
    from app.services.central import auditoria

    tinha = pode(db, alvo, empresa_id, chave)
    if tinha == concedida:
        return False
    if concedida:
        db.add(CentralPermissao(user_id=alvo.id, empresa_id=empresa_id, chave=chave, concedido_por_id=por.id))
    else:
        db.execute(delete(CentralPermissao).where(CentralPermissao.user_id == alvo.id,
                                                  CentralPermissao.empresa_id == empresa_id,
                                                  CentralPermissao.chave == chave))
    auditoria.registrar(db, empresa_id=empresa_id, acao="concedeu_permissao" if concedida else "tirou_permissao",
                        por=por, alvo_id=alvo.id, motivo=motivo,
                        diferencas={chave: [tinha, concedida]}, request=request)
    db.commit()
    acessos.mudou(db, alvo, por, [f"{CATALOGO[chave]}: {'concedida' if concedida else 'tirada'}"],
                  "adm-gs › Central de notificações", empresa_id=empresa_id)
    return True
