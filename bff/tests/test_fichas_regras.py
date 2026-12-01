"""A conferência de UMA ficha de dispositivo (`services/fichas.conferir`, pura, sem banco): o que recusa a ficha
inteira, o que derruba só uma chave (e volta em `avisos`), os tetos, o que nunca viaja (dado de pessoa, de rede e número
comercial) e as chaves v1 de cada sistema, que têm de passar. Os vetores de `docs/contrato_fichas_vetores.json` são os
MESMOS que cada sistema que grava roda na suíte dele: se a regra muda aqui, o arquivo muda junto."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.api.v1 import interno_sistemas
from app.services import fichas

#: o relógio do GS nos vetores
AGORA = datetime(2026, 11, 30, 15, 0, 0, tzinfo=UTC)
VETORES = json.loads((Path(__file__).resolve().parents[2] / "docs" / "contrato_fichas_vetores.json")
                     .read_text(encoding="utf-8"))


def _f(fatos=None, ref="inv:412", **mais) -> dict:
    ficha = {"v": 1, "ref": ref, "generated_at": "2026-11-30T14:20:00Z", **mais}
    if fatos is not None:
        ficha["facts"] = fatos
    return ficha


def _conferir(ficha, quem="meuwatt") -> dict:
    return fichas.conferir(quem, ficha, AGORA)


@pytest.mark.parametrize("vetor", VETORES, ids=[v["nome"] for v in VETORES])
def test_os_vetores_do_contrato(vetor):
    r, espera = fichas.conferir(vetor["sistema"], vetor["ficha"], AGORA), vetor["espera"]
    if "motivo" in espera:
        assert (r["ok"], r["motivo"]) == (False, espera["motivo"])
        return
    assert r["ok"], r
    assert r["avisos"] == espera.get("avisos", [])
    if "fatos" in espera:
        assert r["fatos"] == espera["fatos"]


def test_os_vetores_cobrem_cada_regra_com_um_aceito_e_um_recusado():
    motivos = {v["espera"].get("motivo") for v in VETORES}
    # as recusas que dependem do banco (unknown_device, duplicate_ref, older_than_stored e o gd de outro dispositivo)
    # estão em `test_interno_fichas.py`
    assert motivos >= {None, "bad_envelope", "unsupported_version", "wrong_system", "bad_ref", "gd_mismatch",
                       "bad_generated_at", "generated_at_future", "bad_links", "too_many_keys", "too_large",
                       "personal_data"}
    avisos = {a["motivo"] for v in VETORES for a in v["espera"].get("avisos", [])}
    assert avisos == {"bad_key", "forbidden_key", "bad_value", "personal_data", "network_data"}
    assert {v["sistema"] for v in VETORES} == {"meuwatt", "meuplano", "termovision"}


def test_toda_recusa_tem_a_frase_dela_e_a_usina_de_cada_sistema_e_a_da_porta():
    motivos = {v["espera"]["motivo"] for v in VETORES if "motivo" in v["espera"]}
    assert motivos | {"duplicate_ref", "unknown_device", "older_than_stored"} == set(fichas.DETALHES)
    assert fichas.DA_USINA == interno_sistemas.REFERENCIA


def test_a_ficha_limpa_traz_o_que_a_gravacao_precisa():
    r = _conferir(_f({"down": True, "open_loss_kwh": 1}, gd="GD-000231", generated_at="2026-11-30T11:20:00-03:00",
                     links=[{"rel": "device", "title": "INV-03", "url": "https://app.meuwatt.com.br/x"}]))
    assert r == {"ok": True, "ref": "inv:412", "gd": 231, "v": 1, "removida": False, "no_id": None,
                 "gerada_em": datetime(2026, 11, 30, 14, 20, tzinfo=UTC), "fatos": {"down": True},
                 "links": [{"rel": "device", "title": "INV-03", "url": "https://app.meuwatt.com.br/x"}],
                 "avisos": [{"chave": "open_loss_kwh", "motivo": "forbidden_key"}]}
    assert r["gerada_em"].utcoffset() == timedelta(0)      # sempre em UTC, venha com o fuso que vier
    no = _conferir(_f({}, ref="node:88213"), "meuplano")
    assert (no["no_id"], no["gd"]) == (88213, None)
    usina = _conferir(_f({}, ref="usina"), "meuplano")
    assert (usina["ok"], usina["no_id"]) == (True, None)
    fora = _conferir({"v": 1, "ref": "inv:412", "generated_at": "2026-11-30T14:20:00Z", "removed": True})
    assert (fora["removida"], fora["fatos"], fora["links"]) == (True, {}, [])


def test_o_que_nao_e_objeto_e_a_referencia_que_nao_volta():
    for bruto in (None, 7, "ficha", [1]):
        assert _conferir(bruto) == {"ok": False, "ref": None, "motivo": "bad_envelope"}
    assert _conferir({"v": 1, "ref": 412})["ref"] is None  # a referência que não é texto não volta
    assert _conferir(_f({}, ref="x" * 61))["ref"] is None
    assert _conferir(_f({}, ref="INV:412")) == {"ok": False, "ref": "INV:412", "motivo": "bad_ref"}


def test_o_booleano_nao_e_inteiro():
    assert _conferir(_f({}, v=True))["motivo"] == "bad_envelope"
    assert _conferir(_f({}, gd=True))["motivo"] == "bad_envelope"
    r = _conferir(_f({"strings_count": True, "muted": True}))
    assert (r["fatos"], r["avisos"]) == ({"muted": True}, [{"chave": "strings_count", "motivo": "bad_value"}])


def test_o_numero_que_nao_e_finito_cai():
    # o `json.loads` do Python lê `NaN` e `1e400` (infinito): não chegam ao banco
    corpo = json.loads('{"a": NaN, "b": 1e400, "c": -1e400, "d": 1.5}')
    r = _conferir(_f(corpo))
    assert r["fatos"] == {"d": 1.5}
    assert r["avisos"] == [{"chave": k, "motivo": "bad_value"} for k in "abc"]


def test_as_chaves_que_precisam_de_outro_nome_quando_entrarem():
    """Duas chaves "para depois" da proposta caem na guarda comercial: ficam aqui para ninguém as agendar com este nome."""
    r = _conferir(_f({"availability_24h_pct": 99.1, "loss_pct": 0.5, "reachable": True}))
    assert r["fatos"] == {"reachable": True}
    assert r["avisos"] == [{"chave": "availability_24h_pct", "motivo": "forbidden_key"},
                           {"chave": "loss_pct", "motivo": "forbidden_key"}]


def test_o_aviso_e_a_recusa_nunca_repetem_o_valor():
    segredo = "joao.silva@empresa.com.br"
    r = _conferir(_f({"unit_model": segredo}))
    assert segredo not in json.dumps(r["avisos"])
    r = _conferir(_f({}, links=[{"rel": "device", "title": segredo, "url": "https://a.b/x"}]))
    assert segredo not in json.dumps(r) and r["motivo"] == "personal_data"
    assert all("{" not in frase.replace("{ref}", "") for frase in fichas.DETALHES.values())


def test_o_relogio_do_gs_decide_o_futuro():
    ficha = _f({}, generated_at="2026-11-30T15:05:01Z")
    assert _conferir(ficha)["motivo"] == "generated_at_future"
    assert fichas.conferir("meuwatt", ficha, AGORA + timedelta(seconds=1))["ok"] is True
    # o relógio sem fuso (o que o SQLite devolve) é lido como UTC
    assert fichas.conferir("meuwatt", ficha, AGORA.replace(tzinfo=None))["motivo"] == "generated_at_future"


def test_o_resumo_nao_depende_da_ordem_das_chaves():
    a = fichas.resumo(1, {"down": True, "muted": False}, [])
    assert a == fichas.resumo(1, {"muted": False, "down": True}, []) and len(a) == 64
    assert a != fichas.resumo(1, {"down": True, "muted": True}, [])
    assert a != fichas.resumo(1, {"down": True, "muted": False}, [{"rel": "device", "title": "x", "url": "https://a.b"}])


def test_quem_grava_vem_da_configuracao(monkeypatch):
    from app.core.config import get_settings

    assert fichas.sistemas_que_gravam() == ("meuwatt", "meuplano")       # o padrão: o TermoVision ainda não
    monkeypatch.setattr(get_settings(), "fichas_sistemas", " MeuWatt , termovision, meuguarda,, outro ")
    assert fichas.sistemas_que_gravam() == ("meuwatt", "termovision")   # só quem tem usina ligada no GS
    s = get_settings()
    assert (s.fichas_teto_lote, s.fichas_teto_corpo) == (500, 3_000_000)


def test_tudo_nasce_desligado():
    from app.core.config import Settings

    campos = Settings.model_fields
    assert (campos["fichas_gravar"].default, campos["fichas_ler"].default) == (False, False)
