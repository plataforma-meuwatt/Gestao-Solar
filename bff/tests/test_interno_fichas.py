"""As fichas dos dispositivos pela porta da máquina (`PUT`/`GET /api/v1/interno/maquina/usinas/{gs}/fichas`, o pulso e
as revisões), pela porta HTTP de verdade: só a chave do sistema, sem pessoa. Tudo nasce desligado; o corpo tem teto e é
lido à mão; cada ficha tem a resposta dela e o pedido responde 200 mesmo com todas recusadas; a mesma ficha de novo é
`igual` e não gasta `rev`; a ordem é a do `generated_at` (a mais velha não passa por cima, nem com duas sessões); a
remoção deixa uma marca para quem lê pelo `rev`; a ficha do meuPlano fica no NÓ e atravessa a troca de nó sem perder
nada; gravar ficha nunca mexe no índice; e a usina sem ficha se comporta exatamente como antes."""
import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

from app.api.v1 import empresa_dispositivos, interno_fichas
from app.core.config import get_settings
from app.core.db import Base, get_db
from app.main import app
from app.models.acesso import AcessoGS
from app.models.empresa import Empresa
from app.models.plant import DeviceCard, DeviceCardRev, DeviceCardSync, DeviceLink, PlantLink
from app.models.user import Perfil, User
from app.services import acessos, fichas

CHAVES = {"meuguarda": "chave-mg", "meuwatt": "chave-mw", "meuplano": "chave-mp", "termovision": "chave-tv"}
#: os instantes das fichas são contados a partir de duas horas atrás (o relógio da máquina do teste é o do GS)
T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
LISTA = [{"ref": "trafo:41", "tipo": "transformador", "nome": "TR-01", "pai": None},
         {"ref": "inv:412", "tipo": "inversor", "nome": "INV-03", "pai": "trafo:41"},
         {"ref": "inv:413", "tipo": "inversor", "nome": "INV-04", "pai": "trafo:41"},
         {"ref": "str:412:5", "tipo": "string", "nome": "String 5", "pai": "inv:412"},
         {"ref": "rele:7", "tipo": "rele", "nome": "Relé 7", "pai": "trafo:41"}]


