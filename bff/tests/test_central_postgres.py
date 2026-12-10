"""Central de notificações no POSTGRES de verdade (plano §9 item 15). Pulado sem `GS_PG_TESTE_URL`.

`GS_PG_TESTE_URL` aponta um servidor Postgres DESCARTÁVEL (ex.: `postgresql+psycopg2://u@127.0.0.1:55461/postgres`).
O teste cria um banco próprio nele (`gs_central_teste_<aleatório>`), roda `alembic upgrade head` num processo à parte
(com o `DATABASE_URL` desse banco: a suíte nunca troca o banco dela), confere os triggers e a concorrência, e apaga o
banco no fim. Só aceita servidor local (127.0.0.1/localhost): nunca a produção.
"""

import asyncio
import os
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

URL = os.environ.get("GS_PG_TESTE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="sem GS_PG_TESTE_URL (Postgres descartável)")
BFF = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(BFF)}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BFF, env=env, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]


@pytest.fixture(scope="module")
def banco():
    base = make_url(URL)
    assert base.host in ("127.0.0.1", "localhost"), "o teste só roda num Postgres local e descartável"
    nome = f"gs_central_teste_{secrets.token_hex(4)}"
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
    """Uma empresa, duas contas, um gatilho LIGADO com uma versão, um envio e uma tentativa e a auditoria."""
    from app.models.empresa import Empresa
    from app.models.user import Perfil, User
    from app.services.central import config, versoes

    motor = create_engine(banco)
    Sessao = sessionmaker(bind=motor)
    with Sessao() as db:
        emp = Empresa(nome="Splendor O&M")
        db.add(emp)
        db.flush()
        g1 = User(apelido="g1", nome="G1", perfil=Perfil.GESTOR_EMPRESA, empresa_id=emp.id, senha_hash="x",
                  telefone="+5516999990001")
        db.add(g1)
        db.commit()
        cfg = config.rascunho()
        cfg["destinatarios"] = [{"user_id": g1.id, "canais": ["telegram"]}]
        g = versoes.criar(db, emp.id, g1, cfg, "primeiro rascunho")
        versoes.nova_versao(db, g, g1, {**cfg, "ligado": True}, "ligar para o teste", base=1)
        db.execute(text("INSERT INTO gs_central_envios (gatilho_id, versao_id, empresa_id, agendado_para, "
                        "destinatario_id, canal, estado) VALUES (:g, :v, :e, now(), :u, 'telegram', 'enviado')"),
                   {"g": g.id, "v": g.versao_atual_id, "e": emp.id, "u": g1.id})
        envio = db.execute(text("SELECT id FROM gs_central_envios")).scalar()
        db.execute(text("INSERT INTO gs_central_tentativas (envio_id, n, fase, canal, em) "
                        "VALUES (:e, 1, 'iniciada', 'telegram', now())"), {"e": envio})
        db.execute(text("INSERT INTO gs_central_canais_historico (chave, em, por_nome, habilitado_antes, "
                        "habilitado_depois, motivo) VALUES ('push', now(), 'G1', false, true, 'push pronto')"))
        db.commit()
        ids = {"empresa": emp.id, "user": g1.id, "gatilho": g.id}
    yield motor, Sessao, ids
    motor.dispose()


@pytest.mark.parametrize("sql", [
    "UPDATE gs_central_versoes SET motivo = 'x'",
    "DELETE FROM gs_central_versoes",
    "TRUNCATE gs_central_versoes CASCADE",
    "UPDATE gs_central_auditoria SET motivo = 'x'",
    "DELETE FROM gs_central_auditoria",
    "TRUNCATE gs_central_auditoria",
    "UPDATE gs_central_tentativas SET resultado = 'aceita'",
    "DELETE FROM gs_central_tentativas",
    "TRUNCATE gs_central_tentativas",
    "UPDATE gs_central_canais_historico SET motivo = 'x'",
    "DELETE FROM gs_central_canais_historico",
    "TRUNCATE gs_central_canais_historico",
])
def test_as_tabelas_so_de_acrescimo_recusam_mudar_e_apagar(dados, sql):
    motor, _, _ = dados
    with motor.connect() as c:
        with pytest.raises(DBAPIError, match="só de acréscimo"):
            c.execute(text(sql))
        c.rollback()
    with motor.connect() as c:                             # e nada mudou
        assert c.execute(text("SELECT count(*) FROM gs_central_versoes")).scalar() == 2
        assert c.execute(text("SELECT count(*) FROM gs_central_auditoria")).scalar() == 2


def test_a_conferencia_da_cadeia_fecha_e_acusa_com_o_trigger_desligado(dados):
    from app.services.central import auditoria

    motor, Sessao, ids = dados
    with Sessao() as db:
        assert auditoria.conferir(db, ids["empresa"])["integra"] is True
    with motor.begin() as c:                               # o dono do banco desliga o trigger e adultera
        c.execute(text("ALTER TABLE gs_central_auditoria DISABLE TRIGGER gs_central_auditoria_so_acrescimo"))
        c.execute(text("UPDATE gs_central_auditoria SET motivo = 'adulterado' WHERE id = "
                       "(SELECT min(id) FROM gs_central_auditoria)"))
        c.execute(text("ALTER TABLE gs_central_auditoria ENABLE TRIGGER gs_central_auditoria_so_acrescimo"))
    with Sessao() as db:
        r = auditoria.conferir(db, ids["empresa"])
        assert r["integra"] is False and "alterada" in r["motivo"]
    with motor.begin() as c:                               # devolve o original (o teste seguinte confere a cadeia)
        c.execute(text("ALTER TABLE gs_central_auditoria DISABLE TRIGGER gs_central_auditoria_so_acrescimo"))
        c.execute(text("UPDATE gs_central_auditoria SET motivo = 'primeiro rascunho' WHERE id = "
                       "(SELECT min(id) FROM gs_central_auditoria)"))
        c.execute(text("ALTER TABLE gs_central_auditoria ENABLE TRIGGER gs_central_auditoria_so_acrescimo"))


