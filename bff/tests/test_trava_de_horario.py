"""A trava de horário: aviso de evento com mais de 1 h não sai (o dono, 02/12/2026).

O caso (horas de Brasília): às 18:56 e 19:08 saíram três "skid DESARMADO agora" de Porto Ferreira (SKID-02, 03 e 05)
com os trips 51-2 das 09:54, 09:29 e 09:32. No pôr do sol os relés foram a zero, e a regra 3 leu o zero da noite como
disjuntor aberto; o helper dizia "Standby - no light". O dono: "mandou mensagem novamente do passado, eu PEDI que isso
NUNCA mais aconteça, instale trava de mensagens, toda mensagem da IA passará por um filtro de horário, o gestão pede:
qual horário do evento, se for superior a 1 hr não será entregue".

As horas são relativas a AGORA (com data fixa o teste quebraria dias depois).
"""

import inspect
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from app.api.v1 import avisos as rota_avisos
from app.clients import whatsapp
from app.services import avisos, diagnostico, push, trava_de_horario
from tests.test_nunca_dado_velho import _MeuWatt, _rele, _z

PORTO = {"slug": "porto-ferreira", "nome": "Porto Ferreira"}
PIRA = {"slug": "pirapozinho", "nome": "Pirapozinho"}


def test_a_regua_uma_hora_e_sem_hora_nao_sai():
    agora = datetime.now(UTC)
    assert trava_de_horario.motivo(agora - timedelta(minutes=59), agora) is None
    assert "o limite é 1 h" in trava_de_horario.motivo(agora - timedelta(minutes=61), agora)
    assert trava_de_horario.motivo(None, agora) == "sem a hora do evento"
    assert trava_de_horario.motivo(_z(agora - timedelta(minutes=5)), agora) is None          # ISO com Z, como o meuWatt
    assert trava_de_horario.motivo("lixo", agora) == "sem a hora do evento"


async def test_o_por_do_sol_de_porto_ferreira_nao_vira_desarmado():
    """18:55: os relés dos cinco skids lidos agora em ZERO (noite), e os 51-2 da manhã sem a linha de limpeza; cada
    skid voltou a gerar logo depois do trip (o SKID-02 com 518 kW às 09:55, o histórico de 5 min do relé)."""
    agora = datetime.now(UTC)
    mw = _MeuWatt()
    mw.reles = [_rele(i, f"SKID-0{i}", 0.0, agora - timedelta(minutes=1)) for i in range(1, 6)]
    trips = {2: agora - timedelta(hours=9, minutes=2), 3: agora - timedelta(hours=9, minutes=27),
             5: agora - timedelta(hours=9, minutes=24)}
    mw.trips = {r: [{"timestamp": _z(t), "trip_code": "51-2", "event": "TRIPPED"}] for r, t in trips.items()}
    mw.historico = {r: [(t + timedelta(minutes=5), 518.0)] for r, t in trips.items()}
    assert await diagnostico.diagnosticar(mw, PORTO, [], agora=agora) == []
    # e, mesmo que o histórico dissesse que não geraram, o trip de 9 h atrás não sai (a trava de horário)
    mw.historico = {r: [] for r in trips}
    achados = await diagnostico.diagnosticar(mw, PORTO, [], agora=agora)
    assert achados and all(trava_de_horario.motivo(a.evento_em, agora) for a in achados)


async def test_o_desligamento_de_madrugada_avisa_na_hora():
    """O dono, 03/12/2026: "pode acontecer desligamento de madrugada sim. A energia não acaba à noite?" Pirapozinho,
    12/11 22:48: o 47 no Skid 1 de noite, o relé lendo 7,8 kV (ele mede do lado da rede) e o skid sem gerar até o
    rearme das 07:34. O trip de agora, sem geração depois dele, é "desarmado" de noite também, e a trava deixa sair."""
    agora = datetime.now(UTC)
    mw = _MeuWatt()
    mw.reles = [_rele(i, f"SKID-0{i}", 0.0, agora - timedelta(minutes=1)) for i in range(1, 4)]
    mw.trips = {1: [{"timestamp": _z(agora - timedelta(minutes=6)), "trip_code": "47", "event": "TRIPPED"}]}
    mw.historico = {1: []}                                  # de noite: nenhum intervalo com geração depois do trip
    [a] = await diagnostico.diagnosticar(mw, PIRA, [], agora=agora)
    assert a.titulo == "skid DESARMADO agora" and a.skids == ["SKID-01"]
    assert trava_de_horario.motivo(a.evento_em, agora) is None
    # sem o histórico do relé: o trip de agora ainda avisa; o de 3 h atrás não (não dá para saber se religou)
    mw.historico = {}
    assert [x.skids for x in await diagnostico.diagnosticar(mw, PIRA, [], agora=agora)] == [["SKID-01"]]
    mw.trips = {1: [{"timestamp": _z(agora - timedelta(hours=3)), "trip_code": "47", "event": "TRIPPED"}]}
    assert await diagnostico.diagnosticar(mw, PIRA, [], agora=agora) == []


