"""O bot NUNCA manda informação antiga nem "parado" com o skid gerando: o dia 02/12/2026 de Porto Ferreira, de novo.

O dono: "quero comprovação que o bot NUNCA irá enviar informações antigas como aconteceu hoje em Porto Ferreira. Então,
sempre quero, além do horário da leitura e fonte, que fale o horário do acontecimento; se foi trip, igual hoje que foi
falso em Porto, quero o horário do trip. Isso vai evitar falso positivo."

O que aconteceu (horas de Brasília; o Log do bot e o `gs_notificacoes_enviadas` de produção):
- 09:17, evento da rede (27 em vários relés no mesmo minuto): DEZ mensagens para o mesmo evento, de 09:20 a 09:44,
  uma a cada causa nova que os trips seguintes montavam; o de 01/12 19:12 ainda gerava aviso às 21:44.
- 11:23, "SKID-02: skid desarmado, inversores sem gerar", pelo 51-2 das 09:54 (os inversores religaram às 09:55) e uma
  parada do detector às 11:17, com o relé do Skid 2 medindo 816 kW (o total nulo, 272 kW em cada fase) e o helper
  lendo os quatro inversores em Grid-On. "Quase desloquei uma equipe".

As horas aqui são relativas a AGORA (com data fixa o teste quebraria dias depois).
"""

import itertools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.api.v1 import paradas as rota_paradas
from app.models.permissao import AvisoEnviado
from app.models.user import Perfil, User
from app.services import assistente_geracao as ger
from app.services import assistente_helper, avisos, diagnostico

_ids = itertools.count(1)
USINA = SimpleNamespace(id=4, mw_plant_slug="porto-ferreira", nome="Porto Ferreira")