def _t(minutos: float = 0) -> str:
    return (T0 + timedelta(minutes=minutos)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def db():
    from sqlalchemy.pool import StaticPool
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessao = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    sessao.add(DeviceCardRev(id=1, rev=0))                 # a linha do contador é da migração, não do `create_all`
    sessao.commit()
    try:
        yield sessao
    finally:
        sessao.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def http(db, monkeypatch):
    for s, chave in CHAVES.items():
        monkeypatch.setattr(get_settings(), f"{s}_chave_interna", chave)
    monkeypatch.setattr(get_settings(), "fichas_gravar", True)
    monkeypatch.setattr(get_settings(), "fichas_ler", True)
    monkeypatch.setattr(acessos, "_ultimos", {})           # o agrupamento do registro é da memória do processo
    monkeypatch.setattr(interno_fichas.random, "random", lambda: 1.0)   # a limpeza só roda quando o teste chama
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def c(db, http):
    """Ibitinga (nos três sistemas) com um transformador, dois inversores, uma string e um relé, os inversores e a
    string com nó do meuPlano; Ouro Fino (só no meuWatt) com um inversor; e uma usina só do meuPlano."""
    a = Empresa(nome="Splendor O&M")
    db.add(a)
    db.commit()
    ib = PlantLink(nome="Ibitinga", empresa_id=a.id, mw_plant_slug="ibitinga", mp_usina_id=7, tv_codigo="dv96wz32")
    of = PlantLink(nome="Ouro Fino", empresa_id=a.id, mw_plant_slug="ouro-fino")
    so_mp = PlantLink(nome="Só no meuPlano", empresa_id=a.id, mp_usina_id=9)
    db.add_all([ib, of, so_mp])
    db.commit()
    assert http.put(_disp(ib), headers=_h(), json={"dispositivos": LISTA}).status_code == 200
    assert http.put(_disp(of), headers=_h(), json={"dispositivos": [
        {"ref": "inv:500", "tipo": "inversor", "nome": "INV-01", "pai": None}]}).status_code == 200
    assert http.put(_disp(ib) + "/nos", headers=_h("meuplano"), json={"nos": [
        {"ref": "inv:412", "node_id": 88213}, {"ref": "inv:413", "node_id": 88214},
        {"ref": "str:412:5", "node_id": 90377}]}).status_code == 200
    db.expire_all()
    gd = {x.mw_ref: x.id for x in db.query(DeviceLink)}
    return dict(ib=ib, of=of, so_mp=so_mp, gd=gd, empresa=a)


def _h(sistema="meuwatt", chave=None, **mais):
    return {"X-Sistema": sistema, "X-Chave-Interna": chave or CHAVES[sistema], **mais}


def _disp(usina) -> str:
    return f"/api/v1/interno/maquina/usinas/{usina.id}/dispositivos"


def _url(usina) -> str:
    return f"/api/v1/interno/maquina/usinas/{usina.id if isinstance(usina, PlantLink) else usina}/fichas"


PULSO = "/api/v1/interno/maquina/fichas/pulso"
REVISOES = "/api/v1/interno/maquina/fichas/revisoes"


def _fi(ref="inv:412", fatos=None, em=None, **mais) -> dict:
    return {"v": 1, "ref": ref, "generated_at": em or _t(), "facts": {"down": True} if fatos is None else fatos, **mais}


def _fora(ref="inv:412", em=None) -> dict:
    return {"v": 1, "ref": ref, "generated_at": em or _t(), "removed": True}


def _put(http, usina, fichas_, sistema="meuwatt", **corpo):
    return http.put(_url(usina), headers=_h(sistema), json={"fichas": fichas_, **corpo})


def _ler(http, usina, quem="meuwatt", **params) -> dict:
    r = http.get(_url(usina), headers=_h(quem), params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _guardada(db, ref, sistema="meuwatt") -> DeviceCard | None:
    db.expire_all()
    return db.query(DeviceCard).filter_by(ref=ref, sistema=sistema).one_or_none()


def _volta(db, usina, sistema="meuwatt") -> DeviceCardSync | None:
    db.expire_all()
    return db.get(DeviceCardSync, (usina.id, sistema))


def _marcas_do_indice(db) -> tuple:
    """O `atualizado_em` de cada dispositivo e de cada usina, como está escrito no banco."""
    db.rollback()
    return (db.execute(text("SELECT id, atualizado_em FROM gs_device_links ORDER BY id")).all(),
            db.execute(text("SELECT id, atualizado_em FROM gs_plant_links ORDER BY id")).all())


# --------------------------------------------------------------------------- desligado, a chave e quem entra
def test_tudo_nasce_desligado_e_desligado_nao_toca_tabela(http, c, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "fichas_gravar", False)
    monkeypatch.setattr(get_settings(), "fichas_ler", False)
    for r in (_put(http, c["ib"], [_fi()]), http.put(PULSO, headers=_h("meuplano"), json={"usinas": [c["ib"].id]}),
              http.get(REVISOES, headers=_h()), http.get(_url(c["ib"]), headers=_h())):
        assert (r.status_code, r.json()["detail"]) == (503, "As fichas ainda não estão ligadas.")
    assert db.query(DeviceCard).count() == 0 and db.query(DeviceCardSync).count() == 0
    assert db.get(DeviceCardRev, 1).rev == 0
    # cada chave liga só o lado dela
    monkeypatch.setattr(get_settings(), "fichas_gravar", True)
    assert _put(http, c["ib"], []).status_code == 200
    assert http.get(REVISOES, headers=_h()).status_code == 503


def test_a_chave_errada_o_meuguarda_e_quem_ainda_nao_grava(http, c, monkeypatch):
    for chamada in (lambda h: http.put(_url(c["ib"]), headers=h, json={"fichas": []}),
                    lambda h: http.put(PULSO, headers=h, json={"usinas": []}),
                    lambda h: http.get(REVISOES, headers=h), lambda h: http.get(_url(c["ib"]), headers=h)):
        r = chamada(_h(chave="errada"))
        assert (r.status_code, r.json()["detail"]) == (401, "Chave inválida.")
        r = chamada(_h("meuguarda"))
        assert (r.status_code, r.json()["detail"]) == (
            403, "Este sistema usa as usinas do GS: não tem usina ligada a ele.")
    # o TermoVision lê desde já, e só grava quando entra em FICHAS_SISTEMAS
    r = _put(http, c["ib"], [_fi()], "termovision")
    assert (r.status_code, r.json()["detail"]) == (403, "As fichas ainda não recebem do TermoVision.")
    assert http.put(PULSO, headers=_h("termovision"), json={"usinas": []}).status_code == 403
    assert http.get(REVISOES, headers=_h("termovision")).status_code == 200
    assert http.get(_url(c["ib"]), headers=_h("termovision")).status_code == 200
    monkeypatch.setattr(get_settings(), "fichas_sistemas", "meuwatt,meuplano,termovision")
    r = _put(http, c["ib"], [_fi("str:412:5", {"last_flight_date": "2026-11-03"})], "termovision")
    assert r.status_code == 200 and r.json()["resultados"][0]["status"] == "aceita"
    # a ficha do TermoVision fica no dispositivo, pela grafia padrão
    assert _guardada(http.app.dependency_overrides[get_db](), "str:412:5", "termovision").device_link_id == c["gd"]["str:412:5"]


def test_a_usina_que_nao_existe_ou_nao_e_do_sistema(http, c):
    for r in (_put(http, c["of"], [_fi("node:1")], "meuplano"), _put(http, c["so_mp"], [_fi()]),
              _put(http, 99999, [_fi()]), http.get(_url(c["of"]), headers=_h("meuplano")),
              http.get(_url(99999), headers=_h())):
        assert (r.status_code, r.json()["detail"]) == (404, "Pessoa ou usina não encontrada.")


# --------------------------------------------------------------------------- o corpo: o teto e o formato
def test_sem_content_length_e_o_teto_do_corpo(http, c, db, monkeypatch):
    r = http.put(_url(c["ib"]), headers=_h(), content=iter([b'{"fichas": []}']))      # em pedaços: sem Content-Length
    assert (r.status_code, r.json()["detail"]) == (411, "Mande o Content-Length.")
    r = http.put(PULSO, headers=_h("meuplano"), content=iter([b'{"usinas": []}']))
    assert r.status_code == 411
    monkeypatch.setattr(get_settings(), "fichas_teto_corpo", 200)
    r = _put(http, c["ib"], [_fi(fatos={"unit_model": "x" * 100})] * 3)
    assert (r.status_code, r.json()["detail"]) == (413, "Pedido grande demais para as fichas.")
    # o cabeçalho que mente para baixo: a conta dos bytes que chegam também corta
    corpo = json.dumps({"fichas": [_fi(fatos={"unit_model": "x" * 100})] * 3}).encode()
    r = http.put(_url(c["ib"]), headers=_h(**{"Content-Length": "50"}), content=corpo)
    assert r.status_code == 413
    r = http.put(_url(c["ib"]), headers=_h(**{"Content-Length": "muito"}), content=b"{}")
    assert r.status_code == 422
    assert db.query(DeviceCard).count() == 0
    r = http.put(PULSO, headers=_h("meuplano"), content=b'{"usinas": [' + b"1," * 40_000 + b"1]}")
    assert r.status_code == 413


def test_o_corpo_fora_do_formato(http, c, db):
    frase = "Corpo fora do formato das fichas."
    for corpo in (b"isto nao e json", b"[1, 2]", b'"texto"', b'{"fichas": {}}', b'{"evento": false}',
                  b'{"fichas": [], "evento": "sim"}', b'{"fichas": [], "outra": 1}', b'{"fichas": [1]}',
                  b'{"fichas": [null]}', b"[" * 100_000, b"\xff\xfe"):
        r = http.put(_url(c["ib"]), headers=_h(), content=corpo)
        assert (r.status_code, r.json()["detail"]) == (422, frase), corpo[:30]
    r = _put(http, c["ib"], [_fi()] * 501)
    assert (r.status_code, r.json()["detail"]) == (422, frase)
    assert db.query(DeviceCard).count() == 0
    r = _put(http, c["ib"], [_fi(f"str:412:{i}") for i in range(500)])                # 500 cabem (e são recusadas uma a uma)
    assert r.status_code == 200 and r.json()["recusadas"] == 499 and r.json()["aceitas"] == 1


def test_a_ordem_das_recusas_do_pedido(http, c, monkeypatch):
    # a chave errada responde antes de o corpo ser olhado
    r = http.put(_url(c["ib"]), headers=_h(chave="errada"), content=iter([b"lixo"]))
    assert r.status_code == 401
    r = http.put(PULSO, headers=_h("meuplano", chave="errada"), content=b'{"usinas": ["x"]}')
    assert r.status_code == 401
    r = http.put(_url(c["ib"]), headers=_h("termovision"), content=b"lixo")           # 403 antes do 422
    assert r.status_code == 403
    r = http.put(_url(99999), headers=_h(), content=b"lixo")                           # 422 antes do 404
    assert r.status_code == 422
    monkeypatch.setattr(get_settings(), "fichas_teto_corpo", 10)
    monkeypatch.setattr(get_settings(), "fichas_gravar", False)
    assert _put(http, c["ib"], [_fi()] * 5).status_code == 503                         # desligado antes do 413


# --------------------------------------------------------------------------- o lote: cada ficha com a resposta dela
def test_o_lote_misturado_responde_200_com_cada_ficha(http, c, db):
    gd = c["gd"]
    r = _put(http, c["ib"], [
        _fi("inv:412", {"unit_serial": "HV2250123456", "reading_ok": True, "down": True, "down_since_at": _t(-300),
                        "down_cause": "zero_active_power", "breakdown_id": 136412}, gd=f"GD-{gd['inv:412']:06d}",
            links=[{"rel": "device", "title": "INV-03 no MeuWatt", "url": "https://app.meuwatt.com.br/ib/412"}]),
        _fi("str:412:5", {"verdict": "zero", "no_current_since_date": "2026-11-28", "muted": False}),
        _fi("usina", {"collector_online": True, "collector_seen_at": None}),
        _fi("inv:999", {"down": False}),
        _fi("rele:7", {"trip_active": False, "open_loss_kwh": 12.5}),
        _fi("inv:500", {"down": False}),                   # é de Ouro Fino
        _fi("inv:413", {"down": False}, gd=gd["inv:412"]),
        {"v": 1, "ref": "trafo:41", "generated_at": _t(), "facts": {}, "nota": "x"},
    ])
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["resultados"] == [
        {"ref": "inv:412", "gd": gd["inv:412"], "status": "aceita", "rev": 1},
        {"ref": "str:412:5", "gd": gd["str:412:5"], "status": "aceita", "rev": 2},
        {"ref": "usina", "gd": None, "status": "aceita", "rev": 3},
        {"ref": "inv:999", "gd": None, "status": "recusada", "motivo": "unknown_device",
         "detalhe": "A referência inv:999 não é de dispositivo desta usina."},
        {"ref": "rele:7", "gd": gd["rele:7"], "status": "aceita", "rev": 4,
         "avisos": [{"chave": "open_loss_kwh", "motivo": "forbidden_key"}]},
        {"ref": "inv:500", "gd": None, "status": "recusada", "motivo": "unknown_device",
         "detalhe": "A referência inv:500 não é de dispositivo desta usina."},
        {"ref": "inv:413", "gd": gd["inv:413"], "status": "recusada", "motivo": "gd_mismatch",
         "detalhe": "O gd mandado não é o do dispositivo de inv:413."},
        {"ref": "trafo:41", "gd": None, "status": "recusada", "motivo": "bad_envelope",
         "detalhe": "A ficha não está no formato (campos: v, ref, generated_at, facts, links, gd, system, removed)."}]
    assert {k: corpo[k] for k in ("aceitas", "iguais", "removidas", "recusadas", "versoes")} == {
        "aceitas": 4, "iguais": 0, "removidas": 0, "recusadas": 4, "versoes": [1]}
    assert db.query(DeviceCard).count() == 4 and db.get(DeviceCardRev, 1).rev == 4
    rele = _guardada(db, "rele:7")
    assert rele.fatos == {"trip_active": False}            # o número comercial não entrou
    assert (rele.device_link_id, rele.no_id, rele.plant_link_id, rele.v) == (gd["rele:7"], None, c["ib"].id, 1)
    usina = _guardada(db, "usina")
    assert (usina.device_link_id, usina.no_id) == (None, None)
    assert _guardada(db, "inv:412").links == [
        {"rel": "device", "title": "INV-03 no MeuWatt", "url": "https://app.meuwatt.com.br/ib/412"}]


def test_a_mesma_ficha_de_novo_e_igual_e_nao_gasta_rev(http, c, db):
    lote = [_fi("inv:412", {"down": True, "muted": False}), _fi("usina", {"collector_online": True})]
    assert _put(http, c["ib"], lote).json()["aceitas"] == 2
    antes = _guardada(db, "inv:412")
    rev, mudou, recebida = antes.rev, antes.mudou_em, antes.recebida_em
    # as chaves em outra ordem e o `generated_at` mais novo: o conteúdo é o mesmo
    de_novo = [_fi("inv:412", {"muted": False, "down": True}, em=_t(5)), _fi("usina", {"collector_online": True}, em=_t(5))]
    corpo = _put(http, c["ib"], de_novo).json()
    assert corpo["resultados"] == [{"ref": "inv:412", "gd": c["gd"]["inv:412"], "status": "igual"},
                                   {"ref": "usina", "gd": None, "status": "igual"}]
    assert (corpo["aceitas"], corpo["iguais"]) == (0, 2)
    depois = _guardada(db, "inv:412")
    assert (depois.rev, depois.mudou_em) == (rev, mudou) and db.get(DeviceCardRev, 1).rev == 2
    assert depois.recebida_em > recebida                   # chegou de novo: só isto e o `gerada_em` andam
    assert fichas.iso(depois.gerada_em) == _t(5)
    # o conteúdo que muda ganha `rev` novo, na ordem do lote
    corpo = _put(http, c["ib"], [_fi("usina", {"collector_online": False}, em=_t(6)),
                                 _fi("inv:412", {"down": False}, em=_t(6))]).json()
    assert [(r["ref"], r["rev"]) for r in corpo["resultados"]] == [("usina", 3), ("inv:412", 4)]


def test_o_generated_at_decide_a_ordem(http, c, db):
    assert _put(http, c["ib"], [_fi(fatos={"down": True}, em=_t(31))]).json()["aceitas"] == 1
    r = _put(http, c["ib"], [_fi(fatos={"down": False}, em=_t(20))]).json()["resultados"][0]
    assert r == {"ref": "inv:412", "gd": c["gd"]["inv:412"], "status": "recusada", "motivo": "older_than_stored",
                 "detalhe": "O GS já guarda uma ficha mais nova de inv:412."}
    assert _guardada(db, "inv:412").fatos == {"down": True} and db.get(DeviceCardRev, 1).rev == 1
    # nem a mesma ficha mais velha passa (o `gerada_em` não anda para trás)
    assert _put(http, c["ib"], [_fi(fatos={"down": True}, em=_t(20))]).json()["resultados"][0]["motivo"] == "older_than_stored"
    # o MESMO instante passa (à noite o meuWatt repete o carimbo): o conteúdo novo entra, o mesmo é igual
    assert _put(http, c["ib"], [_fi(fatos={"down": True}, em=_t(31))]).json()["iguais"] == 1
    assert _put(http, c["ib"], [_fi(fatos={"down": False}, em=_t(31))]).json()["aceitas"] == 1
    # o relógio de quem grava pode estar até 5 min à frente; mais do que isso, não
    agora = datetime.now(UTC).replace(microsecond=0)
    r = _put(http, c["ib"], [_fi("inv:413", em=(agora + timedelta(seconds=200)).isoformat()),
                             _fi("rele:7", em=(agora + timedelta(seconds=420)).isoformat())]).json()["resultados"]
    assert (r[0]["status"], r[1]["motivo"]) == ("aceita", "generated_at_future")
    assert r[1]["detalhe"] == "generated_at está mais de 5 minutos à frente do relógio do GS."


def test_a_ficha_mais_velha_nao_passa_por_cima_com_duas_sessoes(tmp_path, monkeypatch):
    """A guarda da ordem é do BANCO, não da leitura: a sessão A lê a ficha guardada; a sessão B grava uma mais nova e
    confirma; A segue com o que leu e tenta gravar a mais velha. O `UPDATE … WHERE gerada_em <= :a_que_chegou` não
    acha linha: a de A é recusada e fica a de B."""
    engine = create_engine(f"sqlite:///{tmp_path / 'fichas.db'}")
    Base.metadata.create_all(engine)
    sessoes = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    a, b = sessoes(), sessoes()
    try:
        usina = PlantLink(nome="Ibitinga", mw_plant_slug="ibitinga")
        a.add_all([usina, DeviceCardRev(id=1, rev=0)])
        a.commit()
        a.add(DeviceLink(plant_link_id=usina.id, tipo="inversor", nome="INV-03", mw_ref="inv:412"))
        a.commit()
        plant_id, agora = usina.id, T0 + timedelta(hours=1)
        assert fichas.gravar(a, "meuwatt", usina, [_fi(fatos={"n": 0}, em=_t(0))], False, agora)["aceitas"] == 1
        a.commit()
        a.refresh(usina)

        de_verdade, da_b = fichas._guardadas, []

        def com_a_corrida(db, plant, sistema, refs):
            visto = de_verdade(db, plant, sistema, refs)   # o que A enxerga: a ficha do minuto 0
            if db is a and not da_b:                       # ...e, antes de A decidir, B grava a do minuto 31 e confirma
                da_b.append(None)
                da_b[0] = fichas.gravar(b, "meuwatt", b.get(PlantLink, plant), [_fi(fatos={"n": 31}, em=_t(31))],
                                        False, agora)
                b.commit()
            return visto
        monkeypatch.setattr(fichas, "_guardadas", com_a_corrida)
        feito = fichas.gravar(a, "meuwatt", usina, [_fi(fatos={"n": 20}, em=_t(20))], False, agora)
        a.commit()

        assert da_b[0]["resultados"][0] == {"ref": "inv:412", "gd": 1, "status": "aceita", "rev": 2}
        assert feito["resultados"][0]["status"] == "recusada"
        assert feito["resultados"][0]["motivo"] == "older_than_stored"
        assert (feito["aceitas"], feito["recusadas"]) == (0, 1)
        a.expire_all()
        guardada = a.query(DeviceCard).filter_by(plant_link_id=plant_id, ref="inv:412").one()
        assert guardada.fatos == {"n": 31} and fichas.iso(guardada.gerada_em) == _t(31)
        assert guardada.rev == 2                           # o `rev` que A tirou (3) ficou sem uso: não aparece na ficha
        assert a.query(DeviceCard).count() == 1
    finally:
        a.close()
        b.close()
        engine.dispose()


def test_a_trava_e_a_primeira_instrucao_da_gravacao(c, db):
    usina = db.get(PlantLink, c["ib"].id)
    db.refresh(usina)
    instrucoes = []

    def anotar(conn, cursor, statement, parameters, context, executemany):
        instrucoes.append(statement)
    event.listen(db.get_bind(), "before_cursor_execute", anotar)
    try:
        fichas.gravar(db, "meuwatt", usina, [_fi()], False)
        db.commit()
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", anotar)
    assert instrucoes[0].lstrip().upper().startswith("SELECT") and "gs_device_cards_sync" in instrucoes[0]
    # no Postgres é `FOR UPDATE` (o SQLite ignora); a linha da trava nasce com "se já existe, deixa"
    no_postgres = str(fichas._alvo_da_trava(usina.id, "meuwatt").compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in no_postgres and "gs_device_cards_sync" in no_postgres
    assert "ON CONFLICT" in instrucoes[1] and "DO NOTHING" in instrucoes[1]
    # e ninguém escreve no índice: nenhuma instrução de escrita em gs_device_links nem em gs_plant_links
    escritas = [i for i in instrucoes if i.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert escritas and not any("gs_device_links" in i or "gs_plant_links" in i for i in escritas)


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"),
                    reason="só no Postgres (TEST_DATABASE_URL): a trava de linha de verdade")
def test_no_postgres_dois_lotes_cruzados_nao_travam_nem_voltam_no_tempo():
    """Dois fios gravam as mesmas duas referências em ordem trocada, 50 vezes cada: nenhum erro, nenhum deadlock, e o
    que fica é sempre a ficha de maior `generated_at`. Num esquema próprio, criado e apagado aqui."""
    import secrets
    import threading

    url, esquema = os.environ["TEST_DATABASE_URL"], f"fichas_teste_{secrets.token_hex(4)}"
    raiz = create_engine(url)
    with raiz.begin() as con:
        con.execute(text(f'CREATE SCHEMA "{esquema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={esquema}"})
    try:
        Base.metadata.create_all(engine)
        sessoes = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        with sessoes() as s:
            usina = PlantLink(nome="Ibitinga", mw_plant_slug="ibitinga")
            s.add_all([usina, DeviceCardRev(id=1, rev=0)])
            s.commit()
            s.add_all([DeviceLink(plant_link_id=usina.id, tipo="inversor", nome=f"INV-{n}", mw_ref=f"inv:{n}")
                       for n in (1, 2)])
            s.commit()
            plant_id = usina.id
        erros = []

        def fio(qual: int):
            refs = ("inv:1", "inv:2") if qual == 0 else ("inv:2", "inv:1")
            try:
                for i in range(50):
                    n = 2 * i + qual
                    with sessoes() as s:
                        fichas.gravar(s, "meuwatt", s.get(PlantLink, plant_id),
                                      [_fi(r, {"n": n}, em=_t(n / 60)) for r in refs], False)
                        s.commit()
            except Exception as exc:  # noqa: BLE001
                erros.append(exc)
        fios = [threading.Thread(target=fio, args=(q,)) for q in (0, 1)]
        for f in fios:
            f.start()
        for f in fios:
            f.join(timeout=120)
        assert not erros and not any(f.is_alive() for f in fios)
        with sessoes() as s:
            assert {x.ref: x.fatos for x in s.query(DeviceCard)} == {"inv:1": {"n": 99}, "inv:2": {"n": 99}}
    finally:
        engine.dispose()
        with raiz.begin() as con:
            con.execute(text(f'DROP SCHEMA "{esquema}" CASCADE'))
        raiz.dispose()


def test_a_remocao_deixa_a_marca(http, c, db):
    gd = c["gd"]["inv:412"]
    assert _put(http, c["ib"], [_fi(em=_t(10))]).json()["aceitas"] == 1
    # a remoção mais velha que a ficha guardada é recusada
    assert _put(http, c["ib"], [_fora(em=_t(5))]).json()["resultados"][0]["motivo"] == "older_than_stored"
    corpo = _put(http, c["ib"], [_fora(em=_t(11))]).json()
    assert corpo["resultados"] == [{"ref": "inv:412", "gd": gd, "status": "removida", "rev": 2}]
    assert (corpo["removidas"], corpo["aceitas"]) == (1, 0)
    marca = _guardada(db, "inv:412")
    assert (marca.removida, marca.fatos, marca.links, marca.resumo, marca.rev) == (True, None, None, "", 2)
    # de novo, e a do que o GS nunca guardou: igual, sem gastar `rev` e sem criar linha
    corpo = _put(http, c["ib"], [_fora(em=_t(12)), _fora("inv:413", em=_t(12))]).json()
    assert [r["status"] for r in corpo["resultados"]] == ["igual", "igual"]
    assert db.get(DeviceCardRev, 1).rev == 2 and _guardada(db, "inv:413") is None
    # a ficha que volta depois da remoção é uma mudança, mesmo com o conteúdo de antes
    corpo = _put(http, c["ib"], [_fi(em=_t(13))]).json()
    assert corpo["resultados"] == [{"ref": "inv:412", "gd": gd, "status": "aceita", "rev": 3}]
    assert _guardada(db, "inv:412").removida is False


def test_a_referencia_repetida_recusa_as_duas(http, c, db):
    corpo = _put(http, c["ib"], [_fi("inv:412", {"down": True}), _fi("inv:413"), _fi("inv:412", {"down": False})]).json()
    assert [(r["ref"], r["status"], r.get("motivo")) for r in corpo["resultados"]] == [
        ("inv:412", "recusada", "duplicate_ref"), ("inv:413", "aceita", None), ("inv:412", "recusada", "duplicate_ref")]
    assert corpo["resultados"][0]["detalhe"] == "A referência inv:412 veio mais de uma vez: nenhuma foi gravada."
    assert _guardada(db, "inv:412") is None


def test_a_ficha_do_meuplano_fica_no_no(http, c, db):
    gd = c["gd"]
    corpo = _put(http, c["ib"], [
        _fi("node:88213", {"work_in_progress": True, "work_in_progress_since_at": _t(-1), "open_correctives_count": 1,
                           "corrective_status": "em_andamento", "next_work_date": "2026-11-30"}),   # sem gd: o evento
        _fi("node:90377", {"work_in_progress": False}, gd=gd["str:412:5"]),
        _fi("node:88214", {"work_in_progress": False}, gd=gd["inv:412"]),             # o nó é do outro inversor
        _fi("node:555", {"work_in_progress": False}),                                 # nó sem dispositivo nesta usina
        _fi("inv:412", {"work_in_progress": False}),                                  # a grafia do meuWatt não é dele
        _fi("usina", {"work_in_progress": True, "unlinked_work_count": 1}),
    ], "meuplano", evento=True).json()
    assert [(r["ref"], r["gd"], r["status"], r.get("motivo")) for r in corpo["resultados"]] == [
        ("node:88213", gd["inv:412"], "aceita", None), ("node:90377", gd["str:412:5"], "aceita", None),
        ("node:88214", gd["inv:413"], "recusada", "gd_mismatch"), ("node:555", None, "recusada", "unknown_device"),
        ("inv:412", None, "recusada", "bad_ref"), ("usina", None, "aceita", None)]
    do_no = _guardada(db, "node:88213", "meuplano")
    assert (do_no.device_link_id, do_no.no_id) == (None, 88213)        # presa ao nó, não ao dispositivo
    assert _guardada(db, "usina", "meuplano").no_id is None
    # o system do corpo, quando vem, tem de ser o da chave
    r = _put(http, c["ib"], [_fi("node:88214", system="meuwatt"), _fi("node:88213", {"work_in_progress": False},
                                                                    system="meuplano", em=_t(1))], "meuplano").json()
    assert [(x["status"], x.get("motivo")) for x in r["resultados"]] == [("recusada", "wrong_system"), ("aceita", None)]


def test_gravar_ficha_nao_mexe_no_indice(http, c, db):
    antes = _marcas_do_indice(db)
    assert antes[0] and antes[1]
    assert _put(http, c["ib"], [_fi(), _fi("usina", {"collector_online": True}), _fi("inv:999")]).status_code == 200
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True})], "meuplano", evento=True).status_code == 200
    assert _put(http, c["ib"], [_fora(em=_t(1))]).status_code == 200
    assert http.put(PULSO, headers=_h("meuplano"), json={"usinas": [c["ib"].id, c["so_mp"].id]}).status_code == 200
    assert _marcas_do_indice(db) == antes                  # byte a byte: nem dispositivo nem usina


# --------------------------------------------------------------------------- a volta, o pulso e o registro
def test_a_volta_da_rotina_e_a_do_caminho_rapido(http, c, db):
    assert _volta(db, c["ib"]) is None
    assert _put(http, c["ib"], []).json() == {"resultados": [], "aceitas": 0, "iguais": 0, "removidas": 0,
                                              "recusadas": 0, "versoes": [1]}
    volta = _volta(db, c["ib"])                            # o lote vazio é a batida da rotina
    assert volta.ultima_volta_em is not None and volta.ultimo_evento_em is None
    assert _volta(db, c["ib"], "meuplano") is None         # a volta é de cada sistema
    # o evento marca só o caminho rápido: a rotina parada continua aparecendo parada
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True})], "meuplano", evento=True).status_code == 200
    volta = _volta(db, c["ib"], "meuplano")
    assert volta.ultimo_evento_em is not None and volta.ultima_volta_em is None
    evento = volta.ultimo_evento_em
    assert _put(http, c["ib"], [], "meuplano", evento=False).status_code == 200
    volta = _volta(db, c["ib"], "meuplano")
    assert volta.ultima_volta_em is not None and volta.ultimo_evento_em == evento
    # o lote só de recusadas também bate
    antes = _volta(db, c["ib"]).ultima_volta_em
    assert _put(http, c["ib"], [_fi("inv:999")]).json()["recusadas"] == 1
    assert _volta(db, c["ib"]).ultima_volta_em > antes