def _rota(db, monkeypatch, achados):
    """A rota da varredura com o achado pronto: grava o que sairia por push e por WhatsApp."""
    from app.models.plant import PlantLink
    from app.models.user import Perfil, User

    pessoa = User(apelido="renan.marquezini", nome="Renan", perfil=Perfil.GESTOR_EMPRESA, senha_hash="x",
                  telefone="+5517997377626")
    usina = PlantLink(id=4, nome="Porto Ferreira", mw_plant_slug="porto-ferreira", ativo=True)
    db.add_all([pessoa, usina])
    db.commit()
    saiu = {"push": [], "zap": []}

    async def _candidatos(db_):
        return [avisos.AvisoDeDiagnostico(usuario=pessoa, usina=usina, achado=a) for a in achados]

    async def _push(tokens, titulo, corpo, dados=None, *, evento_em):
        saiu["push"].append(evento_em)
        return push.Resultado(enviados=len(tokens))

    async def _zap(**k):
        saiu["zap"].append(k)
        return {"ok": True}

    monkeypatch.setattr(avisos, "diagnosticos_por_usuario", _candidatos)
    monkeypatch.setattr(avisos, "tokens_do_usuario", lambda db_, u: ["ExponentPushToken[x]"])
    monkeypatch.setattr(avisos, "na_janela_do_whatsapp", lambda db_, u: True)
    monkeypatch.setattr(rota_avisos.push, "enviar", _push)
    monkeypatch.setattr(whatsapp, "enviar_conteudo", _zap)
    return saiu


async def test_o_aviso_do_trip_da_manha_nao_sai_a_noite(db, monkeypatch):
    """A mensagem das 18:56, montada como saiu: o trip das 09:54. Nem push, nem WhatsApp; conta em `barrados`."""
    agora = datetime.now(UTC)
    velho = diagnostico.Achado("51", "skid DESARMADO agora", "alta", "Porto Ferreira", ["SKID-02"],
                               agora - timedelta(hours=9), quando="trip 51-2 às 09:54, sem limpar", todo_o_skid=True)
    saiu = _rota(db, monkeypatch, [velho])
    saida = rota_avisos.DisparoOut()
    await rota_avisos._diagnosticos(db, False, saida)
    assert saiu == {"push": [], "zap": []} and saida.barrados == 1 and saida.enviados == 0


async def test_o_evento_de_agora_sai_com_a_hora_dele(db, monkeypatch):
    agora = datetime.now(UTC)
    novo = diagnostico.Achado("51", "skid DESARMADO agora", "alta", "Porto Ferreira", ["SKID-02"],
                              agora - timedelta(minutes=8), todo_o_skid=True)
    saiu = _rota(db, monkeypatch, [novo])
    saida = rota_avisos.DisparoOut()
    await rota_avisos._diagnosticos(db, False, saida)
    assert saiu["push"] == [novo.desde] and saiu["zap"][0]["evento_em"] == novo.desde and saida.barrados == 0


def test_o_estado_sem_comeco_diz_quando_comecou():
    """Relé mudo: o evento é a última leitura válida (mudo desde ontem não é notícia hoje)."""
    agora = datetime.now(UTC)
    mudo = diagnostico.Achado("RELE_SEM_COMUNICACAO", "RL-02 sem comunicação", "media", "Ouro Fino", ["TR-02"], None,
                              observado_em=agora - timedelta(hours=20))
    assert mudo.evento_em == agora - timedelta(hours=20) and trava_de_horario.motivo(mudo.evento_em, agora)


