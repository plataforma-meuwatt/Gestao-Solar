"""O gestor avisa o cliente pelo bot que a equipe chegou à usina, ou que terminou (o dono, 05/12/2026: "manutenção
iniciada … para falar pro cliente que tem equipe na usina", pelo bot e automático).

Os mesmos modelos da Meta do motor (`gs_manutencao_iniciada`, `gs_manutencao_concluida`) e a mesma chave por usina
por dia (`motor.chave_da_chegada`): o aviso do bot e o do play no app não chegam duas vezes, e quem recebeu a chegada
recebe o fim quando a OS fecha. Vai a quem tem a usina (conta do cliente ou contato) e está apto (celular e o aceite
do WhatsApp, `notificacoes.motivo_de_nao_receber`), com o Sim do gestor.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from app.core.datas import hoje as hoje_na_usina
from app.services import assistente_helper as helper
from app.services import motor
from app.services import notificacoes as catalogo
from app.services.assistente_geracao import Recusa, _norm, escolher_usina, usinas_do_bot

PRAZO_S = 600
MOMENTOS = {"chegada": "os_iniciada", "conclusao": "os_finalizada"}

FERRAMENTA = {"type": "function", "function": {
    "name": "avisar_cliente",
    "description": "Avisa o dono da usina no WhatsApp que a equipe chegou ou terminou o serviço (pede o Sim).",
    "parameters": {"type": "object", "required": ["usina", "momento", "servico"], "properties": {
        "usina": {"type": "string"},
        "momento": {"type": "string", "enum": list(MOMENTOS)},
        "servico": {"type": "string"},
        "hora": {"type": "string", "description": "HH:MM"},
        "cliente": {"type": "string"}}}}}


def _quem(db, link_id: int, nome: str | None) -> tuple[list[catalogo.Destino], list[str]]:
    """Quem tem a usina e pode receber; e, para o gestor, quem ficou de fora e por quê."""
    from app.models.contato import ContatoUsina
    from app.models.user import Perfil, User, UserPlantAccess

    clientes = db.scalars(select(User).join(UserPlantAccess, UserPlantAccess.user_id == User.id).where(
        UserPlantAccess.plant_link_id == link_id, User.perfil == Perfil.CLIENTE)).all()
    contatos = db.scalars(select(ContatoUsina).where(ContatoUsina.plant_link_id == link_id, ContatoUsina.ativo)).all()
    alvo = _norm(nome) if (nome or "").strip() else None
    aptos, fora = [], []
    for u in clientes:
        if alvo and alvo not in _norm(u.nome):
            continue
        if m := catalogo.motivo_de_nao_receber(u):
            fora.append(f"{u.nome}: {m}")
        else:
            aptos.append(catalogo.Destino("cliente", u.id, u.nome, u.telefone or ""))
    for c in contatos:
        if alvo and alvo not in _norm(c.nome):
            continue
        if c.apto:
            aptos.append(catalogo.Destino("contato", c.id, c.nome, c.telefone))
        else:
            fora.append(f"{c.nome}: {c.motivo_de_nao_receber}")
    return aptos, fora


async def avisar_cliente(ctx, a: dict) -> dict:
    tipo = MOMENTOS.get(a.get("momento") or "")
    servico = " ".join(str(a.get("servico") or "").split())[:150]
    if tipo is None or not servico:
        return {"erro": "Diga se é a chegada ou a conclusão, e o serviço."}
    links = [{"nome": l.nome, "slug": str(l.id), "id": l.id} for l in usinas_do_bot(ctx.db, ctx.user)]
    try:
        usina = escolher_usina(links, a.get("usina"))
    except Recusa as e:
        return {"erro": str(e)}
    hora = (a.get("hora") or "").strip() or datetime.now(UTC).astimezone(motor.BRT).strftime("%H:%M")
    aptos, fora = _quem(ctx.db, usina["id"], a.get("cliente"))
    if not aptos:
        motivo = ("; ".join(fora) if fora else
                  f"ninguém com {'o nome ' + a['cliente'] if a.get('cliente') else 'a usina'} no Gestão Solar")
        return {"erro": f"Ninguém para avisar em {usina['nome']}: {motivo}. Nada foi enviado."}
    template = motor.TEMPLATE_POR_TIPO[tipo]
    dia = hoje_na_usina()
    chave = (motor.chave_da_chegada(usina["id"], dia) if tipo == "os_iniciada"
             else f"os_finalizada:bot:{usina['id']}:{dia.isoformat()}")
    parametros = [usina["nome"], hora, servico]
    texto = ("chegou à usina" if tipo == "os_iniciada" else "concluiu o serviço na usina")
    resumo = f"Avisar no WhatsApp que a equipe {texto} {usina['nome']} às {hora}: {servico}"
    detalhes = [f"{d.nome} ({d.telefone})" for d in aptos]
    avisos = [f"Não recebe: {f}" for f in fora]

    async def executar(db, quem, telefone: str) -> str:
        return await _enviar(db, tipo, usina["id"], chave, template, parametros, aptos)

    return helper.propor(ctx, resumo, PRAZO_S, executar, detalhes, avisos, parte=None, confirmacao="sim")


async def _enviar(db, tipo, link_id, chave, template, parametros, aptos) -> str:
    """Como o motor: a linha nasce antes do envio (o log responde "por que não recebeu") e quem já recebeu esta chave
    hoje não recebe de novo."""
    from app.clients import whatsapp as gateway
    from app.models.notificacao import NotificacaoEnviada

    feitos, falhas, ja = [], [], []
    for d in aptos:
        cliente = d.especie == "cliente"
        if (catalogo.ja_enviada if cliente else catalogo.ja_enviada_para_contato)(db, d.id, chave):
            ja.append(d.nome)
            continue
        linha = NotificacaoEnviada(user_id=d.id if cliente else None, contato_id=None if cliente else d.id, tipo=tipo,
                                   chave=chave, plant_link_id=link_id, canal="whatsapp", destino=d.telefone,
                                   status="pendente")
        db.add(linha)
        db.commit()
        try:
            r = await gateway.enviar_template(telefone=d.telefone, template=template,
                                              parametros=motor.parametros_para(template, d.nome, parametros),
                                              origem=f"bot:{tipo}", evento_em=datetime.now(UTC))
            ok = bool(r.get("ok"))
            linha.wamid, linha.status = r.get("wamid"), "enviada" if ok else "falhou"
            linha.erro = None if ok else str(r.get("erro") or "recusado pela Meta")
        except Exception as exc:  # noqa: BLE001
            ok, linha.status, linha.erro = False, "falhou", str(exc)[:500]
        linha.status_em = datetime.now(UTC)
        db.commit()
        (feitos if ok else falhas).append(d.nome if ok else f"{d.nome} ({linha.erro})")
    partes = []
    if feitos:
        partes.append("✅ Enviado a " + ", ".join(feitos) + ".")
    if ja:
        partes.append("Já tinham recebido hoje: " + ", ".join(ja) + ".")
    if falhas:
        partes.append("❌ Não saiu para " + "; ".join(falhas) + ".")
    return " ".join(partes)


FERRAMENTAS = {"avisar_cliente": (avisar_cliente, FERRAMENTA)}
