"""Origem da IA (plano `docs/planos/2026-12-10-origem-da-ia.md` §8): troca ao vivo, saúde, fallback, chave do
consumidor, permissão, aviso pelo Telegram e nenhum segredo em resposta, linha ou log."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import criar_token_painel
from app.main import app
from app.models.acesso_painel import AcessoPainel
from app.models.central import CentralTelegram
from app.models.ia_origem import (IaAuditoria, IaConsumidor, IaEscolha, IaPerfil, IaSaude, IaSaudeEvento)
from app.services import ia_origem as svc
from app.services.central import canais

RENAN, GABRIEL = "http://127.0.0.1:18090", "http://10.200.20.34:18091"


@pytest.fixture
def http(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def telegram(monkeypatch):
    """O Telegram falso: guarda o que saiu."""
    saidas: list[dict] = []

    async def _tg(metodo, corpo, timeout=20):
        saidas.append({"metodo": metodo, **corpo})
        return {"ok": True, "result": {"message_id": len(saidas)}}

    monkeypatch.setattr(get_settings(), "gs_telegram_bot_token", "1:x")
    monkeypatch.setattr(canais, "_tg", _tg)
    return saidas


def _h(u):
    return {"Authorization": f"Bearer {criar_token_painel(u.id)[0]}"}


@pytest.fixture
def montado(db, http, administrador):
    """Admin com ia.trocar e ia.gerir, os dois perfis e um consumidor. Devolve (admin, chave, perfis)."""
    for chave in ("ia.trocar", "ia.gerir"):
        svc.definir_permissao(db, administrador, chave, True, por=None)
    ids = {}
    for nome, end in (("Renan", RENAN), ("Gabriel", GABRIEL)):
        r = http.post("/api/painel/ia/perfis", json={"nome": nome, "endereco": end}, headers=_h(administrador))
        assert r.status_code == 201, r.text
        ids[nome] = r.json()["id"]
    r = http.post("/api/painel/ia/consumidores", json={"nome": "bot-filtro-srvclaude"}, headers=_h(administrador))
    assert r.status_code == 201
    return administrador, r.json()["chave"], ids


def _c(chave, nome="bot-filtro-srvclaude", **extra):
    return {"X-Consumidor": nome, "X-Chave-Consumidor": chave, **extra}


def _assumir(http, admin, perfil_id, versao_vista, motivo=None):
    return http.post("/api/painel/ia/escolhas", json={"para_perfil_id": perfil_id, "versao_vista": versao_vista,
                                                      "motivo": motivo}, headers=_h(admin))


def _sonda(nome, ok, erro=None):
    return svc.Sonda(perfil=nome, endereco={"Renan": RENAN, "Gabriel": GABRIEL}[nome], ok=ok,
                     http=200 if ok else None, ms=4 if ok else 5000, erro=None if ok else (erro or "sem_resposta"))


def test_troca_ao_vivo_sobe_a_versao_e_a_tela_mostra_aplicada(http, montado, telegram, db):
    admin, chave, ids = montado
    r = http.get("/api/v1/interno/ia/origem", headers=_c(chave))
    assert r.status_code == 503 and r.json()["detail"] == svc.SEM_ESCOLHA
    assert _assumir(http, admin, ids["Renan"], 0).status_code == 201
    r = http.get("/api/v1/interno/ia/origem", headers=_c(chave))
    assert r.status_code == 200 and r.json()["perfil"] == "Renan" and r.json()["versao"] == 1
    assert r.headers["etag"] == '"v1"' and r.headers["cache-control"] == "no-store" and r.json()["cache_s"] == 15
    assert http.get("/api/v1/interno/ia/origem", headers=_c(chave, **{"If-None-Match": '"v1"'})).status_code == 304
    r = _assumir(http, admin, ids["Gabriel"], 1, "Gabriel assume")
    assert r.status_code == 201 and r.json()["versao"] == 2
    r = http.get("/api/v1/interno/ia/origem", headers=_c(chave, **{"If-None-Match": '"v1"'}))
    assert r.status_code == 200
    assert r.json() == {"perfil": "Gabriel", "endereco": GABRIEL, "versao": 2,
                        "atualizado_em": r.json()["atualizado_em"], "cache_s": 15}
    # a versão vista velha não troca (alguém trocou enquanto a pessoa olhava)
    assert _assumir(http, admin, ids["Renan"], 1).status_code == 409
    tela = http.get("/api/painel/ia", headers=_h(admin)).json()
    assert tela["aplicada"].startswith("Esperando o bot-filtro")
    r = http.post("/api/v1/interno/ia/saude", headers=_c(chave), json={
        "versao_aplicada": 2, "sondas": [{"perfil": "Gabriel", "endereco": GABRIEL, "ok": True, "http": 200, "ms": 9}]})
    assert r.status_code == 202 and r.json()["versao_atual"] == 2
    tela = http.get("/api/painel/ia", headers=_h(admin)).json()
    assert tela["aplicada"].startswith("Aplicada pelo bot-filtro-srvclaude")
    assert "gasta a conta de Gabriel" in tela["topo"] and tela["trocas"][0]["de"] == "Renan"
    assert {p["nome"]: p["saude"] for p in tela["perfis"]} == {"Renan": "cinza", "Gabriel": "verde"}
    c = db.scalar(select(IaConsumidor))
    assert c.ultima_versao_lida == 2 and c.versao_aplicada == 2
    assert http.get("/api/painel/ia/auditoria/conferir", headers=_h(admin)).json()["integra"] is True


def test_ponte_fora_do_ar_fica_vermelha_e_nao_troca_com_o_fallback_desligado(http, montado, telegram, db):
    admin, chave, ids = montado
    _assumir(http, admin, ids["Gabriel"], 0)
    svc.gravar_config(db, None, {"avisar_user_ids": [admin.id]})
    db.add(CentralTelegram(user_id=admin.id, chat_id="42"))
    db.commit()
    c = db.scalar(select(IaConsumidor))
    t0 = datetime.now(UTC)
    avisos = []
    for i in range(10):                                         # 10 notícias vermelhas em 5 min
        _, _, a = svc.receber_noticia(db, c, [_sonda("Gabriel", False), _sonda("Renan", True)], 1,
                                      agora=t0 + timedelta(seconds=30 * i))
        avisos += a
    assert db.query(IaEscolha).count() == 1                     # nenhuma troca
    assert len(avisos) == 1 and "fallback está desligado" in avisos[0][0]
    assert db.get(IaSaude, ids["Gabriel"]).estado == "vermelho"
    assert db.query(IaSaudeEvento).filter_by(perfil_id=ids["Gabriel"]).count() == 1
    estado, frase = svc.cor(db.get(IaSaude, ids["Gabriel"]), svc.config_vigente(db), t0 + timedelta(seconds=280))
    assert estado == "vermelho" and "sem_resposta" in frase
    # sem notícia há mais de 45 s: cinza, não vermelho nem verde
    assert svc.cor(db.get(IaSaude, ids["Renan"]), svc.config_vigente(db), t0 + timedelta(minutes=10))[0] == "cinza"


def test_fallback_ligado_troca_uma_vez_para_a_reserva_verde_e_avisa(http, montado, telegram, db):
    admin, chave, ids = montado
    _assumir(http, admin, ids["Gabriel"], 0)
    db.add(CentralTelegram(user_id=admin.id, chat_id="42"))
    db.commit()
    r = http.put("/api/painel/ia/config", json={"fallback_ligado": True, "perfil_reserva_id": ids["Renan"],
                                                "avisar_user_ids": [admin.id]}, headers=_h(admin))
    assert r.status_code == 200 and r.json()["config"]["fallback_ligado"] is True
    c = db.scalar(select(IaConsumidor))
    t0 = datetime.now(UTC)
    # reserva vermelha também: não troca
    svc.receber_noticia(db, c, [_sonda("Gabriel", False), _sonda("Renan", False)], 1, agora=t0)
    _, _, a = svc.receber_noticia(db, c, [_sonda("Gabriel", False), _sonda("Renan", False)], 1,
                                  agora=t0 + timedelta(seconds=95))
    assert db.query(IaEscolha).count() == 1 and "as duas pontes estão fora" in a[0][0]
    # a reserva volta verde: antes de 90 s de vermelho da ativa não troca; depois, troca UMA vez
    t1 = t0 + timedelta(seconds=100)
    _, _, a = svc.receber_noticia(db, c, [_sonda("Gabriel", False), _sonda("Renan", True)], 1, agora=t1)
    assert db.query(IaEscolha).count() == 2
    nova = svc.escolha_ativa(db)
    assert nova.origem == "fallback" and nova.para_perfil_id == ids["Renan"] and "AUTOMATICAMENTE" in a[0][0]
    # o aviso pelo Telegram
    import asyncio
    asyncio.run(svc.avisar(db, *a[0]))
    assert telegram and "AUTOMATICAMENTE" in telegram[-1]["text"] and telegram[-1]["chat_id"] == "42"
    # a pessoa volta para o Gabriel; ele cai de novo: a trava de 60 min impede a 2ª troca automática
    assert _assumir(http, admin, ids["Gabriel"], nova.id).status_code == 201
    for s in range(0, 200, 15):
        svc.receber_noticia(db, c, [_sonda("Gabriel", False), _sonda("Renan", True)], 3,
                            agora=t1 + timedelta(minutes=5, seconds=s))
    assert svc.escolha_ativa(db).para_perfil_id == ids["Gabriel"] and db.query(IaEscolha).count() == 3


@pytest.mark.parametrize("rota,metodo", [("/origem", "get"), ("/perfis", "get"), ("/saude", "post")])
def test_chave_errada_desconhecida_revogada_e_outras_credenciais_sao_401(http, montado, rota, metodo, db):
    admin, chave, _ = montado
    url = f"/api/v1/interno/ia{rota}"
    corpo = {"json": {"sondas": []}} if metodo == "post" else {}
    tentativas = [_c(chave + "x"), _c(chave, nome="outro"), {}, _h(admin),
                  {"X-Sistema": "meuplano", "X-Chave-Interna": chave}]
    for cab in tentativas:
        r = getattr(http, metodo)(url, headers=cab, **corpo)
        assert r.status_code == 401 and r.json()["detail"] == svc.CHAVE_INVALIDA, cab
    c = db.scalar(select(IaConsumidor))
    assert http.post(f"/api/painel/ia/consumidores/{c.id}/revogar", json={"motivo": "teste"},
                     headers=_h(admin)).status_code == 200
    r = getattr(http, metodo)(url, headers=_c(chave), **corpo)
    assert r.status_code == 401 and r.json()["detail"] == svc.CHAVE_INVALIDA


def test_sem_permissao_403_e_o_admin_nao_tem_por_perfil(http, db, administrador, atendente):
    # o administrador abre a área por perfil, mas trocar e gerir pedem a linha própria
    assert http.get("/api/painel/ia", headers=_h(administrador)).json()["pode_trocar"] is False
    r = http.post("/api/painel/ia/perfis", json={"nome": "X", "endereco": RENAN}, headers=_h(administrador))
    assert r.status_code == 403 and "gerir" in r.json()["detail"]
    svc.definir_permissao(db, administrador, "ia.gerir", True, por=None)
    p = http.post("/api/painel/ia/perfis", json={"nome": "X", "endereco": RENAN}, headers=_h(administrador)).json()
    r = _assumir(http, administrador, p["id"], 0)
    assert r.status_code == 403 and "trocar" in r.json()["detail"]
    # atendimento sem a área: 403; com a área: vê e não troca
    assert http.get("/api/painel/ia", headers=_h(atendente)).status_code == 403
    db.add(AcessoPainel(user_id=atendente.id, area="ia"))
    db.commit()
    tela = http.get("/api/painel/ia", headers=_h(atendente)).json()
    assert tela["pode_trocar"] is False and tela["perfis"][0]["nome"] == "X"
    assert _assumir(http, atendente, p["id"], 0).status_code == 403


def test_append_only_a_rota_so_acrescenta_e_a_cadeia_confere(http, montado, telegram, db):
    admin, _, ids = montado
    _assumir(http, admin, ids["Renan"], 0, "primeira")
    antes = [(e.id, e.para_perfil_id, e.motivo, e.versao_anterior) for e in db.query(IaEscolha).order_by(IaEscolha.id)]
    _assumir(http, admin, ids["Gabriel"], 1, "segunda")
    depois = [(e.id, e.para_perfil_id, e.motivo, e.versao_anterior) for e in db.query(IaEscolha).order_by(IaEscolha.id)]
    assert depois[:1] == antes and len(depois) == 2
    # adulterar uma linha da auditoria (no SQLite não há trigger): conferir aponta a linha
    a = db.scalars(select(IaAuditoria).order_by(IaAuditoria.id)).first()
    a.motivo = "reescrito"
    db.commit()
    r = http.get("/api/painel/ia/auditoria/conferir", headers=_h(admin)).json()
    assert r["integra"] is False and r["quebra_id"] == a.id


def test_aviso_sem_canal_nao_falha_a_troca(http, montado, telegram, db):
    admin, _, ids = montado
    svc.gravar_config(db, None, {"avisar_user_ids": [admin.id]})   # admin SEM Telegram ligado
    db.commit()
    r = _assumir(http, admin, ids["Gabriel"], 0)
    assert r.status_code == 201 and r.json()["avisos"][0]["resultado"] == "sem canal"
    assert svc.escolha_ativa(db).para_perfil_id == ids["Gabriel"] and telegram == []
    assert db.scalar(select(IaAuditoria).where(IaAuditoria.acao == "aviso_falhou")).motivo.startswith("sem canal")
    # com o Telegram ligado, o texto pedido sai
    db.add(CentralTelegram(user_id=admin.id, chat_id="42"))
    db.commit()
    r = _assumir(http, admin, ids["Renan"], 1, "volta")
    assert r.json()["avisos"][0]["resultado"] == "enviado"
    assert telegram[-1]["text"].startswith("IA dos sistemas: a partir de") and "gasta a conta de Renan" in \
        telegram[-1]["text"] and "Motivo: volta" in telegram[-1]["text"]


def test_nenhum_segredo_em_resposta_linha_ou_log(http, montado, telegram, db, caplog):
    caplog.set_level(logging.DEBUG)
    admin, chave, ids = montado
    db.add(CentralTelegram(user_id=admin.id, chat_id="42"))
    svc.gravar_config(db, None, {"avisar_user_ids": [admin.id]})
    db.commit()
    respostas = [_assumir(http, admin, ids["Gabriel"], 0).text,
                 http.get("/api/painel/ia", headers=_h(admin)).text,
                 http.get("/api/v1/interno/ia/origem", headers=_c(chave)).text,
                 http.get("/api/v1/interno/ia/perfis", headers=_c(chave)).text,
                 http.post("/api/v1/interno/ia/saude", headers=_c(chave), json={"sondas": "x"}).text,
                 http.get("/api/v1/interno/ia/origem", headers=_c(chave + "x")).text]
    assert all(chave not in t for t in respostas)
    assert chave[:8] in respostas[1]                            # só o prefixo aparece
    assert chave not in caplog.text and all(chave not in m["text"] for m in telegram)
    for tabela in ("gs_ia_perfis", "gs_ia_escolhas", "gs_ia_config", "gs_ia_consumidores", "gs_ia_saude",
                   "gs_ia_saude_eventos", "gs_ia_permissoes", "gs_ia_auditoria"):
        assert tabela in inspect(db.get_bind()).get_table_names()
        linhas = db.execute(select(IaPerfil.__table__.metadata.tables[tabela])).all()
        assert all(chave not in str(l) for l in linhas), tabela
    # endereço com usuário:senha é recusado sem ecoar
    r = http.post("/api/painel/ia/perfis", json={"nome": "Z", "endereco": "http://u:segredo123@10.0.0.1:1"},
                  headers=_h(admin))
    assert r.status_code == 400 and "segredo123" not in r.text