def test_o_pulso(http, c, db):
    ib, of, so_mp = c["ib"].id, c["of"].id, c["so_mp"].id
    r = http.put(PULSO, headers=_h("meuplano"), json={"usinas": [so_mp, ib, of, 99999, ib, -3, 2 ** 40]})
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["usinas"] == sorted([ib, so_mp])          # só as ligadas a quem chama
    assert corpo["ignoradas"] == sorted([of, 99999, -3, 2 ** 40]) and corpo["lido_em"].endswith("Z")
    assert _volta(db, c["ib"], "meuplano").ultimo_evento_em is not None
    assert _volta(db, c["ib"], "meuplano").ultima_volta_em is None
    assert _volta(db, c["so_mp"], "meuplano").ultimo_evento_em is not None
    assert _volta(db, c["of"], "meuplano") is None and _volta(db, c["ib"]) is None
    primeiro = _volta(db, c["ib"], "meuplano").ultimo_evento_em
    assert http.put(PULSO, headers=_h("meuplano"), json={"usinas": [ib]}).json()["usinas"] == [ib]
    assert _volta(db, c["ib"], "meuplano").ultimo_evento_em > primeiro
    assert http.put(PULSO, headers=_h("meuplano"), json={"usinas": []}).json()["usinas"] == []
    frase = "Corpo fora do formato das fichas."
    for corpo in ({"usinas": list(range(1, 2002))}, {"usinas": [1, "2"]}, {"usinas": [True]}, {"usinas": [1.0]},
                  {"usinas": 1}, {"usinas": [1], "outra": 1}, {}, [1]):
        r = http.put(PULSO, headers=_h("meuplano"), json=corpo)
        assert (r.status_code, r.json()["detail"]) == (422, frase), corpo
    assert http.put(PULSO, headers=_h("meuplano"), json={"usinas": list(range(1, 2001))}).status_code == 200
    assert db.query(AcessoGS).filter(AcessoGS.sistema == "meuplano", AcessoGS.acao == "gravacao",
                                     AcessoGS.motivo.contains("fichas")).count() == 0   # o pulso não entra no registro


