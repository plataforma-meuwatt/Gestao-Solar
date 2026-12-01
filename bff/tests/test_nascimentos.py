"""O dispositivo que nasce no GS e desce para o meuWatt (`services/nascimentos.py`), pela porta HTTP de verdade: só o
gerente da O&M cadastra, e só o medidor da fronteira e a string; o cadastro ganha o número na hora e fica fora das
listas do índice; o meuWatt lê os que aguardam nas usinas DELE, devolve criado (a referência) ou recusado (a frase); a
lista inteira que traz a referência nova confirma o dispositivo com o MESMO número; a guarda da foto recusa (409, sem
gravar nada) a lista com referência desconhecida enquanto há nascimento aguardando; o gerente cancela; e a usina sem
nascimento aguardando responde ao `PUT …/dispositivos` exatamente como sem a guarda, byte a byte."""
import pytest
from fastapi.testclient import TestClient

from app.api.v1 import interno_dispositivos
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import criar_token, criar_token_empresa, criar_token_painel, criar_token_tecnico
from app.main import app
from app.models.acesso import AcessoGS
from app.models.empresa import Empresa
from app.models.plant import DeviceLink, HistoricoDaUsina, Nascimento, PlantLink
from app.models.user import Perfil, User
from app.services import acessos, nascimentos

CHAVES = {"meuguarda": "chave-mg", "meuwatt": "chave-mw", "meuplano": "chave-mp", "termovision": "chave-tv"}
LISTA = [{"ref": "trafo:41", "tipo": "transformador", "nome": "TR-01", "pai": None},
         {"ref": "inv:99", "tipo": "inversor", "nome": "INV12", "pai": "trafo:41"},
         {"ref": "str:99:1", "tipo": "string", "nome": "String 1", "pai": "inv:99"}]
MEDIDOR = {"modelo": "abs-cel-ssu", "ip": "192.168.100.30", "porta": 5027, "slave_id": 200, "wh_por_pulso": 0.6,
           "rtc": 40, "rtp": 120}
STRING = {"numero": 7, "modulo": "jinko-tiger-neo-570", "quantidade_modulos": 28}
MAQUINA = "/api/v1/interno/maquina/dispositivos/nascimentos"


def _banco():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.db import Base
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)()


@pytest.fixture
def db():
    from app.core.db import Base
    engine, sessao = _banco()
    try:
        yield sessao
    finally:
        sessao.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def http(db, monkeypatch):
    for s, chave in CHAVES.items():
        monkeypatch.setattr(get_settings(), f"{s}_chave_interna", chave)
    monkeypatch.setattr(get_settings(), "nascimentos", True)   # nasce desligado; o desligado tem o teste dele
    monkeypatch.setattr(acessos, "_ultimos", {})           # o agrupamento do registro é da memória do processo
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _cenario(db) -> dict:
    a, b = Empresa(nome="Splendor O&M"), Empresa(nome="Outra O&M")
    db.add_all([a, b])
    db.commit()
    ib = PlantLink(nome="Ibitinga", empresa_id=a.id, mw_plant_slug="ibitinga", mp_usina_id=7)
    of = PlantLink(nome="Ouro Fino", empresa_id=a.id, mw_plant_slug="ouro-fino")
    so_mp = PlantLink(nome="Só no meuPlano", empresa_id=a.id, mp_usina_id=9)
    de_b = PlantLink(nome="Da Outra", empresa_id=b.id, mw_plant_slug="da-outra")
    g = User(apelido="gerente.a", nome="Gerente A", perfil=Perfil.GESTOR_EMPRESA, empresa_id=a.id)
    g_b = User(apelido="gerente.b", nome="Gerente B", perfil=Perfil.GESTOR_EMPRESA, empresa_id=b.id)
    tecnico = User(apelido="tecnico.a", nome="Técnico A", perfil=Perfil.TECNICO, empresa_id=a.id)
    dono = User(apelido="dono.a", nome="Dono A", perfil=Perfil.CLIENTE, empresa_id=a.id)
    admin = User(apelido="admin", nome="Admin", perfil=Perfil.ADMINISTRADOR)
    db.add_all([ib, of, so_mp, de_b, g, g_b, tecnico, dono, admin])
    db.commit()
    return dict(ib=ib, of=of, so_mp=so_mp, de_b=de_b, g=g, g_b=g_b, tecnico=tecnico, dono=dono, admin=admin)


@pytest.fixture
def c(db, http):
    """Duas empresas; Ibitinga com a lista do meuWatt já gravada (um transformador, um inversor e a string 1)."""
    c = _cenario(db)
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": LISTA})
    assert r.status_code == 200, r.text
    c["inv"] = db.query(DeviceLink).filter_by(mw_ref="inv:99").one()
    c["tr"] = db.query(DeviceLink).filter_by(mw_ref="trafo:41").one()
    return c


def _h(sistema="meuwatt", chave=None):
    return {"X-Sistema": sistema, "X-Chave-Interna": chave or CHAVES[sistema]}


def _g(conta: User) -> dict:
    return {"Authorization": f"Bearer {criar_token_empresa(conta.id)[0]}"}


def _foto(usina) -> str:
    return f"/api/v1/interno/maquina/usinas/{usina.id}/dispositivos"


def _url(usina, gd=None) -> str:
    return f"/api/empresa/usinas/{usina.id}/dispositivos/nascimentos" + (f"/{gd}" if gd is not None else "")


