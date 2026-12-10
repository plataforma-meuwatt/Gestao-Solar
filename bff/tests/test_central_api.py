"""A tela da Central: ver é de todo gerente, editar só com a permissão do adm-gs, e a empresa sai da sessão."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import criar_token_empresa, criar_token_painel
from app.main import app
from app.models.central import CentralAuditoria, CentralGatilho
from app.models.plant import UsinaAConfirmar
from tests import central_apoio as apoio


@pytest.fixture
def http(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def c(db, http):
    return apoio.montar(db)


def _h(u):
    return {"Authorization": f"Bearer {criar_token_empresa(u.id)[0]}"}


def _conceder(http, admin, c, u, sim=True):
    r = http.put(f"/api/painel/empresas/{c.empresa.id}/usuarios/{u.id}/central",
                 json={"concedida": sim, "motivo": "pedido do Renan"},
                 headers={"Authorization": f"Bearer {criar_token_painel(admin.id)[0]}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_ver_e_livre_editar_pede_a_permissao_do_adm(http, c, administrador, db):
    r = http.get("/api/empresa/central", headers=_h(c.kewyn))
    assert r.status_code == 200 and r.json()["pode_editar"] is False
    corpo = {"config": apoio.cfg(c), "motivo": "primeiro rascunho"}
    r = http.post("/api/empresa/central/gatilhos", json=corpo, headers=_h(c.kewyn))
    assert r.status_code == 403 and "Editar a Central" in r.json()["detail"]
    assert _conceder(http, administrador, c, c.kewyn)["central_editar"] is True
    r = http.post("/api/empresa/central/gatilhos", json=corpo, headers=_h(c.kewyn))
    assert r.status_code == 200 and r.json()["ligado"] is False
    acoes = [a.acao for a in db.query(CentralAuditoria).order_by(CentralAuditoria.id)]
    assert acoes == ["concedeu_permissao", "criou"]


def test_o_gerente_nao_se_concede(http, c):
    r = http.put(f"/api/painel/empresas/{c.empresa.id}/usuarios/{c.kewyn.id}/central",
                 json={"concedida": True, "motivo": "eu mesmo"}, headers=_h(c.gerente))
    assert r.status_code in (401, 403)


def test_gatilho_de_outra_empresa_e_404_sem_nome(http, c, administrador, db):
    _conceder(http, administrador, c, c.kewyn)
    g = http.post("/api/empresa/central/gatilhos", json={"config": apoio.cfg(c), "motivo": "primeiro rascunho"},
                  headers=_h(c.kewyn)).json()
    r = http.get(f"/api/empresa/central/gatilhos/{g['id']}/versoes", headers=_h(c.gerente_outra))
    assert r.status_code == 404
    assert http.get("/api/empresa/central", headers=_h(c.gerente_outra)).json()["gatilhos"] == []


def test_canais_aparecem_com_o_estado_e_as_pendentes_de_confirmacao(http, c, db):
    db.add(UsinaAConfirmar(empresa_id=c.empresa.id, sistema="meuplano", referencia="12", dados={"nome": "Nova"},
                           parecidas=[]))
    db.commit()
    r = http.get("/api/empresa/central", headers=_h(c.gerente)).json()
    assert {x["chave"]: x["habilitado"] for x in r["canais"]} == {
        "telegram": True, "whatsapp": False, "email": False, "sms": False, "push": False}
    assert r["usinas_a_confirmar"] == 1 and "não entram na mensagem" in r["usinas_a_confirmar_aviso"]
    assert {u["nome"]: u["monitorada"] for u in r["usinas"]}["Ibitinga"] is False
    # o gerente decidiu (a fila esvaziou): a mesma tela passa a dizer 0, lido na hora
    db.query(UsinaAConfirmar).update({"decisao": "outra"})
    db.commit()
    r = http.get("/api/empresa/central", headers=_h(c.gerente)).json()
    assert r["usinas_a_confirmar"] == 0 and r["usinas_a_confirmar_aviso"].startswith("0 usinas")


def test_versao_velha_e_409_e_motivo_curto_e_422(http, c, administrador):
    _conceder(http, administrador, c, c.kewyn)
    _conceder(http, administrador, c, c.gerente)
    g = http.post("/api/empresa/central/gatilhos", json={"config": apoio.cfg(c), "motivo": "primeiro rascunho"},
                  headers=_h(c.kewyn)).json()
    ok = http.put(f"/api/empresa/central/gatilhos/{g['id']}",
                  json={"config": apoio.cfg(c, nome="Outro"), "motivo": "trocar o nome", "base": 1},
                  headers=_h(c.gerente))
    assert ok.status_code == 200
    velha = http.put(f"/api/empresa/central/gatilhos/{g['id']}",
                     json={"config": apoio.cfg(c, nome="Terceiro"), "motivo": "minha mudança", "base": 1},
                     headers=_h(c.kewyn))
    assert velha.status_code == 409
    curto = http.put(f"/api/empresa/central/gatilhos/{g['id']}",
                     json={"config": apoio.cfg(c, nome="Quarto"), "motivo": "x", "base": 2}, headers=_h(c.kewyn))
    assert curto.status_code == 422


def test_versoes_e_auditoria_trazem_antes_e_depois_em_texto(http, c, administrador):
    """M3 da revisão: cada versão diz o que mudou em relação à anterior, com nomes e não ids nem códigos."""
    _conceder(http, administrador, c, c.kewyn)
    g = http.post("/api/empresa/central/gatilhos", json={"config": apoio.cfg(c), "motivo": "criar o status"},
                  headers=_h(c.kewyn)).json()
    novo = apoio.cfg(c, nome="Status da tarde", horarios=["08:00", "17:30"])
    r = http.put(f"/api/empresa/central/gatilhos/{g['id']}", json={"config": novo, "motivo": "horário da tarde",
                                                                   "base": 1}, headers=_h(c.kewyn))
    assert r.status_code == 200, r.text
    vs = http.get(f"/api/empresa/central/gatilhos/{g['id']}/versoes", headers=_h(c.kewyn)).json()
    assert vs[0]["numero"] == 2 and vs[-1]["mudancas"] == []
    por_campo = {m["campo"]: m for m in vs[0]["mudancas"]}
    assert por_campo["Nome"]["depois"] == "Status da tarde"
    assert por_campo["Horários"]["depois"] == "08:00, 17:30"
    aud = http.get("/api/empresa/central/auditoria", headers=_h(c.kewyn)).json()
    assert any(m["campo"] == "Horários" for a in aud["linhas"] for m in a["mudancas"])


def test_adm_liga_e_desliga_canal_com_motivo(http, administrador, db):
    h = {"Authorization": f"Bearer {criar_token_painel(administrador.id)[0]}"}
    """M2 da revisão: o motivo é obrigatório nos dois sentidos e cada mudança deixa uma linha de histórico."""
    from app.models.central import CentralCanalHistorico

    assert http.put("/api/painel/central/canais/push", json={"habilitado": True}, headers=h).status_code == 400
    r = http.put("/api/painel/central/canais/push", json={"habilitado": True, "motivo": "o push ficou pronto"},
                 headers=h)
    assert r.status_code == 200 and r.json()["habilitado"] is True
    assert http.put("/api/painel/central/canais/push", json={"habilitado": True, "motivo": "de novo, ligar"},
                    headers=h).status_code == 409
    assert http.put("/api/painel/central/canais/push", json={"habilitado": False}, headers=h).status_code == 400
    r = http.put("/api/painel/central/canais/push", json={"habilitado": False, "motivo": "teste do aparelho falhou"},
                 headers=h)
    assert r.status_code == 200 and r.json()["motivo"] == "teste do aparelho falhou"
    hist = http.get("/api/painel/central/canais/historico", headers=h).json()
    assert [(x["antes"], x["depois"], x["motivo"]) for x in hist] == [
        ("ligado", "desligado", "teste do aparelho falhou"), ("desligado", "ligado", "o push ficou pronto")]
    assert all(x["por"] == administrador.nome and x["chave"] == "push" for x in hist)
    assert db.query(CentralCanalHistorico).count() == 2


def test_link_do_telegram_de_outra_pessoa_so_quem_edita(http, c, administrador, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "gs_telegram_bot_token", "1:x")
    monkeypatch.setattr(get_settings(), "gs_telegram_bot_nome", "Gestaosolar_bot")
    r = http.post(f"/api/empresa/central/telegram/{c.gerente.id}/link", headers=_h(c.kewyn))
    assert r.status_code == 403
    proprio = http.post(f"/api/empresa/central/telegram/{c.kewyn.id}/link", headers=_h(c.kewyn))
    assert proprio.status_code == 200 and proprio.json()["link"].startswith("https://t.me/Gestaosolar_bot?start=")
    assert http.post(f"/api/empresa/central/telegram/{c.gerente_outra.id}/link",
                     headers=_h(c.kewyn)).status_code == 404
    assert CentralGatilho  # o módulo carrega