def test_o_registro_de_acessos_uma_linha_por_hora(http, c, db):
    for _ in range(3):
        assert _put(http, c["ib"], [_fi()]).status_code == 200
        assert http.get(_url(c["ib"]), headers=_h()).status_code == 200
        assert http.get(REVISOES, headers=_h()).status_code == 200
    linhas = sorted((x.acao, x.motivo) for x in db.query(AcessoGS).filter(AcessoGS.motivo.contains("fichas")))
    codigo = f"GS-{c['ib'].id:04d}"
    assert linhas == [
        ("gravacao", f"meuWatt gravou pela porta da máquina (só a chave, sem pessoa): as fichas dos dispositivos da "
                     f"usina {codigo}"),
        ("leitura", f"meuWatt leu pela porta da máquina (só a chave, sem pessoa): as fichas dos dispositivos da "
                    f"usina {codigo}"),
        ("leitura", "meuWatt leu pela porta da máquina (só a chave, sem pessoa): as revisões das fichas")]


def test_sem_a_linha_do_contador_503_e_nada_gravado(http, c, db):
    db.query(DeviceCardRev).delete()
    db.commit()
    r = _put(http, c["ib"], [_fi()])
    assert (r.status_code, r.json()["detail"]) == (503, "As fichas não estão prontas neste servidor (migração).")
    assert db.query(DeviceCard).count() == 0 and _volta(db, c["ib"]) is None
    assert _put(http, c["ib"], []).status_code == 200      # sem mudança não precisa do contador: a batida passa