def _medidor(http, c, usina=None, **mudancas) -> dict:
    corpo = {"tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "atributos": dict(MEDIDOR)}
    corpo.update(mudancas)
    r = http.post(_url(usina or c["ib"]), headers=_g(c["g"]), json=corpo)
    assert r.status_code == 201, r.text
    return r.json()


def _string(http, c, **atributos) -> dict:
    r = http.post(_url(c["ib"]), headers=_g(c["g"]),
                  json={"tipo": "string", "pai": c["inv"].id, "atributos": {**STRING, **atributos}})
    assert r.status_code == 201, r.text
    return r.json()


def _estado(db) -> list:
    """Tudo o que a porta pode gravar, para provar que uma recusa não gravou nada."""
    db.expire_all()
    return [[(x.id, x.plant_link_id, x.tipo, x.nome, x.pai_id, x.mw_ref, x.mp_node_id, x.ativo, x.ausente_desde,
              x.atualizado_em) for x in db.query(DeviceLink).order_by(DeviceLink.id)],
            [(x.id, x.device_link_id, x.estado, x.atributos, x.motivo, x.recusa_status, x.atualizado_em)
             for x in db.query(Nascimento).order_by(Nascimento.id)],
            db.query(HistoricoDaUsina).count(), db.query(AcessoGS).count()]


# --------------------------------------------------------------------------- quem cadastra
def test_so_o_gerente_da_empresa_da_usina_cadastra_lista_corrige_e_cancela(http, c, db):
    corpo = {"tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "atributos": MEDIDOR}
    gd = _medidor(http, c, nome="SSU Fronteira 1", atributos={**MEDIDOR, "slave_id": 199})["gd"]
    antes = _estado(db)[:3]
    de_fora = {"sem sessão": {}, "token inválido": {"Authorization": "Bearer nada"},
               "o dono, pelo aplicativo": {"Authorization": f"Bearer {criar_token(c['dono'].id)[0]}"},
               "o técnico": {"Authorization": f"Bearer {criar_token_tecnico(c['tecnico'].id)[0]}"},
               "a plataforma": {"Authorization": f"Bearer {criar_token_painel(c['admin'].id)[0]}"},
               # a conta que não é gerente com um token do portão da empresa
               "o dono, no portão da empresa": {"Authorization": f"Bearer {criar_token_empresa(c['dono'].id)[0]}"},
               "o técnico, no portão da empresa": {"Authorization": f"Bearer {criar_token_empresa(c['tecnico'].id)[0]}"}}
    for quem, cabecalho in de_fora.items():
        pedidos = (http.post(_url(c["ib"]), headers=cabecalho, json=corpo), http.get(_url(c["ib"]), headers=cabecalho),
                   http.put(_url(c["ib"], gd), headers=cabecalho, json={"nome": "X", "atributos": MEDIDOR}),
                   http.delete(_url(c["ib"], gd), headers=cabecalho))
        assert all(r.status_code in (401, 403) for r in pedidos), (quem, [r.status_code for r in pedidos])
    # o gerente de OUTRA empresa: a usina não existe para ele (a mesma frase da tela Equipamentos)
    for r in (http.post(_url(c["ib"]), headers=_g(c["g_b"]), json=corpo), http.get(_url(c["ib"]), headers=_g(c["g_b"])),
              http.put(_url(c["ib"], gd), headers=_g(c["g_b"]), json={"nome": "X", "atributos": MEDIDOR}),
              http.delete(_url(c["ib"], gd), headers=_g(c["g_b"]))):
        assert (r.status_code, r.json()["detail"]) == (404, "Usina não encontrada nesta empresa")
    # e o número de um cadastro de outra usina não serve na usina dele
    r = http.delete(_url(c["de_b"], gd), headers=_g(c["g_b"]))
    assert (r.status_code, r.json()["detail"]) == (404, "Cadastro não encontrado nesta usina")
    assert _estado(db)[:3] == antes
    assert http.post(_url(c["ib"]), headers=_g(c["g"]), json=corpo).status_code == 201


def test_o_medidor_ganha_o_numero_na_hora_aguarda_e_fica_fora_das_listas(http, c, db):
    dispositivos_antes = http.get(_foto(c["ib"]), headers=_h()).json()
    do_meuplano_antes = http.get(_foto(c["ib"]), headers=_h("meuplano")).json()
    corpo = _medidor(http, c, nome="  SSU   Fronteira 2 ", atributos={**MEDIDOR, "ip": " 192.168.100.30 ",
                                                                      "modelo": " abs-cel-ssu "})
    gd = corpo["gd"]
    assert corpo == {"gd": gd, "codigo": f"GD-{gd:06d}", "tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "pai": None,
                     "atributos": {**MEDIDOR, "wh_por_pulso": 0.6, "rtc": 40.0, "rtp": 120.0}, "estado": "aguardando",
                     "ref": None, "motivo": None, "recusa_status": None, "criado_em": corpo["criado_em"],
                     "atualizado_em": corpo["atualizado_em"]}
    linha = db.get(DeviceLink, gd)
    assert (linha.plant_link_id, linha.mw_ref, linha.mp_node_id, linha.ativo) == (c["ib"].id, None, None, False)
    assert db.query(Nascimento).one().pedido_por_id == c["g"].id
    # a leitura do gerente traz o cadastro; as listas do índice (a do meuWatt, a do meuPlano e a tela) não
    assert http.get(_url(c["ib"]), headers=_g(c["g"])).json() == {"nascimentos": [corpo]}
    assert http.get(_url(c["of"]), headers=_g(c["g"])).json() == {"nascimentos": []}
    assert http.get(_foto(c["ib"]), headers=_h()).json() == dispositivos_antes
    assert http.get(_foto(c["ib"]), headers=_h("meuplano")).json() == do_meuplano_antes
    tela = http.get(f"/api/empresa/usinas/{c['ib'].id}/dispositivos", headers=_g(c["g"])).json()
    assert tela["grupos"] == [] and (tela["total"], tela["strings"]) == (2, 1)
    # e o meuPlano não liga nó a ele (pela tela do gerente, o número não é de equipamento da usina)
    r = http.put(f"/api/empresa/usinas/{c['ib'].id}/dispositivos/nos", headers=_g(c["g"]),
                 json={"nos": [{"gd": gd, "node_id": 5}]})
    assert (r.status_code, r.json()["detail"]) == (404, "Equipamento não encontrado nesta usina")
    h = db.query(HistoricoDaUsina).filter_by(campo="nascimento_de_dispositivo").one()
    assert (h.plant_link_id, h.antes, h.depois, h.por_id, h.sistema) == (
        c["ib"].id, None, f"GD-{gd:06d} SSU Fronteira 2: cadastrado no GS, aguardando nascer no meuWatt", c["g"].id, "gs")


@pytest.mark.parametrize("tipo", ["transformador", "inversor", "rele", "estacao", "medidor", "stringbox", "gateway",
                                  "bateria"])
def test_os_tipos_fora_da_primeira_fatia_sao_recusados_com_a_frase(http, c, db, tipo):
    antes = _estado(db)
    r = http.post(_url(c["ib"]), headers=_g(c["g"]), json={"tipo": tipo, "nome": "X", "atributos": {}})
    assert r.status_code == 422
    assert r.json()["detail"] == (f"O Gestão Solar ainda não cria {tipo} no meuWatt: cadastre no meuWatt. Por enquanto "
                                  "nascem aqui só o medidor da fronteira (medidor_ssu) e a string (string).")
    assert _estado(db) == antes
    assert nascimentos.TIPOS_LIBERADOS == ("medidor_ssu", "string")


def test_o_medidor_pede_tudo_o_que_o_meuwatt_precisa_e_nada_a_mais(http, c, db):
    antes = _estado(db)

    def recusa(usina=None, **mudancas):
        corpo = {"tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "atributos": dict(MEDIDOR)}
        corpo.update(mudancas)
        r = http.post(_url(usina or c["ib"]), headers=_g(c["g"]), json=corpo)
        return r.status_code, r.json()["detail"]

    for campo in MEDIDOR:                                  # nenhum tem padrão: as constantes de enfeite dariam energia errada
        assert recusa(atributos={k: v for k, v in MEDIDOR.items() if k != campo}) == (
            422, f"Falta {campo} para cadastrar o medidor da fronteira.")
    assert recusa(atributos={**MEDIDOR, "contratada_kw": 5}) == (
        422, "contratada_kw: o medidor da fronteira não tem este atributo.")
    for campo, valor in (("ip", "192.168.100"), ("ip", "fe80::1"), ("porta", 0), ("porta", 65536), ("slave_id", 0),
                         ("slave_id", 248), ("wh_por_pulso", 0), ("rtc", -1), ("rtp", 0), ("modelo", "  ")):
        assert recusa(atributos={**MEDIDOR, campo: valor}) == (422, f"{campo}: valor inválido ({valor!r}).")
    # o número que não é finito passa no "maior que zero" e chegaria ao meuWatt como nulo: o JSON do Python lê 1e999
    # e Infinity como infinito (o cliente de teste não os escreve: o corpo vai pronto)
    for campo in ("wh_por_pulso", "rtc", "rtp"):
        for escrito in ("1e999", "Infinity", "NaN"):
            corpo = ('{"tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "atributos": {"modelo": "abs-cel-ssu", '
                     '"ip": "192.168.100.30", "porta": 5027, "slave_id": 200, "wh_por_pulso": 0.6, "rtc": 40, '
                     f'"rtp": 120, "{campo}": {escrito}}}}}')
            r = http.post(_url(c["ib"]), headers={**_g(c["g"]), "Content-Type": "application/json"}, content=corpo)
            assert (r.status_code, r.json()["detail"]) == (
                422, f"{campo}: valor inválido ({float(escrito)!r})."), (campo, escrito, r.text)
    assert recusa(pai=c["tr"].id) == (422, "O medidor da fronteira é da usina: não tem pai.")
    assert recusa(nome="   ") == (422, "Falta nome para cadastrar o medidor da fronteira.")
    assert recusa(nome=None) == (422, "Falta nome para cadastrar o medidor da fronteira.")
    assert recusa(usina=c["so_mp"]) == (409, "Esta usina não está ligada ao meuWatt: o dispositivo não tem onde nascer.")
    assert http.post(_url(c["ib"]), headers=_g(c["g"]), json={"tipo": "medidor_ssu", "nome": "X", "atributos": MEDIDOR,
                                                              "sistema": "meuplano"}).status_code == 422
    assert _estado(db) == antes
    # o mesmo endereço em dois cadastros que ainda não nasceram, na mesma usina: o segundo é recusado
    gd = _medidor(http, c)["gd"]
    assert recusa(nome="Outro nome") == (409, f"O endereço 192.168.100.30:5027 slave 200 já está no cadastro "
                                              f"GD-{gd:06d} (SSU Fronteira 2), que ainda não nasceu no meuWatt.")
    _medidor(http, c, usina=c["of"])                       # em outra usina, o mesmo endereço (rede de lá) passa
    _medidor(http, c, atributos={**MEDIDOR, "slave_id": 201})


def test_a_string_nasce_na_entrada_de_um_inversor_que_o_meuwatt_ja_conhece(http, c, db):
    antes = _estado(db)

    def recusa(**mudancas):
        corpo = {"tipo": "string", "pai": c["inv"].id, "atributos": dict(STRING)}
        corpo.update(mudancas)
        r = http.post(_url(c["ib"]), headers=_g(c["g"]), json=corpo)
        return r.status_code, r.json()["detail"]

    assert recusa(pai=None) == (422, "Informe o inversor da string.")
    assert recusa(pai=c["tr"].id) == (422, "O pai da string tem de ser um inversor.")
    assert recusa(pai=987654) == (404, "Equipamento não encontrado nesta usina")
    for campo in STRING:
        assert recusa(atributos={k: v for k, v in STRING.items() if k != campo}) == (
            422, f"Falta {campo} para cadastrar a string.")
    for campo, valor in (("numero", 0), ("numero", 33), ("quantidade_modulos", 0), ("modulo", " "),
                         # o teto é o do meuWatt (`module_count`): sem ele, 10**40 era aceito e servido na lista de lá
                         ("quantidade_modulos", nascimentos.MODULOS_MAX + 1), ("quantidade_modulos", 10 ** 40)):
        assert recusa(atributos={**STRING, campo: valor}) == (422, f"{campo}: valor inválido ({valor!r}).")
    # o número do pai que não cabe na coluna (no SQLite era 500) é 422 já no corpo, no cadastro e na correção
    for pai in (10 ** 30, 2 ** 31, 0, -1):
        assert recusa(pai=pai)[0] == 422, pai
        assert http.put(_url(c["ib"], 1), headers=_g(c["g"]),
                        json={"pai": pai, "atributos": STRING}).status_code == 422, pai
    assert recusa(atributos={**STRING, "kwp": 16}) == (422, "kwp: a string não tem este atributo.")
    # a entrada que já tem string no índice (a 1, que veio na lista do meuWatt)
    s1 = db.query(DeviceLink).filter_by(mw_ref="str:99:1").one()
    assert recusa(atributos={**STRING, "numero": 1}) == (
        409, f"A entrada 1 deste inversor já tem string no índice (GD-{s1.id:06d}). Se ela foi removida no meuWatt, "
             "cadastre-a de novo lá: ela volta com o mesmo número.")
    assert _estado(db) == antes
    # o inversor de outra usina não é pai aqui
    http.put(_foto(c["of"]), headers=_h(), json={"dispositivos": [{"ref": "inv:500", "tipo": "inversor", "nome": "I"}]})
    assert recusa(pai=db.query(DeviceLink).filter_by(mw_ref="inv:500").one().id) == (
        404, "Equipamento não encontrado nesta usina")
    # nasce: o nome não se escolhe (é o que a lista do meuWatt vai mandar), o pai é o inversor
    r = http.post(_url(c["ib"]), headers=_g(c["g"]),
                  json={"tipo": "string", "nome": "Fileira leste", "pai": c["inv"].id, "atributos": STRING})
    corpo = r.json()
    assert r.status_code == 201 and (corpo["nome"], corpo["pai"], corpo["atributos"], corpo["estado"]) == (
        "String 7", c["inv"].id, STRING, "aguardando")
    assert recusa() == (409, f"A entrada 7 deste inversor já está no cadastro GD-{corpo['gd']:06d}, que ainda não "
                             "nasceu no meuWatt.")
    assert _string(http, c, numero=8)["nome"] == "String 8"
    assert _string(http, c, numero=9, quantidade_modulos=nascimentos.MODULOS_MAX)["atributos"]["quantidade_modulos"] == 100


# --------------------------------------------------------------------------- a porta da máquina: a lista
def test_o_meuwatt_le_so_os_que_aguardam_e_so_nas_usinas_dele(http, c, db):
    assert http.get(MAQUINA, headers=_h()).json() == {"guarda_da_foto": True, "nascimentos": []}
    m = _medidor(http, c)
    s = _string(http, c)
    de_of = _medidor(http, c, usina=c["of"])
    r = http.get(MAQUINA, headers=_h())
    assert r.status_code == 200
    assert r.json() == {"guarda_da_foto": True, "nascimentos": [
        {"gd": m["gd"], "usina": {"gs": c["ib"].id, "meuwatt": {"slug": "ibitinga"}}, "tipo": "medidor_ssu",
         "nome": "SSU Fronteira 2", "pai": None,
         "atributos": {"modelo": "abs-cel-ssu", "ip": "192.168.100.30", "porta": 5027, "slave_id": 200,
                       "wh_por_pulso": 0.6, "rtc": 40.0, "rtp": 120.0}},
        {"gd": s["gd"], "usina": {"gs": c["ib"].id, "meuwatt": {"slug": "ibitinga"}}, "tipo": "string",
         "nome": "String 7", "pai": {"gd": c["inv"].id, "meuwatt": {"ref": "inv:99"}},
         "atributos": {"numero": 7, "modulo": "jinko-tiger-neo-570", "quantidade_modulos": 28}},
        {"gd": de_of["gd"], "usina": {"gs": c["of"].id, "meuwatt": {"slug": "ouro-fino"}}, "tipo": "medidor_ssu",
         "nome": "SSU Fronteira 2", "pai": None, "atributos": {**MEDIDOR, "rtc": 40.0, "rtp": 120.0}}]}
    acesso = db.query(AcessoGS).filter(AcessoGS.motivo.like("%aguardam nascer%")).one()
    assert (acesso.acao, acesso.sistema, acesso.gs_user_id) == ("leitura", "meuwatt", None)
    # quem não entra: a chave errada, o meuGuarda (sem usina ligada) e os que ainda não recebem dispositivo do GS
    assert http.get(MAQUINA, headers=_h(chave="errada")).status_code == 401
    assert http.get(MAQUINA).status_code == 401
    assert http.get(MAQUINA, headers=_h("meuguarda")).status_code == 403
    for outro, nome in (("meuplano", "meuPlano"), ("termovision", "TermoVision")):
        for r in (http.get(MAQUINA, headers=_h(outro)),
                  http.put(f"{MAQUINA}/{m['gd']}", headers=_h(outro), json={"resultado": "criado", "ref": "ssu:31"})):
            assert (r.status_code, r.json()["detail"]) == (
                403, f"O Gestão Solar ainda não cria dispositivo no {nome}: por enquanto, só no meuWatt.")
    # a usina que deixou de estar ligada ao meuWatt sai da lista (e o resultado dela é 404, como a usina que não existe)
    c["of"].mw_plant_slug = None
    db.commit()
    assert [n["gd"] for n in http.get(MAQUINA, headers=_h()).json()["nascimentos"]] == [m["gd"], s["gd"]]
    r = http.put(f"{MAQUINA}/{de_of['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:77"})
    assert (r.status_code, r.json()["detail"]) == (404, "Pessoa ou usina não encontrada.")
    # o recusado, o cancelado e o criado saem da lista
    http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "recusado", "status": 409, "motivo": "x"})
    assert [n["gd"] for n in http.get(MAQUINA, headers=_h()).json()["nascimentos"]] == [s["gd"]]
    http.put(f"{MAQUINA}/{s['gd']}", headers=_h(), json={"resultado": "criado", "ref": "str:99:7"})
    assert http.get(MAQUINA, headers=_h()).json() == {"guarda_da_foto": True, "nascimentos": []}


