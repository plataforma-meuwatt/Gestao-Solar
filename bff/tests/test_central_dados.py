"""Central de notificações: versões imutáveis, auditoria encadeada e a configuração conferida (plano §3, §9 item 13).

No SQLite da suíte não há trigger: aqui se prova o que o CÓDIGO faz (versão nova a cada mudança, nunca UPDATE na
versão, a cadeia de hash). O trigger do Postgres é provado em `test_central_postgres.py` (com `GS_PG_TESTE_URL`).
"""

import pytest
from sqlalchemy import event, select

from app.models.central import CentralAuditoria, CentralEnvio, CentralVersao
from app.services.central import auditoria, config, versoes
from tests import central_apoio as apoio


@pytest.fixture
def c(db):
    return apoio.montar(db)


def test_o_gatilho_nasce_desligado_com_a_versao_1_e_a_auditoria(db, c):
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c, ligado=True), "primeiro rascunho")
    v = versoes.versao_atual(db, g)
    assert v.numero == 1 and v.ligado is False and g.proxima_em is None
    assert v.horarios == ["08:00", "12:00", "15:00", "17:00"] and v.criada_por_nome == "Renan"
    [a] = db.scalars(select(CentralAuditoria)).all()
    assert a.acao == "criou" and a.versao_depois_id == v.id and a.hash_anterior == auditoria.INICIO


def test_cada_mudanca_e_versao_nova_e_a_versao_nunca_e_atualizada(db, c):
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    updates = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def _olha(conn, cursor, sql, params, context, executemany):
        if sql.lstrip().upper().startswith(("UPDATE GS_CENTRAL_VERSOES", "DELETE FROM GS_CENTRAL_VERSOES",
                                            "UPDATE GS_CENTRAL_AUDITORIA", "DELETE FROM GS_CENTRAL_AUDITORIA")):
            updates.append(sql)

    v2 = versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, ligado=True, horarios=["12:00", "08:00"]),
                             "ligar depois de conferir", base=1)
    v3 = versoes.nova_versao(db, g, c.kewyn, apoio.cfg(c, ligado=False, horarios=["08:00", "12:00"]),
                             "pausa para manutenção", base=2)
    event.remove(db.get_bind(), "before_cursor_execute", _olha)
    assert updates == []
    assert [v.numero for v in versoes.versoes(db, g)] == [3, 2, 1] and g.versao_atual_id == v3.id
    trilha = db.scalars(select(CentralAuditoria).order_by(CentralAuditoria.id)).all()
    assert [a.acao for a in trilha] == ["criou", "ligou", "desligou"]
    assert trilha[1].diferencas["ligado"] == [False, True]
    assert trilha[1].diferencas["horarios"] == [["08:00", "12:00", "15:00", "17:00"], ["08:00", "12:00"]]
    assert trilha[2].por_nome == "Kewyn" and trilha[2].versao_antes_id == v2.id
    assert auditoria.conferir(db, c.empresa.id) == {"integra": True, "linhas": 3, "quebra_id": None, "motivo": None}


def test_motivo_vazio_base_velha_e_nada_mudou_sao_recusados(db, c):
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    with pytest.raises(config.ConfigInvalida, match="motivo"):
        versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Outro nome"), "  ", base=1)
    with pytest.raises(config.ConfigInvalida, match="motivo"):
        versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "")
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Outro nome"), "trocar o nome", base=1)
    with pytest.raises(versoes.Conflito, match="Renan salvou a versão 2"):
        versoes.nova_versao(db, g, c.kewyn, apoio.cfg(c, nome="Terceiro"), "minha mudança", base=1)
    with pytest.raises(versoes.Conflito, match="Nada mudou"):
        versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Outro nome"), "de novo igual", base=2)


