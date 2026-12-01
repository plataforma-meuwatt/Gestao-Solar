"""As fases 5 (o dispositivo que nasce no GS, `NASCIMENTOS`) e 6 (as fichas, `FICHAS_LER` / `FICHAS_GRAVAR`) nascem
DESLIGADAS, e desligadas elas não existem para as rotas que já existiam antes delas: nenhuma dessas rotas manda ao banco
uma consulta que cite as tabelas novas, e todas respondem o mesmo num banco SEM essas tabelas (o deploy em que a migração
não rodou: o Dockerfile segue assim mesmo).

As rotas de antes, cobertas aqui: a lista do meuWatt (`PUT /interno/maquina/usinas/{gs}/dispositivos`, a foto que o
meuWatt manda a cada 10 minutos), a leitura dela pelo meuWatt e pelo meuPlano (`GET …/dispositivos`), os nós do meuPlano
(`PUT …/dispositivos/nos`) e a tela Equipamentos do gerente (`GET /api/empresa/usinas/{id}/dispositivos` e o salvar
dela, `PUT …/dispositivos/nos`)."""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.db import Base, get_db
from app.core.security import criar_token_empresa
from app.main import app
from app.models.empresa import Empresa
from app.models.plant import DeviceLink, PlantLink
from app.models.user import Perfil, User
from app.services import acessos, integracoes

#: as tabelas das duas fases (as migrações fc2e0083ba94 e 7f1c93ab52de)
NOVAS = ("gs_device_nascimentos", "gs_device_cards", "gs_device_cards_rev", "gs_device_cards_sync")
CHAVES = {"meuwatt": "chave-mw", "meuplano": "chave-mp"}
LISTA = [{"ref": "trafo:41", "tipo": "transformador", "nome": "TR-01", "pai": None},
         {"ref": "inv:99", "tipo": "inversor", "nome": "INV12", "pai": "trafo:41"},
         {"ref": "str:99:1", "tipo": "string", "nome": "String 1", "pai": "inv:99"}]
SSU = {"ref": "ssu:31", "tipo": "medidor_ssu", "nome": "SSU Fronteira", "pai": None}
#: a árvore do meuPlano da usina, como o cliente de lá devolve
ARVORE = [{"id": 1, "parent_id": None, "type_code": "usina", "code": "IB", "display_name": "Ibitinga",
           "path": "Ibitinga", "display_order": 0, "node_kind": "PONTO_FUNCIONAL"},
          {"id": 101, "parent_id": 1, "type_code": "transformador_potencia", "code": "TR-S1", "display_name": "Trafo 1",
           "path": "Ibitinga > Trafo 1", "display_order": 1, "node_kind": "PONTO_FUNCIONAL"},
          {"id": 111, "parent_id": 101, "type_code": "inversor", "code": "INV-12", "display_name": "Inversor 12",
           "path": "Ibitinga > Trafo 1 > Inversor 12", "display_order": 1, "node_kind": "PONTO_FUNCIONAL"}]


def _h(sistema: str) -> dict:
    return {"X-Sistema": sistema, "X-Chave-Interna": CHAVES[sistema]}