def test_a_ficha_que_nasceu_em_outro_pedido_agora_409(http, c, db, monkeypatch):
    usina = db.get(PlantLink, c["ib"].id)
    monkeypatch.setattr(fichas, "_guardadas", lambda *a, **k: {})      # a leitura que não viu a linha do outro pedido
    assert _put(http, usina, [_fi()]).json()["aceitas"] == 1
    r = _put(http, usina, [_fi(em=_t(1))])
    assert (r.status_code, r.json()["detail"]) == (
        409, "Outro pedido gravou as mesmas fichas agora: nada foi gravado, mande de novo.")
    monkeypatch.undo()
    assert db.query(DeviceCard).count() == 1


# --------------------------------------------------------------------------- a leitura
@pytest.fixture
def cheia(http, c):
    """Ibitinga com fichas dos dois sistemas: rev 1 a 3 do meuWatt (inversor, string, usina), 4 a 6 do meuPlano (os
    nós do inversor e da string, e a usina)."""
    assert _put(http, c["ib"], [_fi("inv:412", {"down": True}), _fi("str:412:5", {"verdict": "zero"}),
                                _fi("usina", {"collector_online": True})]).json()["aceitas"] == 3
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True}),
                                _fi("node:90377", {"work_in_progress": False}),
                                _fi("usina", {"work_in_progress": True})], "meuplano").json()["aceitas"] == 3
    return c


def test_a_leitura_inteira_so_dos_outros(http, cheia, db):
    c, gd = cheia, cheia["gd"]
    corpo = _ler(http, c["ib"])
    assert corpo["usina"] == {"gs": c["ib"].id, "codigo": f"GS-{c['ib'].id:04d}"}
    assert (corpo["rev_ate"], corpo["mais"]) == (6, False) and corpo["lido_em"].endswith("Z")
    assert [(f["sistema"], f["rev"], f["gd"]) for f in corpo["fichas"]] == [
        ("meuplano", 4, gd["inv:412"]), ("meuplano", 5, gd["str:412:5"]), ("meuplano", 6, None)]
    guardada = _guardada(db, "node:88213", "meuplano")
    assert corpo["fichas"][0] == {
        "gd": gd["inv:412"], "codigo": f"GD-{gd['inv:412']:06d}", "tipo": "inversor", "ativo": True,
        "meuwatt": {"ref": "inv:412"}, "sistema": "meuplano", "rev": 4, "removida": False,
        "recebida_em": fichas.iso(guardada.recebida_em), "mudou_em": fichas.iso(guardada.mudou_em),
        "ficha": {"v": 1, "system": "meuplano", "ref": "node:88213", "gd": f"GD-{gd['inv:412']:06d}",
                  "generated_at": _t(), "facts": {"work_in_progress": True}, "links": []}}
    da_usina = corpo["fichas"][2]                          # a ficha da usina: sem dispositivo e sem blocos de referência
    assert (da_usina["gd"], da_usina["codigo"], da_usina["tipo"], da_usina["ativo"]) == (None, None, "usina", True)
    assert "meuwatt" not in da_usina and da_usina["ficha"]["gd"] is None and da_usina["ficha"]["ref"] == "usina"
    # as voltas são as dos OUTROS sistemas
    assert set(corpo["voltas"]) == {"meuplano"}
    assert set(corpo["voltas"]["meuplano"]) == {"ultima_volta_em", "vence_s", "ultimo_evento_em", "vence_evento_s"}
    assert (corpo["voltas"]["meuplano"]["vence_s"], corpo["voltas"]["meuplano"]["vence_evento_s"]) == (10800, 180)
    # o meuPlano vê as do meuWatt, com o nó dele em cada dispositivo
    corpo = _ler(http, c["ib"], "meuplano")
    assert [(f["sistema"], f["rev"]) for f in corpo["fichas"]] == [("meuwatt", 1), ("meuwatt", 2), ("meuwatt", 3)]
    assert corpo["fichas"][0]["meuplano"] == {"node_id": 88213} and corpo["fichas"][0]["meuwatt"] == {"ref": "inv:412"}
    assert corpo["voltas"] == {"meuwatt": {"ultima_volta_em": corpo["voltas"]["meuwatt"]["ultima_volta_em"],
                                           "vence_s": 1800}}                         # o meuWatt não tem caminho rápido
    # `de=todas` traz as próprias; `sistema=` filtra um
    todas = _ler(http, c["ib"], de="todas")
    assert [f["rev"] for f in todas["fichas"]] == [1, 2, 3, 4, 5, 6] and set(todas["voltas"]) == {"meuwatt", "meuplano"}
    assert [f["rev"] for f in _ler(http, c["ib"], de="todas", sistema="meuwatt")["fichas"]] == [1, 2, 3]
    assert _ler(http, c["ib"], "termovision", sistema="termovision", de="todas")["fichas"] == []
    # a outra usina do meuWatt não tem ficha
    assert _ler(http, c["of"]) == {"usina": {"gs": c["of"].id, "codigo": f"GS-{c['of'].id:04d}"}, "fichas": [],
                                   "rev_ate": 0, "mais": False, "voltas": {}, "lido_em": _ler(http, c["of"])["lido_em"]}
    for params in ({"de": "nenhum"}, {"sistema": "meuguarda"}, {"limite": 0}, {"limite": 2001}, {"desde_rev": -1}):
        assert http.get(_url(c["ib"]), headers=_h(), params=params).status_code == 422


def test_a_leitura_parcial_traz_as_removidas_e_a_inteira_nao(http, cheia):
    c, gd = cheia, cheia["gd"]
    assert _put(http, c["ib"], [_fora("node:90377", em=_t(1)), _fi("node:88213", {"work_in_progress": False}, em=_t(1))],
                "meuplano").json()["removidas"] == 1                                  # rev 7 (remoção) e 8
    parcial = _ler(http, c["ib"], desde_rev=6)
    assert [(f["rev"], f["removida"], f["gd"]) for f in parcial["fichas"]] == [
        (7, True, gd["str:412:5"]), (8, False, gd["inv:412"])]
    assert parcial["fichas"][0]["ficha"] is None and parcial["fichas"][0]["meuwatt"] == {"ref": "str:412:5"}
    assert parcial["fichas"][1]["ficha"]["facts"] == {"work_in_progress": False}
    assert (parcial["rev_ate"], parcial["mais"]) == (8, False)
    inteira = _ler(http, c["ib"])
    assert [f["rev"] for f in inteira["fichas"]] == [6, 8] and inteira["rev_ate"] == 8


def test_o_limite_e_o_mais(http, cheia):
    c = cheia
    primeira = _ler(http, c["ib"], de="todas", limite=4)
    assert ([f["rev"] for f in primeira["fichas"]], primeira["rev_ate"], primeira["mais"]) == ([1, 2, 3, 4], 4, True)
    segunda = _ler(http, c["ib"], de="todas", limite=4, desde_rev=primeira["rev_ate"])
    assert ([f["rev"] for f in segunda["fichas"]], segunda["rev_ate"], segunda["mais"]) == ([5, 6], 6, False)
    exata = _ler(http, c["ib"], de="todas", limite=6)
    assert (len(exata["fichas"]), exata["mais"]) == (6, False)