async def test_os_tres_envios_reais_recusam_o_aviso_velho(monkeypatch):
    """A 2ª camada: mesmo quem esquecer a 1ª não passa pelos envios."""
    velho = datetime.now(UTC) - timedelta(hours=2)

    class _NaoChama:
        def __init__(self, *a, **k):
            raise AssertionError("o envio saiu para a rede")

    async def _req(*a, **k):
        raise AssertionError("o envio saiu para o gateway")

    monkeypatch.setattr(push.httpx, "AsyncClient", _NaoChama)
    monkeypatch.setattr(whatsapp, "_req", _req)
    r = await push.enviar(["ExponentPushToken[x]"], "t", "c", evento_em=velho)
    assert r.barrada and r.enviados == 0
    assert (await push.enviar(["ExponentPushToken[x]"], "t", "c", evento_em=None)).barrada == "sem a hora do evento"
    r = await whatsapp.enviar_template(telefone="+55", template="gs_parada", parametros=[], evento_em=velho)
    assert r["status"] == "barrada"
    for origem in ("diagnostico", "automacao:7", "termovision", "seguranca"):
        r = await whatsapp.enviar_conteudo(telefone="+55", tipo="text", texto="x", origem=origem, evento_em=velho)
        assert r["ok"] is False and r["barrada"]
        assert (await whatsapp.enviar_conteudo(telefone="+55", tipo="text", texto="x", origem=origem))["barrada"]


async def test_a_resposta_a_uma_pergunta_nao_passa_pela_trava(monkeypatch):
    """A pessoa perguntou ("teve trip hoje?"): a resposta sai, e ela mesma diz a hora do acontecimento."""
    chamadas = []

    async def _req(metodo, caminho, **k):
        chamadas.append(caminho)
        return {"ok": True}

    monkeypatch.setattr(whatsapp, "_req", _req)
    assert (await whatsapp.enviar_conteudo(telefone="+55", tipo="text", texto="O 51-2 disparou às 09:54"))["ok"]
    assert chamadas == ["/interno/conteudo"]


def test_o_push_exige_a_hora_do_evento():
    assert inspect.signature(push.enviar).parameters["evento_em"].default is inspect.Parameter.empty
    assert inspect.signature(whatsapp.enviar_template).parameters["evento_em"].default is inspect.Parameter.empty


def _chamadas(fonte: str, nome: str) -> list[str]:
    """O texto de cada chamada `nome(` (até o parêntese que fecha), sem a definição."""
    saida = []
    for m in re.finditer(rf"(?<!def ){re.escape(nome)}\(", fonte):
        i, nivel = m.end(), 1
        while nivel and i < len(fonte):
            nivel += {"(": 1, ")": -1}.get(fonte[i], 0)
            i += 1
        saida.append(fonte[m.start():i])
    return saida


def test_todo_aviso_do_codigo_leva_a_hora_do_evento():
    """Ninguém manda aviso sem perguntar a hora: push e modelo da Meta sempre; o texto do WhatsApp quando a origem é de
    aviso. Origem nova de aviso entra em `trava_de_horario.PROATIVAS`, senão este teste reprova."""
    app = Path(__file__).resolve().parents[1] / "app"
    faltam = []
    for arq in app.rglob("*.py"):
        fonte = arq.read_text(encoding="utf-8")
        for nome in ("push.enviar", "enviar_template"):
            faltam += [f"{arq.name}: {c[:60]}" for c in _chamadas(fonte, nome) if "evento_em=" not in c]
        for c in _chamadas(fonte, "enviar_conteudo"):
            origem = re.search(r'origem=f?"([^":{]+)', c)
            if origem is None:
                continue                                   # sem origem: a resposta ao que a pessoa mandou
            if not trava_de_horario.proativa(origem.group(1)) or "evento_em=" not in c:
                faltam.append(f"{arq.name}: {c[:80]}")
    assert faltam == []


def test_o_amanhecer_mudo_ainda_avisa():
    """Sem dado desde ontem e com sol: o evento é a 1ª volta que viu o sol hoje, não o último dado de ontem."""
    agora = datetime.now(UTC)
    mon = {"in_solar_window": True, "data_at": _z(agora - timedelta(hours=11))}
    avisos._ACORDOU.pop(999, None)
    assert avisos._acordou(999, mon, agora) == agora
    assert avisos._acordou(999, mon, agora + timedelta(minutes=40)) == agora           # o começo do dia não anda
    assert avisos._acordou(999, {"in_solar_window": False}, agora) is None
    evento = max(datetime.fromisoformat(mon["data_at"].replace("Z", "+00:00")), avisos._acordou(999, mon, agora))
    assert trava_de_horario.motivo(evento, agora + timedelta(minutes=40)) is None


def _pessoa_e_usina(db):
    from app.models.plant import PlantLink
    from app.models.user import User
    return db.query(User).filter_by(apelido="renan.marquezini").one(), db.get(PlantLink, 4)


