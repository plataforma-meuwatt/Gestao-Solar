"""Toda resposta do bot diz de onde veio e de quando é (o dono, 02/12/2026: "Quero que toda resposta do bot mostre a
fonte da informação e o horário da coleta; se for algo pontual, tipo qual a tensão do relé, aí ele mostra o horário da
coleta"). O caso: a tensão do RL-01 de Ibitinga respondida sem a hora da leitura, e a potência do Skid 2 de Porto
Ferreira "sem dado" com 272 kW em cada fase."""

from datetime import UTC, datetime, timedelta

from app.core.datas import hora_brt
from app.services import assistente as a
from app.services import assistente_geracao as ger
from app.services import diagnostico


def _ctx(fontes=()):
    ctx = ger.Contexto(db=None, user=None, telefone="+5517997377626")
    ctx.fontes = list(fontes)
    return ctx


def test_cada_consulta_diz_de_onde_veio_e_de_quando_e():
    leitura = datetime.now(UTC) - timedelta(minutes=7)
    f = a._fonte("reles", {"usina": "ibitinga"}, {"coleta": leitura.isoformat().replace("+00:00", "Z"), "reles": []})
    assert f["fonte"] == "meuWatt" and f["coleta"] == leitura and not f["ao_vivo"]
    assert a._fonte("manutencao", {}, {"texto": "a OS 1638 está aberta"})["fonte"] == "meuPlano"
    assert a._fonte("consultar", {"nome": "reles_dia"}, {"consulta": "monitoramento_reles_dia"})["fonte"] == "meuWatt"
    assert a._fonte("consultar", {}, {"consulta": "manutencao_ordens"})["fonte"] == "meuPlano"
    assert a._fonte("usina_helper", {"rota": "/api/read"}, {"ok": True})["ao_vivo"] is True
    assert a._fonte("usina_helper", {"rota": "/api/registry/devices"}, {"ok": True})["ao_vivo"] is False
    assert a._fonte("usina_helper", {"rota": "/api/devices", "metodo": "GET"}, {"resposta": []})["ao_vivo"] is False
    assert a._fonte("usina_helper_catalogo", {}, {"rotas": []})["ao_vivo"] is False
    # a leitura que o equipamento não respondeu não é fonte (Ibitinga, 02/12: "o relé ficou sem resposta")
    assert a._fonte("usina_helper", {"rota": "/api/read"}, {"resposta": {"ok": False, "error": "sem resposta"}}) is None
    assert a._fonte("gemeo", {}, {"mes": "2026-11"})["fonte"] == "gêmeo digital do meuWatt"
    assert a._fonte("cameras", {}, {"cameras": []})["fonte"] == "meuGuarda"
    # a consulta que falhou não leu nada; formulário e busca no catálogo não são dado
    assert a._fonte("reles", {}, {"erro": "O monitoramento (meuWatt) não respondeu agora"}) is None
    assert a._fonte("formulario_de_cadastro", {}, {"ok": True}) is None
    # toda ferramenta do bot tem a fonte decidida (uma nova sem lugar no mapa sairia sem "Fonte")
    sem = [n for n in a.FERRAMENTAS if n not in a.FONTE_DA_FERRAMENTA and n != "consultar"
           and a.FERRAMENTAS[n][0].__module__.rsplit(".", 1)[-1] not in a.FONTE_DO_MODULO]
    assert sem == []


def test_a_linha_da_fonte_e_do_sistema():
    agora = datetime.now(UTC)
    lido = agora - timedelta(minutes=7)
    mw = {"fonte": "meuWatt", "coleta": lido, "em": agora, "ao_vivo": False}
    assert a.linha_da_fonte(_ctx([mw]), "x") == f"_Fonte: meuWatt, leitura das {hora_brt(lido.isoformat())}_"
    mais_velha = {**mw, "coleta": lido - timedelta(minutes=30)}
    assert a.linha_da_fonte(_ctx([mw, mais_velha]), "x") == (
        f"_Fonte: meuWatt, leituras de {hora_brt(mais_velha['coleta'].isoformat())} a {hora_brt(lido.isoformat())}_")
    mp = {"fonte": "meuPlano", "coleta": None, "em": agora, "ao_vivo": False}
    hl = {"fonte": "helper", "coleta": None, "em": agora, "ao_vivo": True}
    assert a.linha_da_fonte(_ctx([mw, mp, hl]), "x") == (
        f"_Fonte: meuWatt, leitura das {hora_brt(lido.isoformat())} · meuPlano, consultado às "
        f"{hora_brt(agora.isoformat())} · helper, ao vivo às {hora_brt(agora.isoformat())}_")
    # sem consulta: o número não sai como se tivesse sido conferido; "bom dia" não ganha rodapé
    assert a.linha_da_fonte(_ctx(), "O RL-01 está com 8.021 V") == "_Fonte: nenhuma consulta nesta mensagem._"
    assert a.linha_da_fonte(_ctx(), "Bom dia! Como posso ajudar?") == ""


class _Leituras:
    """O meuWatt de Porto Ferreira em 02/12: a tela Leituras com o total da potência nulo e 272 kW em cada fase."""

    def __init__(self):
        self.lido = datetime.now(UTC) - timedelta(minutes=4)

    async def monitoramento_atual(self, slug):
        return {"data_at": self.lido.isoformat(), "plant_sleeping": False, "relays": [
            {"relay_db_id": 2, "name": "RL-02", "model": "pextron-urp6000", "transformer_name": "SKID-02",
             "is_temperature_relay": False}]}

    async def leituras(self, slug):
        quando = self.lido.isoformat()
        medida = lambda k, v: {"key": k, "status": "ok", "value": v, "last_valid_at": quando}   # noqa: E731
        return {"relays": [{"relay_id": 2, "name": "RL-02", "transformer_name": "SKID-02", "readings": [
            {"key": "comm", "status": "ok"}, medida("voltage_a", 8410.0), medida("voltage_b", 8380.0),
            medida("voltage_c", 8410.0), {"key": "total_active_power", "status": "ok", "value": None},
            medida("active_power_a", 272.0), medida("active_power_b", 270.0), medida("active_power_c", 272.0)]}]}

    async def eventos_de_trip(self, slug, rele, n):
        return []


async def test_rele_com_a_hora_da_leitura_e_a_potencia_pelas_fases():
    mw = _Leituras()
    ctx = _ctx()
    ctx.mw, ctx.usinas = mw, {"porto-ferreira": {"id": 9378, "nome": "Porto Ferreira", "slug": "porto-ferreira"}}
    r = await ger.reles(ctx, {"usina": "porto"})
    rl = r["reles"][0]
    assert rl["lido_em"] == hora_brt(mw.lido.isoformat()) and rl["potencia_kw"] == 814.0
    assert a._fonte("reles", {}, r)["coleta"] == mw.lido


def test_o_aviso_do_diagnostico_diz_a_fonte():
    achado = diagnostico.Achado("27", "skid desarmou", "alta", "Porto Ferreira", ["SKID-02"], datetime.now(UTC),
                                fontes=["meuWatt, paradas do detector, relé lido às 11:20", "helper, ao vivo às 11:23"])
    assert achado.texto().endswith("_Fonte: meuWatt, paradas do detector, relé lido às 11:20 · helper, ao vivo às "
                                   "11:23_")
