"""A ficha de um dispositivo para a equipe da O&M (`GET /api/empresa/usinas/{id}/dispositivos/{gd}/ficha` e a mesma em
`/api/tecnico`), pela porta HTTP de verdade: o gerente e o técnico da empresa da usina leem; a outra empresa, o
cliente e a conta da plataforma não; desligada, a rota não existe (404). A resposta traz a identidade que o GS guarda
(sem dono, endereço nem coordenada da usina), as fichas vivas de cada sistema (a do meuPlano achada pelo nó do
dispositivo), as fichas da usina, quem ainda não mandou, e se a volta de cada sistema está em dia."""
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import criar_token, criar_token_empresa, criar_token_tecnico
from app.main import app
from app.models.acesso import AcessoGS
from app.models.empresa import Empresa
from app.models.plant import DeviceCardRev, DeviceCardSync, DeviceLink, Nascimento, PlantLink
from app.models.user import Perfil, User
from app.services import fichas

T0 = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)


def _t(minutos: float = 0) -> str:
    return (T0 + timedelta(minutes=minutos)).isoformat().replace("+00:00", "Z")


def _fi(ref, fatos, em=None, **mais) -> dict:
    return {"v": 1, "ref": ref, "generated_at": em or _t(), "facts": fatos, **mais}


@pytest.fixture
def http(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "fichas_ler", True)
    db.add(DeviceCardRev(id=1, rev=0))                     # a linha do contador é da migração, não do `create_all`
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def c(db, http, administrador):
    a, b = Empresa(nome="Splendor O&M"), Empresa(nome="Outra O&M")
    db.add_all([a, b])
    db.commit()
    ib = PlantLink(nome="Ibitinga", cidade="Ibitinga", uf="SP", kwp=5278.0, empresa_id=a.id, mw_plant_slug="ufv-ibitinga",
                   mp_usina_id=7, tv_codigo="dv96wz32", endereco="Estrada vicinal, km 4", latitude=-21.7,
                   longitude=-48.8)
    so_mw = PlantLink(nome="Ouro Fino", empresa_id=a.id, mw_plant_slug="ouro-fino")
    de_b = PlantLink(nome="Da Outra", empresa_id=b.id, mw_plant_slug="da-outra")
    pessoas = dict(
        gerente=User(apelido="gerente.a", nome="Gerente A", perfil=Perfil.GESTOR_EMPRESA, empresa_id=a.id),
        gerente_b=User(apelido="gerente.b", nome="Gerente B", perfil=Perfil.GESTOR_EMPRESA, empresa_id=b.id),
        tecnico=User(apelido="tecnico.a", nome="Técnico A", perfil=Perfil.TECNICO, empresa_id=a.id),
        tecnico_b=User(apelido="tecnico.b", nome="Técnico B", perfil=Perfil.TECNICO, empresa_id=b.id),
        cliente=User(apelido="dono", nome="Dono", perfil=Perfil.CLIENTE, empresa_id=a.id))
    db.add_all([ib, so_mw, de_b, *pessoas.values()])
    db.commit()
    tr = DeviceLink(plant_link_id=ib.id, tipo="transformador", nome="TR-01", mw_ref="trafo:41")
    db.add(tr)
    db.commit()
    inv = DeviceLink(plant_link_id=ib.id, tipo="inversor", nome="INV-03", mw_ref="inv:412", mp_node_id=88213,
                     pai_id=tr.id)
    db.add(inv)
    db.commit()
    agora = datetime.now(UTC)
    strings = [DeviceLink(plant_link_id=ib.id, tipo="string", nome=f"String {n}", mw_ref=f"str:412:{n}", pai_id=inv.id,
                          ativo=n != 3, ausente_desde=agora - timedelta(days=2) if n == 3 else None) for n in (1, 2, 3)]
    da_outra = DeviceLink(plant_link_id=de_b.id, tipo="inversor", nome="INV-01", mw_ref="inv:500")
    db.add_all([*strings, da_outra])
    db.commit()
    return dict(a=a, ib=ib, so_mw=so_mw, de_b=de_b, tr=tr, inv=inv, strings=strings, da_outra=da_outra,
                administrador=administrador, **pessoas)