# --------------------------------------------------------------------------- a porta da máquina: o resultado
def test_o_criado_liga_a_referencia_e_a_lista_do_meuwatt_confirma_com_o_mesmo_numero(http, c, db):
    m, s = _medidor(http, c), _string(http, c)
    r = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"})
    assert r.status_code == 200
    assert r.json() == {"gd": m["gd"], "codigo": f"GD-{m['gd']:06d}", "estado": "criado", "ref": "ssu:31"}
    linha = db.get(DeviceLink, m["gd"])
    db.refresh(linha)
    assert (linha.mw_ref, linha.ativo) == ("ssu:31", False)        # ligado; ativo quando vier na lista do meuWatt
    h = db.query(HistoricoDaUsina).filter_by(campo="nascimento_de_dispositivo", sistema="meuwatt").one()
    assert (h.antes, h.depois, h.por_id) == (f"GD-{m['gd']:06d} SSU Fronteira 2: aguardando",
                                             f"GD-{m['gd']:06d} SSU Fronteira 2: criado no meuWatt (ssu:31)", None)
    assert db.query(AcessoGS).filter(AcessoGS.acao == "gravacao", AcessoGS.motivo.like("%resultado dos%")).count() == 1
    # o mesmo resultado de novo: 200, nada muda (o meuWatt repete quando não soube se chegou)
    antes = _estado(db)
    r2 = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"})
    assert r2.status_code == 200 and r2.json() == r.json() and _estado(db) == antes
    # outra referência para o mesmo número, e recusar o que já nasceu: 409, nada muda
    r = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:32"})
    assert (r.status_code, r.json()["detail"]) == (
        409, f"GD-{m['gd']:06d} já nasceu como ssu:31: não vira ssu:32. Nada foi gravado.")
    r = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "recusado", "status": 409, "motivo": "x"})
    assert (r.status_code, r.json()["detail"]) == (
        409, f"GD-{m['gd']:06d} já nasceu como ssu:31: não pode ser recusado. Nada foi gravado.")
    assert _estado(db) == antes
    # a string ainda aguarda: a lista que só traz referência CONHECIDA (a do medidor que já nasceu) passa, e confirma
    # o medidor com o número que ele já tinha: nenhum número novo
    total = db.query(DeviceLink).count()
    lista = [*LISTA, {"ref": "ssu:31", "tipo": "medidor_ssu", "nome": "SSU Fronteira 2 (meuWatt)", "pai": None}]
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": lista})
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert (corpo["criados"], corpo["alterados"], corpo["ausentes"]) == (0, 1, 0)
    do_medidor = {d["meuwatt"]["ref"]: d for d in corpo["dispositivos"]}["ssu:31"]
    assert do_medidor == {"gd": m["gd"], "codigo": f"GD-{m['gd']:06d}", "tipo": "medidor_ssu",
                          "nome": "SSU Fronteira 2 (meuWatt)", "pai": None, "ativo": True, "meuwatt": {"ref": "ssu:31"}}
    assert db.query(DeviceLink).count() == total
    # agora ele é um dispositivo como os outros: está na tela do gerente e na leitura do meuPlano
    tela = http.get(f"/api/empresa/usinas/{c['ib'].id}/dispositivos", headers=_g(c["g"])).json()
    assert [(g["tipo"], [i["gd"] for i in g["itens"]]) for g in tela["grupos"]] == [("medidor_ssu", [m["gd"]])]
    assert m["gd"] in [d["gd"] for d in http.get(_foto(c["ib"]), headers=_h("meuplano")).json()["dispositivos"]]
    assert http.get(_url(c["ib"]), headers=_g(c["g"])).json()["nascimentos"][0]["estado"] == "criado"
    # a string: a referência tem de ser a da entrada do cadastro (a vaga do pai e o número)
    http.put(f"{MAQUINA}/{s['gd']}", headers=_h(), json={"resultado": "criado", "ref": "str:99:7"})
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [
        *lista, {"ref": "str:99:7", "tipo": "string", "nome": "String 7", "pai": "inv:99"}]})
    assert r.status_code == 200 and (r.json()["criados"], r.json()["alterados"]) == (0, 1)
    da_string = {d["meuwatt"]["ref"]: d for d in r.json()["dispositivos"]}["str:99:7"]
    assert (da_string["gd"], da_string["pai"], da_string["ativo"]) == (s["gd"], c["inv"].id, True)
    assert db.query(DeviceLink).count() == total