def test_a_pagina_vazia_nao_anda_o_cursor(http, cheia):
    c = cheia
    vazia = _ler(http, c["ib"], desde_rev=50)              # nada mais novo: o cursor fica onde estava
    assert (vazia["fichas"], vazia["rev_ate"], vazia["mais"]) == ([], 50, False)
    filtrada = _ler(http, c["ib"], desde_rev=3, sistema="termovision")
    assert (filtrada["fichas"], filtrada["rev_ate"]) == ([], 3)
    assert _ler(http, c["ib"], desde_rev=0, sistema="termovision")["rev_ate"] == 0
    assert _ler(http, c["of"])["rev_ate"] == 0             # a leitura inteira vazia: zero
    assert _ler(http, c["ib"], sistema="termovision")["rev_ate"] == 0


def test_as_revisoes_da_frota(http, c, db):
    ib, of, so_mp = c["ib"].id, c["of"].id, c["so_mp"].id
    r = http.get(REVISOES, headers=_h())
    assert r.status_code == 200 and r.headers["etag"].startswith('W/"') and len(r.headers["etag"]) == 12
    corpo = r.json()
    assert [(u["gs"], u["codigo"], u["rev"], u["voltas"]) for u in corpo["usinas"]] == [
        (ib, f"GS-{ib:04d}", 0, {}), (of, f"GS-{of:04d}", 0, {})]       # só as ligadas a quem chama
    assert corpo["lido_em"].endswith("Z") and all(u["indice_em"].endswith("Z") for u in corpo["usinas"])
    assert len(corpo["usinas"][0]["indice_em"]) == len("2026-11-30T11:40:02.118304Z")
    # a usina sem dispositivo: `indice_em` nulo (é um valor, não um defeito)
    mp = http.get(REVISOES, headers=_h("meuplano")).json()["usinas"]
    assert [(u["gs"], u["indice_em"] is None) for u in mp] == [(ib, False), (so_mp, True)]
    # a ficha PRÓPRIA não anda o `rev` de quem grava; a do outro, sim
    assert _put(http, c["ib"], [_fi()]).json()["aceitas"] == 1
    assert http.get(REVISOES, headers=_h()).json()["usinas"][0]["rev"] == 0
    assert http.get(REVISOES, headers=_h("meuplano")).json()["usinas"][0]["rev"] == 1
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True})], "meuplano", evento=True).json()["aceitas"] == 1
    da_ib = http.get(REVISOES, headers=_h()).json()["usinas"][0]
    assert da_ib["rev"] == 2
    assert da_ib["voltas"] == {"meuplano": {"ultima_volta_em": None, "vence_s": 10800,
                                            "ultimo_evento_em": da_ib["voltas"]["meuplano"]["ultimo_evento_em"],
                                            "vence_evento_s": 180}}
    assert da_ib["voltas"]["meuplano"]["ultimo_evento_em"] is not None
    # a remoção também anda o `rev` (quem lê precisa saber dela)
    assert _put(http, c["ib"], [_fora("node:88213", em=_t(1))], "meuplano").json()["removidas"] == 1
    assert http.get(REVISOES, headers=_h()).json()["usinas"][0]["rev"] == 3


def test_o_etag_das_revisoes(http, c):
    primeira = http.get(REVISOES, headers=_h())
    etag = primeira.headers["etag"]
    assert http.get(REVISOES, headers=_h()).headers["etag"] == etag                  # nada mudou: o mesmo
    r = http.get(REVISOES, headers=_h(**{"If-None-Match": f"  {etag} "}))
    assert (r.status_code, r.content, r.headers["etag"]) == (304, b"", etag)
    assert http.get(REVISOES, headers=_h(**{"If-None-Match": 'W/"outro000"'})).status_code == 200
    # o pulso do meuPlano muda a resposta do meuWatt (a volta dele é o que o meuWatt vigia)
    assert http.put(PULSO, headers=_h("meuplano"), json={"usinas": [c["ib"].id]}).status_code == 200
    r = http.get(REVISOES, headers=_h(**{"If-None-Match": etag}))
    assert r.status_code == 200 and r.headers["etag"] != etag
    # e a ficha nova também
    etag = r.headers["etag"]
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True})], "meuplano").status_code == 200
    assert http.get(REVISOES, headers=_h()).headers["etag"] != etag
    # o ETag é de quem pergunta: o do meuWatt não serve ao meuPlano
    assert http.get(REVISOES, headers=_h("meuplano", **{"If-None-Match": etag})).status_code == 200


def test_o_indice_em_anda_quando_o_indice_muda(http, c):
    def indice():
        return http.get(REVISOES, headers=_h()).json()["usinas"][0]["indice_em"]
    antes = indice()
    assert _put(http, c["ib"], [_fi()]).status_code == 200                             # ficha não é índice
    assert indice() == antes
    assert http.put(_disp(c["ib"]), headers=_h(), json={"dispositivos": LISTA[:4]}).json()["ausentes"] == 1
    depois_do_ausente = indice()
    assert depois_do_ausente > antes                       # o relé ficou ausente
    assert http.put(_disp(c["ib"]) + "/nos", headers=_h("meuplano"),
                    json={"nos": [{"ref": "trafo:41", "node_id": 500}]}).json()["ligados"] == 1
    assert indice() > depois_do_ausente                    # um nó ligado


# --------------------------------------------------------------------------- o nó trocado, o nó solto e o ausente
@pytest.fixture
def dois(http, c):
    """Os dois inversores com serviço em andamento, cada ficha no nó dele (88213 em inv:412, 88214 em inv:413)."""
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True, "work_tasks_count": 1}),
                                _fi("node:88214", {"work_in_progress": True, "work_tasks_count": 4})],
                "meuplano", evento=True).json()["aceitas"] == 2
    return c


def _por_no(corpo: dict) -> dict:
    return {f["ficha"]["ref"]: (f["meuwatt"]["ref"], f["rev"], f["removida"], f["ficha"]["facts"])
            for f in corpo["fichas"] if f["ficha"]}


def _conferir_a_troca(http, c, db, indice_antes, linhas_antes):
    depois = http.get(REVISOES, headers=_h()).json()["usinas"][0]
    assert depois["indice_em"] > indice_antes and depois["rev"] == 2       # o índice avisou; nenhuma ficha mudou
    inteira = _ler(http, c["ib"])
    assert _por_no(inteira) == {"node:88213": ("inv:413", 1, False, {"work_in_progress": True, "work_tasks_count": 1}),
                                "node:88214": ("inv:412", 2, False, {"work_in_progress": True, "work_tasks_count": 4})}
    assert inteira["fichas"][0]["ficha"]["gd"] == f"GD-{c['gd']['inv:413']:06d}"      # o gd servido é o de agora
    assert _ler(http, c["ib"], desde_rev=2)["fichas"] == []                           # nenhuma marca de remoção
    db.expire_all()
    assert [(x.ref, x.rev, x.removida, x.fatos, x.mudou_em) for x in db.query(DeviceCard).order_by(DeviceCard.id)
            ] == linhas_antes                              # nenhuma linha de ficha foi tocada


def test_a_troca_de_no_pela_porta_da_maquina_nao_perde_ficha(http, dois, db):
    c = dois
    antes = http.get(REVISOES, headers=_h()).json()["usinas"][0]
    assert _por_no(_ler(http, c["ib"]))["node:88213"][0] == "inv:412"
    linhas = [(x.ref, x.rev, x.removida, x.fatos, x.mudou_em) for x in db.query(DeviceCard).order_by(DeviceCard.id)]
    r = http.put(_disp(c["ib"]) + "/nos", headers=_h("meuplano"), json={"nos": [
        {"ref": "inv:412", "node_id": 88214}, {"ref": "inv:413", "node_id": 88213}]})
    assert r.status_code == 200 and r.json()["ligados"] == 2
    _conferir_a_troca(http, c, db, antes["indice_em"], linhas)


def test_a_troca_de_no_pela_pessoa_no_oem_gs_nao_perde_ficha(http, dois, db, monkeypatch):
    c = dois
    gerente = User(apelido="gerente", nome="Gerente", perfil=Perfil.GESTOR_EMPRESA, empresa_id=c["empresa"].id)
    db.add(gerente)
    db.commit()

    class MeuPlano:
        async def nos_da_usina(self, usina_id):
            return [{"id": n, "parent_id": None, "type_code": "inversor", "code": f"INV-{n}", "display_name": f"Inv {n}",
                     "path": f"Ibitinga > Inv {n}", "display_order": n} for n in (88213, 88214)]

    async def cliente(db_, empresa_id):
        return MeuPlano()
    monkeypatch.setattr(empresa_dispositivos.integracoes, "cliente_meuplano", cliente)
    antes = http.get(REVISOES, headers=_h()).json()["usinas"][0]
    linhas = [(x.ref, x.rev, x.removida, x.fatos, x.mudou_em) for x in db.query(DeviceCard).order_by(DeviceCard.id)]
    corpo = empresa_dispositivos.NosIn(nos=[{"gd": c["gd"]["inv:412"], "node_id": 88214},
                                            {"gd": c["gd"]["inv:413"], "node_id": 88213}])
    asyncio.run(empresa_dispositivos.gravar_nos_da_usina(c["ib"].id, corpo, db, gerente))
    _conferir_a_troca(http, c, db, antes["indice_em"], linhas)


