"""O "Status das usinas": cada usina com a hora do seu dado, e o que não se leu é dito, nunca vira "normal"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models.plant import PlantLink
from app.services.central import modelo_texto, status_usinas
from tests import central_apoio as apoio

AGORA = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)          # 08:00 em Brasília
FRESCOR = timedelta(minutes=20)


def _u(nome, slug="x", i=1):
    return PlantLink(id=i, nome=nome, mw_plant_slug=slug, ativo=True)


def _texto(fatos, atrasado=False):
    return status_usinas.compor(modelo_texto.PADRAO, fatos, AGORA, AGORA, atrasado)[0]


def test_dado_velho_e_sem_dado_desde_nunca_ligada_nem_parada():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA, data_at=AGORA - timedelta(minutes=47)),
                              apoio.leituras(AGORA), AGORA, FRESCOR)
    assert f.estado == "branco" and f.resumo == "sem dado desde 07:13"
    assert "PARADA" not in _texto([f]) and "gerando" not in _texto([f])


def test_parada_na_janela_e_vermelha_e_vem_primeiro():
    parada = status_usinas.avaliar(_u("Ouro Fino", i=2), apoio.monitoramento(AGORA, potencias=(0.0, 0.0), down=True),
                                   apoio.leituras(AGORA), AGORA, FRESCOR)
    ok = status_usinas.avaliar(_u("Aaa", i=3), apoio.monitoramento(AGORA), apoio.leituras(AGORA), AGORA, FRESCOR)
    assert parada.estado == "vermelho"
    texto = _texto([ok, parada])
    assert texto.index("Ouro Fino") < texto.index("Aaa") and "🔴" in texto and "PARADA" in texto


def test_rele_sem_leitura_e_amarelo_e_o_ja_sei_nao_conta():
    mudo = status_usinas.avaliar(_u("Pirapozinho"), apoio.monitoramento(AGORA),
                                 apoio.leituras(AGORA, comm="no_comm", desde=AGORA - timedelta(minutes=40)),
                                 AGORA, FRESCOR)
    assert mudo.estado == "amarelo" and any("Relé Skid 1 sem leitura há 40 min" in p for p in mudo.problemas)
    sabido = status_usinas.avaliar(_u("Pirapozinho"), apoio.monitoramento(AGORA),
                                   apoio.leituras(AGORA, comm="no_comm", ignorado=True), AGORA, FRESCOR)
    assert sabido.estado == "verde"


def test_sem_a_tela_leituras_usa_a_reserva_e_diz():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA), RuntimeError("503"), AGORA, FRESCOR)
    assert f.prova["reles"]["fonte"].startswith("reserva")


def test_meuwatt_fora_em_todas_a_mensagem_sai_dizendo_que_nao_leu():
    fatos = [status_usinas.avaliar(_u(n, i=i), RuntimeError("timeout"), None, AGORA, FRESCOR)
             for i, n in enumerate(("A", "B"), 1)]
    texto = _texto(fatos)
    assert "Não consegui ler" in texto or "não consegui ler" in texto.lower()
    assert "Tudo normal" not in texto


def test_fora_da_janela_solar_nao_e_parada():
    f = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA, potencias=(0.0,), janela=False,
                                                               status="bedtime"),
                              apoio.leituras(AGORA), AGORA, FRESCOR)
    assert f.estado == "verde" and f.resumo == "fora da janela solar"


def test_usina_sem_meuwatt_entra_numa_linha_e_atraso_aparece_no_cabecalho():
    sem = status_usinas.Fatos(9, "Ibitinga", "sem_monitoramento", "sem monitoramento")
    ok = status_usinas.avaliar(_u("Tietê"), apoio.monitoramento(AGORA), apoio.leituras(AGORA), AGORA, FRESCOR)
    texto = status_usinas.compor(modelo_texto.PADRAO, [ok, sem], AGORA, AGORA + timedelta(minutes=25), True)[0]
    assert "Ibitinga" in texto and "atrasou" in texto and "08:25" in texto