def _gravar(db, usina, quem, lote, *, evento=False, agora=None) -> dict:
    feito = fichas.gravar(db, quem, usina, lote, evento, agora)
    db.commit()
    return feito


def _url(usina, gd, portao="empresa") -> str:
    return f"/api/{portao}/usinas/{usina.id}/dispositivos/{getattr(gd, 'id', gd)}/ficha"


def _gerente(c) -> dict:
    return {"Authorization": f"Bearer {criar_token_empresa(c['gerente'].id)[0]}"}


def _tecnico(c) -> dict:
    return {"Authorization": f"Bearer {criar_token_tecnico(c['tecnico'].id)[0]}"}


def test_o_gerente_le_a_identidade_as_fichas_e_as_da_usina(http, c, db):
    ib, inv, tr = c["ib"], c["inv"], c["tr"]
    _gravar(db, ib, "meuwatt", [
        _fi("inv:412", {"down": True, "down_since_at": _t(-60), "down_cause": "zero_active_power"},
            links=[{"rel": "device", "title": "INV-03 no MeuWatt", "url": "https://app.meuwatt.com.br/ib/412"}]),
        _fi("usina", {"collector_online": True, "collector_seen_at": None}),
        _fi("trafo:41", {"inverters_count": 1})])
    _gravar(db, ib, "meuplano", [_fi("node:88213", {"work_in_progress": True}),
                                 _fi("usina", {"work_in_progress": True, "unlinked_work_count": 0})], evento=True)
    r = http.get(_url(ib, inv), headers=_gerente(c))
    assert r.status_code == 200, r.text
    corpo = r.json()
    db.expire_all()
    assert {k: v for k, v in corpo.items() if k not in ("cards", "plant_cards")} == {
        "gd": inv.id, "codigo": f"GD-{inv.id:06d}", "kind": "inversor", "label": "INV-03",
        "plant": {"gs": ib.id, "codigo": f"GS-{ib.id:04d}", "nome": "Ibitinga", "cidade": "Ibitinga", "uf": "SP",
                  "kwp": 5278.0, "meuwatt": {"slug": "ufv-ibitinga"}, "meuplano": {"id": 7},
                  "termovision": {"codigo": "dv96wz32"}},
        "parent": {"gd": tr.id, "codigo": f"GD-{tr.id:06d}", "label": "TR-01"},
        "children_count": 2,                               # só as strings ativas
        "present": True, "absent_since_at": None,
        "refs": {"meuwatt": {"ref": "inv:412"}, "meuplano": {"node_id": 88213}, "termovision": None},
        "created_at": fichas.iso(inv.criado_em), "updated_at": fichas.iso(inv.atualizado_em),
        "no_card_from": []}
    # a usina vai sem dono, endereço e coordenada
    assert not {"endereco", "latitude", "longitude", "empresa_id", "proprietaria_id"} & set(corpo["plant"])
    assert "Estrada vicinal" not in r.text
    mp, mw = corpo["cards"]                                # na ordem do nome do sistema; a do meuPlano veio pelo NÓ
    assert set(mw) == set(mp) == {"system", "received_at", "changed_at", "stale", "last_sync_at", "last_event_at",
                                  "event_stale", "card"}
    assert mw["card"] == {"v": 1, "system": "meuwatt", "ref": "inv:412", "gd": f"GD-{inv.id:06d}",
                          "generated_at": _t(), "facts": {"down": True, "down_since_at": _t(-60),
                                                          "down_cause": "zero_active_power"},
                          "links": [{"rel": "device", "title": "INV-03 no MeuWatt",
                                     "url": "https://app.meuwatt.com.br/ib/412"}]}
    assert (mw["system"], mw["stale"], mw["last_event_at"], mw["event_stale"]) == ("meuwatt", False, None, None)
    assert mw["last_sync_at"] is not None and mw["received_at"] == mw["changed_at"]
    assert mp["card"] == {"v": 1, "system": "meuplano", "ref": "node:88213", "gd": f"GD-{inv.id:06d}",
                          "generated_at": _t(), "facts": {"work_in_progress": True}, "links": []}
    # o meuPlano só mandou pelo caminho rápido: o pulso está em dia, a rotina nunca deu a volta
    assert (mp["stale"], mp["last_sync_at"], mp["event_stale"]) == (True, None, False) and mp["last_event_at"]
    assert [(x["system"], x["card"]["ref"], x["card"]["gd"]) for x in corpo["plant_cards"]] == [
        ("meuplano", "usina", None), ("meuwatt", "usina", None)]
    assert corpo["plant_cards"][1]["card"]["facts"] == {"collector_online": True, "collector_seen_at": None}
    # é uma leitura de tela comum: não entra no Registro de acessos
    assert db.query(AcessoGS).filter(AcessoGS.motivo.contains("ficha")).count() == 0