def test_o_no_solto_some_e_volta_sem_o_meuplano_gravar_de_novo(http, dois, db):
    c = dois
    nos = _disp(c["ib"]) + "/nos"
    assert http.put(nos, headers=_h("meuplano"), json={"nos": [{"ref": "inv:412", "node_id": None}]}).json()["desligados"] == 1
    inteira = _ler(http, c["ib"])                          # a ficha do nó solto não é servida
    assert list(_por_no(inteira)) == ["node:88214"] and inteira["rev_ate"] == 2
    parcial = _ler(http, c["ib"], desde_rev=0)             # na parcial vem como removida, sem dispositivo
    assert parcial["fichas"][0] == {
        "gd": None, "codigo": None, "tipo": None, "ativo": None, "meuwatt": None, "sistema": "meuplano", "rev": 1,
        "removida": True, "recebida_em": parcial["fichas"][0]["recebida_em"],
        "mudou_em": parcial["fichas"][0]["mudou_em"], "ficha": None}
    assert parcial["fichas"][1]["removida"] is False
    # o cursor é o da última linha LIDA, mesmo que ela seja a solta
    assert _ler(http, c["ib"], desde_rev=0, limite=1)["rev_ate"] == 1
    so_a_solta = _ler(http, c["ib"], limite=1)
    assert (so_a_solta["fichas"], so_a_solta["rev_ate"], so_a_solta["mais"]) == ([], 1, True)
    # a ficha segue guardada, e o meuPlano ainda pode regravá-la? não: o nó não é de dispositivo desta usina
    assert _guardada(db, "node:88213", "meuplano").removida is False
    r = _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": False}, em=_t(1))], "meuplano").json()
    assert r["resultados"][0]["motivo"] == "unknown_device"
    # ligado de novo (em outro dispositivo, até): a ficha volta como foi mandada, sem gravação nova
    assert http.put(nos, headers=_h("meuplano"), json={"nos": [{"ref": "trafo:41", "node_id": 88213}]}).json()["ligados"] == 1
    de_volta = _por_no(_ler(http, c["ib"]))
    assert de_volta["node:88213"] == ("trafo:41", 1, False, {"work_in_progress": True, "work_tasks_count": 1})
    assert db.get(DeviceCardRev, 1).rev == 2


def _ligar(db, usina, **campos) -> None:
    """O que as telas do GS fazem ao ligar, desligar ou reapontar a usina num sistema (`empresa.py`,
    `interno_termovision.desligar_mapa`): só o campo da usina muda, nenhuma ficha é tocada."""
    for campo, valor in campos.items():
        setattr(usina, campo, valor)
    db.commit()


def test_o_mapa_da_usina_cobre_todo_sistema_que_grava():
    from app.api.v1.interno_sistemas import REFERENCIA
    assert fichas.DA_USINA == REFERENCIA                    # um sistema fora do mapa teria as fichas dele escondidas


def test_a_usina_desligada_do_meuplano_nao_serve_mais_as_fichas_dele(http, cheia, db):
    ib, gd = cheia["ib"], cheia["gd"]
    antes = _ler(http, ib)
    assert [f["rev"] for f in antes["fichas"]] == [4, 5, 6] and set(antes["voltas"]) == {"meuplano"}
    volta_antes = _volta(db, ib, "meuplano").ultima_volta_em

    _ligar(db, ib, mp_usina_id=None)                       # a pessoa desligou a usina do meuPlano
    # o meuPlano não consegue mais gravar nem remover (por isso a leitura é que tem de parar de servir)
    assert _put(http, ib, [_fora("node:88213", em=_t(1))], "meuplano").status_code == 404
    inteira = _ler(http, ib)                               # nem as dos nós nem a da usina; e a volta dele some
    assert (inteira["fichas"], inteira["rev_ate"], inteira["mais"], inteira["voltas"]) == ([], 0, False, {})
    da_frota = http.get(REVISOES, headers=_h()).json()["usinas"][0]
    assert da_frota["gs"] == ib.id and da_frota["voltas"] == {}     # "o meuPlano não acompanha esta usina"
    todas = _ler(http, ib, de="todas")                     # as do meuWatt seguem como estavam
    assert [f["rev"] for f in todas["fichas"]] == [1, 2, 3] and set(todas["voltas"]) == {"meuwatt"}
    assert _ler(http, ib, sistema="meuplano")["fichas"] == []
    # na parcial vêm como removidas, cada uma no dispositivo dela, sem a ficha (quem lê pelo `rev` tira o que guardou)
    parcial = _ler(http, ib, desde_rev=3)
    assert [(f["sistema"], f["rev"], f["gd"], f["tipo"], f["removida"], f["ficha"]) for f in parcial["fichas"]] == [
        ("meuplano", 4, gd["inv:412"], "inversor", True, None), ("meuplano", 5, gd["str:412:5"], "string", True, None),
        ("meuplano", 6, None, "usina", True, None)]
    assert parcial["rev_ate"] == 6 and parcial["voltas"] == {}
    # nada foi apagado nem regravado
    assert db.get(DeviceCardRev, 1).rev == 6 and db.query(DeviceCard).filter_by(removida=False).count() == 6
    assert _guardada(db, "node:88213", "meuplano").fatos == {"work_in_progress": True}

    _ligar(db, ib, mp_usina_id=7)                          # ligada de novo: tudo volta, sem o meuPlano gravar
    depois = _ler(http, ib)
    assert depois["fichas"] == antes["fichas"] and depois["rev_ate"] == 6
    assert depois["voltas"] == antes["voltas"] and _volta(db, ib, "meuplano").ultima_volta_em == volta_antes
    assert http.get(REVISOES, headers=_h()).json()["usinas"][0]["voltas"] == antes["voltas"]
    assert db.get(DeviceCardRev, 1).rev == 6


def test_a_usina_desligada_do_termovision_nao_serve_mais_as_fichas_dele(http, cheia, db, monkeypatch):
    ib = cheia["ib"]
    monkeypatch.setattr(get_settings(), "fichas_sistemas", "meuwatt,meuplano,termovision")
    assert _put(http, ib, [_fi("inv:412", {"last_flight_date": "2026-11-03"}),
                           _fi("usina", {"flights_count": 1})], "termovision").json()["aceitas"] == 2   # rev 7 e 8
    antes = _ler(http, ib, sistema="termovision")
    assert [f["rev"] for f in antes["fichas"]] == [7, 8]
    assert antes["voltas"]["termovision"]["vence_s"] is None      # a ficha do TermoVision nunca vence pelo tempo...

    _ligar(db, ib, tv_codigo=None)                         # `desligar_mapa`
    depois = _ler(http, ib)                                # ...então sem isto seria servida como viva para sempre
    assert [f["rev"] for f in depois["fichas"]] == [4, 5, 6] and set(depois["voltas"]) == {"meuplano"}
    assert _ler(http, ib, sistema="termovision")["fichas"] == []
    assert set(http.get(REVISOES, headers=_h()).json()["usinas"][0]["voltas"]) == {"meuplano"}
    parcial = _ler(http, ib, desde_rev=6)
    assert [(f["rev"], f["removida"], f["ficha"]) for f in parcial["fichas"]] == [(7, True, None), (8, True, None)]

    _ligar(db, ib, tv_codigo="dv96wz32")                   # ligada de novo, sem gravação nova
    assert _ler(http, ib, sistema="termovision")["fichas"] == antes["fichas"]
    assert set(_ler(http, ib)["voltas"]) == {"meuplano", "termovision"} and db.get(DeviceCardRev, 1).rev == 8


def test_a_usina_reapontada_no_meuplano_nao_leva_nem_deixa_ficha(http, cheia, db):
    ib, so_mp = cheia["ib"], cheia["so_mp"]
    _ligar(db, so_mp, mw_plant_slug="so-mp")               # o meuWatt lê as duas
    _ligar(db, ib, mp_usina_id=None)                       # a usina 7 do meuPlano passa a ser a outra usina do GS
    _ligar(db, so_mp, mp_usina_id=7)
    assert (_ler(http, ib)["fichas"], _ler(http, ib)["voltas"]) == ([], {})   # a antiga não guarda a ficha da usina
    assert (_ler(http, so_mp)["fichas"], _ler(http, so_mp)["voltas"]) == ([], {})   # e a nova não herda nada


