"""A Central de notificações, a volta de um minuto: materializar sem duplicar, enviar pelo Telegram (um servidor HTTP
FALSO local, nunca a API real), tentar de novo, atrasar uma vez, perder o que passou do teto, cair no meio e retomar.

Plano: docs/planos/2026-12-10-central-de-notificacoes.md §11 (os critérios do revisor).
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.central import CentralEnvio, CentralGatilho, CentralTelegram, CentralTentativa
from app.services import integracoes
from app.services.central import canais, motor, versoes
from tests import central_apoio as apoio

TOKEN = "123456:TOKEN-FALSO-DO-TESTE"
# 10/12/2026 (quinta) 08:00 em Brasília = 11:00 UTC
OITO = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)


class Telegram:
    """A Bot API de mentira: guarda o que recebeu, devolve `message_id`, e falha quando mandam."""

    def __init__(self):
        self.recebidas: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.falhar: list[int] = []                    # status HTTP a devolver nas próximas chamadas de sendMessage
        self.caminhos: list[str] = []
        teste = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):                 # silêncio
                pass

            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                teste.caminhos.append(self.path)
                metodo = self.path.rsplit("/", 1)[-1]
                teste.recebidas.append((metodo, corpo))
                if metodo == "sendMessage" and teste.falhar:
                    st = teste.falhar.pop(0)
                    return self._json(st, {"ok": False, "error_code": st, "description": f"falha {st}"})
                if metodo == "sendMessage":
                    n = sum(1 for m, _ in teste.recebidas if m == "sendMessage")
                    return self._json(200, {"ok": True, "result": {"message_id": 1000 + n}})
                if metodo == "getUpdates":
                    off = corpo.get("offset") or 0
                    return self._json(200, {"ok": True, "result": [u for u in teste.updates
                                                                   if u["update_id"] >= off]})
                if metodo == "getMe":
                    return self._json(200, {"ok": True, "result": {"username": "Gestaosolar_bot"}})
                return self._json(404, {"ok": False, "description": "não existe"})

            def _json(self, st, dados):
                b = json.dumps(dados).encode()
                self.send_response(st)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def mensagens(self, chat_id=None):
        return [c for m, c in self.recebidas if m == "sendMessage" and (chat_id is None or c["chat_id"] == chat_id)]


@pytest.fixture
def tg(monkeypatch):
    t = Telegram()
    monkeypatch.setattr(get_settings(), "gs_telegram_bot_token", TOKEN)
    monkeypatch.setattr(get_settings(), "gs_telegram_api_url", t.url)
    monkeypatch.setattr(get_settings(), "gs_telegram_bot_nome", "")
    canais._BOT_NOME.clear()
    yield t
    t.srv.shutdown()


@pytest.fixture
def c(db):
    return apoio.montar(db)


@pytest.fixture
def mw(monkeypatch):
    m = apoio.MeuWatt()

    async def cliente(_db, _empresa):
        return m

    monkeypatch.setattr(integracoes, "cliente_meuwatt", cliente)
    return m


def _ligar_tg(db, *contas):
    for u in contas:
        db.merge(CentralTelegram(user_id=u.id, chat_id=str(9000 + u.id), vinculado_em=OITO))
    db.commit()


def _ligado(db, c, agora=OITO - timedelta(minutes=30), **mudar):
    """Um gatilho LIGADO às 08:00, 12:00, 15:00 e 17:00, para Renan e Kewyn no Telegram."""
    dest = mudar.pop("destinatarios", None) or [{"user_id": c.gerente.id, "canais": ["telegram"]},
                                                {"user_id": c.kewyn.id, "canais": ["telegram"]}]
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c, destinatarios=dest, **mudar), "primeiro rascunho",
                      agora=agora)
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, destinatarios=dest, ligado=True, **mudar), "ligar",
                        base=1, agora=agora)
    return g


def _tudo_ok(mw, agora):
    for s in ("pirapozinho", "tiete", "ouro-fino"):
        mw.mon[s] = apoio.monitoramento(agora)
        mw.leit[s] = apoio.leituras(agora)


def _envios(db):
    db.expire_all()
    return db.scalars(select(CentralEnvio).order_by(CentralEnvio.id)).all()


# ── materializar ────────────────────────────────────────────────────────────


async def test_o_horario_vira_um_envio_por_destinatario_e_canal_e_sai_uma_vez(db, c, mw, tg):
    _ligar_tg(db, c.gerente, c.kewyn)
    g = _ligado(db, c)
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=20))
    await motor.rodar_tique(db, OITO + timedelta(seconds=80))           # a volta seguinte não repete
    es = _envios(db)
    assert [(e.destinatario_id, e.canal, e.estado) for e in es] == [
        (c.gerente.id, "telegram", "enviado"), (c.kewyn.id, "telegram", "enviado")]
    assert len(tg.mensagens()) == 2
    texto = tg.mensagens(str(9000 + c.kewyn.id))[0]["text"]
    assert "08:00" in texto and "atrasou" not in texto
    assert "Ibitinga" in texto and "Sem monitoramento" in texto        # TODAS as usinas do GS
    assert es[0].evento_em is not None
    t = db.scalars(select(CentralTentativa).where(CentralTentativa.envio_id == es[0].id)).all()
    assert [x.fase for x in t] == ["iniciada", "desfecho"] and t[1].wamid.startswith("100")
    db.refresh(g)
    assert motor._utc(g.proxima_em) == datetime(2026, 12, 10, 15, 0, tzinfo=UTC)   # 12:00 em Brasília
    # o meuWatt foi lido UMA vez por usina para os dois destinatários
    assert sum(1 for k, _ in mw.chamadas if k == "mon") == 3


async def test_o_token_do_bot_nao_aparece_em_log_nem_em_erro(db, c, mw, tg, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    _ligar_tg(db, c.gerente, c.kewyn)
    _ligado(db, c)
    _tudo_ok(mw, OITO)
    tg.falhar = [400, 400]
    await motor.rodar_tique(db, OITO + timedelta(seconds=20))
    assert all(TOKEN not in r.getMessage() for r in caplog.records)
    assert all(TOKEN not in (e.erro or "") for e in _envios(db))
    assert any(TOKEN in p for p in tg.caminhos)                       # foi no caminho, só para a API


async def test_dois_processos_na_mesma_volta_nao_duplicam(db, c, mw, tg):
    """A única (gatilho, horário, destinatário, canal) e a reivindicação atômica: o segundo não acha nada."""
    from sqlalchemy.orm import sessionmaker

    _ligar_tg(db, c.gerente, c.kewyn)
    _ligado(db, c)
    _tudo_ok(mw, OITO)
    outra = sessionmaker(bind=db.get_bind())()
    agora = OITO + timedelta(seconds=20)
    motor.materializar(db, agora)
    motor.materializar(outra, agora)                    # o gatilho está travado (ou já andou): nada novo
    assert len(_envios(db)) == 2
    pegos1 = [i for i in motor.candidatos(db, agora) if motor.reivindicar(db, i, agora)]
    pegos2 = [i for i in motor.candidatos(outra, agora) if motor.reivindicar(outra, i, agora)]
    assert len(pegos1) == 2 and pegos2 == []
    # mesmo forçando o INSERT repetido, a única barra
    e = _envios(db)[0]
    assert motor._inserir(outra, CentralEnvio(gatilho_id=e.gatilho_id, versao_id=e.versao_id,
                                              empresa_id=e.empresa_id, agendado_para=e.agendado_para,
                                              destinatario_id=e.destinatario_id, canal="telegram")) is False
    outra.close()


async def test_servidor_fora_na_hora_sai_uma_vez_marcado_atrasou(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    agora = OITO + timedelta(minutes=25)
    _tudo_ok(mw, agora)
    await motor.rodar_tique(db, agora)
    await motor.rodar_tique(db, agora + timedelta(minutes=1))
    es = _envios(db)
    assert [(e.estado, e.atrasado) for e in es] == [("enviado", True)]
    assert "atrasou" in tg.mensagens()[0]["text"] and "08:00" in tg.mensagens()[0]["text"]


async def test_passou_do_teto_e_perdido_com_o_motivo_e_so_o_mais_recente_sai(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    agora = datetime(2026, 12, 10, 15, 30, tzinfo=UTC)                 # 12:30 em Brasília: 08:00 passou do teto
    _tudo_ok(mw, agora)
    await motor.rodar_tique(db, agora)
    es = {motor._utc(e.agendado_para).astimezone(motor.BRT).strftime("%H:%M"): e for e in _envios(db)}
    assert es["08:00"].estado == "perdido" and "teto de 60 min" in es["08:00"].erro
    assert es["12:00"].estado == "enviado" and es["12:00"].atrasado
    assert len(tg.mensagens()) == 1


async def test_erro_transitorio_tenta_de_novo_com_espera_e_depois_sai(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    tg.falhar = [502, 429]
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    e = _envios(db)[0]
    assert e.estado == "a_tentar" and motor._utc(e.proxima_tentativa_em) == OITO + timedelta(seconds=10, minutes=1)
    await motor.rodar_tique(db, OITO + timedelta(seconds=40))          # antes da hora: nada
    assert _envios(db)[0].tentativas == 1
    await motor.rodar_tique(db, OITO + timedelta(minutes=1, seconds=15))
    e = _envios(db)[0]
    assert e.estado == "a_tentar" and e.tentativas == 2
    assert motor._utc(e.proxima_tentativa_em) == OITO + timedelta(minutes=3, seconds=15)
    await motor.rodar_tique(db, OITO + timedelta(minutes=3, seconds=20))
    e = _envios(db)[0]
    assert e.estado == "enviado" and e.tentativas == 3 and len(tg.mensagens()) == 3
    assert "atrasou" not in (e.texto or "")                             # o texto não é recomposto


async def test_erro_permanente_para_e_fica_visivel(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    tg.falhar = [403]
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    e = _envios(db)[0]
    assert e.estado == "falhou" and "403" in e.erro


async def test_sem_chat_id_e_sem_canal_nunca_finge_entrega(db, c, mw, tg):
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    e = _envios(db)[0]
    assert e.estado == "sem_canal" and "ligou o Telegram" in e.erro and tg.mensagens() == []


async def test_canal_desligado_vira_sem_canal_com_o_motivo(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    canal = canais.todos(db)["telegram"]
    canal.habilitado, canal.motivo = False, "o Renan desligou para teste"
    db.commit()
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    e = _envios(db)[0]
    assert e.estado == "sem_canal" and "o Renan desligou para teste" in e.erro and tg.mensagens() == []


async def test_caiu_no_meio_do_telegram_vira_incerto_e_nao_repete(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    agora = OITO + timedelta(seconds=10)
    motor.materializar(db, agora)
    e = _envios(db)[0]
    motor.reivindicar(db, e.id, agora)
    # o processo compôs, gravou a tentativa INICIADA e morreu antes do desfecho
    e.texto, e.evento_em, e.tentativas = "Status", agora, 1
    motor._tentativa(db, e.id, 1, "iniciada", "telegram", agora)
    db.commit()
    await motor.rodar_tique(db, agora + timedelta(minutes=6))          # o arrendamento venceu
    e = _envios(db)[0]
    assert e.estado == "incerto" and "PODE ter saído" in e.erro and tg.mensagens() == []


async def test_caiu_antes_de_mandar_retoma_e_manda_uma_vez(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    agora = OITO + timedelta(seconds=10)
    motor.materializar(db, agora)
    motor.reivindicar(db, _envios(db)[0].id, agora)                     # reivindicou e morreu
    await motor.rodar_tique(db, agora + timedelta(minutes=1))           # o arrendamento ainda vale: espera
    assert _envios(db)[0].estado == "enviando" and tg.mensagens() == []
    await motor.rodar_tique(db, agora + timedelta(minutes=3))
    assert _envios(db)[0].estado == "enviado" and len(tg.mensagens()) == 1


async def test_queda_no_meio_da_volta_nao_prende_os_que_nao_foram_tentados(db, c, mw, tg, monkeypatch):
    """M1 da revisão de 10/12/2026: o processo morre no 1º envio da volta; o 2º, nunca tentado, NÃO fica travado
    pelo arrendamento e sai na volta seguinte (um minuto depois), sem "atrasou"."""
    from app.services.central import canais

    _ligar_tg(db, c.gerente, c.kewyn)
    _ligado(db, c)
    _tudo_ok(mw, OITO)
    agora = OITO + timedelta(seconds=10)
    motor.materializar(db, agora)
    primeiro, segundo = sorted(_envios(db), key=lambda e: e.id)

    original = canais.Telegram.enviar

    class Queda(BaseException):
        """Não é Exception: passa pelo `except Exception` do laço, como o processo que morre."""

    async def cai(self, *a, **k):
        raise Queda()

    monkeypatch.setattr(canais.Telegram, "enviar", cai)
    with pytest.raises(Queda):
        await motor.processar(db, agora)
    db.rollback()
    monkeypatch.setattr(canais.Telegram, "enviar", original)
    db.expire_all()
    assert db.get(CentralEnvio, primeiro.id).estado == "enviando"
    assert db.get(CentralEnvio, segundo.id).estado == "agendado"             # nem foi travado
    await motor.rodar_tique(db, agora + timedelta(minutes=1))
    db.expire_all()
    s = db.get(CentralEnvio, segundo.id)
    assert s.estado == "enviado" and not s.atrasado and len(tg.mensagens()) == 1
    assert db.get(CentralEnvio, primeiro.id).estado == "enviando"            # o do meio espera o arrendamento
    await motor.rodar_tique(db, agora + timedelta(minutes=3))
    db.expire_all()
    assert db.get(CentralEnvio, primeiro.id).estado == "incerto"             # o Telegram não repete às cegas


def test_o_teto_minimo_e_bem_maior_que_o_arrendamento():
    from app.services.central import config

    minimo = config.PARAMETROS["teto_atraso_min"][1]
    assert timedelta(minutes=minimo) >= 4 * motor.TRAVA_ENVIO


async def test_desligar_o_gatilho_cancela_o_que_nao_saiu(db, c, mw, tg):
    _ligar_tg(db, c.kewyn)
    g = _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram"]}])
    agora = OITO + timedelta(seconds=10)
    motor.materializar(db, agora)
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, destinatarios=[{"user_id": c.kewyn.id,
                                                                        "canais": ["telegram"]}], ligado=False),
                        "desligar", base=2, agora=agora)
    await motor.processar(db, agora)
    assert _envios(db)[0].estado == "cancelado" and tg.mensagens() == []


async def test_destinatario_ve_so_as_usinas_do_recorte_dele(db, c, mw, tg):
    from app.models.user import Perfil, User, UserPlantAccess

    dono = User(apelido="dono", nome="Dono", perfil=Perfil.CLIENTE, empresa_id=c.empresa.id, senha_hash="x")
    db.add(dono)
    db.flush()
    db.add(UserPlantAccess(user_id=dono.id, plant_link_id=c.usinas[1].id))
    db.commit()
    _ligar_tg(db, dono)
    _ligado(db, c, destinatarios=[{"user_id": dono.id, "canais": ["telegram"]}])
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    texto = tg.mensagens()[0]["text"]
    assert "Tietê" in texto or "1 usina" in texto
    assert "Pirapozinho" not in texto and "Ibitinga" not in texto


def test_usina_so_do_termovision_nao_entra_no_status(db, c):
    from app.models.plant import PlantLink

    db.add_all([PlantLink(nome="Mapa TV desligado", tv_codigo="TV-1", empresa_id=c.empresa.id, ativo=False),
                PlantLink(nome="Mapa TV ligado à mão", tv_codigo="TV-2", empresa_id=c.empresa.id, ativo=True)])
    db.commit()
    nomes = {u.nome for u in motor.usinas_do_escopo(db, c.empresa.id, {"todas": True, "menos": []})}
    assert nomes == {"Pirapozinho", "Tietê", "Ouro Fino", "Ibitinga"}


async def test_sem_tabelas_a_volta_diz_e_nao_quebra(db, monkeypatch):
    from sqlalchemy.exc import OperationalError

    def quebra(*_a, **_k):
        raise OperationalError("select", {}, Exception("no such table: gs_central_gatilhos"))

    async def nada(*_a, **_k):
        return 0

    monkeypatch.setattr(canais, "ler_vinculos", nada)
    monkeypatch.setattr(motor, "materializar", quebra)
    assert await motor.rodar_tique(db, OITO) == {"sem_tabelas": True}
    assert motor.SEM_TABELAS


# ── o vínculo do Telegram ───────────────────────────────────────────────────


async def test_o_link_de_uso_unico_liga_o_chat_id_e_o_offset_fica_no_banco(db, c, tg):
    link, _ = await canais.gerar_link(db, c.kewyn, c.gerente, agora=OITO)
    db.commit()
    assert link.startswith("https://t.me/Gestaosolar_bot?start=")
    codigo = link.split("start=")[1]
    assert db.get(CentralTelegram, c.kewyn.id).codigo_hash != codigo     # só o hash
    tg.updates = [{"update_id": 41, "message": {"text": f"/start {codigo}", "chat": {"id": 777, "type": "private"},
                                                 "from": {"first_name": "Kewyn", "username": "kewyn"}}}]
    assert await canais.ler_vinculos(db, OITO + timedelta(minutes=1)) == 1
    t = db.get(CentralTelegram, c.kewyn.id)
    assert t.chat_id == "777" and t.codigo_hash is None
    assert canais.todos(db)["telegram"].cursor == 41
    # o mesmo código de novo (outro chat): não vale mais
    tg.updates = [{"update_id": 42, "message": {"text": f"/start {codigo}", "chat": {"id": 888, "type": "private"},
                                                 "from": {}}}]
    assert await canais.ler_vinculos(db, OITO + timedelta(minutes=2)) == 0
    assert db.get(CentralTelegram, c.kewyn.id).chat_id == "777"
    assert ("getUpdates", {"timeout": 0, "allowed_updates": ["message"], "offset": 42}) in tg.recebidas
    assert "não vale mais" in tg.mensagens("888")[0]["text"]


async def test_o_link_vence_em_30_minutos(db, c, tg):
    link, _ = await canais.gerar_link(db, c.kewyn, c.gerente, agora=OITO)
    db.commit()
    tg.updates = [{"update_id": 1, "message": {"text": f"/start {link.split('start=')[1]}",
                                                "chat": {"id": 5, "type": "private"}, "from": {}}}]
    assert await canais.ler_vinculos(db, OITO + timedelta(minutes=31)) == 0
    assert db.get(CentralTelegram, c.kewyn.id).chat_id is None


async def test_sem_token_o_telegram_diz_o_motivo(db, c, monkeypatch):
    monkeypatch.setattr(get_settings(), "gs_telegram_bot_token", "")
    sub, motivo = canais.ADAPTADORES["telegram"].destino(db, c.kewyn, None, OITO)
    assert sub is None and "GS_TELEGRAM_BOT_TOKEN" in motivo
    with pytest.raises(RuntimeError):
        await canais.gerar_link(db, c.kewyn, c.gerente)


def test_os_canais_nascem_so_o_telegram_ligado(db):
    assert {k: v.habilitado for k, v in canais.todos(db).items()} == {
        "telegram": True, "whatsapp": False, "email": False, "sms": False, "push": False}
    assert all(v.motivo for k, v in canais.todos(db).items() if not v.habilitado)


def test_canal_desligado_novo_e_recusado_e_o_que_ja_estava_nao_trava_a_edicao(db, c):
    from app.services.central import config

    with pytest.raises(config.ConfigInvalida, match="SMS está desligado"):
        versoes.criar(db, c.empresa.id, c.gerente,
                      apoio.cfg(c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["telegram", "sms"]}]), "teste x")
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    canal = canais.todos(db)["telegram"]
    canal.habilitado = False
    db.commit()
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Outro nome"), "trocar o nome", base=1)
    assert db.get(CentralGatilho, g.id).versao_atual_id is not None


def test_a_origem_central_passa_pela_trava_de_horario():
    from app.services import trava_de_horario

    assert trava_de_horario.proativa("central:1")


# ── M4 da revisão de 10/12/2026: os canais que o Renan ainda vai ligar (WhatsApp, push) e o interruptor ─────────


def _ligar_canal(db, chave):
    canais.todos(db)[chave].habilitado = True
    db.commit()


@pytest.fixture
def wa(db, monkeypatch):
    """O WhatsApp ligado, com o gateway de mentira (com a idempotência dele) e a conversa do bot calada."""
    from app.clients import whatsapp as gw
    from app.services import assistente

    _ligar_canal(db, "whatsapp")
    g = apoio.Gateway()
    monkeypatch.setattr(gw, "enviar_conteudo", g.enviar_conteudo)
    monkeypatch.setattr(gw, "enviar_template", g.enviar_template)

    async def nada(*a, **k):
        return None

    monkeypatch.setattr(assistente, "aviso_na_conversa", nada)
    return g


def _janela(monkeypatch, aberta: bool):
    from app.services import automacoes

    monkeypatch.setattr(automacoes, "na_janela", lambda db, user, agora=None: aberta)


async def test_whatsapp_retomado_depois_da_queda_usa_a_mesma_chave_e_nao_manda_duas_vezes(db, c, mw, tg, wa,
                                                                                            monkeypatch):
    """Item 5 da §9: o gateway aceitou e o processo morreu antes do desfecho. A volta seguinte repete com a MESMA
    `idempotencia`; o gateway devolve o que já mandou e a Meta não recebe a mensagem de novo."""
    _janela(monkeypatch, True)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["whatsapp"]}])
    _tudo_ok(mw, OITO)
    agora = OITO + timedelta(seconds=10)
    original = wa.enviar_conteudo

    class Queda(BaseException):
        pass

    async def manda_e_cai(**k):
        await original(**k)
        raise Queda()

    from app.clients import whatsapp as gw

    monkeypatch.setattr(gw, "enviar_conteudo", manda_e_cai)
    with pytest.raises(Queda):
        await motor.rodar_tique(db, agora)
    db.rollback()
    monkeypatch.setattr(gw, "enviar_conteudo", original)
    assert len(wa.enviados) == 1 and _envios(db)[0].estado == "enviando"
    await motor.rodar_tique(db, agora + timedelta(minutes=3))           # o arrendamento venceu
    e = _envios(db)[0]
    assert e.estado == "enviado" and len(wa.enviados) == 1 and wa.chamadas == 2
    chaves = [k["idempotencia"] for k in wa.enviados]
    assert chaves == [f"central:{e.id}:whatsapp_texto:0"]
    fases = [(t.n, t.fase, t.resultado) for t in db.scalars(select(CentralTentativa).where(
        CentralTentativa.envio_id == e.id).order_by(CentralTentativa.id)).all()]
    assert fases[:2] == [(1, "iniciada", None), (1, "desfecho", "incerta")] and fases[-1][2] == "aceita"


async def test_whatsapp_fora_da_janela_sem_modelo_espera_a_pessoa_e_sai_na_conversa(db, c, mw, tg, wa, monkeypatch):
    """Item 8 da §9: fora da janela de 24 h e sem modelo da Meta, `adiado`; a pessoa fala com o bot dentro do teto e
    a mensagem sai antes da resposta, uma vez."""
    _janela(monkeypatch, False)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["whatsapp"]}])
    _tudo_ok(mw, OITO)
    agora = OITO + timedelta(seconds=10)
    await motor.rodar_tique(db, agora)
    e = _envios(db)[0]
    assert e.estado == "adiado" and wa.enviados == [] and e.texto
    monkeypatch.setattr(motor, "_agora", lambda: agora + timedelta(minutes=20))
    assert await motor.entregar_adiadas(db, c.kewyn) == 1
    assert await motor.entregar_adiadas(db, c.kewyn) == 0                  # não sai duas vezes
    e = _envios(db)[0]
    assert e.estado == "entregue_na_conversa" and len(wa.enviados) == 1
    assert wa.enviados[0]["texto"] == e.texto


async def test_whatsapp_adiado_vence_no_teto_sem_sair(db, c, mw, tg, wa, monkeypatch):
    _janela(monkeypatch, False)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["whatsapp"]}])
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    await motor.rodar_tique(db, OITO + timedelta(minutes=61))
    e = _envios(db)[0]
    assert e.estado == "venceu" and "não chegou" in e.erro and wa.enviados == []
    monkeypatch.setattr(motor, "_agora", lambda: OITO + timedelta(minutes=62))
    assert await motor.entregar_adiadas(db, c.kewyn) == 0


async def test_status_da_meta_anda_so_para_frente(db, c, mw, tg, wa, monkeypatch):
    """Item 9 da §9: entregue e lida mudam o envio; "falhou" depois de lida não volta atrás; wamid de fora não mexe."""
    _janela(monkeypatch, True)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["whatsapp"]}])
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    assert _envios(db)[0].estado == "enviado"
    wamid = wa.chaves[next(iter(wa.chaves))]["wamid"]
    assert motor.status_da_meta(db, "wamid.de-outro", "entregue") is False
    assert motor.status_da_meta(db, wamid, "entregue") is True
    assert _envios(db)[0].estado == "entregue"
    assert motor.status_da_meta(db, wamid, "lida") is True
    assert motor.status_da_meta(db, wamid, "falhou") is False
    e = _envios(db)[0]
    assert e.estado == "lido" and e.entregue_em is not None and e.lido_em is not None


async def test_push_que_quebra_no_meio_fica_incerto_e_nao_repete(db, c, mw, tg, monkeypatch):
    """Push não tem idempotência: a exceção do envio e a queda depois da `iniciada` viram `incerto`, nunca repetição."""
    from app.services import avisos, push

    _ligar_canal(db, "push")
    monkeypatch.setattr(avisos, "tokens_do_usuario", lambda db, u: ["ExponentPushToken[x]"])
    chamadas = []

    async def quebra(*a, **k):
        chamadas.append(1)
        raise RuntimeError("expo caiu no meio")

    monkeypatch.setattr(push, "enviar", quebra)
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["push"]}])
    _tudo_ok(mw, OITO)
    await motor.rodar_tique(db, OITO + timedelta(seconds=10))
    await motor.rodar_tique(db, OITO + timedelta(minutes=5))
    e = _envios(db)[0]
    assert e.estado == "incerto" and "PODE ter saído" in e.erro and len(chamadas) == 1


async def test_push_com_queda_depois_da_iniciada_vira_incerto(db, c, mw, tg, monkeypatch):
    from app.services import avisos

    _ligar_canal(db, "push")
    monkeypatch.setattr(avisos, "tokens_do_usuario", lambda db, u: ["ExponentPushToken[x]"])
    _ligado(db, c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["push"]}])
    agora = OITO + timedelta(seconds=10)
    motor.materializar(db, agora)
    e = _envios(db)[0]
    motor.reivindicar(db, e.id, agora)
    e.texto, e.evento_em, e.tentativas = "Status", agora, 1
    motor._tentativa(db, e.id, 1, "iniciada", "push", agora)
    db.commit()
    await motor.rodar_tique(db, agora + timedelta(minutes=3))
    e = _envios(db)[0]
    assert e.estado == "incerto" and "PODE ter saído" in e.erro


@pytest.mark.parametrize("desligada", [True, False])
async def test_gs_central_desligada_nao_sobe_a_volta(monkeypatch, desligada):
    """Item 17 da §9: com `GS_CENTRAL_DESLIGADA` a volta de um minuto nem nasce (o resto do motor segue)."""
    import asyncio

    from app import main

    subiu = []

    async def marca(nome):
        subiu.append(nome)
        await asyncio.sleep(3600)

    monkeypatch.setattr(main.settings, "gs_motor_minutos", 10)
    monkeypatch.setattr(main.settings, "gs_automacoes_desligadas", True)
    monkeypatch.setattr(main.settings, "gs_central_desligada", desligada)
    monkeypatch.setattr(main, "_rodar_motor_de_tempos_em_tempos", lambda m: marca("motor"))
    monkeypatch.setattr(main, "_rodar_central_de_minuto_em_minuto", lambda: marca("central"))

    async def nada():
        return None

    monkeypatch.setattr(main.http_upstream, "fechar_sessoes", nada)
    async with main._ciclo_de_vida(main.app):
        await asyncio.sleep(0)
    assert ("central" in subiu) is (not desligada) and "motor" in subiu


async def test_salvar_no_meio_do_materializar_nao_tem_o_relogio_regravado_pela_versao_velha(db, c, mw, tg,
                                                                                         monkeypatch):
    """B6 da revisão: quem salva a versão nova não solta a trava do materializar em curso, e o materializar não grava
    o `proxima_em` calculado com a versão que leu antes."""
    from app.services.central import agenda

    _ligar_tg(db, c.kewyn)
    dest = [{"user_id": c.kewyn.id, "canais": ["telegram"]}]
    g = _ligado(db, c, destinatarios=dest)
    gid = g.id
    agora = OITO + timedelta(seconds=10)
    original = agenda.horarios_entre
    salvou = []

    def no_meio(*a, **k):
        if not salvou:
            salvou.append(1)
            versoes.nova_versao(db, db.get(CentralGatilho, gid), c.gerente,
                                apoio.cfg(c, destinatarios=dest, ligado=True, horarios=["09:30"]),
                                "só às 09:30", base=2, agora=agora)
            assert db.get(CentralGatilho, gid).rodando_ate is not None       # a trava do materializar ficou
        return original(*a, **k)

    monkeypatch.setattr(agenda, "horarios_entre", no_meio)
    motor.materializar(db, agora)
    assert salvou
    db.expire_all()
    g = db.get(CentralGatilho, gid)
    assert motor._utc(g.proxima_em) == datetime(2026, 12, 10, 12, 30, tzinfo=UTC)   # 09:30 de Brasília
    assert g.rodando_ate is None


def test_usina_so_do_termovision_nao_aparece_no_editor(db, c):
    """B3 da revisão: o editor oferece as mesmas usinas que a mensagem cita."""
    from app.models.plant import PlantLink
    from app.services.central import config

    db.add(PlantLink(nome="SoTermo Ativa", empresa_id=c.empresa.id, ativo=True, tv_codigo="tv-1"))
    db.commit()
    nomes = [u.nome for u in config.usinas_da_empresa(db, c.empresa.id)]
    assert "SoTermo Ativa" not in nomes
    assert nomes == [u.nome for u in motor.usinas_do_escopo(db, c.empresa.id, {"todas": True})]