def test_destinatario_e_usina_de_outra_empresa_sao_recusados(db, c):
    with pytest.raises(config.ConfigInvalida, match="não é uma conta ativa desta empresa"):
        versoes.criar(db, c.empresa.id, c.gerente,
                      apoio.cfg(c, destinatarios=[{"user_id": c.gerente_outra.id, "canais": ["whatsapp"]}]), "teste x")
    with pytest.raises(config.ConfigInvalida, match="não são desta empresa"):
        versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c, escopo={"usinas": [c.usina_outra.id]}), "teste x")
    with pytest.raises(config.ConfigInvalida, match="E-mail está desligado"):
        versoes.criar(db, c.empresa.id, c.gerente,
                      apoio.cfg(c, destinatarios=[{"user_id": c.kewyn.id, "canais": ["email"]}]), "teste x")
    c.kewyn.ativo = False
    db.commit()
    with pytest.raises(config.ConfigInvalida, match="não é uma conta ativa"):
        versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "teste x")


@pytest.mark.parametrize("bloco,texto,frase", [
    ("cabecalho", "Status {x.__class__}", "jeito que não vale"),
    ("cabecalho", "Status {0}", "jeito que não vale"),
    ("cabecalho", "Status {hora!r}", "jeito que não vale"),
    ("cabecalho", "Status {usina}", "não vale no bloco «cabecalho»"),
    ("linha_problema", "{segredo}", "não vale no bloco"),
    ("rodape", "x" * 301, "passa de 300"),
])
def test_modelo_com_chave_que_nao_vale_e_recusado(db, c, bloco, texto, frase):
    modelo = dict(apoio.cfg(c)["modelo"], **{bloco: texto})
    with pytest.raises(config.ConfigInvalida, match=frase):
        versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c, modelo=modelo), "modelo ruim")


def test_desligar_cancela_so_o_que_nao_comecou(db, c):
    from datetime import UTC, datetime

    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    v2 = versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, ligado=True), "ligar", base=1)
    agora = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
    novo = CentralEnvio(gatilho_id=g.id, versao_id=v2.id, empresa_id=c.empresa.id, agendado_para=agora,
                        destinatario_id=c.kewyn.id, canal="telegram", estado="agendado")
    tentando = CentralEnvio(gatilho_id=g.id, versao_id=v2.id, empresa_id=c.empresa.id, agendado_para=agora,
                            destinatario_id=c.gerente.id, canal="telegram", estado="a_tentar", tentativas=1)
    db.add_all([novo, tentando])
    db.commit()
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, ligado=False), "desligar", base=2)
    db.refresh(novo)
    db.refresh(tentando)
    assert novo.estado == "cancelado" and "desligado (versão 3)" in novo.erro and tentando.estado == "a_tentar"


def test_a_cadeia_acusa_a_linha_adulterada(db, c):
    g = versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Novo"), "trocar o nome", base=1)
    versoes.nova_versao(db, g, c.gerente, apoio.cfg(c, nome="Novo 2"), "trocar o nome de novo", base=2)
    meio = db.scalars(select(CentralAuditoria).order_by(CentralAuditoria.id)).all()[1]
    # (no Postgres o trigger recusaria este UPDATE; aqui simula quem desligou o trigger)
    db.execute(CentralAuditoria.__table__.update().where(CentralAuditoria.id == meio.id).values(motivo="outro"))
    db.commit()
    r = auditoria.conferir(db, c.empresa.id)
    assert r["integra"] is False and r["quebra_id"] == meio.id and "alterada" in r["motivo"]


def test_a_cadeia_e_por_empresa(db, c):
    versoes.criar(db, c.empresa.id, c.gerente, apoio.cfg(c), "primeiro rascunho")
    outro = apoio.cfg(c, destinatarios=[{"user_id": c.gerente_outra.id, "canais": ["telegram"]}],
                      escopo={"todas": True, "menos": []})
    versoes.criar(db, c.outra.id, c.gerente_outra, outro, "da outra empresa")
    hashes = db.scalars(select(CentralAuditoria.hash_anterior)).all()
    assert hashes == [auditoria.INICIO, auditoria.INICIO]
    assert db.scalar(select(CentralVersao.numero).where(CentralVersao.gatilho_id == 2)) == 1