def test_quem_nao_mandou_o_pai_e_o_ausente(http, c, db):
    ib, inv, tr, s3 = c["ib"], c["inv"], c["tr"], c["strings"][2]
    sem = http.get(_url(ib, tr), headers=_gerente(c)).json()                # nenhuma ficha ainda
    assert (sem["cards"], sem["plant_cards"], sem["no_card_from"]) == ([], [], ["meuwatt", "meuplano"])
    assert (sem["parent"], sem["children_count"], sem["kind"]) == (None, 1, "transformador")
    assert sem["refs"] == {"meuwatt": {"ref": "trafo:41"}, "meuplano": None, "termovision": None}
    _gravar(db, ib, "meuwatt", [_fi("inv:412", {"down": False}), _fi("str:412:3", {"verdict": "no_data"})])
    com = http.get(_url(ib, inv), headers=_gerente(c)).json()
    assert ([x["system"] for x in com["cards"]], com["no_card_from"]) == (["meuwatt"], ["meuplano"])
    assert http.get(_url(ib, tr), headers=_gerente(c)).json()["no_card_from"] == ["meuwatt", "meuplano"]
    # a ficha removida não é ficha: o sistema volta para "ainda não mandou"
    _gravar(db, ib, "meuwatt", [{"v": 1, "ref": "inv:412", "generated_at": _t(1), "removed": True}])
    com = http.get(_url(ib, inv), headers=_gerente(c)).json()
    assert (com["cards"], com["no_card_from"]) == ([], ["meuwatt", "meuplano"])
    # o dispositivo ausente segue com a ficha dele, e diz desde quando
    ausente = http.get(_url(ib, s3), headers=_gerente(c)).json()
    db.expire_all()
    assert (ausente["present"], ausente["absent_since_at"]) == (False, fichas.iso(s3.ausente_desde))
    assert ausente["cards"][0]["card"]["facts"] == {"verdict": "no_data"}
    assert ausente["parent"] == {"gd": inv.id, "codigo": f"GD-{inv.id:06d}", "label": "INV-03"}


def test_no_card_from_segue_a_configuracao(http, c, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "fichas_sistemas", "meuwatt,meuplano,termovision")
    _gravar(db, c["ib"], "termovision", [_fi("inv:412", {"last_flight_date": "2026-11-03", "flights_count": 1})])
    corpo = http.get(_url(c["ib"], c["inv"]), headers=_gerente(c)).json()
    assert ([x["system"] for x in corpo["cards"]], corpo["no_card_from"]) == (["termovision"], ["meuwatt", "meuplano"])
    assert corpo["cards"][0]["stale"] is False             # a do TermoVision não vence pelo tempo (vale a data do voo)
    assert corpo["cards"][0]["event_stale"] is None