def test_o_resultado_que_nao_serve_e_recusado_sem_gravar(http, c, db):
    m, s = _medidor(http, c), _string(http, c)
    cancelado = _medidor(http, c, atributos={**MEDIDOR, "slave_id": 201})
    assert http.delete(_url(c["ib"], cancelado["gd"]), headers=_g(c["g"])).status_code == 200
    antes = _estado(db)

    def manda(gd, **corpo):
        r = http.put(f"{MAQUINA}/{gd}", headers=_h(), json=corpo)
        return r.status_code, r.json()["detail"]

    # o número que não é de cadastro (um dispositivo comum, um que não existe): a mesma frase da usina que não existe
    for gd in (c["inv"].id, 987654):
        assert manda(gd, resultado="criado", ref="ssu:31") == (404, "Pessoa ou usina não encontrada.")
    assert manda(cancelado["gd"], resultado="criado", ref="ssu:31") == (
        410, f"O cadastro GD-{cancelado['gd']:06d} foi cancelado no Gestão Solar.")
    assert manda(cancelado["gd"], resultado="recusado", status=409, motivo="x")[0] == 410
    # a grafia: o medidor é ssu:<número>; a string é a entrada do cadastro
    for ref in ("str:99:7", "inv:31", "ssu:abc", "SSU:31"):
        assert manda(m["gd"], resultado="criado", ref=ref) == (
            422, f"A referência {ref!r} não serve: o medidor da fronteira é ssu:<número>.")
    for ref in ("ssu:31", "str:99:8", "str:98:7"):
        assert manda(s["gd"], resultado="criado", ref=ref) == (
            422, f"A referência {ref!r} não serve: a string deste cadastro é str:99:7.")
    assert _estado(db) == antes
    # a referência que já é de outro dispositivo do GS
    assert http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"}).status_code == 200
    outro = _medidor(http, c, nome="SSU Fronteira 3", atributos={**MEDIDOR, "slave_id": 202})
    antes = _estado(db)
    assert manda(outro["gd"], resultado="criado", ref="ssu:31") == (
        409, f"A referência ssu:31 já é GD-{m['gd']:06d} no GS: não pode ser também GD-{outro['gd']:06d}. Nada foi "
             "gravado.")
    # o corpo fora do formato: o 422 do FastAPI
    for corpo in ({"resultado": "criado"}, {"resultado": "criado", "ref": "ssu:40", "motivo": "x"},
                  {"resultado": "recusado", "motivo": "x"}, {"resultado": "recusado", "status": 500, "motivo": "x"},
                  {"resultado": "recusado", "status": 409, "motivo": ""}, {"resultado": "talvez"},
                  {"resultado": "criado", "ref": "ssu:40", "a_mais": 1}):
        r = http.put(f"{MAQUINA}/{outro['gd']}", headers=_h(), json=corpo)
        assert r.status_code == 422 and isinstance(r.json()["detail"], list), corpo
    assert http.put(f"{MAQUINA}/{outro['gd']}", headers=_h(chave="errada"),
                    json={"resultado": "criado", "ref": "ssu:40"}).status_code == 401
    assert _estado(db) == antes