async def test_o_push_de_parada_usa_a_hora_completa_e_segura_a_velha(db, monkeypatch):
    """O `desde` da parada é o HH:MM do texto; a trava lê o `down_since` inteiro (`evento_em`)."""
    agora = datetime.now(UTC)
    saiu = _rota(db, monkeypatch, [])
    pessoa, usina = _pessoa_e_usina(db)

    def _aviso(n, ha):
        return avisos.AvisoDeParada(usuario=pessoa, usina=usina, inversor=f"Inv {n}", equipamento_id=f"slot-{n}",
                                    chave=f"4:slot-{n}:{n}", desde=diagnostico._h(agora - ha), evento_em=_z(agora - ha))

    async def _candidatos(db_, imediatas=frozenset()):
        return [_aviso(41, timedelta(hours=3)), _aviso(42, timedelta(minutes=25))]

    monkeypatch.setattr(avisos, "paradas_por_usuario", _candidatos)
    saida = rota_avisos.DisparoOut()
    await rota_avisos._paradas(db, False, saida)
    assert saida.barrados == 1 and len(saiu["push"]) == 1
    assert trava_de_horario.motivo(saiu["push"][0]) is None


async def test_tracker_e_sem_comunicacao_velhos_nao_saem(db, monkeypatch):
    agora = datetime.now(UTC)
    saiu = _rota(db, monkeypatch, [])
    pessoa, usina = _pessoa_e_usina(db)

    async def _trackers(db_):
        return [avisos.AvisoDeTracker(usuario=pessoa, usina=usina, chave=f"4:tracker:{n}:volta", titulo="t", corpo="c",
                                      evento_em=agora - ha) for n, ha in ((1, timedelta(hours=5)), (2, timedelta(minutes=9)))]

    async def _sem_dado(db_):
        return [avisos.AvisoSemComunicacao(usuario=pessoa, usina=usina, desde=_z(agora - timedelta(hours=11)),
                                           chave="4:sem_dado:x", evento_em=agora - timedelta(hours=2))]

    monkeypatch.setattr(avisos, "trackers_por_usuario", _trackers)
    monkeypatch.setattr(avisos, "sem_comunicacao_por_usuario", _sem_dado)
    saida = rota_avisos.DisparoOut()
    await rota_avisos._trackers(db, False, saida)
    await rota_avisos._sem_comunicacao(db, False, saida)
    assert saida.barrados == 2 and saiu["push"] == [agora - timedelta(minutes=9)]


async def test_o_modelo_da_meta_de_evento_velho_nao_sai(db, cenario, envio_falso, monkeypatch):
    from app.services import motor
    usina, _, _ = cenario

    async def _coletar(db_, rel):
        return [motor.Evento(tipo="parada", plant_link_id=usina.id, chave="parada:velha", parametros=["a", "b", "c"],
                             evento_em=datetime.now(UTC) - timedelta(hours=5))]

    monkeypatch.setitem(motor.COLETORES, "parada", _coletar)
    rel = await motor.disparar(db, tipos=["parada"])
    assert envio_falso == [] and rel.enviadas == 0 and {l.situacao for l in rel.linhas} == {"barrada"}


from tests.test_motor_notificacoes import cenario, envio_falso  # noqa: E402,F401 — os fixtures do motor


async def test_a_parada_do_meuwatt_leva_a_hora_completa(db, monkeypatch):
    """O aviso de parada nasce com o `down_since` inteiro (o `desde` é só o HH:MM do texto)."""
    agora = datetime.now(UTC)
    _rota(db, monkeypatch, [])
    pessoa, usina = _pessoa_e_usina(db)
    desde = _z(agora - timedelta(minutes=30))

    class _MW:
        async def monitoramento_atual(self, slug):
            return {"inverters": [{"id": "slot-42", "name": "Inv 42", "down": True, "down_since": desde}]}

    async def _todas(cliente, slug, parados):
        return parados

    monkeypatch.setattr(avisos.permissoes, "usuarios_com_permissao", lambda db_, c, s: [pessoa])
    monkeypatch.setattr(avisos, "usinas_do_usuario", lambda db_, p: [usina])
    monkeypatch.setattr(avisos, "_leitores", lambda db_, ps, esc: {usina.id: pessoa.id})
    monkeypatch.setattr(avisos.vinculos, "cliente_meuwatt", lambda db_, uid, **k: _MW())
    monkeypatch.setattr(avisos, "_so_as_materiais", _todas)
    [a] = await avisos.paradas_por_usuario(db)
    assert a.evento_em == desde and trava_de_horario.motivo(a.evento_em) is None