def test_o_nó_trocado_muda_de_quem_e_a_ficha_do_meuplano(http, c, db):
    ib, inv, tr = c["ib"], c["inv"], c["tr"]
    _gravar(db, ib, "meuplano", [_fi("node:88213", {"work_in_progress": True})])
    assert [x["system"] for x in http.get(_url(ib, inv), headers=_gerente(c)).json()["cards"]] == ["meuplano"]
    inv.mp_node_id = None
    db.commit()
    tr.mp_node_id = 88213
    db.commit()
    assert http.get(_url(ib, inv), headers=_gerente(c)).json()["cards"] == []
    do_trafo = http.get(_url(ib, tr), headers=_gerente(c)).json()["cards"]
    assert [(x["system"], x["card"]["gd"], x["card"]["facts"]) for x in do_trafo] == [
        ("meuplano", f"GD-{tr.id:06d}", {"work_in_progress": True})]


def test_a_volta_velha_e_o_pulso_velho(http, c, db):
    ib, inv = c["ib"], c["inv"]
    agora = datetime.now(UTC)
    _gravar(db, ib, "meuwatt", [_fi("inv:412", {"down": False})])
    _gravar(db, ib, "meuplano", [_fi("node:88213", {"work_in_progress": True})])
    _gravar(db, ib, "meuplano", [], evento=True)

    def marcar(sistema, **quando):
        linha = db.get(DeviceCardSync, (ib.id, sistema))
        for campo, ha_segundos in quando.items():
            setattr(linha, campo, agora - timedelta(seconds=ha_segundos))
        db.commit()

    def ler() -> dict:
        return {x["system"]: (x["stale"], x["event_stale"]) for x in
                http.get(_url(ib, inv), headers=_gerente(c)).json()["cards"]}
    assert ler() == {"meuwatt": (False, None), "meuplano": (False, False)}
    marcar("meuplano", ultimo_evento_em=170)
    assert ler()["meuplano"] == (False, False)
    marcar("meuplano", ultimo_evento_em=190)               # o pulso passou de 180 s: o caminho rápido não responde
    assert ler()["meuplano"] == (False, True)
    marcar("meuplano", ultima_volta_em=10_900)             # a rotina do meuPlano passou de 3 h
    assert ler()["meuplano"] == (True, True)
    marcar("meuwatt", ultima_volta_em=1_700)
    assert ler()["meuwatt"] == (False, None)
    marcar("meuwatt", ultima_volta_em=1_900)               # a do meuWatt, de 30 min
    assert ler()["meuwatt"] == (True, None)
    # a conta é do relógio do GS na hora da leitura (a função aceita o relógio, para o teste do limite exato)
    marcar("meuplano", ultimo_evento_em=0)
    db.expire_all()
    linha = db.get(DeviceLink, inv.id)
    em_dia = fichas.do_dispositivo(db, ib, linha, agora + timedelta(seconds=180))["cards"][0]
    vencido = fichas.do_dispositivo(db, ib, linha, agora + timedelta(seconds=181))["cards"][0]
    assert (em_dia["system"], em_dia["event_stale"], vencido["event_stale"]) == ("meuplano", False, True)


