"""A Origem da IA: a escolha de qual ponte Claude atende os sistemas, a saúde de cada ponte e o fallback.

O GS é dono da ESCOLHA, não do tráfego: o `bot-filtro` (consumidor) lê `GET /api/v1/interno/ia/origem` e encaminha
`/llm/*` para o endereço ativo com a chave DAQUELA ponte, que só ele tem (cofre). Aqui não mora token Claude nem chave
de ponte; da chave do consumidor só o sha256 e o prefixo de 8.

* A versão é o id da escolha (só de acréscimo). `versao_anterior` única: duas trocas sobre a mesma versão não gravam as
  duas.
* Permissão explícita (`ia.trocar`, `ia.gerir`): o administrador NÃO a tem por perfil. Ver a tela é a área `ia`.
* Ponte fora do ar fica vermelha e NUNCA troca sozinha com o fallback desligado (o padrão). Ligado, só troca para a
  reserva VERDE, com a ativa vermelha há `vermelho_por_s` e nenhuma troca automática em `trava_min`. A volta é sempre de
  pessoa.
* Toda troca avisa pelo Telegram do GS (o adaptador da Central) quem está em `avisar_user_ids`; sem canal, a auditoria
  diz "sem canal" e a troca fica.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import Request
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.ia_origem import (IaAuditoria, IaConfig, IaConsumidor, IaEscolha, IaPerfil, IaPermissao, IaSaude,
                                  IaSaudeEvento)
from app.models.user import User

log = logging.getLogger(__name__)

PERMISSOES = {"ia.trocar": "Origem da IA › trocar", "ia.gerir": "Origem da IA › gerir (perfis, consumidores, fallback)"}
ERROS_DA_SONDA = ("sem_resposta", "http_401", "http_4xx", "http_5xx", "sem_chave", "resposta_invalida")
ACOES = {"criou_perfil", "editou_perfil", "arquivou_perfil", "trocou", "config", "criou_consumidor",
         "revogou_consumidor", "concedeu", "tirou", "avisou", "aviso_falhou", "fallback_recusado"}
ACOES_DE_PERFIL = ("criou_perfil", "editou_perfil", "arquivou_perfil")
INICIO = "0" * 64
FUSO = ZoneInfo("America/Sao_Paulo")
CHAVE_INVALIDA = "Consumidor ou chave inválidos."
SEM_ESCOLHA = "Nenhuma origem escolhida ainda."


class Recusa(Exception):
    """Pedido recusado com uma frase para a tela. `status` é o HTTP."""

    def __init__(self, status: int, frase: str):
        super().__init__(frase)
        self.status = status
        self.frase = frase


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _z(dt: datetime | None) -> str | None:
    dt = _utc(dt)
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def hora(dt: datetime | None) -> str:
    """HH:MM em Brasília (ou "—")."""
    dt = _utc(dt)
    return dt.astimezone(FUSO).strftime("%H:%M") if dt else "—"


def data_hora(dt: datetime | None) -> str:
    dt = _utc(dt)
    return dt.astimezone(FUSO).strftime("%d/%m %H:%M:%S") if dt else "—"


# ── permissões ──────────────────────────────────────────────────────────────


def pode(db: Session, usuario: User, chave: str) -> bool:
    if chave not in PERMISSOES:
        raise ValueError(f"Permissão desconhecida da Origem da IA: {chave!r}")
    return db.scalar(select(IaPermissao.id).where(IaPermissao.user_id == usuario.id,
                                                  IaPermissao.chave == chave)) is not None


def definir_permissao(db: Session, alvo: User, chave: str, concedida: bool, por: User | None,
                      onde: str = "adm-gs › Origem da IA") -> bool:
    """Concede ou tira. Devolve se mudou. Faz commit e grava no Registro de acessos."""
    from app.services import acessos

    tinha = pode(db, alvo, chave)
    if tinha == concedida:
        return False
    if concedida:
        db.add(IaPermissao(user_id=alvo.id, chave=chave, concedido_por_id=por.id if por else None))
    else:
        db.execute(delete(IaPermissao).where(IaPermissao.user_id == alvo.id, IaPermissao.chave == chave))
    registrar(db, "concedeu" if concedida else "tirou", por=por, alvo=f"user:{alvo.id}",
              diferencas={chave: [tinha, concedida]})
    db.commit()
    acessos.mudou(db, alvo, por, [f"{PERMISSOES[chave]}: {'concedida' if concedida else 'tirada'}"], onde)
    return True


# ── auditoria encadeada (o desenho da Central, sem empresa) ─────────────────


def _campos(a: IaAuditoria) -> dict:
    return {"em": _utc(a.em).isoformat(), "acao": a.acao, "por_id": a.por_id, "por_nome": a.por_nome, "alvo": a.alvo,
            "motivo": a.motivo or "", "diferencas": a.diferencas, "ip": a.ip, "aparelho": a.aparelho}


def _calcular(anterior: str, a: IaAuditoria) -> str:
    canonica = json.dumps(_campos(a), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256((anterior + canonica).encode()).hexdigest()


def registrar(db: Session, acao: str, *, por: User | None, alvo: str | None = None, motivo: str = "",
              diferencas: dict | None = None, request: Request | None = None) -> IaAuditoria:
    """Acrescenta UMA linha na transação de quem chama (savepoint: a corrida pela ponta só refaz esta). Sem commit."""
    if acao not in ACOES:
        raise ValueError(f"ação de auditoria desconhecida: {acao}")
    from app.services.acessos import _ip

    ip = _ip(request) if request is not None else None
    aparelho = ((request.headers.get("user-agent") or "")[:300] or None) if request is not None else None
    for _ in range(5):
        a = IaAuditoria(em=datetime.now(UTC), acao=acao, por_id=por.id if por else None,
                        por_nome=por.nome if por else "o sistema", alvo=alvo, motivo=motivo or "",
                        diferencas=diferencas, ip=ip, aparelho=aparelho)
        anterior = db.scalar(select(IaAuditoria.hash).order_by(IaAuditoria.id.desc()).limit(1)) or INICIO
        a.hash_anterior = anterior
        a.hash = _calcular(anterior, a)
        try:
            with db.begin_nested():
                db.add(a)
            return a
        except IntegrityError:
            continue
    raise RuntimeError("a auditoria da Origem da IA não conseguiu a ponta da cadeia em 5 tentativas")


def conferir(db: Session) -> dict:
    anterior, n = INICIO, 0
    for a in db.scalars(select(IaAuditoria).order_by(IaAuditoria.id)):
        n += 1
        if a.hash_anterior != anterior:
            return {"integra": False, "linhas": n, "quebra_id": a.id,
                    "motivo": f"a linha {a.id} não aponta a anterior (a cadeia foi cortada ou uma linha sumiu)"}
        if _calcular(anterior, a) != a.hash:
            return {"integra": False, "linhas": n, "quebra_id": a.id,
                    "motivo": f"a linha {a.id} foi alterada depois de gravada (o conteúdo não bate com o hash)"}
        anterior = a.hash
    return {"integra": True, "linhas": n, "quebra_id": None, "motivo": None}


# ── config ──────────────────────────────────────────────────────────────────


def config_vigente(db: Session, travar: bool = False) -> IaConfig:
    """A última linha. Sem linha (banco de teste), os padrões, sem gravar: fallback DESLIGADO."""
    q = select(IaConfig).order_by(IaConfig.id.desc()).limit(1)
    if travar:
        q = q.with_for_update()
    c = db.scalar(q)
    if c is None:
        return IaConfig(id=0, fallback_ligado=False, perfil_reserva_id=None, vermelho_por_s=90, trava_min=60,
                        cache_s=15, noticia_max_s=45, avisar_user_ids=[])
    return c


CAMPOS_DA_CONFIG = ("fallback_ligado", "perfil_reserva_id", "vermelho_por_s", "trava_min", "cache_s", "noticia_max_s",
                    "avisar_user_ids")


def gravar_config(db: Session, por: User | None, novos: dict, request: Request | None = None) -> IaConfig:
    """Uma linha nova com a config inteira (o que não veio fica como estava). Sem commit."""
    atual = config_vigente(db)
    valores = {k: getattr(atual, k) for k in CAMPOS_DA_CONFIG}
    valores["avisar_user_ids"] = list(valores["avisar_user_ids"] or [])
    for k, v in novos.items():
        if k in CAMPOS_DA_CONFIG and v is not None:
            valores[k] = v
    if "perfil_reserva_id" in novos and novos["perfil_reserva_id"] is None:
        valores["perfil_reserva_id"] = None
    if valores["perfil_reserva_id"] is not None:
        p = db.get(IaPerfil, valores["perfil_reserva_id"])
        if p is None or p.arquivado_em is not None:
            raise Recusa(400, "A reserva tem de ser um perfil não arquivado.")
    for k, minimo in (("vermelho_por_s", 30), ("trava_min", 5), ("cache_s", 5), ("noticia_max_s", 15)):
        if int(valores[k]) < minimo:
            raise Recusa(400, f"{k} não pode ser menor que {minimo}.")
    for uid in valores["avisar_user_ids"]:
        if db.get(User, uid) is None:
            raise Recusa(400, "Conta de aviso desconhecida.")
    diferencas = {k: [getattr(atual, k), valores[k]] for k in CAMPOS_DA_CONFIG if getattr(atual, k) != valores[k]}
    nova = IaConfig(em=datetime.now(UTC), por_id=por.id if por else None, **valores)
    db.add(nova)
    db.flush()
    registrar(db, "config", por=por, alvo=f"config:{nova.id}", diferencas=diferencas or None, request=request)
    return nova


# ── perfis ──────────────────────────────────────────────────────────────────


def validar_endereco(endereco: str) -> str:
    """Só `http(s)://host[:porta][/caminho]`, sem usuário/senha, query nem fragmento. A frase não ecoa o valor."""
    e = (endereco or "").strip().rstrip("/")
    try:
        p = urlsplit(e)
        porta_ok = p.port is None or 0 < p.port < 65536
    except ValueError:
        raise Recusa(400, "Endereço inválido: use http(s)://host:porta.") from None
    if p.scheme not in ("http", "https") or not p.hostname or not porta_ok:
        raise Recusa(400, "Endereço inválido: use http(s)://host:porta.")
    if p.username or p.password or "@" in p.netloc:
        raise Recusa(400, "O endereço não pode levar usuário ou senha.")
    if p.query or p.fragment:
        raise Recusa(400, "O endereço não pode levar ? nem #.")
    return e


def criar_perfil(db: Session, nome: str, endereco: str, descricao: str | None, por: User | None,
                 request: Request | None = None) -> IaPerfil:
    nome = (nome or "").strip()
    if not nome or len(nome) > 60:
        raise Recusa(400, "Dê um nome ao perfil (até 60 letras).")
    endereco = validar_endereco(endereco)
    if db.scalar(select(IaPerfil.id).where(func.lower(IaPerfil.nome) == nome.lower())):
        raise Recusa(409, "Já existe um perfil com esse nome.")
    p = IaPerfil(nome=nome, endereco=endereco, descricao=(descricao or "").strip() or None,
                 criado_por_id=por.id if por else None, criado_em=datetime.now(UTC))
    db.add(p)
    db.flush()
    registrar(db, "criou_perfil", por=por, alvo=f"perfil:{p.id}",
              diferencas={"nome": [None, nome], "endereco": [None, endereco]}, request=request)
    return p


def editar_perfil(db: Session, p: IaPerfil, *, nome: str | None, endereco: str | None, descricao: str | None,
                  motivo: str, por: User | None, request: Request | None = None) -> IaPerfil:
    diferencas = {}
    if nome is not None and nome.strip() != p.nome:
        nome = nome.strip()
        if not nome or len(nome) > 60:
            raise Recusa(400, "Dê um nome ao perfil (até 60 letras).")
        if db.scalar(select(IaPerfil.id).where(func.lower(IaPerfil.nome) == nome.lower(), IaPerfil.id != p.id)):
            raise Recusa(409, "Já existe um perfil com esse nome.")
        diferencas["nome"] = [p.nome, nome]
        p.nome = nome
    if endereco is not None:
        endereco = validar_endereco(endereco)
        if endereco != p.endereco:
            diferencas["endereco"] = [p.endereco, endereco]
            p.endereco = endereco
            db.execute(delete(IaSaude).where(IaSaude.perfil_id == p.id))   # a saúde era do endereço antigo
    if descricao is not None and (descricao.strip() or None) != p.descricao:
        diferencas["descricao"] = [p.descricao, descricao.strip() or None]
        p.descricao = descricao.strip() or None
    if diferencas:
        registrar(db, "editou_perfil", por=por, alvo=f"perfil:{p.id}", motivo=motivo, diferencas=diferencas,
                  request=request)
    return p


def arquivar_perfil(db: Session, p: IaPerfil, motivo: str, por: User | None, request: Request | None = None) -> None:
    ativa = escolha_ativa(db)
    if ativa is not None and ativa.para_perfil_id == p.id:
        raise Recusa(409, "O perfil ativo não se arquiva: troque a origem antes.")
    if config_vigente(db).perfil_reserva_id == p.id:
        raise Recusa(409, "Este perfil é a reserva do fallback: troque a reserva antes.")
    if p.arquivado_em is None:
        p.arquivado_em = datetime.now(UTC)
        registrar(db, "arquivou_perfil", por=por, alvo=f"perfil:{p.id}", motivo=motivo, request=request)


def perfis_vivos(db: Session) -> list[IaPerfil]:
    return list(db.scalars(select(IaPerfil).where(IaPerfil.arquivado_em.is_(None)).order_by(IaPerfil.id)))


def versao_dos_perfis(db: Session) -> int:
    return db.scalar(select(func.max(IaAuditoria.id)).where(IaAuditoria.acao.in_(ACOES_DE_PERFIL))) or 0


# ── a escolha ───────────────────────────────────────────────────────────────


def escolha_ativa(db: Session) -> IaEscolha | None:
    return db.scalar(select(IaEscolha).order_by(IaEscolha.id.desc()).limit(1))


def versao_atual(db: Session) -> int:
    e = escolha_ativa(db)
    return e.id if e else 0


def trocar(db: Session, para: IaPerfil, *, por: User | None, origem: str, motivo: str | None,
           versao_vista: int | None, request: Request | None = None) -> IaEscolha:
    """Grava a escolha nova (sem commit). `versao_vista` diferente da ativa = 409; a única de `versao_anterior` fecha
    a corrida de duas trocas ao mesmo tempo."""
    from app.services.acessos import _ip

    if para.arquivado_em is not None:
        raise Recusa(400, "Este perfil está arquivado.")
    ativa = escolha_ativa(db)
    atual = ativa.id if ativa else 0
    if versao_vista is not None and versao_vista != atual:
        raise Recusa(409, "A origem mudou enquanto você olhava: recarregue e confira antes de trocar.")
    if ativa is not None and ativa.para_perfil_id == para.id:
        raise Recusa(409, f"A IA já gasta a conta de {para.nome}.")
    e = IaEscolha(em=datetime.now(UTC), versao_anterior=atual, de_perfil_id=ativa.para_perfil_id if ativa else None,
                  para_perfil_id=para.id, por_id=por.id if por else None,
                  por_nome=por.nome if por else {"fallback": "sistema (fallback automático)",
                                                 "script": "script ia_conceder.py"}.get(origem, "sistema"),
                  origem=origem,
                  motivo=(motivo or "").strip() or None, ip=_ip(request) if request is not None else None)
    try:
        with db.begin_nested():
            db.add(e)
    except IntegrityError:
        raise Recusa(409, "A origem mudou enquanto você olhava: recarregue e confira antes de trocar.") from None
    de = db.get(IaPerfil, e.de_perfil_id) if e.de_perfil_id else None
    registrar(db, "trocou", por=por, alvo=f"escolha:{e.id}", motivo=e.motivo or "",
              diferencas={"perfil": [de.nome if de else None, para.nome], "versao": [atual, e.id],
                          "origem": origem}, request=request)
    return e


def texto_da_troca(db: Session, e: IaEscolha, extra: str | None = None) -> str:
    para = db.get(IaPerfil, e.para_perfil_id)
    de = db.get(IaPerfil, e.de_perfil_id) if e.de_perfil_id else None
    antes = f" (antes: {de.nome})" if de else ""
    if e.origem == "fallback":
        return (f"IA dos sistemas trocada AUTOMATICAMENTE: a partir de {hora(e.em)} gasta a conta de {para.nome}"
                f"{antes}. {extra or e.motivo or ''}").strip()
    linhas = [f"IA dos sistemas: a partir de {hora(e.em)} gasta a conta de {para.nome}{antes}.", f"Por: {e.por_nome}."]
    if e.motivo:
        linhas.append(f"Motivo: {e.motivo}")
    return "\n".join(linhas)


async def avisar(db: Session, texto: str, alvo: str) -> list[dict]:
    """Manda `texto` pelo Telegram do GS a cada conta de `avisar_user_ids`. Nunca levanta: o que não saiu vira linha
    `aviso_falhou` ("sem canal: …"). Faz commit."""
    from app.services.central import canais

    resultados: list[dict] = []
    try:
        ids = list(config_vigente(db).avisar_user_ids or [])
        if not ids:
            registrar(db, "aviso_falhou", por=None, alvo=alvo,
                      motivo="sem canal: ninguém na lista de avisados da Origem da IA")
            resultados.append({"para": None, "resultado": "sem canal",
                               "detalhe": "ninguém na lista de avisados da Origem da IA"})
        tg = canais.ADAPTADORES["telegram"]
        for uid in ids:
            user = db.get(User, uid)
            if user is None:
                continue
            motivo = None
            if canais.habilitado(db, "telegram") is None:
                motivo = "o Telegram está desligado na Central"
            else:
                destino, motivo = tg.destino(db, user, None, datetime.now(UTC))
            if motivo:
                registrar(db, "aviso_falhou", por=None, alvo=alvo, motivo=f"sem canal: {user.nome}: {motivo}")
                resultados.append({"para": user.nome, "resultado": "sem canal", "detalhe": motivo})
                continue
            saida = await tg.enviar(db, SimpleNamespace(texto=texto), user, None, "telegram", alvo)
            if saida.resultado == "aceita":
                registrar(db, "avisou", por=None, alvo=alvo, motivo=f"Telegram de {user.nome}")
                resultados.append({"para": user.nome, "resultado": "enviado", "detalhe": None})
            else:
                registrar(db, "aviso_falhou", por=None, alvo=alvo, motivo=f"{user.nome}: {saida.erro}")
                resultados.append({"para": user.nome, "resultado": "falhou", "detalhe": saida.erro})
        db.commit()
    except Exception as exc:                                # o aviso nunca desfaz a troca
        db.rollback()
        log.warning("Origem da IA: aviso não saiu (%s)", type(exc).__name__)
        resultados.append({"para": None, "resultado": "falhou", "detalhe": "erro interno ao avisar"})
    return resultados


# ── consumidores ────────────────────────────────────────────────────────────


def _hash_da_chave(chave: str) -> str:
    return hashlib.sha256(chave.encode()).hexdigest()


def criar_consumidor(db: Session, nome: str, por: User | None, request: Request | None = None
                     ) -> tuple[IaConsumidor, str]:
    """Devolve o consumidor e a chave EM CLARO, que só existe nesta resposta. Sem commit."""
    nome = (nome or "").strip()
    if not nome or len(nome) > 60:
        raise Recusa(400, "Dê um nome ao consumidor (até 60 letras).")
    if db.scalar(select(IaConsumidor.id).where(IaConsumidor.nome == nome)):
        raise Recusa(409, "Já existe um consumidor com esse nome.")
    chave = "gsia_" + secrets.token_urlsafe(32)
    c = IaConsumidor(nome=nome, chave_hash=_hash_da_chave(chave), prefixo=chave[:8],
                     criado_por_id=por.id if por else None, criado_em=datetime.now(UTC))
    db.add(c)
    db.flush()
    registrar(db, "criou_consumidor", por=por, alvo=f"consumidor:{c.id}", diferencas={"nome": [None, nome],
              "prefixo": [None, c.prefixo]}, request=request)
    return c, chave


def revogar_consumidor(db: Session, c: IaConsumidor, por: User | None, motivo: str = "",
                       request: Request | None = None) -> None:
    if c.revogado_em is None:
        c.revogado_em = datetime.now(UTC)
        c.revogado_por_id = por.id if por else None
        registrar(db, "revogou_consumidor", por=por, alvo=f"consumidor:{c.id}", motivo=motivo, request=request)


def autenticar(db: Session, nome: str | None, chave: str | None) -> IaConsumidor | None:
    if not nome or not chave:
        return None
    c = db.scalar(select(IaConsumidor).where(IaConsumidor.nome == nome))
    h = _hash_da_chave(chave)
    if c is None:
        hmac.compare_digest(h, h)                         # o mesmo trabalho com e sem consumidor
        return None
    if not hmac.compare_digest(c.chave_hash, h) or c.revogado_em is not None:
        return None
    return c


# ── saúde e fallback ────────────────────────────────────────────────────────


@dataclass
class Sonda:
    perfil: str
    endereco: str
    ok: bool
    http: int | None = None
    ms: int | None = None
    erro: str | None = None


def receber_noticia(db: Session, consumidor: IaConsumidor, sondas: list[Sonda], versao_aplicada: int | None,
                    agora: datetime | None = None) -> tuple[int, int, list[tuple[str, str]]]:
    """Atualiza a saúde, grava o evento quando o estado muda, roda o fallback. Faz commit. Devolve
    `(versao_atual, ignoradas, avisos)`; `avisos` = [(texto, alvo)] a mandar DEPOIS do commit."""
    agora = agora or datetime.now(UTC)
    cfg = config_vigente(db, travar=True)              # notícias simultâneas: uma decide de cada vez (Postgres)
    consumidor.ultima_noticia_em = agora
    if versao_aplicada is not None and versao_aplicada != consumidor.versao_aplicada:
        consumidor.versao_aplicada = versao_aplicada
        consumidor.versao_aplicada_em = agora
    por_nome = {p.nome: p for p in perfis_vivos(db)}
    ignoradas = 0
    for s in sondas:
        p = por_nome.get(s.perfil)
        if p is None or p.endereco.rstrip("/") != (s.endereco or "").rstrip("/"):
            ignoradas += 1                                  # perfil desconhecido ou endereço antigo: não é deste
            continue
        estado = "verde" if s.ok else "vermelho"
        atual = db.get(IaSaude, p.id)
        if atual is None:
            atual = IaSaude(perfil_id=p.id, estado=estado, desde=agora, ultima_sonda_em=agora)
            db.add(atual)
            db.add(IaSaudeEvento(em=agora, perfil_id=p.id, de_estado=None, para_estado=estado,
                                 erro=None if s.ok else s.erro, consumidor_id=consumidor.id))
        elif atual.estado != estado:
            db.add(IaSaudeEvento(em=agora, perfil_id=p.id, de_estado=atual.estado, para_estado=estado,
                                 erro=None if s.ok else s.erro, consumidor_id=consumidor.id))
            atual.estado, atual.desde = estado, agora
        atual.ultima_sonda_em = agora
        atual.http, atual.ms = s.http, s.ms
        if s.ok:
            atual.ultimo_ok_em, atual.ultimo_erro = agora, None
        else:
            atual.ultimo_erro = s.erro or "sem_resposta"
    db.flush()
    avisos = _fallback(db, cfg, agora)
    db.commit()
    return versao_atual(db), ignoradas, avisos


def _fresca(s: IaSaude | None, cfg: IaConfig, agora: datetime) -> bool:
    return s is not None and _utc(s.ultima_sonda_em) >= agora - timedelta(seconds=cfg.noticia_max_s)


def _fallback(db: Session, cfg: IaConfig, agora: datetime) -> list[tuple[str, str]]:
    ativa = escolha_ativa(db)
    if ativa is None:
        return []
    s = db.get(IaSaude, ativa.para_perfil_id)
    if s is None or s.estado != "vermelho" or not _fresca(s, cfg, agora):
        return []
    vermelha_ha = int((agora - _utc(s.desde)).total_seconds())
    if vermelha_ha < cfg.vermelho_por_s:
        return []
    ponte = db.get(IaPerfil, ativa.para_perfil_id)
    porque = f"a ponte de {ponte.nome} não responde há {vermelha_ha} s ({s.ultimo_erro or 'sem_resposta'})"
    recusa = None
    if not cfg.fallback_ligado:
        recusa = "o fallback está desligado: nada foi trocado"
    else:
        reserva = db.get(IaPerfil, cfg.perfil_reserva_id) if cfg.perfil_reserva_id else None
        rs = db.get(IaSaude, reserva.id) if reserva else None
        ultima_auto = db.scalar(select(IaEscolha.em).where(IaEscolha.origem == "fallback")
                                .order_by(IaEscolha.id.desc()).limit(1))
        if reserva is None or reserva.arquivado_em is not None or reserva.id == ponte.id:
            recusa = "o fallback está ligado, mas não há reserva válida: nada foi trocado"
        elif rs is None or rs.estado != "verde" or not _fresca(rs, cfg, agora):
            recusa = f"a reserva {reserva.nome} também não está verde (as duas pontes estão fora): nada foi trocado"
        elif ultima_auto is not None and _utc(ultima_auto) > agora - timedelta(minutes=cfg.trava_min):
            recusa = f"já houve troca automática há menos de {cfg.trava_min} min: nada foi trocado"
        else:
            e = trocar(db, reserva, por=None, origem="fallback",
                       motivo=f"{porque[0].upper()}{porque[1:]}; reserva {reserva.nome} verde.", versao_vista=None)
            s.avisado_desde = s.desde
            return [(texto_da_troca(db, e), f"escolha:{e.id}")]
    if _utc(s.avisado_desde) == _utc(s.desde):
        return []                                           # este episódio já foi avisado
    s.avisado_desde = s.desde
    registrar(db, "fallback_recusado", por=None, alvo=f"perfil:{ponte.id}", motivo=f"{porque}; {recusa}")
    return [(f"IA dos sistemas: {porque}. {recusa[0].upper()}{recusa[1:]}.", f"perfil:{ponte.id}")]


def cor(s: IaSaude | None, cfg: IaConfig, agora: datetime) -> tuple[str, str]:
    """(estado, frase) para a tela: verde e vermelho só com notícia fresca; sem ela, cinza."""
    if s is None:
        return "cinza", "sem notícia do bot-filtro sobre esta ponte"
    if not _fresca(s, cfg, agora):
        return "cinza", f"sem notícia do bot-filtro desde {data_hora(s.ultima_sonda_em)}"
    if s.estado == "verde":
        ha = int((agora - _utc(s.ultima_sonda_em)).total_seconds())
        ms = f" ({s.ms} ms)" if s.ms is not None else ""
        return "verde", f"respondeu há {ha} s{ms}"
    return "vermelho", f"sem resposta desde {data_hora(s.desde)} ({s.ultimo_erro or 'sem_resposta'})"