def _roteiro(mp, *, tabelas_novas: bool, ligadas: bool = False) -> tuple[list, list[str]]:
    """As rotas de antes, na mesma sequência, num banco novo (com as tabelas novas ou sem elas). Devolve o status e os
    BYTES de cada resposta, e o texto de cada consulta que foi ao banco."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables
                                             if tabelas_novas or t.name not in NOVAS])
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    for s, chave in CHAVES.items():
        mp.setattr(get_settings(), f"{s}_chave_interna", chave)
    for chave in ("nascimentos", "fichas_ler", "fichas_gravar"):
        mp.setattr(get_settings(), chave, ligadas)
    mp.setattr(acessos, "_ultimos", {})

    class MeuPlano:
        async def nos_da_usina(self, usina_id):
            return ARVORE

    async def cliente(db_, empresa_id):
        return MeuPlano()
    mp.setattr(integracoes, "cliente_meuplano", cliente)
    app.dependency_overrides[get_db] = lambda: db
    try:
        empresa = Empresa(nome="Splendor O&M")
        db.add(empresa)
        db.commit()
        ib = PlantLink(nome="Ibitinga", empresa_id=empresa.id, mw_plant_slug="ibitinga", mp_usina_id=7)
        gerente = User(apelido="gerente.a", nome="Gerente A", perfil=Perfil.GESTOR_EMPRESA, empresa_id=empresa.id)
        db.add_all([ib, gerente])
        db.commit()
        g = {"Authorization": f"Bearer {criar_token_empresa(gerente.id)[0]}"}
        maquina, tela = f"/api/v1/interno/maquina/usinas/{ib.id}/dispositivos", f"/api/empresa/usinas/{ib.id}/dispositivos"
        sql: list[str] = []
        event.listen(engine, "before_cursor_execute", lambda *a: sql.append(a[2]))
        http, saida = TestClient(app), []

        def anota(r):
            saida.append((r.status_code, r.content))
        anota(http.put(maquina, headers=_h("meuwatt"), json={"dispositivos": LISTA}))
        anota(http.put(maquina, headers=_h("meuwatt"), json={"dispositivos": LISTA}))                 # a mesma: nada muda
        anota(http.put(maquina, headers=_h("meuwatt"), json={"dispositivos": [*LISTA, SSU]}))         # uma ref nova
        anota(http.put(maquina, headers=_h("meuwatt"), json={"dispositivos": LISTA[:2]}))             # a string some
        anota(http.put(maquina, headers=_h("meuwatt"), json={"dispositivos": [{**SSU, "pai": "inv:99"}]}))  # 422
        anota(http.get(maquina, headers=_h("meuwatt")))
        anota(http.get(maquina, headers=_h("meuplano")))
        anota(http.put(maquina + "/nos", headers=_h("meuplano"),
                       json={"nos": [{"ref": "inv:99", "node_id": 111}, {"ref": "inv:7", "node_id": 112}]}))
        anota(http.get(tela, headers=g))
        trafo = db.query(DeviceLink).filter_by(mw_ref="trafo:41").one().id
        anota(http.put(tela + "/nos", headers=g, json={"nos": [{"gd": trafo, "node_id": 101}]}))
        anota(http.get(tela, headers=g))
        return saida, sql
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


def _citam(sql: list[str]) -> list[str]:
    return [s for s in sql if any(t in s for t in NOVAS)]


def test_desligadas_as_rotas_de_antes_nao_consultam_as_tabelas_novas(monkeypatch):
    with monkeypatch.context() as mp:
        saida, sql = _roteiro(mp, tabelas_novas=True)
    assert [s for s, _ in saida] == [200, 200, 200, 200, 422, 200, 200, 200, 200, 200, 200]
    assert len(sql) > 50 and _citam(sql) == []
    assert all(b'"fichas"' not in corpo for _, corpo in saida)       # a chave da fase 6 nem sai na resposta
    # o controle: ligadas, as mesmas rotas consultam (a guarda da foto, o filtro das listas, as fichas da tela), então
    # o detector acima enxerga a consulta quando ela existe
    with monkeypatch.context() as mp:
        _, sql_ligadas = _roteiro(mp, tabelas_novas=True, ligadas=True)
    citadas = " ".join(_citam(sql_ligadas))
    assert "gs_device_nascimentos" in citadas and "gs_device_cards" in citadas


def test_desligadas_as_rotas_de_antes_respondem_igual_num_banco_sem_as_tabelas_novas(monkeypatch):
    """O deploy em que as duas migrações não rodaram: com as chaves desligadas, cada rota responde os mesmos bytes, com
    as mesmas consultas, que no banco com as tabelas."""
    with monkeypatch.context() as mp:
        com = _roteiro(mp, tabelas_novas=True)
    with monkeypatch.context() as mp:
        sem = _roteiro(mp, tabelas_novas=False)
    assert com == sem
    assert b'"criados":1' in com[0][2][1] and b"ssu:31" in com[0][2][1]       # a referência nova entrou


def test_a_ficha_da_equipe_com_nascimentos_desligado_nao_le_a_tabela_deles(monkeypatch):
    """Uma fase não depende da outra: fichas ligadas e nascimentos desligados, num banco sem `gs_device_nascimentos`,
    a ficha da equipe abre (o filtro do que não nasceu, `dispositivos.so_nascidos`, some com a chave)."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t.name != "gs_device_nascimentos"])
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    monkeypatch.setattr(get_settings(), "nascimentos", False)
    monkeypatch.setattr(get_settings(), "fichas_ler", True)
    app.dependency_overrides[get_db] = lambda: db
    try:
        empresa = Empresa(nome="Splendor O&M")
        db.add(empresa)
        db.commit()
        ib = PlantLink(nome="Ibitinga", empresa_id=empresa.id, mw_plant_slug="ibitinga")
        gerente = User(apelido="gerente.a", nome="Gerente A", perfil=Perfil.GESTOR_EMPRESA, empresa_id=empresa.id)
        db.add_all([ib, gerente])
        db.commit()
        trafo = DeviceLink(plant_link_id=ib.id, tipo="transformador", nome="TR-01", mw_ref="trafo:41")
        db.add(trafo)
        db.commit()
        db.add(DeviceLink(plant_link_id=ib.id, tipo="inversor", nome="INV12", mw_ref="inv:99", pai_id=trafo.id))
        db.commit()
        sql: list[str] = []
        event.listen(engine, "before_cursor_execute", lambda *a: sql.append(a[2]))
        r = TestClient(app).get(f"/api/empresa/usinas/{ib.id}/dispositivos/{trafo.id}/ficha",
                                headers={"Authorization": f"Bearer {criar_token_empresa(gerente.id)[0]}"})
        assert (r.status_code, r.json()["gd"], r.json()["children_count"]) == (200, trafo.id, 1), r.text
        assert sql and not any("gs_device_nascimentos" in s for s in sql)
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()