def test_a_usina_desligada_de_um_sistema_nao_mostra_mais_as_fichas_dele(http, c, db):
    ib, inv = c["ib"], c["inv"]
    _gravar(db, ib, "meuwatt", [_fi("inv:412", {"down": True}), _fi("usina", {"collector_online": True})])
    _gravar(db, ib, "meuplano", [_fi("node:88213", {"work_in_progress": True}),
                                 _fi("usina", {"work_in_progress": True})], evento=True)
    _gravar(db, ib, "termovision", [_fi("inv:412", {"last_flight_date": "2026-11-03"}),
                                    _fi("usina", {"flights_count": 1})])

    def ler() -> dict:
        r = http.get(_url(ib, inv), headers=_gerente(c))
        assert r.status_code == 200, r.text
        return r.json()

    def sistemas(corpo) -> tuple:
        return [x["system"] for x in corpo["cards"]], [x["system"] for x in corpo["plant_cards"]]

    antes = ler()
    assert sistemas(antes) == (["meuplano", "meuwatt", "termovision"], ["meuplano", "meuwatt", "termovision"])
    assert antes["cards"][2]["stale"] is False              # a do TermoVision nunca vence pelo tempo

    ib.mp_usina_id = None                                  # a pessoa desligou a usina do meuPlano
    db.commit()
    sem_mp = ler()
    assert sistemas(sem_mp) == (["meuwatt", "termovision"], ["meuwatt", "termovision"])
    assert sem_mp["plant"]["meuplano"] is None and sem_mp["no_card_from"] == ["meuplano"]
    ib.mp_usina_id = 7                                     # ligada de novo: volta como estava, sem gravação nova
    db.commit()
    assert sistemas(ler()) == sistemas(antes) and ler()["cards"][0]["card"] == antes["cards"][0]["card"]
    assert ler()["plant_cards"][0]["card"] == antes["plant_cards"][0]["card"]

    ib.tv_codigo = None                                    # o mesmo com o TermoVision (`desligar_mapa`)
    db.commit()
    assert sistemas(ler()) == (["meuplano", "meuwatt"], ["meuplano", "meuwatt"])
    ib.tv_codigo = "dv96wz32"
    db.commit()
    assert ler()["cards"][2]["card"] == antes["cards"][2]["card"]
    assert ler()["plant_cards"][2]["card"] == antes["plant_cards"][2]["card"]


def test_a_outra_empresa_o_dispositivo_de_outra_usina_e_o_desligado(http, c, db, monkeypatch):
    ib, inv = c["ib"], c["inv"]
    de_b = {"Authorization": f"Bearer {criar_token_empresa(c['gerente_b'].id)[0]}"}
    r = http.get(_url(ib, inv), headers=de_b)
    assert (r.status_code, r.json()["detail"]) == (404, "Usina não encontrada nesta empresa")
    assert http.get(_url(c["de_b"], c["da_outra"]), headers=de_b).status_code == 200  # a dele, sim
    for usina, gd in ((ib, c["da_outra"]), (c["so_mw"], inv), (ib, 99999)):          # o gd tem de ser DAQUELA usina
        r = http.get(_url(usina, gd), headers=_gerente(c))
        assert (r.status_code, r.json()["detail"]) == (404, "Equipamento não encontrado nesta usina")
    assert http.get(_url(c["de_b"], c["da_outra"]), headers=_gerente(c)).status_code == 404
    monkeypatch.setattr(get_settings(), "fichas_ler", False)
    for url, cabecalho in ((_url(ib, inv), _gerente(c)), (_url(ib, inv, "tecnico"), _tecnico(c))):
        r = http.get(url, headers=cabecalho)
        assert (r.status_code, r.json()["detail"]) == (404, "Não encontrado")


def _sem_nascer(db, c, estado: str, *, ativo: bool = False) -> DeviceLink:
    """A string cadastrada no GS que o meuWatt ainda não criou (`services/nascimentos.criar` grava estas duas linhas)."""
    linha = DeviceLink(plant_link_id=c["ib"].id, tipo="string", nome=f"String {estado}", pai_id=c["inv"].id,
                       ativo=ativo)
    db.add(linha)
    db.flush()
    db.add(Nascimento(device_link_id=linha.id, plant_link_id=c["ib"].id, sistema="meuwatt", atributos={},
                      estado=estado))
    db.commit()
    return linha


