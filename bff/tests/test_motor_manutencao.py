"""Chegada e fim da equipe na usina (05/12/2026): a chegada é o play do cronômetro da OS no app, o nome de quem recebe
vai no "Olá, {{1}}!", o aviso do bot e o do motor não se repetem no dia, e quem soube da chegada sabe do fim."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models.notificacao import NotificacaoEnviada, NotificacaoPreferencia
from app.models.user import Perfil, User, UserPlantAccess
from app.services import motor


class _MeuPlanoFalso:
    def __init__(self, ordens, logs):
        self.ordens, self.logs = ordens, logs

    async def ordens_servico(self, usina_id):
        return self.ordens

    async def cronometro_da_ordem(self, so_id):
        return {"logs": self.logs}


@pytest.fixture
def cenario(db, usinas, monkeypatch):
    usina, _ = usinas
    cliente = User(apelido="janderson", nome="Janderson Silva", perfil=Perfil.CLIENTE, telefone="+5547984344225",
                   whatsapp_aceite_em=datetime.now(UTC))
    db.add(cliente)
    db.commit()
    db.add(UserPlantAccess(user_id=cliente.id, plant_link_id=usina.id))
    db.add(NotificacaoPreferencia(user_id=cliente.id, tipo="os_iniciada", plant_link_id=usina.id))
    db.commit()
    monkeypatch.setattr(motor, "_leitor", lambda db, link_id, produto: cliente.id)
    enviados: list[dict] = []

    async def fake(*, telefone, template, parametros, origem=None, evento_em=None):
        enviados.append({"template": template, "parametros": parametros})
        return {"ok": True, "wamid": f"w{len(enviados)}", "status": "enviada", "erro": None}

    monkeypatch.setattr(motor.gateway, "enviar_template", fake)
    return usina, cliente, enviados


def _plano(monkeypatch, ordens, logs):
    monkeypatch.setattr(motor.vinculos, "cliente_meuplano", lambda db, dono: _MeuPlanoFalso(ordens, logs))


@pytest.mark.asyncio
async def test_chegada_pelo_play_do_cronometro(db, cenario, monkeypatch):
    usina, _, enviados = cenario
    play = datetime.now(UTC) - timedelta(minutes=5)
    _plano(monkeypatch, [{"id": 7, "status": "EM_EXECUCAO", "objetivo": "Limpeza\n dos módulos"}],
           [{"kind": "START", "at": play.replace(tzinfo=None).isoformat()}])   # o meuPlano manda UTC sem fuso

    rel = await motor.disparar(db, tipos=["os_iniciada"])

    assert rel.enviadas == 1
    assert enviados == [{"template": "gs_manutencao_iniciada",
                         "parametros": ["Janderson", usina.nome, play.astimezone(motor.BRT).strftime("%H:%M"),
                                        "Limpeza dos módulos"]}]


@pytest.mark.asyncio
async def test_sem_play_nao_ha_chegada(db, cenario, monkeypatch):
    """OS agendada ou em execução sem play hoje: ninguém chegou, nada sai."""
    _, _, enviados = cenario
    ontem = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    _plano(monkeypatch, [{"id": 7, "status": "EM_EXECUCAO"}, {"id": 8, "status": "PROGRAMADA"}],
           [{"kind": "START", "at": ontem}])

    rel = await motor.disparar(db, tipos=["os_iniciada"])

    assert rel.eventos == 0 and enviados == []


@pytest.mark.asyncio
async def test_bot_avisou_motor_nao_repete_e_o_fim_vai_a_quem_soube(db, cenario, monkeypatch):
    usina, cliente, enviados = cenario
    db.query(NotificacaoPreferencia).delete()             # só o aviso do bot: ninguém marcou nada
    db.add(NotificacaoEnviada(user_id=cliente.id, tipo="os_iniciada", chave=motor.chave_da_chegada(
        usina.id, motor.hoje_na_usina()), plant_link_id=usina.id, canal="whatsapp", destino=cliente.telefone,
        status="enviada"))
    db.add(NotificacaoPreferencia(user_id=cliente.id, tipo="os_iniciada", plant_link_id=usina.id))
    db.commit()
    agora = datetime.now(UTC).replace(tzinfo=None).isoformat()
    _plano(monkeypatch, [{"id": 7, "status": "EM_EXECUCAO"}], [{"kind": "START", "at": agora}])
    assert (await motor.disparar(db, tipos=["os_iniciada"])).enviadas == 0

    db.query(NotificacaoPreferencia).delete()
    db.commit()
    _plano(monkeypatch, [{"id": 7, "status": "FECHADA", "closed_at": agora, "objetivo": "Limpeza"}], [])
    rel = await motor.disparar(db, tipos=["os_finalizada"])

    assert rel.enviadas == 1
    assert enviados[-1]["template"] == "gs_manutencao_concluida"
    assert enviados[-1]["parametros"][0] == "Janderson"
