"""Entrar sozinho nos produtos com a sessão do GS (01/12/2026, o dono: "se eu estiver logado no gestão solar, quando
eu entrar em qualquer produto é para entrar automaticamente").

O login de qualquer portão (`/api/sessao/lembrar`) deixa o cookie de entrada em `*.gestao.solar`; a página
`gestao.solar/entrar/<produto>` chama `POST /api/sessao/<produto>` sem cabeçalho e o cookie basta. Sair apaga.
"""
import pytest
from fastapi.testclient import TestClient

from app.core import security
from app.core.db import get_db
from app.main import app
from app.models.empresa import Empresa
from app.models.user import Perfil, User
from tests.test_sso_meuguarda import publica  # noqa: F401 — a fixture de lá

VOLTA = "https://meuguarda.gestao.solar/"
HOST: dict = {}


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app, base_url="https://api.gestao.solar")   # o cookie é Secure e do gestao.solar
    finally:
        app.dependency_overrides.clear()


def _gerente(db):
    emp = Empresa(nome="Splendor")
    db.add(emp)
    db.commit()
    u = User(apelido="gerente.cookie", nome="G", perfil=Perfil.GESTOR_EMPRESA, empresa_id=emp.id,
             meuguarda_liberado=True)
    db.add(u)
    db.commit()
    return u


def test_o_login_do_oem_vale_para_entrar_no_produto_sem_cabecalho(client, db, publica):
    g = _gerente(db)
    sem = client.post("/api/sessao/meuguarda", json={"volta": VOLTA}, headers=HOST)
    assert sem.status_code == 401                          # sem cookie, nada
    oem = security.criar_token_empresa(g.id)[0]
    r = client.post("/api/sessao/lembrar", headers={**HOST, "Authorization": f"Bearer {oem}"})
    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    assert "gs_entrada=" in cookie and "HttpOnly" in cookie and "Domain=gestao.solar" in cookie
    assert "samesite=lax" in cookie.lower() and "Path=/api/sessao" in cookie
    r = client.post("/api/sessao/meuguarda", json={"volta": VOLTA}, headers=HOST)
    assert r.status_code == 200 and r.json()["url"].startswith(VOLTA + "#assercao=")
    # o cookie sozinho não abre portão nenhum
    assert client.get("/api/empresa/eu", headers=HOST).status_code == 401
    # sair encerra a sessão do cookie: mesmo que o navegador o reenvie, não vale mais
    guardado = client.cookies.get("gs_entrada")
    client.post("/api/sessao/sair", headers={**HOST, "Authorization": f"Bearer {oem}"})
    client.cookies.set("gs_entrada", guardado, domain="gestao.solar", path="/api/sessao")
    assert client.post("/api/sessao/meuguarda", json={"volta": VOLTA}, headers=HOST).status_code == 401


def test_lembrar_de_novo_renova_a_mesma_sessao(client, db, publica):
    from jose import jwt
    g = _gerente(db)
    oem = security.criar_token_empresa(g.id)[0]
    client.post("/api/sessao/lembrar", headers={**HOST, "Authorization": f"Bearer {oem}"})
    client.post("/api/sessao/meuguarda", json={"volta": VOLTA}, headers=HOST)   # a linha da sessão nasce no uso
    um = jwt.get_unverified_claims(client.cookies.get("gs_entrada"))["sid"]
    client.post("/api/sessao/lembrar", headers={**HOST, "Authorization": f"Bearer {oem}"})
    assert jwt.get_unverified_claims(client.cookies.get("gs_entrada"))["sid"] == um


def test_o_token_curto_da_foto_do_mapa_nao_ganha_sessao_de_entrada(client, db, publica):
    """O Chromium da API abre o portal com um token de 5 min, sem `sid`, para fotografar o mapa; o portal pedia o
    cookie de entrada e nascia uma sessão de 30 dias que entra nos produtos sem senha (3 abertas em 04/12/2026)."""
    from app.models.sessao import SessaoGS
    u = _gerente(db)
    curto = security.criar_token(u.id, minutos=5)[0]
    r = client.post("/api/sessao/lembrar", headers={**HOST, "Authorization": f"Bearer {curto}"})
    assert r.status_code == 204 and "gs_entrada=" not in r.headers.get("set-cookie", "")
    assert db.query(SessaoGS).filter_by(gs_user_id=u.id, escopo="entrada").count() == 0