def test_o_dispositivo_que_ainda_nao_nasceu_nao_tem_ficha_nem_conta_como_filho(http, c, db, monkeypatch):
    """Fase 5 × fase 6: o número cadastrado no GS que o sistema ainda não criou não existe em lugar algum. A ficha dele
    responde o mesmo 404 da tela Equipamentos (`dispositivos.todos_da_usina`), nos dois portões, e ele não entra na
    conta dos filhos do pai, nem quando a linha estiver marcada presente (a regra é a do nascimento, não a do `ativo`).
    A regra é a de `dispositivos.so_nascidos`: vale com `NASCIMENTOS` ligado (desligado, nem a tabela é lida)."""
    monkeypatch.setattr(get_settings(), "nascimentos", True)
    ib, inv = c["ib"], c["inv"]
    antes = http.get(_url(ib, inv), headers=_gerente(c)).json()["children_count"]
    assert antes == 2                                                       # as strings 1 e 2 (a 3 está ausente)
    for estado in ("aguardando", "recusado", "cancelado"):
        linha = _sem_nascer(db, c, estado, ativo=True)
        for url, cabecalho in ((_url(ib, linha), _gerente(c)), (_url(ib, linha, "tecnico"), _tecnico(c))):
            r = http.get(url, headers=cabecalho)
            assert (r.status_code, r.json()["detail"]) == (404, "Equipamento não encontrado nesta usina")
    assert http.get(_url(ib, inv), headers=_gerente(c)).json()["children_count"] == antes
    nasceu = _sem_nascer(db, c, "criado", ativo=True)                       # o que nasceu é um dispositivo como outro
    nasceu.mw_ref = "str:412:4"
    db.commit()
    r = http.get(_url(ib, nasceu), headers=_gerente(c))
    assert (r.status_code, r.json()["gd"]) == (200, nasceu.id)
    assert http.get(_url(ib, inv), headers=_gerente(c)).json()["children_count"] == antes + 1


def test_o_tecnico_da_empresa_le_a_mesma_ficha(http, c, db):
    ib, inv = c["ib"], c["inv"]
    assert "/api/tecnico/usinas/{usina_id}/dispositivos/{gd}/ficha" in {r.path for r in app.routes}
    assert "/api/empresa/usinas/{usina_id}/dispositivos/{gd}/ficha" in {r.path for r in app.routes}
    _gravar(db, ib, "meuwatt", [_fi("inv:412", {"down": False})])
    _gravar(db, ib, "meuplano", [_fi("node:88213", {"work_in_progress": True})])
    do_tecnico = http.get(_url(ib, inv, "tecnico"), headers=_tecnico(c))
    assert do_tecnico.status_code == 200
    assert do_tecnico.json() == http.get(_url(ib, inv), headers=_gerente(c)).json()
    assert do_tecnico.json()["cards"][0]["card"]["facts"] == {"work_in_progress": True}
    de_b = {"Authorization": f"Bearer {criar_token_tecnico(c['tecnico_b'].id)[0]}"}
    r = http.get(_url(ib, inv, "tecnico"), headers=de_b)
    assert (r.status_code, r.json()["detail"]) == (404, "Usina não encontrada nesta empresa")


def test_quem_nao_e_da_equipe_nao_entra(http, c):
    ib, inv = c["ib"], c["inv"]
    assert http.get(_url(ib, inv)).status_code == 401
    assert http.get(_url(ib, inv, "tecnico")).status_code == 401
    # o cliente (o dono da usina), com a sessão do aplicativo: a sessão não é de nenhum dos dois portões
    do_app = {"Authorization": f"Bearer {criar_token(c['cliente'].id)[0]}"}
    assert http.get(_url(ib, inv), headers=do_app).status_code == 403
    assert http.get(_url(ib, inv, "tecnico"), headers=do_app).status_code == 403
    # nem com uma sessão de empresa forjada para ele: o perfil é conferido
    forjada = {"Authorization": f"Bearer {criar_token_empresa(c['cliente'].id)[0]}"}
    assert http.get(_url(ib, inv), headers=forjada).status_code == 403
    # cada portão com a sessão dele: a do técnico não abre a do gerente, nem o contrário
    assert http.get(_url(ib, inv), headers=_tecnico(c)).status_code == 403
    assert http.get(_url(ib, inv, "tecnico"), headers=_gerente(c)).status_code == 403
    # a conta da plataforma não passa pela guarda (não é uma questão de escopo de empresa)
    da_plataforma = {"Authorization": f"Bearer {criar_token_empresa(c['administrador'].id)[0]}"}
    assert http.get(_url(ib, inv), headers=da_plataforma).status_code == 403