def test_a_auditoria_concorrente_nao_bifurca_a_cadeia(dados, monkeypatch):
    """Duas sessões leem a MESMA ponta (b leu antes de a gravar): b bate na única (empresa, hash_anterior), relê a
    ponta e grava depois de a — a cadeia segue uma só."""
    from app.models.user import User
    from app.services.central import auditoria

    _, Sessao, ids = dados
    with Sessao() as a, Sessao() as b:
        ua, ub = a.get(User, ids["user"]), b.get(User, ids["user"])
        ponta_velha = auditoria._fim(b, ids["empresa"])
        auditoria.registrar(a, empresa_id=ids["empresa"], acao="previa", por=ua, gatilho_id=ids["gatilho"])
        a.commit()
        lidas = []
        real = auditoria._fim

        def _fim(db, empresa_id):                         # a 1ª leitura de b é a de antes de a gravar
            lidas.append(1)
            return ponta_velha if len(lidas) == 1 else real(db, empresa_id)

        monkeypatch.setattr(auditoria, "_fim", _fim)
        auditoria.registrar(b, empresa_id=ids["empresa"], acao="previa", por=ub, gatilho_id=ids["gatilho"])
        b.commit()
        assert len(lidas) == 2                            # bateu na única e releu
    with Sessao() as db:
        assert auditoria.conferir(db, ids["empresa"]) == {"integra": True, "linhas": 4, "quebra_id": None,
                                                          "motivo": None}


def test_downgrade_e_upgrade_de_novo_limpos(banco, dados):
    motor, _, _ = dados
    motor.dispose()
    _alembic(banco, "downgrade", "7f1c93ab52de")
    with create_engine(banco).connect() as c:
        tabelas = set(c.execute(text("SELECT tablename FROM pg_tables WHERE tablename LIKE 'gs_central_%'"))
                      .scalars().all())
        funcao = c.execute(text("SELECT count(*) FROM pg_proc WHERE proname = 'gs_so_acrescimo'")).scalar()
    assert tabelas == set() and funcao == 0
    _alembic(banco, "upgrade", "head")


def test_a_migracao_semeia_os_canais_so_o_telegram_ligado(banco):
    motor = create_engine(banco)
    with motor.connect() as c:
        linhas = dict(c.execute(text("SELECT chave, habilitado FROM gs_central_canais")).all())
    motor.dispose()
    assert linhas == {"telegram": True, "whatsapp": False, "email": False, "sms": False, "push": False}


def test_dois_processos_reivindicam_ao_mesmo_tempo_sem_pegar_o_mesmo_envio(banco):
    """No Postgres de verdade: duas sessões reivindicam a mesma fila AO MESMO TEMPO; cada envio vai a uma só, e o
    INSERT repetido do mesmo horário é barrado pela única."""
    import threading
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import sessionmaker

    from app.models.central import CentralEnvio
    from app.models.empresa import Empresa
    from app.models.user import Perfil, User
    from app.services.central import config, versoes
    from app.services.central import motor as central

    motor_bd = create_engine(banco)
    Sessao = sessionmaker(bind=motor_bd)
    base = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
    with Sessao() as db:
        emp = Empresa(nome="Concorrência O&M")
        db.add(emp)
        db.flush()
        u = User(apelido="conc", nome="Conc", perfil=Perfil.GESTOR_EMPRESA, empresa_id=emp.id, senha_hash="x")
        db.add(u)
        db.commit()
        cfg = config.rascunho()
        cfg["destinatarios"] = [{"user_id": u.id, "canais": ["telegram"]}]
        g = versoes.criar(db, emp.id, u, cfg, "primeiro rascunho")
        for i in range(40):
            db.add(CentralEnvio(gatilho_id=g.id, versao_id=g.versao_atual_id, empresa_id=emp.id,
                                agendado_para=base + timedelta(minutes=i), destinatario_id=u.id, canal="telegram",
                                estado="agendado"))
        db.commit()
        repetido = CentralEnvio(gatilho_id=g.id, versao_id=g.versao_atual_id, empresa_id=emp.id, agendado_para=base,
                                destinatario_id=u.id, canal="telegram", estado="agendado")
        assert central._inserir(db, repetido) is False
        db.commit()
    agora = base + timedelta(hours=1)
    pegos: list[list[int]] = [[], []]
    largada = threading.Barrier(2)

    def um(i):
        with Sessao() as db:
            largada.wait()
            pegos[i] = [e for e in central.candidatos(db, agora) if central.reivindicar(db, e, agora)]

    fios = [threading.Thread(target=um, args=(i,)) for i in (0, 1)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    motor_bd.dispose()
    assert not set(pegos[0]) & set(pegos[1])
    assert len(pegos[0]) + len(pegos[1]) == 40