def test_a_ficha_do_dispositivo_ausente_e_servida_como_ausente(http, c, db):
    assert _put(http, c["ib"], [_fi("rele:7", {"relay_role": "protection"})]).json()["aceitas"] == 1
    assert http.put(_disp(c["ib"]), headers=_h(), json={"dispositivos": LISTA[:4]}).json()["ausentes"] == 1
    ficha = _ler(http, c["ib"], "meuplano")["fichas"][0]
    assert (ficha["meuwatt"], ficha["ativo"], ficha["removida"]) == ({"ref": "rele:7"}, False, False)
    assert ficha["ficha"]["facts"] == {"relay_role": "protection"}
    # e o sistema ainda pode gravar a ficha do ausente (ele resolve)
    assert _put(http, c["ib"], [_fi("rele:7", {"relay_role": "thermal"}, em=_t(1))]).json()["aceitas"] == 1


# --------------------------------------------------------------------------- a limpeza
def test_a_limpeza_apaga_so_o_que_passou_do_prazo(http, c, db):
    agora, gd, ib = datetime.now(UTC), c["gd"], c["ib"].id
    velho_rele = db.get(DeviceLink, gd["rele:7"])
    velho_rele.ativo, velho_rele.ausente_desde = False, agora - timedelta(days=181)
    recente = db.get(DeviceLink, gd["inv:413"])
    recente.ativo, recente.ausente_desde = False, agora - timedelta(days=179)
    db.commit()

    def ficha(ref, sistema="meuwatt", *, dispositivo=None, no=None, removida=False, mudou=1, recebida=1, rev=0):
        return DeviceCard(plant_link_id=ib, sistema=sistema, ref=ref, v=1, device_link_id=dispositivo, no_id=no,
                          gerada_em=agora, recebida_em=agora - timedelta(days=recebida),
                          mudou_em=agora - timedelta(days=mudou), rev=rev, resumo="" if removida else "x",
                          fatos=None if removida else {"down": True}, links=None if removida else [], removida=removida)
    db.add_all([
        ficha("inv:412", dispositivo=gd["inv:412"], removida=True, mudou=31, rev=1),          # removida há 31 dias: sai
        ficha("str:412:5", dispositivo=gd["str:412:5"], removida=True, mudou=29, rev=2),      # há 29: fica
        ficha("rele:7", dispositivo=gd["rele:7"], rev=3),                                     # ausente há 181 dias: sai
        ficha("inv:413", dispositivo=gd["inv:413"], rev=4),                                   # ausente há 179: fica
        ficha("node:88214", "meuplano", no=88214, rev=5),                                     # nó de ausente recente: fica
        ficha("node:700", "meuplano", no=700, recebida=31, rev=6),                            # solta há 31 dias: sai
        ficha("node:701", "meuplano", no=701, recebida=29, rev=7),                            # solta há 29: fica
        ficha("node:88213", "meuplano", no=88213, recebida=40, mudou=40, rev=8),              # velha mas LIGADA: fica
        ficha("trafo:41", dispositivo=gd["trafo:41"], mudou=400, recebida=400, rev=9),        # viva e velha: fica
        ficha("usina", mudou=400, recebida=400, rev=10),                                      # a da usina: fica
    ])
    db.commit()
    marcas = _marcas_do_indice(db)
    fichas.podar(db)
    assert sorted(x.ref for x in db.query(DeviceCard)) == sorted([
        "str:412:5", "inv:413", "node:88214", "node:701", "node:88213", "trafo:41", "usina"])
    assert _marcas_do_indice(db) == marcas and db.query(DeviceLink).count() == 6
    # o nó de um dispositivo ausente há mais de 180 dias leva a ficha do meuPlano junto
    recente.ausente_desde = agora - timedelta(days=200)
    db.commit()
    fichas.podar(db)
    assert sorted(x.ref for x in db.query(DeviceCard)) == sorted(["str:412:5", "node:701", "node:88213", "trafo:41", "usina"])


def test_a_limpeza_que_falha_nao_derruba_a_gravacao(http, c, db, monkeypatch):
    monkeypatch.setattr(interno_fichas.random, "random", lambda: 0.0)                  # a vez da limpeza

    def quebra(db_):
        raise RuntimeError("banco fora")
    monkeypatch.setattr(fichas, "podar", quebra)
    r = _put(http, c["ib"], [_fi()])
    assert r.status_code == 200 and r.json()["aceitas"] == 1 and _guardada(db, "inv:412") is not None


# --------------------------------------------------------------------------- a usina sem ficha: exatamente como antes
def test_a_usina_sem_ficha_se_comporta_como_antes(http, c, db, monkeypatch):
    """As rotas do índice respondem a mesma coisa, byte a byte, com as fichas desligadas, ligadas e vazias, e ligadas
    e cheias: nenhuma delas lê nem escreve ficha."""
    def retrato():
        saida = []
        for sistema in ("meuwatt", "meuplano"):
            saida.append(http.get(_disp(c["ib"]), headers=_h(sistema)).content)
        saida.append(http.put(_disp(c["ib"]), headers=_h(), json={"dispositivos": LISTA}).content)   # a mesma lista
        saida.append(http.put(_disp(c["ib"]) + "/nos", headers=_h("meuplano"), json={"nos": [
            {"ref": "inv:412", "node_id": 88213}]}).content)                                         # o mesmo nó
        saida.append(http.get("/api/v1/interno/maquina/usinas", headers=_h()).content)
        return saida, _marcas_do_indice(db)

    monkeypatch.setattr(get_settings(), "fichas_gravar", False)
    monkeypatch.setattr(get_settings(), "fichas_ler", False)
    desligadas = retrato()
    monkeypatch.setattr(get_settings(), "fichas_gravar", True)
    monkeypatch.setattr(get_settings(), "fichas_ler", True)
    assert retrato() == desligadas                         # ligadas, sem ficha nenhuma
    assert db.query(DeviceCard).count() == 0 and db.query(DeviceCardSync).count() == 0
    assert _put(http, c["ib"], [_fi(), _fi("usina", {"collector_online": True})]).json()["aceitas"] == 2
    assert _put(http, c["ib"], [_fi("node:88213", {"work_in_progress": True})], "meuplano").json()["aceitas"] == 1
    assert retrato() == desligadas                         # e com fichas
    # a usina que nunca recebeu ficha lê vazio, sem volta nenhuma, e segue com o `rev` zero
    assert _ler(http, c["of"])["fichas"] == [] and _ler(http, c["of"])["voltas"] == {}
    assert http.get(REVISOES, headers=_h()).json()["usinas"][1]["rev"] == 0


# --------------------------------------------------------------------------- a migração
def test_a_migracao_cria_as_tres_tabelas_e_a_linha_do_contador_uma_vez():
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    caminho = next(Path(__file__).parents[1].glob("alembic/versions/7f1c93ab52de_*.py"))
    spec = importlib.util.spec_from_file_location("mig_fichas", caminho)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("7f1c93ab52de", "b8d0f2a4c6e9")

    engine = create_engine("sqlite://")
    with engine.begin() as con:
        # as duas tabelas de que as fichas dependem, como a migração as encontra
        con.execute(text("CREATE TABLE gs_plant_links (id INTEGER PRIMARY KEY)"))
        con.execute(text("CREATE TABLE gs_device_links (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(con)):
            mig.upgrade()
            mig.upgrade()                                  # de novo: não cria nem soma nada
        tabelas = set(sa.inspect(con).get_table_names())
        assert {"gs_device_cards", "gs_device_cards_rev", "gs_device_cards_sync"} <= tabelas
        assert con.execute(text("SELECT id, rev FROM gs_device_cards_rev")).all() == [(1, 0)]
        indices = {i["name"]: (i["column_names"], bool(i["unique"])) for i in sa.inspect(con).get_indexes("gs_device_cards")}
        assert indices == {"ux_gs_device_cards_dono": (["plant_link_id", "sistema", "ref"], True),
                           "ix_gs_device_cards_plant_rev": (["plant_link_id", "rev"], False),
                           "ix_gs_device_cards_device_link_id": (["device_link_id"], False),
                           "ix_gs_device_cards_no_id": (["no_id"], False)}
        # as colunas são as do modelo (o `create_all` dos testes e a migração da produção dão a mesma tabela)
        for tabela in (DeviceCard, DeviceCardRev, DeviceCardSync):
            da_migracao = {col["name"]: bool(col["nullable"]) for col in sa.inspect(con).get_columns(tabela.__tablename__)}
            assert da_migracao == {col.name: bool(col.nullable) for col in tabela.__table__.columns}
        do_modelo = {i.name: ([col.name for col in i.columns], bool(i.unique)) for i in DeviceCard.__table__.indexes}
        assert do_modelo == indices
        with Operations.context(MigrationContext.configure(con)):
            mig.downgrade()
        assert not {"gs_device_cards", "gs_device_cards_rev", "gs_device_cards_sync"} & set(
            sa.inspect(con).get_table_names())
