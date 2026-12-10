"""adm-gs › Origem da IA. Ver é a área `ia`; trocar é `ia.trocar`; perfis, consumidores e fallback são `ia.gerir`.

As duas permissões são linha explícita em `gs_ia_permissoes`: o administrador NÃO as tem por perfil (plano, decisão 5).
As frases que a tela mostra vêm daqui.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import exige_area, gestor_atual
from app.models.ia_origem import IaAuditoria, IaConsumidor, IaEscolha, IaPerfil, IaSaude, IaSaudeEvento
from app.models.user import User
from app.services import ia_origem as svc

router = APIRouter(prefix="/api/painel/ia", tags=["painel-ia"])
EXIGE_IA = exige_area("ia")


def exige_permissao_ia(chave: str):
    if chave not in svc.PERMISSOES:
        raise ValueError(f"Permissão desconhecida da Origem da IA: {chave!r}")

    def guarda(gestor: User = Depends(gestor_atual), db: Session = Depends(get_db)) -> User:
        if not svc.pode(db, gestor, chave):
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"Seu acesso não inclui “{svc.PERMISSOES[chave]}”. A permissão é concedida "
                                "pelo script ia_conceder.py ou por quem tem ia.gerir.")
        return gestor

    return guarda


EXIGE_TROCAR = exige_permissao_ia("ia.trocar")
EXIGE_GERIR = exige_permissao_ia("ia.gerir")


def _recusa(e: svc.Recusa):
    return HTTPException(e.status, e.frase)


def _perfil(db: Session, perfil_id: int) -> IaPerfil:
    p = db.get(IaPerfil, perfil_id)
    if p is None:
        raise HTTPException(404, "Perfil não encontrado.")
    return p


def _estado(db: Session, usuario: User) -> dict:
    agora = datetime.now(UTC)
    cfg = svc.config_vigente(db)
    ativa = svc.escolha_ativa(db)
    nomes = {p.id: p.nome for p in db.scalars(select(IaPerfil))}
    consumidores = list(db.scalars(select(IaConsumidor).order_by(IaConsumidor.id)))
    vivos = [c for c in consumidores if c.revogado_em is None]

    perfis = []
    for p in db.scalars(select(IaPerfil).order_by(IaPerfil.id)):
        estado, frase = svc.cor(db.get(IaSaude, p.id), cfg, agora)
        perfis.append({"id": p.id, "nome": p.nome, "endereco": p.endereco, "descricao": p.descricao,
                       "arquivado": p.arquivado_em is not None, "ativo": bool(ativa and ativa.para_perfil_id == p.id),
                       "saude": estado, "saude_frase": frase})

    if ativa is None:
        topo, aplicada = "Nenhuma origem escolhida: o bot-filtro segue o padrão local dele.", None
    else:
        topo = (f"A IA dos sistemas gasta a conta de {nomes[ativa.para_perfil_id]} desde {svc.data_hora(ativa.em)} "
                f"(versão {ativa.id}), por {ativa.por_nome}.")
        quem = [c for c in vivos if c.versao_aplicada == ativa.id]
        if quem:
            aplicada = f"Aplicada pelo {quem[0].nome} às {svc.data_hora(quem[0].versao_aplicada_em)}."
        elif vivos:
            ultima = max((c.ultima_noticia_em for c in vivos if c.ultima_noticia_em), default=None)
            aplicada = ("Esperando o bot-filtro aplicar (última notícia: "
                        f"{svc.data_hora(ultima) if ultima else 'nunca'}).")
        else:
            aplicada = "Nenhum consumidor cadastrado: ninguém lê esta escolha ainda."

    avisos_por_escolha: dict[str, list[str]] = {}
    for a in db.scalars(select(IaAuditoria).where(IaAuditoria.acao.in_(("avisou", "aviso_falhou")),
                                                  IaAuditoria.alvo.like("escolha:%"))):
        avisos_por_escolha.setdefault(a.alvo, []).append(
            ("Avisado: " if a.acao == "avisou" else "Aviso não saiu: ") + (a.motivo or ""))

    trocas = [{"versao": e.id, "em": svc._z(e.em), "quando": svc.data_hora(e.em),
               "quem": e.por_nome, "origem": e.origem,
               "de": nomes.get(e.de_perfil_id) if e.de_perfil_id else None, "para": nomes.get(e.para_perfil_id),
               "motivo": e.motivo, "avisos": avisos_por_escolha.get(f"escolha:{e.id}", [])}
              for e in db.scalars(select(IaEscolha).order_by(IaEscolha.id.desc()).limit(50))]
    eventos = [{"quando": svc.data_hora(v.em), "perfil": nomes.get(v.perfil_id), "de": v.de_estado,
                "para": v.para_estado, "erro": v.erro}
               for v in db.scalars(select(IaSaudeEvento).order_by(IaSaudeEvento.id.desc()).limit(50))]
    avisados = [u.nome for uid in (cfg.avisar_user_ids or []) if (u := db.get(User, uid))]
    reserva = nomes.get(cfg.perfil_reserva_id) if cfg.perfil_reserva_id else None
    return {
        "versao": ativa.id if ativa else 0,
        "ativo_id": ativa.para_perfil_id if ativa else None,
        "topo": topo,
        "aplicada": aplicada,
        "perfis": perfis,
        "config": {"fallback_ligado": cfg.fallback_ligado, "perfil_reserva_id": cfg.perfil_reserva_id,
                   "vermelho_por_s": cfg.vermelho_por_s, "trava_min": cfg.trava_min, "cache_s": cfg.cache_s,
                   "noticia_max_s": cfg.noticia_max_s, "avisados": avisados,
                   "frase": (f"Ligado: se a ponte ativa ficar vermelha por {cfg.vermelho_por_s} s e a reserva "
                             f"({reserva or 'nenhuma'}) estiver verde, troca sozinho para ela, no máximo uma vez a "
                             f"cada {cfg.trava_min} min. A volta é sempre de uma pessoa."
                             if cfg.fallback_ligado else
                             "Desligado: ponte fora do ar fica vermelha e NADA troca sozinho; quem está na lista "
                             "de avisados recebe um aviso por episódio."),
                   "avisados_frase": ("Avisados no Telegram a cada troca: " + ", ".join(avisados)) if avisados
                   else "Ninguém na lista de avisados: as trocas ficam só no histórico (sem canal)."},
        "consumidores": [{"id": c.id, "nome": c.nome, "prefixo": c.prefixo, "revogado": c.revogado_em is not None,
                          "ultima_leitura": svc.data_hora(c.ultima_leitura_em),
                          "versao_lida": c.ultima_versao_lida, "ultima_noticia": svc.data_hora(c.ultima_noticia_em),
                          "versao_aplicada": c.versao_aplicada} for c in consumidores],
        "trocas": trocas,
        "eventos": eventos,
        "pode_trocar": svc.pode(db, usuario, "ia.trocar"),
        "pode_gerir": svc.pode(db, usuario, "ia.gerir"),
        "sem_trocar_frase": "Trocar pede a permissão Origem da IA › trocar.",
    }


@router.get("")
def ver(usuario: User = Depends(EXIGE_IA), db: Session = Depends(get_db)):
    return _estado(db, usuario)


class EscolhaIn(BaseModel):
    para_perfil_id: int
    versao_vista: int
    motivo: str | None = Field(default=None, max_length=500)


@router.post("/escolhas", status_code=201)
async def assumir(corpo: EscolhaIn, request: Request, usuario: User = Depends(EXIGE_TROCAR),
                  _area: User = Depends(EXIGE_IA), db: Session = Depends(get_db)):
    p = _perfil(db, corpo.para_perfil_id)
    try:
        e = svc.trocar(db, p, por=usuario, origem="pessoa", motivo=corpo.motivo, versao_vista=corpo.versao_vista,
                       request=request)
    except svc.Recusa as r:
        db.rollback()
        raise _recusa(r) from None
    db.commit()
    avisos = await svc.avisar(db, svc.texto_da_troca(db, e), f"escolha:{e.id}")
    return {"versao": e.id, "perfil": p.nome, "avisos": avisos, "estado": _estado(db, usuario)}


class PerfilIn(BaseModel):
    nome: str = Field(max_length=60)
    endereco: str = Field(max_length=255)
    descricao: str | None = Field(default=None, max_length=500)


class PerfilPatch(BaseModel):
    nome: str | None = Field(default=None, max_length=60)
    endereco: str | None = Field(default=None, max_length=255)
    descricao: str | None = Field(default=None, max_length=500)
    motivo: str = Field(default="", max_length=500)


class MotivoIn(BaseModel):
    motivo: str = Field(default="", max_length=500)


def _gravar(db: Session, fn):
    try:
        r = fn()
    except svc.Recusa as e:
        db.rollback()
        raise _recusa(e) from None
    db.commit()
    return r


@router.post("/perfis", status_code=201)
def criar_perfil(corpo: PerfilIn, request: Request, usuario: User = Depends(EXIGE_GERIR),
                 db: Session = Depends(get_db)):
    p = _gravar(db, lambda: svc.criar_perfil(db, corpo.nome, corpo.endereco, corpo.descricao, usuario, request))
    return {"id": p.id, "nome": p.nome, "endereco": p.endereco}


@router.patch("/perfis/{perfil_id}")
def editar_perfil(perfil_id: int, corpo: PerfilPatch, request: Request, usuario: User = Depends(EXIGE_GERIR),
                  db: Session = Depends(get_db)):
    p = _perfil(db, perfil_id)
    _gravar(db, lambda: svc.editar_perfil(db, p, nome=corpo.nome, endereco=corpo.endereco, descricao=corpo.descricao,
                                          motivo=corpo.motivo, por=usuario, request=request))
    return {"id": p.id, "nome": p.nome, "endereco": p.endereco}


@router.post("/perfis/{perfil_id}/arquivar")
def arquivar_perfil(perfil_id: int, corpo: MotivoIn, request: Request, usuario: User = Depends(EXIGE_GERIR),
                    db: Session = Depends(get_db)):
    p = _perfil(db, perfil_id)
    _gravar(db, lambda: svc.arquivar_perfil(db, p, corpo.motivo, usuario, request))
    return {"id": p.id, "arquivado": True}


class ConfigIn(BaseModel):
    fallback_ligado: bool | None = None
    perfil_reserva_id: int | None = None
    vermelho_por_s: int | None = None
    trava_min: int | None = None
    cache_s: int | None = None
    noticia_max_s: int | None = None
    avisar_user_ids: list[int] | None = None


@router.put("/config")
def config(corpo: ConfigIn, request: Request, usuario: User = Depends(EXIGE_GERIR), db: Session = Depends(get_db)):
    novos = corpo.model_dump(exclude_unset=True)
    _gravar(db, lambda: svc.gravar_config(db, usuario, novos, request))
    return _estado(db, usuario)


class ConsumidorIn(BaseModel):
    nome: str = Field(max_length=60)


@router.post("/consumidores", status_code=201)
def criar_consumidor(corpo: ConsumidorIn, request: Request, usuario: User = Depends(EXIGE_GERIR),
                     db: Session = Depends(get_db)):
    c, chave = _gravar(db, lambda: svc.criar_consumidor(db, corpo.nome, usuario, request))
    return {"id": c.id, "nome": c.nome, "prefixo": c.prefixo, "chave": chave,
            "aviso": "A chave aparece só agora: guarde no cofre (gestaosolar-ia-origem-bot-filtro). O GS guarda só "
                     "o hash."}


@router.post("/consumidores/{consumidor_id}/revogar")
def revogar_consumidor(consumidor_id: int, corpo: MotivoIn, request: Request, usuario: User = Depends(EXIGE_GERIR),
                       db: Session = Depends(get_db)):
    c = db.get(IaConsumidor, consumidor_id)
    if c is None:
        raise HTTPException(404, "Consumidor não encontrado.")
    _gravar(db, lambda: svc.revogar_consumidor(db, c, usuario, corpo.motivo, request))
    return {"id": c.id, "revogado": True}


@router.get("/auditoria/conferir")
def conferir(usuario: User = Depends(EXIGE_IA), db: Session = Depends(get_db)):
    return svc.conferir(db)
