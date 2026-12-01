"""O bot procura na caixa pessoal do WhatsApp de QUEM fala com ele, para ajudá-la (01/12/2026).

Só a caixa da própria pessoa (`ctx.user.id`, a conta casada com o número que escreveu): o gateway não devolve a de
outra. A resposta do turno que usa esta ferramenta fica fora do Log do bot e da cópia do gateway (`assistente`:
`RESPOSTA_OMITIDA`), e a automação não a recebe. A IA lê na hora da pergunta; nada é guardado aqui.
"""
from __future__ import annotations

import unicodedata
from typing import Any

from app.clients import whatsapp as gateway
from app.services.assistente_geracao import Recusa

#: ponytail: varre as 30 conversas mais recentes, 200 mensagens cada; uma busca no gateway se a caixa crescer
CONVERSAS, POR_CONVERSA, ACHADOS = 30, 200, 40

FERRAMENTA = {"type": "function", "function": {
    "name": "minha_caixa",
    "description": (
        "Procura nas conversas do WhatsApp PESSOAL desta pessoa (o número dela conectado em Meu WhatsApp; só a caixa "
        "dela, que só ela lê). 'O que o fornecedor da Huawei me disse sobre o inversor?', 'acha a mensagem do "
        "Fulano com o protocolo', 'quais conversas eu tive hoje?'. Sem `procurar`, lista as conversas recentes."),
    "parameters": {"type": "object", "properties": {
        "procurar": {"type": "string", "description": "palavras a achar no texto das mensagens"},
        "contato": {"type": "string", "description": "parte do nome ou do número do contato"},
    }}}}


def _n(t: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")


def _curta(m: dict) -> dict:
    return {k: m.get(k) for k in ("id", "direcao", "texto", "tipo", "ocorrida_em", "nome_perfil", "telefone") if m.get(k)}


async def minha_caixa(ctx, a: dict) -> dict:
    if getattr(ctx, "automacao", False):
        raise Recusa("A caixa pessoal não é lida por automação: só quando a própria pessoa pergunta.")
    try:
        conversas = await gateway.caixa_conversas(ctx.user.id)
    except gateway.GatewayIndisponivel as exc:
        raise Recusa(f"Não consegui abrir a sua caixa agora: {exc}") from exc
    if not conversas:
        return {"nota": "Nenhuma conversa: a pessoa não tem número pessoal conectado (oem-gs › Meu WhatsApp) ou ele "
                        "ainda não recebeu mensagem."}
    contato = _n(a.get("contato"))
    if contato:
        conversas = [c for c in conversas
                     if contato in _n((c.get("ultima") or {}).get("nome_perfil")) or contato in _n(c.get("telefone"))]
    palavras = _n(a.get("procurar")).split()
    if not palavras:
        return {"conversas": [{"contato": (c.get("ultima") or {}).get("nome_perfil"), "telefone": c.get("telefone"),
                               "ultima": _curta(c.get("ultima") or {})} for c in conversas[:CONVERSAS]]}
    achados: list[dict] = []
    for c in conversas[:CONVERSAS]:
        msgs = await gateway.caixa_mensagens(ctx.user.id, c["phone_number_id"], c["wa_id"], limite=POR_CONVERSA)
        nome = (c.get("ultima") or {}).get("nome_perfil")
        for m in msgs:
            if all(p in _n(m.get("texto")) for p in palavras):
                achados.append({**_curta(m), "contato": nome or c.get("telefone")})
    achados.sort(key=lambda m: m.get("ocorrida_em") or "", reverse=True)
    return {"achados": achados[:ACHADOS], "procurou_em": f"{min(len(conversas), CONVERSAS)} conversa(s)"}


FERRAMENTAS = {"minha_caixa": (minha_caixa, FERRAMENTA)}