def _z(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _rele(rid: int, skid: str, kw_por_fase: float | None, lido: datetime) -> dict:
    """Um relé como a tela Leituras do meuWatt devolve; o total da potência nulo, como o do Skid 2 em 02/12."""
    medida = lambda k, v: {"key": k, "status": "ok", "value": v, "last_valid_at": lido.isoformat()}  # noqa: E731
    return {"relay_id": rid, "name": f"RL-0{rid}", "transformer_name": skid, "last_read_at": lido.isoformat(),
            "readings": [{"key": "comm", "status": "ok"}, medida("voltage_a", 8410.0), medida("voltage_b", 8380.0),
                         medida("voltage_c", 8410.0), {"key": "total_active_power", "status": "ok", "value": None},
                         *[medida(f"active_power_{f}", kw_por_fase) for f in "abc"]]}


def _parada(skid: str, inv: str, desde: datetime, ate: datetime | None) -> dict:
    return {"id": next(_ids), "plant_id": 9378, "group_id": None, "transformer_name": skid, "slot_label": inv,
            "stopped_at": _z(desde), "resolved_at": _z(ate) if ate else None, "cause": "zero_active_power",
            "materiality": "material", "shadow_loss_kwh": 10.0, "inversores_no_skid": 4}


class _MeuWatt:
    def __init__(self):
        self.reles: list[dict] = []
        self.trips: dict[int, list[dict]] = {}
        self.historico: dict[int, list[tuple[datetime, float]]] = {}
        self.checks: dict = {}                              # o que a matriz conferiu (a lição 4 lê o relé dela)

    async def intraday_rele(self, slug, dia):
        """O histórico de 5 min de cada relé (`charts/intraday/relay`), em hora de Brasília: {relé: [(instante, kW)]}."""
        from app.core.datas import BRT
        return {"relays": [{"id": f"relay-{rid}", "points": [
            {"time": t.astimezone(BRT).strftime("%H:%M"), "total_active_power": kw}
            for t, kw in pts if t.astimezone(BRT).date() == dia]} for rid, pts in self.historico.items()]}

    async def leituras(self, slug):
        return {"read_evidence": "ok", "can_mark": True, "relays": self.reles}

    async def eventos_de_trip(self, slug, rele, n):
        return {"events": self.trips.get(rele, [])}

    async def verificacao_da_parada(self, plant_id, grupo=None, linha=None):
        return {"row": "R0", "result": "Parada: o próprio inversor registrou a falha", "kind": "parada",
                "checks": self.checks}


@pytest.fixture
def varredura(db, monkeypatch):
    """A varredura de 10 em 10 min (`avisos.diagnosticos_por_usuario`) com o meuWatt falso e o envio que grava a trava
    como o `_diagnosticos` da rota faz. `rodar()` devolve os textos que sairiam nesta volta."""
    pessoa = User(apelido="renan.marquezini", nome="Renan", perfil=Perfil.GESTOR_EMPRESA, senha_hash="x")
    db.add(pessoa)
    db.commit()
    mw, estado = _MeuWatt(), {"paradas": []}

    async def _detector(cliente, plant_id, saida):
        return estado["paradas"]

    async def _id(cliente, slug):
        return 9378

    monkeypatch.setattr(avisos.permissoes, "usuarios_com_permissao", lambda db_, c, s: [pessoa])
    monkeypatch.setattr(avisos, "usinas_do_usuario", lambda db_, p: [USINA])
    monkeypatch.setattr(avisos, "_leitores", lambda db_, ps, esc: {USINA.id: pessoa.id})
    monkeypatch.setattr(avisos.vinculos, "cliente_meuwatt", lambda db_, uid, **k: mw)
    monkeypatch.setattr(rota_paradas, "ler_do_detector", _detector)
    monkeypatch.setattr(rota_paradas, "_id_no_meuwatt", _id)
    monkeypatch.setattr(assistente_helper, "_cliente", lambda db_, u: None)    # o helper entra em outro teste

    async def rodar() -> list[str]:
        saida = await avisos.diagnosticos_por_usuario(db)
        for c in saida:
            db.add(AvisoEnviado(user_id=c.usuario.id, chave=c.achado.chave, enviado_em=datetime.now(UTC)))
        db.commit()
        return [c.achado.texto() for c in saida]

    return SimpleNamespace(mw=mw, estado=estado, rodar=rodar)


async def test_o_evento_da_rede_sai_uma_vez_com_a_hora_do_trip_da_leitura_e_a_fonte(varredura):
    agora = datetime.now(UTC)
    t0 = agora - timedelta(minutes=25)                      # "09:17": a rede caiu
    mw, est = varredura.mw, varredura.estado
    # 1ª volta: o 27 no mesmo minuto nos relés dos Skids 1 e 3, os inversores dos dois parados, os relés sem energia
    mw.reles = [_rele(1, "SKID-01", 0.0, agora - timedelta(minutes=2)), _rele(3, "SKID-03", 0.0, agora - timedelta(minutes=2))]
    # (os relés carimbam o mesmo evento em minutos vizinhos: cada skid vira um achado, e eram uma mensagem por skid)
    mw.trips = {1: [{"timestamp": _z(t0 - timedelta(minutes=2)), "trip_code": "27/59 PhA", "event": "TRIPPED"}],
                3: [{"timestamp": _z(t0 - timedelta(minutes=1)), "trip_code": "27/59 PhB", "event": "TRIPPED"}]}
    est["paradas"] = ([_parada("SKID-01", f"Inv 1{i}", t0, None) for i in range(1, 5)]
                      + [_parada("SKID-03", f"Inv 3{i}", t0 + timedelta(minutes=1), None) for i in range(1, 5)])
    primeira = await varredura.rodar()
    assert len(primeira) == 1                               # UM aviso para o evento (eram quatro na mesma volta)
    texto = primeira[0]
    hora = lambda t: diagnostico._h(t)                       # noqa: E731 — a hora de Brasília, como a mensagem escreve
    assert f"🕒 Aconteceu: trip 27/59 PhA às {hora(t0 - timedelta(minutes=2))}; parado desde {hora(t0)}" in texto
    assert "REDE" in texto and "No mesmo evento, SKID-03: skid desarmado" in texto
    assert f"trip 27/59 PhB às {hora(t0 - timedelta(minutes=1))}" in texto
    assert texto.endswith(f"_Fonte: meuWatt, paradas do detector, relé lido às {hora(agora - timedelta(minutes=2))}_")

    # 2ª volta: os 51 que chegaram depois mudam a causa e a junção dos skids; o evento é o mesmo e não sai de novo
    mw.trips[3].append({"timestamp": _z(t0 + timedelta(minutes=5)), "trip_code": "51-2", "event": "TRIPPED"})
    mw.trips[1].append({"timestamp": _z(t0 + timedelta(minutes=6)), "trip_code": "51-1", "event": "TRIPPED"})
    assert await varredura.rodar() == []

    # 3ª volta: voltou há 5 min, os relés medindo de novo; o evento já foi avisado
    for p in est["paradas"]:
        p["resolved_at"] = _z(agora - timedelta(minutes=5))
    mw.reles = [_rele(1, "SKID-01", 272.0, agora - timedelta(minutes=1)), _rele(3, "SKID-03", 272.0, agora - timedelta(minutes=1))]
    assert await varredura.rodar() == []


async def test_o_que_ja_voltou_ha_mais_de_meia_hora_nao_vira_aviso(varredura):
    """O evento visto pela 1ª vez depois de voltar (o deploy, o detector atrasado): é histórico, não aviso."""
    agora = datetime.now(UTC)
    t0 = agora - timedelta(hours=3)
    varredura.mw.reles = [_rele(1, "SKID-01", 272.0, agora - timedelta(minutes=1))]
    varredura.mw.trips = {1: [{"timestamp": _z(t0), "trip_code": "27/59 PhA", "event": "TRIPPED"}]}
    varredura.estado["paradas"] = [_parada("SKID-01", f"Inv 1{i}", t0, t0 + timedelta(minutes=13)) for i in range(1, 5)]
    assert await varredura.rodar() == []
    # o mesmo, voltando há 10 min: sai, dizendo quando aconteceu e quando voltou
    t1 = agora - timedelta(minutes=40)
    varredura.mw.trips = {1: [{"timestamp": _z(t1), "trip_code": "27/59 PhA", "event": "TRIPPED"}]}
    varredura.estado["paradas"] = [_parada("SKID-01", f"Inv 1{i}", t1, agora - timedelta(minutes=10)) for i in range(1, 5)]
    [texto] = await varredura.rodar()
    assert f"parado desde {diagnostico._h(t1)} até {diagnostico._h(agora - timedelta(minutes=10))}" in texto


async def test_skid_2_de_porto_ferreira_nao_sai_com_o_skid_gerando_e_o_trip_velho_nao_e_a_causa(varredura):
    agora = datetime.now(UTC)
    trip = agora - timedelta(minutes=89)                    # o 51-2 das 09:54, que nunca "limpou" na lista
    parou = agora - timedelta(minutes=6)                    # a parada do detector das 11:17
    mw, est = varredura.mw, varredura.estado
    mw.trips = {2: [{"timestamp": _z(trip), "trip_code": "51-2", "event": "TRIPPED"}]}
    est["paradas"] = [_parada("SKID-02", f"Inv 2{i}", parou, None) for i in range(1, 5)]
    # o relé do Skid 2 lido há 3 min: 272 kW em cada fase, o total nulo
    mw.reles = [_rele(2, "SKID-02", 272.0, agora - timedelta(minutes=3))]
    assert await varredura.rodar() == []                    # a trava: nada sai
    achados = await diagnostico.diagnosticar(mw, {"slug": "porto-ferreira", "nome": "Porto Ferreira"}, est["paradas"])
    assert achados and all(a.contradito and "816 kW" in a.contradito for a in achados)

    # Sem a leitura de agora do relé (a última de 40 min atrás): o 51-2 de 83 min antes NÃO é a causa da parada, e
    # nada diz "desarmado"; o aviso diz a hora da parada e de quando é a leitura do relé.
    mw.reles = [_rele(2, "SKID-02", 272.0, agora - timedelta(minutes=40))]
    [texto] = await varredura.rodar()
    assert "desarmad" not in texto.lower() and "51-2" not in texto
    assert f"🕒 Aconteceu: parado desde {diagnostico._h(parou)}, ainda parado na última leitura" in texto
    assert f"relé lido às {diagnostico._h(agora - timedelta(minutes=40))}" in texto


async def test_desarmado_agora_so_com_a_leitura_fresca_do_rele_sem_energia(varredura):
    """A bandeira de trip que não limpou, sozinha, é dado velho: "DESARMADO agora" pede o relé lendo zero agora."""
    agora = datetime.now(UTC)
    trip = agora - timedelta(hours=2)
    varredura.mw.trips = {2: [{"timestamp": _z(trip), "trip_code": "86", "event": "TRIPPED"}]}
    varredura.mw.reles = [_rele(2, "SKID-02", None, agora - timedelta(minutes=50))]     # sem leitura de agora
    assert await varredura.rodar() == []
    varredura.mw.reles = [_rele(2, "SKID-02", 272.0, agora - timedelta(minutes=2))]     # gerando agora
    assert await varredura.rodar() == []
    # sem energia, lido agora, e sem gerar desde o trip (o histórico de 5 min do relé)
    varredura.mw.reles = [_rele(2, "SKID-02", 0.0, agora - timedelta(minutes=2))]
    varredura.mw.historico = {2: []}
    [texto] = await varredura.rodar()
    assert "skid DESARMADO agora" in texto
    assert (f"🕒 Aconteceu: trip 86 às {diagnostico._h(trip)}, sem limpar; o relé leu às "
            f"{diagnostico._h(agora - timedelta(minutes=2))} sem energia passando") in texto


async def test_o_helper_lendo_os_inversores_gerando_tambem_trava(monkeypatch):
    """O helper (ao vivo) lê os quatro inversores em Grid-On: o "parado" do meuWatt não sai."""
    import app.services.assistente_helper as ah

    class Helper:
        async def rede(self):
            return {"ok": True, "vpn_ultimo_contato_s": 5}

        async def chamar(self, rota, corpo, origem, metodo="POST"):
            if rota == "/api/registry/devices":
                return {"resposta": {"devices": [{"category": "inverter", "tag": f"Inv 2{i}", "driver": "huawei_sun2000",
                                                  "group": "SKID-02", "ip": "10.1.170.2", "slave": i}
                                                 for i in range(1, 5)]}}
            if rota == "/api/read":
                return {"resposta": {"ok": True, "estado": "Grid-On (running)", "falha_ativa": False,
                                     "alarmes_ativos": False}}
            return {"ok": True}

    ah._VPN = None
    a = diagnostico.Achado("PARADA:zero_active_power", "skid inteiro parado", "alta", "Porto Ferreira", ["SKID-02"],
                           datetime.now(UTC) - timedelta(minutes=6), de_parada=True, todo_o_skid=True)
    await diagnostico.com_helper(Helper(), "porto-ferreira", [a])
    assert a.contradito == "o helper lê Inv 21, Inv 22, Inv 23, Inv 24 gerando agora"
    assert a.fontes[-1].startswith("helper, ao vivo às ")


async def test_a_tensao_do_rele_vem_com_a_hora_e_a_velha_nao_sai_como_de_agora():
    agora = datetime.now(UTC)
    mw = _MeuWatt()
    mw.reles = [_rele(1, "TR-01", 31.0, agora - timedelta(minutes=4)), _rele(2, "TR-02", 31.0, agora - timedelta(minutes=50))]

    async def monitoramento_atual(slug):
        return {"data_at": _z(agora - timedelta(minutes=4)), "relays": [
            {"relay_db_id": 1, "name": "RL-01", "model": "pextron", "transformer_name": "TR-01"},
            {"relay_db_id": 2, "name": "RL-02", "model": "pextron", "transformer_name": "TR-02"}]}

    mw.monitoramento_atual = monitoramento_atual
    ctx = ger.Contexto(db=None, user=None, telefone="+5517997377626", mw=mw,
                       usinas={"ibitinga": {"id": 1, "nome": "Ibitinga", "slug": "ibitinga"}})
    r = await ger.reles(ctx, {"usina": "ibitinga"})
    fresco, velho = r["reles"]
    assert fresco["tensao_v"] == [8410.0, 8380.0, 8410.0] and fresco["lido_em"] == diagnostico._h(agora - timedelta(minutes=4))
    assert fresco["potencia_kw"] == 93.0
    # a leitura de 50 min atrás não sai como valor de agora: nula, com a hora dela
    assert velho["tensao_v"] == [None, None, None] and velho["potencia_kw"] is None
    assert velho["lido_em"] == diagnostico._h(agora - timedelta(minutes=50))


async def test_a_queda_da_rede_e_a_falha_de_comunicacao_depois_sao_dois_eventos():
    """Porto Ferreira, 02/12/2026, as linhas reais do detector: cada skid parou às 09:17 (a rede; de volta entre 09:28 e
    09:33) e, às 11:17, os 20 inversores ficaram 7 min sem dado (falha de comunicação). Juntas por skid, viravam
    "parado desde 09:17 até 11:24", e o bot respondeu que os skids ficaram parados duas horas."""
    agora = datetime.now(UTC)
    rede, sem_dado = agora - timedelta(hours=3, minutes=40), agora - timedelta(hours=1, minutes=40)
    mw = _MeuWatt()
    mw.reles = [_rele(1, "SKID-01", 272.0, agora - timedelta(minutes=2))]
    mw.trips = {1: [{"timestamp": _z(rede - timedelta(minutes=1)), "trip_code": "27/59 PhA", "event": "TRIPPED"},
                    {"timestamp": _z(rede + timedelta(minutes=5)), "trip_code": "27/59 PhA", "event": "CLEARED"}]}
    linhas = ([_parada("SKID-01", f"Inv 1{i}", rede, rede + timedelta(minutes=11)) for i in range(1, 5)]
              + [{**_parada("SKID-01", f"Inv 1{i}", sem_dado, sem_dado + timedelta(minutes=7)),
                  "cause": "communication_failure"} for i in range(1, 5)])
    achados = await diagnostico.diagnosticar(mw, {"slug": "porto-ferreira", "nome": "Porto Ferreira"}, linhas)
    [a] = [x for x in achados if x.de_parada]             # a falha de comunicação sozinha não é parada
    assert a.quando == (f"trip 27/59 PhA às {diagnostico._h(rede - timedelta(minutes=1))}; parado desde "
                        f"{diagnostico._h(rede)} até {diagnostico._h(rede + timedelta(minutes=11))}")
    assert diagnostico._h(sem_dado) not in a.texto()


def _monitor(agora: datetime, gerando: dict[str, tuple[str, float]], ha_min: int = 2):
    """O `monitoring/current` do meuWatt: {inversor: (skid, kW)} lidos há `ha_min` minutos."""
    async def monitoramento_atual(slug):
        return {"inverters": [{"name": n, "meter_name": s, "active_power": kw * 1000,
                               "last_read_at": _z(agora - timedelta(minutes=ha_min))} for n, (s, kw) in gerando.items()]}
    return monitoramento_atual


async def test_o_inversor_parado_com_os_outros_do_skid_gerando_ainda_avisa(varredura):
    """A trava só desmente o que o aviso afirma: "Inv 42 parado (os outros do skid geram)" não é desmentido pelo relé
    do skid medindo (os outros três geram, é o normal) nem pelos outros inversores; só o próprio Inv 42 entregando."""
    agora = datetime.now(UTC)
    parou = agora - timedelta(minutes=25)
    varredura.mw.reles = [_rele(4, "SKID-04", 200.0, agora - timedelta(minutes=2))]
    varredura.mw.monitoramento_atual = _monitor(agora, {f"Inv 4{i}": ("SKID-04", 200.0) for i in (1, 3, 4)})
    varredura.estado["paradas"] = [_parada("SKID-04", "Inv 42", parou, None)]
    [texto] = await varredura.rodar()
    assert "Inv 42 parado (os outros do skid geram)" in texto
    assert f"🕒 Aconteceu: parado desde {diagnostico._h(parou)}, ainda parado na última leitura" in texto
    # o próprio Inv 42 entregando agora: desmentido, e a próxima volta não manda nada
    varredura.estado["paradas"] = [_parada("SKID-04", "Inv 42", parou + timedelta(minutes=30), None)]
    varredura.mw.monitoramento_atual = _monitor(agora, {f"Inv 4{i}": ("SKID-04", 200.0) for i in range(1, 5)})
    assert await varredura.rodar() == []


async def test_o_rele_lendo_zero_com_os_inversores_do_skid_gerando_nao_e_desarmado(varredura):
    """Porto Ferreira, 02/12/2026 13:13: céu fechado, o relé do Skid 2 leu 0 kW e os quatro inversores dele entregavam
    16 kW cada (13:16); a bandeira do 51-2 das 09:54 seguia "disparada" na lista. Sem o helper, sairia "DESARMADO"."""
    agora = datetime.now(UTC)
    varredura.mw.trips = {2: [{"timestamp": _z(agora - timedelta(hours=3, minutes=25)), "trip_code": "51-2",
                               "event": "TRIPPED"}]}
    varredura.mw.reles = [_rele(2, "SKID-02", 0.0, agora - timedelta(minutes=3))]
    varredura.mw.historico = {2: []}                     # o relé não mediu geração depois do trip
    varredura.mw.monitoramento_atual = _monitor(agora, {f"Inv 2{i}": ("SKID-02", 16.4) for i in range(1, 5)})
    assert await varredura.rodar() == []
    achados = await diagnostico.diagnosticar(varredura.mw, {"slug": "porto-ferreira", "nome": "Porto Ferreira"}, [])
    [a] = achados
    assert a.titulo == "skid DESARMADO agora" and a.contradito.startswith("4 inversor(es) do skid entregando 66 kW")
    assert a.para_ia()["titulo"].endswith("(DESMENTIDO pela leitura de agora)") and a.para_ia()["fazer"] == []


async def test_licao_4_ibitinga_o_rele_sozinho_nao_cala_a_parada_que_a_matriz_confirmou(varredura):
    """Ibitinga, 09/12/2026 14:20: os 4 inversores do TR-01 em "Shutdown - abnormal", 0 W, o medidor da fronteira em
    zero, e o RL-01 "medindo" ~360 kW a tarde toda. A matriz do meuWatt deu R0 com o relé "N/A"; o relé sozinho
    desmentiu a parada, nada saiu no WhatsApp e o cliente soube pela plataforma do inversor. "Foi falha grande"."""
    agora = datetime.now(UTC)
    t0 = agora - timedelta(minutes=20)
    mw, est = varredura.mw, varredura.estado
    mw.reles = [_rele(1, "TR-01", 120.0, agora - timedelta(minutes=2))]
    est["paradas"] = [{**_parada("TR-01", f"Inv {i}", t0, None), "detector_ate": _z(agora - timedelta(minutes=1))}
                      for i in range(1, 5)]
    # Sem o que a matriz concluiu do relé, a trava de 02/12 segue valendo: o relé medindo desmente (Porto Ferreira).
    assert await varredura.rodar() == []
    # A matriz pesou o relé e não o leu como gerando: o aviso SAI.
    mw.checks = {"rele": {"res": "na"}}
    [texto] = await varredura.rodar()
    assert "TR-01" in texto and "skid inteiro parado" in texto


async def test_licao_4_parada_que_segue_confirmada_nao_e_mensagem_do_passado(varredura):
    """A trava de horário contava do começo da parada: o aviso segurado na 1ª hora nunca mais saía, com a usina parada
    até a noite. A parada ainda aberta, confirmada pela matriz e com o detector fresco, é notícia de agora."""
    from app.services import trava_de_horario

    agora = datetime.now(UTC)
    t0 = agora - timedelta(hours=7)
    varredura.mw.reles = [_rele(1, "TR-01", 0.0, agora - timedelta(minutes=2))]
    paradas = [_parada("TR-01", f"Inv {i}", t0, None) for i in range(1, 5)]
    usina = {"slug": "ibitinga", "nome": "Ibitinga"}

    async def trava(ate):
        for p in paradas:
            p["detector_ate"] = _z(ate) if ate else None
        [a] = await diagnostico.diagnosticar(varredura.mw, usina, paradas, agora=agora)
        return a, trava_de_horario.motivo(a.evento_em, agora)

    assert (await trava(None))[1]                           # sem o detector: segue barrada (lição 3)
    assert (await trava(agora - timedelta(minutes=30)))[1]  # detector parado há 30 min: não prova o agora
    a, motivo = await trava(agora - timedelta(minutes=1))
    assert motivo is None and a.desde == t0                 # sai, e diz desde quando
    assert f"parado desde {diagnostico._h(t0)}, ainda parado" in a.texto() and "detector conferido às" in a.texto()
    resolvida = [{**p, "resolved_at": _z(agora - timedelta(minutes=5))} for p in paradas]
    [r] = await diagnostico.diagnosticar(varredura.mw, usina, resolvida, agora=agora)
    assert trava_de_horario.motivo(r.evento_em, agora)      # a que já voltou conta do começo, como antes
