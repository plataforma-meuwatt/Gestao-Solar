"""O script das decisões do Renan sobre a fila de confirmação (10/12/2026): ensaio não grava, `--aplicar` grava pelo
caminho da tela, rodar de novo não duplica, e o que não casa é recusado com o motivo."""

import importlib.util
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base
from app.models.empresa import Empresa
from app.models.plant import HistoricoDaUsina, PlantLink, UsinaAConfirmar
from app.models.user import Perfil, User

_spec = importlib.util.spec_from_file_location(
    "confirmar", Path(__file__).resolve().parents[1] / "scripts" / "confirmar_usinas_fora_do_gs.py")
script = importlib.util.module_from_spec(_spec)
sys.modules["confirmar"] = script
_spec.loader.exec_module(script)


@pytest.fixture
def fabrica(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    db = f()
    e = Empresa(nome="Splendor O&M")
    db.add(e)
    db.commit()
    db.add_all([User(apelido="renan.marquezini", nome="Renan", perfil=Perfil.GESTOR_EMPRESA, empresa_id=e.id),
                PlantLink(nome="Mairinque", empresa_id=e.id, mw_plant_slug="mairinque"),
                PlantLink(nome="Bady Bassit 2", empresa_id=e.id, mp_usina_id=900)])
    ineer = PlantLink(nome="Itatiba - Ineer", empresa_id=e.id, tv_codigo="n73tye3n", ativo=False)
    db.add(ineer)
    db.flush()
    db.add(HistoricoDaUsina(plant_link_id=ineer.id, campo="criada", depois="Mapa no TermoVision: n73tye3n",
                            sistema="gs", motivo="o gerente confirmou que é outra usina (pedido do TermoVision)"))
    db.add_all([
        UsinaAConfirmar(empresa_id=e.id, sistema="meuplano", referencia="2474", dados={"nome": "MAIRINQUE AREA 205"},
                        parecidas=[]),
        UsinaAConfirmar(empresa_id=e.id, sistema="termovision", referencia="khp6ynxr",
                        dados={"nome": "Mairinque 205"}, parecidas=[]),
        UsinaAConfirmar(empresa_id=e.id, sistema="meuplano", referencia="2468",
                        dados={"nome": "BADY BASSIT 02 - AREA 319", "cidade": "Bady Bassit"}, parecidas=[]),
        UsinaAConfirmar(empresa_id=e.id, sistema="meuplano", referencia="2466", dados={"nome": "OUTRO NOME"},
                        parecidas=[]),
        UsinaAConfirmar(empresa_id=e.id, sistema="meuplano", referencia="852", dados={"nome": "UFV Itatiba"},
                        parecidas=[]),
    ])
    db.commit()
    db.close()
    monkeypatch.setattr(script, "DECISOES", [d for d in script.DECISOES
                                             if d.referencia in {"2474", "khp6ynxr", "2468", "2466", "2469", "852"}])
    yield f
    Base.metadata.drop_all(engine)


def _estado(f):
    db = f()
    try:
        return (sorted((p.referencia, p.decisao, p.usina_id) for p in db.scalars(select(UsinaAConfirmar))),
                sorted((u.nome, u.mp_usina_id, u.tv_codigo) for u in db.scalars(select(PlantLink))),
                db.query(HistoricoDaUsina).count())
    finally:
        db.close()


def test_ensaio_nao_grava_e_diz_o_que_faria(fabrica):
    antes = _estado(fabrica)
    linhas = []
    c = script.rodar(fabrica, False, "renan.marquezini", linhas.append)
    assert _estado(fabrica) == antes
    texto = "\n".join(linhas)
    assert "ENSAIO" in texto
    assert "LIGADA à usina do GS Mairinque" in texto
    assert "DISPENSADA (fica só no termovision" in texto      # a do TermoVision não entra no GS
    assert "CRIADA no GS: BADY BASSIT 02 - AREA 319" in texto and "possível duplicata de Bady Bassit 2" in texto
    assert "o pedido se chama 'OUTRO NOME'" in texto          # o nome que não confere não é aplicado
    assert "não há pedido na fila" in texto                   # 2469 não está nesta fila
    # a Itatiba - Ineer do GS veio do TermoVision: a 852 do meuPlano não se liga a ela, entra nova e marcada
    assert "CRIADA no GS: UFV Itatiba" in texto and "Itatiba - Ineer (#" in texto and "origem TermoVision" in texto
    assert "origem: TermoVision (criada em" in texto
    # a lista só leitura das usinas do GS de origem TermoVision
    final = texto.split("Usinas JÁ no GS")[1]
    assert "Itatiba - Ineer" in final and "Mairinque" not in final
    assert c == {"feitas": 4, "ja_decididas": 0, "recusadas": 2}


def test_aplicar_grava_pela_rota_e_rodar_de_novo_nao_duplica(fabrica):
    c = script.rodar(fabrica, True, "renan.marquezini", lambda _: None)
    assert c["feitas"] == 4
    db0 = fabrica()
    ineer = db0.scalar(select(PlantLink).where(PlantLink.nome == "Itatiba - Ineer"))
    assert (ineer.mp_usina_id, ineer.tv_codigo, ineer.ativo) == (None, "n73tye3n", False)   # intocada
    nova852 = db0.scalar(select(PlantLink).where(PlantLink.mp_usina_id == 852))
    assert nova852.nome == "UFV Itatiba" and nova852.id != ineer.id
    db0.close()
    pedidos, usinas, n_hist = _estado(fabrica)
    db = fabrica()
    mairinque = db.scalar(select(PlantLink).where(PlantLink.nome == "Mairinque"))
    assert (mairinque.mp_usina_id, mairinque.tv_codigo) == (2474, None)   # a do TermoVision não foi ligada
    tv = db.scalar(select(UsinaAConfirmar).where(UsinaAConfirmar.referencia == "khp6ynxr"))
    assert tv.decisao == "descartada" and tv.usina_id is None
    assert db.query(HistoricoDaUsina).filter(HistoricoDaUsina.plant_link_id == mairinque.id,
                                             HistoricoDaUsina.campo == "observacao").count() == 1
    nova = db.scalar(select(PlantLink).where(PlantLink.mp_usina_id == 2468))
    assert nova is not None and nova.nome == "BADY BASSIT 02 - AREA 319"
    renan = db.scalar(select(User).where(User.apelido == "renan.marquezini"))
    decididos = db.scalars(select(UsinaAConfirmar).where(UsinaAConfirmar.decisao.is_not(None))).all()
    assert {p.decidido_por_id for p in decididos} == {renan.id}
    obs = db.scalars(select(HistoricoDaUsina).where(HistoricoDaUsina.plant_link_id == nova.id,
                                                    HistoricoDaUsina.campo == "observacao")).all()
    assert len(obs) == 1 and "Renan (via Nuvem)" in obs[0].depois and "esporádica/micro" in obs[0].depois
    db.close()

    linhas = []
    c2 = script.rodar(fabrica, True, "renan.marquezini", linhas.append)
    assert c2["feitas"] == 0 and c2["ja_decididas"] == 4
    assert _estado(fabrica) == (pedidos, usinas, n_hist)       # nada criado nem ligado de novo


def test_conta_que_nao_e_gerente_para_antes(fabrica):
    with pytest.raises(SystemExit):
        script.rodar(fabrica, False, "ninguem", lambda _: None)