def test_o_recusado_sai_da_lista_a_frase_vai_ao_gerente_e_o_corrigido_volta_a_aguardar(http, c, db):
    m = _medidor(http, c)
    # o que ainda aguarda não se corrige (o meuWatt pode estar criando agora)
    r = http.put(_url(c["ib"], m["gd"]), headers=_g(c["g"]), json={"nome": "SSU", "atributos": MEDIDOR})
    assert (r.status_code, r.json()["detail"]) == (
        409, "Este cadastro está esperando o meuWatt: para mudar, cancele e cadastre de novo.")
    frase = "O endereço 192.168.100.30:5027 slave 200 já está em uso nesta usina por SSU Fronteira (ssu:12)."
    r = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "recusado", "status": 409, "motivo": frase})
    assert r.status_code == 200
    assert r.json() == {"gd": m["gd"], "codigo": f"GD-{m['gd']:06d}", "estado": "recusado", "ref": None}
    antes = _estado(db)
    assert http.put(f"{MAQUINA}/{m['gd']}", headers=_h(),
                    json={"resultado": "recusado", "status": 409, "motivo": frase}).status_code == 200
    assert _estado(db) == antes                            # a mesma recusa de novo não muda nada
    assert http.get(MAQUINA, headers=_h()).json()["nascimentos"] == []
    visto = http.get(_url(c["ib"]), headers=_g(c["g"])).json()["nascimentos"][0]
    assert (visto["estado"], visto["motivo"], visto["recusa_status"], visto["ref"]) == ("recusado", frase, 409, None)
    # o recusado não segura a lista do meuWatt (não aguarda nada)
    nova = [*LISTA, {"ref": "ssu:12", "tipo": "medidor_ssu", "nome": "SSU Fronteira", "pai": None}]
    assert http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": nova}).status_code == 200
    # a pessoa corrige: as mesmas regras do cadastro, o mesmo número, e volta a aguardar
    r = http.put(_url(c["ib"], m["gd"]), headers=_g(c["g"]), json={"nome": "SSU", "atributos": {**MEDIDOR, "rtc": 0}})
    assert (r.status_code, r.json()["detail"]) == (422, "rtc: valor inválido (0).")
    r = http.put(_url(c["ib"], m["gd"]), headers=_g(c["g"]),
                 json={"nome": "SSU Fronteira 2", "atributos": {**MEDIDOR, "slave_id": 201}})
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert (corpo["gd"], corpo["estado"], corpo["motivo"], corpo["recusa_status"], corpo["atributos"]["slave_id"]) == (
        m["gd"], "aguardando", None, None, 201)
    pendente = http.get(MAQUINA, headers=_h()).json()["nascimentos"]
    assert [(n["gd"], n["atributos"]["slave_id"]) for n in pendente] == [(m["gd"], 201)]
    # o que o meuWatt criou apesar de recusado antes aqui (o resultado atrasado): vale o que existe lá
    http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "recusado", "status": 409, "motivo": "x"})
    r = http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"})
    assert r.status_code == 200 and r.json()["estado"] == "criado"
    r = http.put(_url(c["ib"], m["gd"]), headers=_g(c["g"]), json={"nome": "SSU", "atributos": MEDIDOR})
    assert (r.status_code, r.json()["detail"]) == (409, "Este dispositivo já nasceu no meuWatt: mude lá.")


