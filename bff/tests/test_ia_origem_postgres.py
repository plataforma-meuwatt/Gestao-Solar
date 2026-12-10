"""Origem da IA no POSTGRES de verdade (plano §8 item 6). Pulado sem `GS_PG_TESTE_URL`, no padrão da Central
(`test_central_postgres.py`): banco próprio num servidor LOCAL e descartável, `alembic upgrade head` à parte."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

URL = os.environ.get("GS_PG_TESTE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="sem GS_PG_TESTE_URL (Postgres descartável)")
BFF = Path(__file__).resolve().parents[1]
SO_ACRESCIMO = ("gs_ia_escolhas", "gs_ia_config", "gs_ia_saude_eventos", "gs_ia_auditoria")


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(BFF)}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BFF, env=env, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]


@pytest.fixture(scope="module")
def banco():
    base = make_url(URL)
    assert base.host in ("127.0.0.1", "localhost"), "o teste só roda num Postgres local e descartável"
    nome = f"gs_ia_teste_{secrets.token_hex(4)}"
    adm = create_engine(base, isolation_level="AUTOCOMMIT")
    with adm.connect() as c:
        c.execute(text(f'CREATE DATABASE "{nome}"'))
    url = base.set(database=nome).render_as_string(hide_password=False)
    try:
        _alembic(url, "upgrade", "head")
        yield url
    finally:
        create_engine(url).dispose()
        with adm.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)'))
        adm.dispose()


@pytest.fixture(scope="module")
def dados(banco):
    from app.services import ia_origem as svc

    motor = create_engine(banco)
    Sessao = sessionmaker(bind=motor)
    with Sessao() as db:
        a = svc.criar_perfil(db, "Renan", "http://127.0.0.1:18090", None, None)
        svc.criar_perfil(db, "Gabriel", "http://10.200.20.34:18091", None, None)
        svc.trocar(db, a, por=None, origem="script", motivo="teste", versao_vista=0)
        db.execute(text("INSERT INTO gs_ia_saude_eventos (em, perfil_id, para_estado) VALUES (now(), :p, 'verde')"),
                   {"p": a.id})
        db.commit()
    yield motor, Sessao
    motor.dispose()


@pytest.mark.parametrize("tabela", SO_ACRESCIMO)
@pytest.mark.parametrize("sql", ["UPDATE {t} SET id = id", "DELETE FROM {t}", "TRUNCATE {t} CASCADE"])
def test_as_tabelas_so_de_acrescimo_recusam(dados, tabela, sql):
    motor, _ = dados
    with motor.connect() as c:
        with pytest.raises(DBAPIError, match="só de acréscimo"):
            c.execute(text(sql.format(t=tabela)))
        c.rollback()


def test_a_migracao_semeia_a_config_inerte(dados):
    motor, _ = dados
    with motor.connect() as c:
        linhas = c.execute(text("SELECT fallback_ligado, perfil_reserva_id FROM gs_ia_config")).all()
    assert linhas == [(False, None)]


def test_duas_trocas_sobre_a_mesma_versao_so_uma_grava(dados):
    from app.models.ia_origem import IaPerfil
    from app.services import ia_origem as svc

    _, Sessao = dados
    with Sessao() as a, Sessao() as b:
        ga = a.query(IaPerfil).filter_by(nome="Gabriel").one()
        gb = b.query(IaPerfil).filter_by(nome="Gabriel").one()
        v = svc.versao_atual(a)
        assert v == svc.versao_atual(b)
        svc.trocar(a, ga, por=None, origem="pessoa", motivo="a", versao_vista=v)
        a.commit()
        # b viu a mesma versão; a única de versao_anterior barra mesmo se a leitura dele fosse a de antes
        with pytest.raises(svc.Recusa) as e:
            svc.trocar(b, gb, por=None, origem="pessoa", motivo="b", versao_vista=v)
        assert e.value.status == 409
    with Sessao() as db:
        assert svc.conferir(db)["integra"] is True
