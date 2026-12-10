"""A OS do meuPlano sem o GERENTE não vira proposta (10/12/2026).

O caso: o Renan pediu pelo WhatsApp a OS de Ibitinga (troca da SKC 7, Diogo líder, Michel auxiliar). O meuPlano
propôs sem ele de gerente, a IA daqui escreveu "O Renan (gerente) não apareceu na proposta, então confira o resumo
abaixo" e o botão Sim, logo embaixo, criou a OS exatamente assim. O aviso em prosa não tinha efeito nenhum.

Agora o contrato decide, não a prosa: a prévia de uma ação que CRIA OS (`assistente.CRIAM_OS`) tem de trazer a linha
`kind="gerente"` (o meuPlano a monta em `tools_om.preview_criar_os`); sem ela, nada é proposto e o erro volta à IA,
que pergunta à pessoa.
"""

import json

from app.services import assistente
from app.services import assistente_geracao as ger
from app.services import assistente_helper as h
from tests.test_assistente_whatsapp import _conta, _ev, bot_local  # noqa: F401 (bot_local é fixture)

PEDIDO = "Abre uma OS em Ibitinga para a troca da SKC 7, Diogo líder, Michel auxiliar"
RESUMO = "Criar OS em UFV Ibitinga (sem data), 1 tarefa(s):"
SEM_GERENTE = {"status": "DONE", "type": "proposal", "action": "criar_ordem_servico",
               "args": {"usina_id": 37, "tecnico_nome": "Diogo", "auxiliares": ["Michel"]},
               "preview": {"summary": RESUMO, "warnings": [],
                           "lines": [{"kind": "lider", "text": "Técnico líder: Diogo"},
                                     {"kind": "auxiliares", "text": "Técnicos auxiliares: Michel"},
                                     {"kind": "tarefa", "text": "1. Troca da SKC 7"}]}}
COM_GERENTE = {**SEM_GERENTE, "preview": {**SEM_GERENTE["preview"], "lines": [
    {"kind": "gerente", "text": "Gerente: Renan Marquezini"}, *SEM_GERENTE["preview"]["lines"]]}}


class _MeuPlano:
    def __init__(self, *respostas):
        self.respostas, self.conversas, self.aplicadas = list(respostas), [], []

    async def assistente_chat(self, token, mensagens):
        self.conversas.append(mensagens)
        return len(self.conversas)

    async def assistente_run(self, token, run_id):
        return self.respostas[min(run_id, len(self.respostas)) - 1]

    async def assistente_aplicar(self, token, acao, args):
        self.aplicadas.append(acao)
        return {"ok": True, "data": {"os_id": 2100, "status": "ABERTA"}}


def _meuplano(monkeypatch, *respostas):
    from app.services import vinculos

    falso = _MeuPlano(*respostas)
    monkeypatch.setattr(vinculos, "cliente_meuplano", lambda db, uid, so_proprio=False: falso)

    async def _sem_espera(_):
        return None
    monkeypatch.setattr(assistente.asyncio, "sleep", _sem_espera)
    h.PENDENTES.clear()
    return falso


async def test_criar_os_sem_linha_de_gerente_nao_vira_proposta(db, monkeypatch):
    falso = _meuplano(monkeypatch, SEM_GERENTE)
    dono = _conta(db, "renan", "+5517997377626")
    ctx = ger.Contexto(db=db, user=dono, telefone=dono.telefone, historico=[])
    r = await assistente.manutencao(ctx, {"pergunta": PEDIDO})
    assert r == {"erro": assistente.SEM_GERENTE} and "GERENTE" in r["erro"] and "Pergunte à pessoa" in r["erro"]
    assert ctx.proposta is None and dono.id not in h.PENDENTES and falso.aplicadas == []
    # o relato de campo também cria OS: a mesma régua
    falso.respostas = [{**SEM_GERENTE, "action": "analisar_relato_de_campo"}]
    r = await assistente.manutencao(ger.Contexto(db=db, user=dono, telefone=dono.telefone, historico=[]),
                                    {"pergunta": "registra o relato"})
    assert r == {"erro": assistente.SEM_GERENTE} and dono.id not in h.PENDENTES
    # outra ação do meuPlano não pede linha de gerente
    falso.respostas = [{"status": "DONE", "type": "proposal", "action": "fechar_os", "args": {"os_id": 1638},
                        "preview": {"summary": "Fechar a OS 1638", "lines": [], "warnings": []}}]
    r = await assistente.manutencao(ger.Contexto(db=db, user=dono, telefone=dono.telefone, historico=[]),
                                    {"pergunta": "fecha a 1638"})
    assert "proposta_pendente" in r and dono.id in h.PENDENTES