# --------------------------------------------------------------------------- a guarda da foto
def test_com_nascimento_aguardando_a_lista_com_referencia_desconhecida_e_409_e_nada_e_gravado(http, c, db):
    m, s = _medidor(http, c), _string(http, c)
    antes = _estado(db)
    # o meuWatt criou o medidor (ssu:31) e o resultado não chegou aqui: a lista traz a referência que o GS não conhece
    nova = [LISTA[0], {**LISTA[1], "nome": "INV12 renomeado"},
            {"ref": "ssu:31", "tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "pai": None}]
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": nova})
    assert r.status_code == 409
    assert r.json() == {"detail": {
        "mensagem": f"Há dispositivo cadastrado no Gestão Solar esperando nascer nesta usina (GD-{m['gd']:06d}, "
                    f"GD-{s['gd']:06d}), e a lista trouxe referência que o GS não conhece (ssu:31): devolva antes o "
                    "resultado de cada nascimento. Nada foi gravado.",
        "nascimentos_abertos": [m["gd"], s["gd"]]}}
    # nada: nem a referência nova, nem o nome que mudou, nem o ausente (a string 1 não veio), nem o registro de acesso
    assert _estado(db) == antes
    # a outra usina do meuWatt, sem nascimento aguardando, segue recebendo referência nova
    r = http.put(_foto(c["of"]), headers=_h(), json={"dispositivos": [{"ref": "ssu:50", "tipo": "medidor_ssu",
                                                                       "nome": "SSU", "pai": None}]})
    assert r.status_code == 200 and r.json()["criados"] == 1
    # o meuWatt devolve o resultado do que ele criou; a string segue aguardando e a MESMA lista agora passa
    assert http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"}).status_code == 200
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": nova})
    assert r.status_code == 200, r.text
    assert (r.json()["criados"], r.json()["alterados"], r.json()["ausentes"]) == (0, 2, 1)
    assert {d["meuwatt"]["ref"]: d["gd"] for d in r.json()["dispositivos"]}["ssu:31"] == m["gd"]
    # e outra desconhecida continua recusada enquanto a string aguarda, até ela ser recusada ou cancelada
    mais = [*nova, {"ref": "trafo:42", "tipo": "transformador", "nome": "TR-02", "pai": None}]
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": mais})
    assert r.status_code == 409 and r.json()["detail"]["nascimentos_abertos"] == [s["gd"]]
    assert http.delete(_url(c["ib"], s["gd"]), headers=_g(c["g"])).status_code == 200
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": mais})
    assert r.status_code == 200 and r.json()["criados"] == 1


def test_a_guarda_vem_depois_da_conferencia_da_lista_e_so_le(http, c, db):
    _medidor(http, c)
    antes = _estado(db)
    # a lista que não serve continua 422, com a frase de sempre
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [{"ref": "xx:1", "tipo": "inversor", "nome": "I"}]})
    assert r.status_code == 422 and "não serve" in r.json()["detail"]
    # quem não manda lista continua 403, e a usina de outro continua 404
    assert http.put(_foto(c["ib"]), headers=_h("meuplano"), json={"dispositivos": []}).status_code == 403
    assert http.put(_foto(c["so_mp"]), headers=_h(), json={"dispositivos": []}).status_code == 404
    assert _estado(db) == antes
    # a lista vazia e a lista só com conhecidas passam com nascimento aguardando
    assert http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": LISTA}).status_code == 200
    assert http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": []}).json()["ausentes"] == 3


# --------------------------------------------------------------------------- o cancelamento
def test_o_gerente_cancela_o_que_nao_nasceu_e_o_numero_nao_volta(http, c, db):
    m = _medidor(http, c)
    r = http.delete(_url(c["ib"], m["gd"]), headers=_g(c["g"]))
    assert r.status_code == 200 and (r.json()["gd"], r.json()["estado"]) == (m["gd"], "cancelado")
    assert db.query(Nascimento).one().cancelado_por_id == c["g"].id
    h = db.query(HistoricoDaUsina).filter_by(campo="nascimento_de_dispositivo").order_by(HistoricoDaUsina.id.desc()).first()
    assert (h.antes, h.depois, h.por_id) == (f"GD-{m['gd']:06d} SSU Fronteira 2: aguardando",
                                             f"GD-{m['gd']:06d} SSU Fronteira 2: cancelado", c["g"].id)
    antes = _estado(db)
    assert http.delete(_url(c["ib"], m["gd"]), headers=_g(c["g"])).json()["estado"] == "cancelado"   # de novo: igual
    assert _estado(db) == antes
    # sai da lista do meuWatt; o resultado atrasado é 410; o cadastro segue na leitura do gerente, cancelado
    assert http.get(MAQUINA, headers=_h()).json()["nascimentos"] == []
    assert http.put(f"{MAQUINA}/{m['gd']}", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"}).status_code == 410
    assert [n["estado"] for n in http.get(_url(c["ib"]), headers=_g(c["g"])).json()["nascimentos"]] == ["cancelado"]
    r = http.put(_url(c["ib"], m["gd"]), headers=_g(c["g"]), json={"nome": "SSU", "atributos": MEDIDOR})
    assert (r.status_code, r.json()["detail"]) == (409, "Este cadastro foi cancelado: cadastre de novo.")
    assert http.delete(_url(c["ib"], 987654), headers=_g(c["g"])).status_code == 404
    assert http.delete(_url(c["of"], m["gd"]), headers=_g(c["g"])).status_code == 404       # o número é de outra usina
    # o número cancelado não é de mais ninguém: a linha fica, sem referência e fora das listas, e o que o meuWatt
    # criou apesar do cancelamento chega pela lista e ganha OUTRO número (sem nascimento aguardando, a lista passa)
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [
        *LISTA, {"ref": "ssu:31", "tipo": "medidor_ssu", "nome": "SSU Fronteira 2", "pai": None}]})
    assert r.status_code == 200 and r.json()["criados"] == 1
    novo = {d["meuwatt"]["ref"]: d["gd"] for d in r.json()["dispositivos"]}["ssu:31"]
    assert novo > m["gd"]
    morto = db.get(DeviceLink, m["gd"])
    db.refresh(morto)
    assert (morto.mw_ref, morto.ativo) == (None, False)
    assert m["gd"] not in [d["gd"] for d in http.get(_foto(c["ib"]), headers=_h("meuplano")).json()["dispositivos"]]
    outro = _medidor(http, c, atributos={**MEDIDOR, "slave_id": 201})       # o mesmo endereço já não esbarra no cancelado
    assert outro["gd"] > novo
    # o recusado também se cancela; o que já nasceu, não
    http.put(f"{MAQUINA}/{outro['gd']}", headers=_h(), json={"resultado": "recusado", "status": 422, "motivo": "x"})
    assert http.delete(_url(c["ib"], outro["gd"]), headers=_g(c["g"])).json()["estado"] == "cancelado"
    s = _string(http, c)
    http.put(f"{MAQUINA}/{s['gd']}", headers=_h(), json={"resultado": "criado", "ref": "str:99:7"})
    r = http.delete(_url(c["ib"], s["gd"]), headers=_g(c["g"]))
    assert (r.status_code, r.json()["detail"]) == (
        409, "Este dispositivo já nasceu no meuWatt (str:99:7): para tirá-lo, remova lá.")


