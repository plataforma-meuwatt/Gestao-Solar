"""Criar gatilho, versão nova (ligar e desligar inclusive) e arquivar — sempre com motivo e na auditoria.

Uma versão nunca muda depois de gravada (trigger no Postgres). O gatilho só aponta a atual e guarda o relógio: ao
salvar, `proxima_em` é recalculado a partir de AGORA (o horário das 12:00 criado às 12:05 não sai retroativo).
Desligar cancela o envio ainda NÃO INICIADO (agendado, sem tentativa); o que já está tentando ou esperando a pessoa
segue até o fim (decisão provisória da execução, ver o plano).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.central import CentralEnvio, CentralGatilho, CentralVersao
from app.models.user import User
from app.services.central import agenda, auditoria, config


class Conflito(Exception):
    """409: outra pessoa salvou antes, ou nada mudou. A frase vai à pessoa."""


def _motivo(motivo: str | None) -> str:
    m = (motivo or "").strip()
    if len(m) < config.MOTIVO_MIN:
        raise config.ConfigInvalida(f"Diga o motivo da mudança (pelo menos {config.MOTIVO_MIN} caracteres).")
    if len(m) > config.MOTIVO_MAX:
        raise config.ConfigInvalida(f"O motivo passa de {config.MOTIVO_MAX} caracteres: resuma.")
    return m


def versao_atual(db: Session, gatilho: CentralGatilho) -> CentralVersao | None:
    return db.get(CentralVersao, gatilho.versao_atual_id) if gatilho.versao_atual_id else None


def _gravar_versao(db: Session, gatilho: CentralGatilho, cfg: dict, numero: int, por: User, motivo: str,
                   agora: datetime) -> CentralVersao:
    v = CentralVersao(gatilho_id=gatilho.id, numero=numero, criada_em=agora, criada_por_id=por.id,
                      criada_por_nome=por.nome, motivo=motivo, hash=config.hash_de(cfg),
                      **{k: cfg[k] for k in config.CAMPOS})
    db.add(v)
    db.flush()
    return v


def _relogio(gatilho: CentralGatilho, cfg: dict, agora: datetime) -> None:
    """O relógio da versão nova. A trava de um `materializar` em curso fica (B6 da revisão): ele confere a versão antes
    de mexer no relógio, e soltá-la aqui deixaria outra volta materializar junto."""
    gatilho.proxima_em = agenda.proxima_hora(cfg["horarios"], cfg["dias"], agora) if cfg["ligado"] else None


def criar(db: Session, empresa_id: int, por: User, cfg_entrada: dict, motivo: str | None,
          request: Request | None = None, agora: datetime | None = None) -> CentralGatilho:
    """O gatilho nasce DESLIGADO, qualquer que seja o pedido: ligar é uma versão nova, com motivo, depois de ver."""
    agora = agora or datetime.now(UTC)
    motivo = _motivo(motivo)
    cfg = config.conferir(db, empresa_id, {**cfg_entrada, "ligado": False})
    gatilho = CentralGatilho(empresa_id=empresa_id, criado_por_id=por.id)
    db.add(gatilho)
    db.flush()
    v = _gravar_versao(db, gatilho, cfg, 1, por, motivo, agora)
    gatilho.versao_atual_id = v.id
    _relogio(gatilho, cfg, agora)
    auditoria.registrar(db, empresa_id=empresa_id, acao="criou", por=por, motivo=motivo, gatilho_id=gatilho.id,
                        versao_depois_id=v.id, diferencas=config.diferencas(None, cfg), request=request)
    db.commit()
    return gatilho


def nova_versao(db: Session, gatilho: CentralGatilho, por: User, cfg_entrada: dict, motivo: str | None,
                base: int | None, request: Request | None = None, agora: datetime | None = None) -> CentralVersao:
    """`base` = o número da versão que a pessoa editou: se outra pessoa salvou no meio, 409 (sem sobrescrever)."""
    agora = agora or datetime.now(UTC)
    if gatilho.arquivado_em is not None:
        raise Conflito("Este gatilho foi arquivado: não muda mais.")
    motivo = _motivo(motivo)
    atual = versao_atual(db, gatilho)
    if base is not None and atual is not None and atual.numero != base:
        raise Conflito(f"{atual.criada_por_nome} salvou a versão {atual.numero} enquanto você editava a "
                       f"{base}: recarregue e refaça a mudança.")
    antes = config.da_versao(atual) if atual else None
    cfg = config.conferir(db, gatilho.empresa_id, cfg_entrada, antes)
    if atual is not None and config.hash_de(cfg) == atual.hash:
        raise Conflito("Nada mudou em relação à versão atual.")
    try:
        v = _gravar_versao(db, gatilho, cfg, (atual.numero if atual else 0) + 1, por, motivo, agora)
    except IntegrityError:
        db.rollback()
        raise Conflito("Outra pessoa salvou uma versão agora mesmo: recarregue e refaça a mudança.") from None
    gatilho.versao_atual_id = v.id
    _relogio(gatilho, cfg, agora)
    ligou, desligou = bool(antes and not antes["ligado"] and cfg["ligado"]), bool(antes and antes["ligado"]
                                                                                   and not cfg["ligado"])
    if not cfg["ligado"]:
        # desligar cancela o que ainda não começou; o que está tentando ou esperando a pessoa segue
        db.execute(update(CentralEnvio)
                   .where(CentralEnvio.gatilho_id == gatilho.id, CentralEnvio.estado == "agendado",
                          CentralEnvio.tentativas == 0, CentralEnvio.teste.is_(False))
                   .values(estado="cancelado", erro=f"o gatilho foi desligado (versão {v.numero})",
                           atualizado_em=agora)
                   .execution_options(synchronize_session=False))
    auditoria.registrar(db, empresa_id=gatilho.empresa_id, acao="ligou" if ligou else "desligou" if desligou
                        else "editou", por=por, motivo=motivo, gatilho_id=gatilho.id,
                        versao_antes_id=atual.id if atual else None, versao_depois_id=v.id,
                        diferencas=config.diferencas(antes, cfg), request=request)
    db.commit()
    return v


def arquivar(db: Session, gatilho: CentralGatilho, por: User, motivo: str | None,
             request: Request | None = None, agora: datetime | None = None) -> None:
    agora = agora or datetime.now(UTC)
    motivo = _motivo(motivo)
    if gatilho.arquivado_em is not None:
        raise Conflito("Este gatilho já está arquivado.")
    gatilho.arquivado_em = agora
    gatilho.proxima_em = None
    db.execute(update(CentralEnvio)
               .where(CentralEnvio.gatilho_id == gatilho.id, CentralEnvio.estado == "agendado",
                      CentralEnvio.tentativas == 0)
               .values(estado="cancelado", erro="o gatilho foi arquivado", atualizado_em=agora)
               .execution_options(synchronize_session=False))
    auditoria.registrar(db, empresa_id=gatilho.empresa_id, acao="arquivou", por=por, motivo=motivo,
                        gatilho_id=gatilho.id, request=request)
    db.commit()


def versoes(db: Session, gatilho: CentralGatilho) -> list[CentralVersao]:
    return list(db.scalars(select(CentralVersao).where(CentralVersao.gatilho_id == gatilho.id)
                           .order_by(CentralVersao.numero.desc())).all())
