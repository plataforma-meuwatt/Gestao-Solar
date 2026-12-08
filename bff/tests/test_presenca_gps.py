"""A presença pelo GPS do app do meuPlano (08/12/2026, a central de automação do meuGuarda em ladder): só o meuPlano, com a
chave dele, manda "entrou/saiu" de uma pessoa; o GS repassa ao meuGuarda COM A SESSÃO DELA (origem gps), e só para a usina que
ela vê e com o meuGuarda liberado."""
from types import SimpleNamespace

from app.api.v1 import interno_sistemas as porta
from app.models.user import Perfil, User
from app.services import assistente_meuguarda as mgs
from tests.test_interno_maquina import CHAVES, _h, c, db, http  # noqa: F401 (as fixtures)

URL = "/api/v1/interno/presenca"


def test_so_o_meuplano_manda_e_o_meuguarda_recebe_pela_sessao_da_pessoa(http, c, db, monkeypatch):
    u = User(apelido="kewyn", email="kewyn@x.com", nome="Kewyn", perfil=Perfil.TECNICO, ativo=True, empresa_id=c["a"].id,
             meuguarda_liberado=True)
    db.add(u)
    db.commit()
    chamadas = []

    class _MG:
        async def entrada(self, acao, **k):
            chamadas.append((acao, k))
            return {"texto": "perguntei", "execucao_id": None, "nova": False}

    monkeypatch.setattr(mgs, "disponivel", lambda user: True)
    monkeypatch.setattr(mgs, "cliente", lambda user: (chamadas.append(("quem", user.id)), _MG())[1])
    monkeypatch.setattr(porta, "usina_da_pessoa", lambda db_, user, gs, emp: c["ib"] if gs == c["ib"].id else None)
    pede = lambda corpo, h, quem=u.id: http.post(URL, json=corpo, headers={**h, "X-Usuario-GS": str(quem)})
    corpo = {"usina_gs": c["ib"].id, "evento": "entrou"}
    assert pede(corpo, _h("meuplano", "errada")).status_code == 401
    assert pede(corpo, _h("meuwatt")).status_code == 403                       # outro sistema não fala pela presença
    assert pede({**corpo, "evento": "voou"}, _h("meuplano")).status_code == 422
    assert pede({**corpo, "usina_gs": c["of"].id}, _h("meuplano")).status_code == 404   # usina que ela não vê
    assert pede(corpo, _h("meuplano"), quem=999).status_code == 404
    assert chamadas == []
    r = pede(corpo, _h("meuplano"))
    assert r.status_code == 200 and r.json()["texto"] == "perguntei", r.text
    assert chamadas == [("quem", u.id), ("entrou", {"origem": "gps", "usina_gs_id": c["ib"].id})]
    u.meuguarda_liberado = False
    db.commit()
    assert pede({**corpo, "evento": "saiu"}, _h("meuplano")).status_code == 404       # meuGuarda desligado para ela