# --------------------------------------------------------------------------- o clique junto com o resultado
def test_o_cancelar_o_corrigir_e_o_resultado_travam_o_pedido_e_decidem_pelo_que_esta_gravado(http, c, db):
    """O gerente cancela (ou corrige) no mesmo instante em que o meuWatt devolve o resultado: os três leem o pedido,
    decidem pelo estado e gravam. Sem a trava, o segundo decidia pelo estado que JÁ leu e o pedido terminava cancelado
    (ou aguardando de novo) com a referência gravada. O SQLite da suíte não tem a trava de linha: confere-se o SELECT
    que vai ao Postgres (`FOR UPDATE` no pedido e no dispositivo, não na usina) e, com o outro lado gravando por fora
    da sessão depois de ela já ter lido, que a decisão é pelo que está no banco."""
    from sqlalchemy import event, text                 # `text` com `:nome`: o mesmo SQL roda no SQLite e no Postgres
    from sqlalchemy.dialects import postgresql

    def por_fora(gd, estado, ref=None):
        """O que a OUTRA transação confirmou enquanto esta esperava a trava (a sessão não fica sabendo)."""
        db.connection().execute(text("UPDATE gs_device_nascimentos SET estado = :e WHERE device_link_id = :gd"),
                                {"e": estado, "gd": gd})
        db.connection().execute(text("UPDATE gs_device_links SET mw_ref = :ref WHERE id = :gd"), {"ref": ref, "gd": gd})

    def ja_lido(gd):
        return db.query(Nascimento).filter_by(device_link_id=gd).one(), db.get(DeviceLink, gd)

    def gravado(gd):
        return db.connection().execute(text(
            "SELECT n.estado, d.mw_ref FROM gs_device_nascimentos n JOIN gs_device_links d ON d.id = n.device_link_id "
            "WHERE d.id = :gd"), {"gd": gd}).one()

    lidos = []
    ouvir = lambda estado: lidos.append(estado.statement) if estado.is_select else None  # noqa: E731
    event.listen(db, "do_orm_execute", ouvir)
    try:
        # cancelar x criado: os dois leram aguardando; o criado confirmou primeiro
        m = _medidor(http, c)
        pedido, linha = ja_lido(m["gd"])
        assert (pedido.estado, linha.mw_ref) == ("aguardando", None)
        por_fora(m["gd"], "criado", "ssu:31")
        lidos.clear()
        with pytest.raises(nascimentos.Recusa) as recusa:
            nascimentos.cancelar(db, c["ib"], m["gd"], por=c["g"])
        assert (recusa.value.status, str(recusa.value)) == (
            409, "Este dispositivo já nasceu no meuWatt (ssu:31): para tirá-lo, remova lá.")
        do_gerente = next(q for q in lidos if "gs_device_nascimentos" in str(q))
        assert not db.dirty                                # nada a gravar: a recusa veio antes
        db.commit()
        assert tuple(gravado(m["gd"])) == ("criado", "ssu:31")
        # corrigir x criado atrasado no recusado: a correção não devolve à fila o que já nasceu
        outro = _medidor(http, c, atributos={**MEDIDOR, "slave_id": 201})
        http.put(f"{MAQUINA}/{outro['gd']}", headers=_h(), json={"resultado": "recusado", "status": 422, "motivo": "x"})
        assert ja_lido(outro["gd"])[0].estado == "recusado"
        por_fora(outro["gd"], "criado", "ssu:32")
        with pytest.raises(nascimentos.Recusa) as recusa:
            nascimentos.reenviar(db, c["ib"], outro["gd"], nome="SSU", pai_gd=None,
                                 atributos={**MEDIDOR, "slave_id": 202})
        assert (recusa.value.status, str(recusa.value)) == (409, "Este dispositivo já nasceu no meuWatt: mude lá.")
        assert not db.dirty                                # nada a gravar: a recusa veio antes
        db.commit()
        assert tuple(gravado(outro["gd"])) == ("criado", "ssu:32")
        assert http.get(MAQUINA, headers=_h()).json()["nascimentos"] == []
        # resultado x cancelar: o cancelamento confirmou primeiro, o criado é 410 e a referência não entra
        s = _string(http, c)
        assert ja_lido(s["gd"])[0].estado == "aguardando"
        por_fora(s["gd"], "cancelado")
        lidos.clear()
        with pytest.raises(nascimentos.Recusa) as recusa:
            nascimentos.resultado(db, "meuwatt", s["gd"], criado="str:99:7")
        assert recusa.value.status == 410
        da_maquina = next(q for q in lidos if "gs_device_nascimentos" in str(q))
        assert not db.dirty                                # nada a gravar: a recusa veio antes
        db.commit()
        assert tuple(gravado(s["gd"])) == ("cancelado", None)
    finally:
        event.remove(db, "do_orm_execute", ouvir)
    # o que vai ao Postgres: a trava de linha no pedido e no dispositivo (a usina, só lida, fica livre)
    for consulta in (do_gerente, da_maquina):
        sql = str(consulta.compile(dialect=postgresql.dialect()))
        assert sql.rstrip().endswith("FOR UPDATE OF gs_device_nascimentos, gs_device_links"), sql


# --------------------------------------------------------------------------- sem nascimento aguardando: como antes
def _roteiro(monkeypatch, com_a_guarda: bool) -> list:
    """A mesma sequência de listas num banco novo, com a guarda da foto ou sem ela (como era antes): devolve o status,
    os BYTES de cada resposta e o que ficou no banco."""
    from app.core.db import Base
    engine, db = _banco()
    with monkeypatch.context() as mp:
        for s, chave in CHAVES.items():
            mp.setattr(get_settings(), f"{s}_chave_interna", chave)
        mp.setattr(get_settings(), "nascimentos", True)
        mp.setattr(acessos, "_ultimos", {})
        if not com_a_guarda:
            mp.setattr(interno_dispositivos.nascimentos, "seguram_a_foto", lambda *a, **k: ([], []))
        app.dependency_overrides[get_db] = lambda: db
        try:
            http = TestClient(app)
            c = _cenario(db)
            # o que NÃO aguarda não conta: em Ibitinga um recusado e um cancelado; em Ouro Fino um que aguarda (é de
            # outra usina). Cadastrados antes da primeira lista, nos dois bancos, para os números serem os mesmos
            for usina, slave in ((c["ib"], 200), (c["ib"], 201), (c["of"], 200)):
                r = http.post(_url(usina), headers=_g(c["g"]), json={
                    "tipo": "medidor_ssu", "nome": "SSU", "atributos": {**MEDIDOR, "slave_id": slave}})
                assert r.status_code == 201, r.text
            gds = [n.device_link_id for n in db.query(Nascimento).order_by(Nascimento.id)]
            assert http.put(f"{MAQUINA}/{gds[0]}", headers=_h(),
                            json={"resultado": "recusado", "status": 409, "motivo": "x"}).status_code == 200
            assert http.delete(_url(c["ib"], gds[1]), headers=_g(c["g"])).status_code == 200
            listas = (LISTA, LISTA[::-1], LISTA[:1],
                      [*LISTA, {"ref": "ssu:31", "tipo": "medidor_ssu", "nome": "SSU", "pai": None},
                       {"ref": "rele:5", "tipo": "rele", "nome": "Relé", "pai": "trafo:41"}],
                      [], [{"ref": "xx:1", "tipo": "inversor", "nome": "I", "pai": None}],
                      [{**LISTA[0], "nome": "TR 1"}, {"ref": "str:99:2", "tipo": "string", "nome": "String 2",
                                                     "pai": "inv:99"}])
            saida = []
            for lista in listas:
                r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": lista})
                saida.append((r.status_code, r.content, r.headers.get("content-type")))
            r = http.get(_foto(c["ib"]), headers=_h())
            saida.append((r.status_code, r.content, r.headers.get("content-type")))
            saida.append([(x.id, x.plant_link_id, x.tipo, x.nome, x.pai_id, x.mw_ref, x.mp_node_id, x.tv_ref, x.ativo,
                           x.ausente_desde is None) for x in db.query(DeviceLink).order_by(DeviceLink.id)])
            saida.append([(a.acao, a.sistema, a.motivo) for a in db.query(AcessoGS).order_by(AcessoGS.id)])
            return saida
        finally:
            app.dependency_overrides.clear()
            db.close()
            Base.metadata.drop_all(engine)


