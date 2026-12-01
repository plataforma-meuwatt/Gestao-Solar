"""A caixa pessoal do WhatsApp: o número de cada pessoa é só dela (regra do dono, 01/12/2026).

O conteúdo mora cifrado no gateway (`whatsapp/gateway/services/caixa.py`), com a chave da pessoa. Aqui moram as duas
formas de ela tornar público algo da caixa, no help-desk do meuPlano: PUBLICAR mensagens escolhidas num assunto, ou
LIGAR a conversa a um assunto (tudo até agora e o que chegar enquanto estiver ligada; desligar para o envio e o que
já foi fica). Gestor, admin da empresa e admin da plataforma não leem por rota nenhuma: toda função recebe a PESSOA
que está lendo, tirada da sessão dela, e o gateway só devolve a caixa desse id.

O empurrão ao meuPlano: `POST {MEUPLANO_API_URL}/api/v1/interno/gs/helpdesk/mensagens` com a chave do meuPlano
(`X-Chave-Interna`) e `{assunto_id, gs_user_id, mensagem}`; idempotente lá pelo `wamid`. 404 = o assunto sumiu: a
ligação se desfaz aqui.
"""
from __future__ import annotations

import base64
import logging
from collections import defaultdict

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clients import whatsapp as gateway
from app.core.config import get_settings
from app.models.caixa_pessoal import LigacaoDaCaixa

log = logging.getLogger("gs.caixa")
CAMINHO_DO_MEUPLANO = "/api/v1/interno/gs/helpdesk/mensagens"
#: o arquivo vai junto no empurrão (lá não há pessoa na tela para pedir a mídia); acima disto, só a legenda
TETO_DO_ARQUIVO = 16 * 1024 * 1024


async def _com_arquivo(dona: int, mensagem: dict) -> dict:
    if not mensagem.get("midia"):
        return mensagem
    try:
        conteudo, _tipo = await gateway.caixa_midia(dona, mensagem["id"])
    except gateway.GatewayIndisponivel as exc:
        if exc.status in (404, 502):          # sem arquivo na Meta (local, contato, número desligado): vai sem
            return mensagem
        raise
    if len(conteudo) > TETO_DO_ARQUIVO:
        return mensagem
    return {**mensagem, "midia": {**mensagem["midia"], "conteudo_b64": base64.b64encode(conteudo).decode()}}


def ligacoes(db: Session, gs_user_id: int) -> dict[tuple[str, str], str]:
    return {(l.phone_number_id, l.wa_id): l.assunto_id
            for l in db.scalars(select(LigacaoDaCaixa).where(LigacaoDaCaixa.gs_user_id == gs_user_id))}


async def ligar(db: Session, gs_user_id: int, phone_number_id: str, wa_id: str, assunto_id: str) -> list[dict]:
    """Liga a conversa ao assunto e devolve tudo o que ela tem até agora. Conversa que não é dela = `[]` e nada
    ligado (a mesma resposta de "não existe")."""
    tudo = await gateway.caixa_mensagens(gs_user_id, phone_number_id, wa_id, tudo=True)
    if not tudo:
        return []
    linha = db.scalar(select(LigacaoDaCaixa).where(
        LigacaoDaCaixa.gs_user_id == gs_user_id, LigacaoDaCaixa.phone_number_id == phone_number_id,
        LigacaoDaCaixa.wa_id == wa_id))
    if linha is None:
        db.add(LigacaoDaCaixa(gs_user_id=gs_user_id, phone_number_id=phone_number_id, wa_id=wa_id,
                              assunto_id=assunto_id))
    else:
        linha.assunto_id = assunto_id
    db.commit()
    return tudo


def desligar(db: Session, gs_user_id: int, phone_number_id: str, wa_id: str) -> bool:
    r = db.execute(delete(LigacaoDaCaixa).where(
        LigacaoDaCaixa.gs_user_id == gs_user_id, LigacaoDaCaixa.phone_number_id == phone_number_id,
        LigacaoDaCaixa.wa_id == wa_id))
    db.commit()
    return bool(r.rowcount)


async def _empurrar(cliente: httpx.AsyncClient, assunto_id: str, gs_user_id: int, mensagem: dict) -> int:
    s = get_settings()
    r = await cliente.post(s.meuplano_api_url.rstrip("/") + CAMINHO_DO_MEUPLANO,
                           json={"assunto_id": assunto_id, "gs_user_id": gs_user_id, "mensagem": mensagem},
                           headers={"X-Chave-Interna": s.meuplano_chave_interna})
    return r.status_code


async def tratar_avisos(db: Session, avisos: list[dict]) -> list[int]:
    """O gateway avisa que entrou mensagem na caixa de alguém (só ids). A da conversa ligada vai ao assunto; a outra
    não sai daqui. Devolve os ids tratados (o gateway marca e não manda de novo); o que falhou volta na varredura."""
    tratadas: list[int] = []
    por_dona: dict[int, list[dict]] = defaultdict(list)
    for a in avisos:
        por_dona[int(a["gs_user_id"])].append(a)
    async with httpx.AsyncClient(timeout=20) as cliente:
        for dona, lista in por_dona.items():
            ligadas = ligacoes(db, dona)
            a_mandar = [a for a in lista if (a["phone_number_id"], a["wa_id"]) in ligadas]
            tratadas += [a["id"] for a in lista if a not in a_mandar]
            if not a_mandar:
                continue
            if not get_settings().meuplano_chave_interna:
                log.warning("caixa: conversa ligada sem MEUPLANO_CHAVE_INTERNA; fica para depois")
                continue
            try:
                abertas = {m["id"]: m for m in await gateway.caixa_ler(dona, [a["id"] for a in a_mandar])}
            except gateway.GatewayIndisponivel as exc:
                log.warning("caixa: não deu para ler a caixa de %s: %s", dona, exc)
                continue
            for a in a_mandar:
                assunto = ligadas[(a["phone_number_id"], a["wa_id"])]
                try:
                    st = await _empurrar(cliente, assunto, dona, await _com_arquivo(dona, abertas[a["id"]]))
                except (httpx.HTTPError, KeyError, gateway.GatewayIndisponivel) as exc:
                    log.warning("caixa: empurrar %s ao meuPlano falhou: %s", a["id"], exc)
                    continue
                if st == 404:
                    desligar(db, dona, a["phone_number_id"], a["wa_id"])   # o assunto sumiu lá
                    tratadas.append(a["id"])
                elif st < 300:
                    tratadas.append(a["id"])
                else:
                    log.warning("caixa: o meuPlano respondeu %s à mensagem %s", st, a["id"])
    return tratadas