async def test_aviso_da_ia_nao_substitui_a_pergunta(db, bot_local, monkeypatch):
    """O turno de hoje, inteiro: o meuPlano propõe sem o gerente e a IA escreve o aviso — não sai bloco de
    confirmação, nem botão Sim, e nada é aplicado."""
    falso = _meuplano(monkeypatch, SEM_GERENTE)
    vistos = []

    async def _nada(*a, **k):
        return None

    async def _llm(msgs, ferramentas=None):
        if msgs[-1]["role"] == "tool":
            vistos.append(msgs[-1]["content"])
            return {"content": "Vou abrir a OS em Ibitinga. O Renan (gerente) não apareceu na proposta, então confira "
                               "o resumo abaixo."}
        return {"content": "", "tool_calls": [{"id": "m", "type": "function", "function": {
            "name": "manutencao", "arguments": json.dumps({"pergunta": msgs[-1]["content"]})}}]}

    monkeypatch.setattr(assistente, "_llm", _llm)
    monkeypatch.setattr(ger, "preparar", _nada)
    dono = _conta(db, "renan", "+5517997377626")
    await assistente.atender(_ev(dono, 1, PEDIDO))
    assert vistos and "GERENTE" in json.loads(vistos[0])["erro"]       # a IA ouviu o motivo
    assert not any("Ação esperando a sua confirmação" in (m or "") for m in bot_local.enviados)
    assert all(t != ("botoes", ["Sim", "Não"]) for t in bot_local.tipos)
    assert dono.id not in h.PENDENTES
    await assistente.atender(_ev(dono, 2, "Sim"))                       # o Sim não tem o que confirmar
    assert falso.aplicadas == []


async def test_gerente_aparece_no_bloco(db, monkeypatch):
    _meuplano(monkeypatch, COM_GERENTE)
    dono = _conta(db, "renan", "+5517997377626")
    ctx = ger.Contexto(db=db, user=dono, telefone=dono.telefone, historico=[])
    r = await assistente.manutencao(ctx, {"pergunta": PEDIDO})
    assert "proposta_pendente" in r and ctx.proposta is not None
    bloco = h.bloco_da_proposta(ctx.proposta)
    assert "Gerente: Renan Marquezini" in bloco and "Técnico líder: Diogo" in bloco
    assert "Técnicos auxiliares: Michel" in bloco and "Ação esperando a sua confirmação" in bloco
    assert "não apareceu" in r["instrucao"] and "peça a correção" in r["instrucao"]


async def test_proximo_passo_sem_gerente_volta_a_ia_e_nao_vira_bloco(db, monkeypatch):
    """No resto do pedido (depois de um Sim), o passo que cria OS sem o gerente também não vira bloco: o erro volta à
    IA que decide o resto, e ela pergunta à pessoa."""
    falso = _meuplano(monkeypatch, SEM_GERENTE)
    decisoes = iter([
        {"content": "", "tool_calls": [{"id": "p", "type": "function", "function": {
            "name": "proximo_passo", "arguments": json.dumps({"passo": "criar a OS de Ibitinga"})}}]},
        {"content": "", "tool_calls": [{"id": "f", "type": "function", "function": {
            "name": "fim_do_pedido", "arguments": json.dumps({"situacao": "pergunta",
                                                               "texto": "Quem é o gerente da OS?"})}}]},
    ])
    vistos = []

    async def _decidir(msgs):
        vistos.append(msgs[-1].get("content"))
        return next(decisoes)

    monkeypatch.setattr(assistente, "_decidir_o_resto", _decidir)
    dono = _conta(db, "renan", "+5517997377626")
    p = h.Pendente("Fechar a OS 1638", 0, None, 60, [], [], "bot_meuplano", confirmacao="sim", conversa=[],
                   pedido="fecha a 1638 e abre a OS de Ibitinga")
    texto = await assistente._seguir_no_meuplano(db, dono, dono.telefone, p, "✅ Feito no meuPlano: Fechar a OS 1638")
    assert texto == "Quem é o gerente da OS?" and dono.id not in h.PENDENTES and falso.aplicadas == []
    assert "GERENTE" in json.loads(vistos[1])["erro"]