def test_a_usina_sem_nascimento_aguardando_responde_a_lista_como_antes_byte_a_byte(monkeypatch):
    com, sem = _roteiro(monkeypatch, True), _roteiro(monkeypatch, False)
    assert [s for s, *_ in com[:8]] == [200, 200, 200, 200, 200, 422, 422, 200]
    assert com == sem
    assert b'"criados":2' in com[3][1] and b"ssu:31" in com[3][1]      # a referência nova entrou, com número novo


# --------------------------------------------------------------------------- NASCIMENTOS desligado
def test_desligado_as_rotas_se_fecham_e_a_lista_do_meuwatt_segue_como_antes(http, db, monkeypatch):
    """Nasce desligado (`NASCIMENTOS` falso): as quatro rotas da equipe são 404 e não criam pedido, as duas da máquina
    são 503 (depois da chave e do sistema), e a lista com referência que o GS não conhece entra (200)."""
    assert type(get_settings()).model_fields["nascimentos"].default is False      # o padrão
    monkeypatch.setattr(get_settings(), "nascimentos", False)
    c = _cenario(db)
    antes = _estado(db)
    corpo = {"tipo": "medidor_ssu", "nome": "SSU", "atributos": dict(MEDIDOR)}
    for r in (http.get(_url(c["ib"]), headers=_g(c["g"])), http.post(_url(c["ib"]), headers=_g(c["g"]), json=corpo),
              http.put(_url(c["ib"], 1), headers=_g(c["g"]), json={"nome": "SSU", "atributos": dict(MEDIDOR)}),
              http.delete(_url(c["ib"], 1), headers=_g(c["g"]))):
        assert (r.status_code, r.json()["detail"]) == (404, "Não encontrado")
    desligado = (503, "O Gestão Solar ainda não cria dispositivo em outro sistema neste ambiente.")
    for r in (http.get(MAQUINA, headers=_h()),
              http.put(f"{MAQUINA}/1", headers=_h(), json={"resultado": "criado", "ref": "ssu:31"})):
        assert (r.status_code, r.json()["detail"]) == desligado
    assert http.get(MAQUINA, headers=_h(chave="errada")).status_code == 401      # a chave vem antes
    assert http.get(MAQUINA, headers=_h("meuplano")).status_code == 403         # e o sistema também
    assert _estado(db) == antes
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [*LISTA, {"ref": "ssu:31", "tipo": "medidor_ssu",
                                                                                   "nome": "SSU", "pai": None}]})
    assert r.status_code == 200, r.text
    assert db.query(Nascimento).count() == 0


def test_desligado_com_pedido_de_antes_a_guarda_se_solta(http, c, db, monkeypatch):
    """O preço aceito de o desligado não ler a tabela dos nascimentos: o pedido que ficou aguardando quando alguém
    desligou NÃO segura mais a lista (a guarda nem roda), e a referência nova entra com OUTRO número, mesmo que seja a
    do dispositivo que o meuWatt criou por ele; e o número que não nasceu volta à lista do meuPlano, sem referência. Por
    isso o contrato manda cancelar os pedidos aguardando antes de desligar."""
    gd = _medidor(http, c)["gd"]
    monkeypatch.setattr(get_settings(), "nascimentos", False)
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [*LISTA, {"ref": "ssu:31", "tipo": "medidor_ssu",
                                                                                   "nome": "SSU", "pai": None}]})
    assert r.status_code == 200 and r.json()["criados"] == 1, r.text
    novo = db.query(DeviceLink).filter_by(mw_ref="ssu:31").one()
    assert novo.id != gd and db.query(Nascimento).filter_by(device_link_id=gd).one().estado == "aguardando"
    lidos = http.get(_foto(c["ib"]), headers=_h("meuplano")).json()["dispositivos"]
    assert {d["gd"]: d.get("meuwatt") for d in lidos}[gd] is None                 # o que não nasceu volta à lista
    # religada a chave, tudo volta: a guarda segura de novo e o número que não nasceu sai da lista
    monkeypatch.setattr(get_settings(), "nascimentos", True)
    r = http.put(_foto(c["ib"]), headers=_h(), json={"dispositivos": [{"ref": "ssu:32", "tipo": "medidor_ssu",
                                                                       "nome": "SSU 2", "pai": None}]})
    assert r.status_code == 409 and r.json()["detail"]["nascimentos_abertos"] == [gd], r.text
    assert gd not in {d["gd"] for d in http.get(_foto(c["ib"]), headers=_h("meuplano")).json()["dispositivos"]}


def test_a_guarda_nao_grava_nem_olha_a_lista_quando_nada_aguarda(db, http):
    c = _cenario(db)
    assert nascimentos.seguram_a_foto(db, "meuwatt", c["ib"], ["inv:1", "ssu:2"]) == ([], [])
    assert nascimentos.seguram_a_foto(db, "meuplano", c["ib"], ["inv:1"]) == ([], [])
    gd = _medidor(http, c)["gd"]
    assert nascimentos.seguram_a_foto(db, "meuwatt", c["ib"], []) == ([gd], [])
    assert nascimentos.seguram_a_foto(db, "meuwatt", c["ib"], ["inv:1", "ssu:2"]) == ([gd], ["inv:1", "ssu:2"])
    assert nascimentos.seguram_a_foto(db, "meuwatt", c["of"], ["inv:1"]) == ([], [])
    assert not db.new and not db.dirty
    get_settings().nascimentos = False                     # desligada, a guarda não roda (o `http` desfaz no fim)
    assert nascimentos.seguram_a_foto(db, "meuwatt", c["ib"], ["inv:1", "ssu:2"]) == ([], [])
