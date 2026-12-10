"""GS: a Central de notificações de automação (plano `docs/planos/2026-12-10-central-de-notificacoes.md`, 10/12/2026).

Aditiva: nascem oito tabelas. A de canais nasce com os cinco canais (Telegram HABILITADO; WhatsApp, e-mail, SMS e
push DESLIGADOS, cada um com o motivo, até o Renan ligar); as outras, vazias. NENHUM gatilho nasce aqui (o primeiro nasce pela tela, desligado e sem
destinatários: a migração não sabe o id da empresa nem das contas, e um gatilho semeado às cegas mandaria mensagem a
quem ninguém confirmou).

No Postgres, `gs_central_versoes`, `gs_central_auditoria` e `gs_central_tentativas` ficam SÓ DE ACRÉSCIMO: um trigger
recusa UPDATE e DELETE (por linha) e TRUNCATE (por comando). No SQLite (a suíte) os triggers não existem: lá a prova é o
teste com Postgres real (`GS_PG_TESTE_URL`). Limite honesto: o papel dono das tabelas pode `DROP TRIGGER`; a cadeia de
hash da auditoria torna a adulteração detectável (`GET /api/empresa/central/auditoria/conferir`).

Idempotente nas tabelas (confere antes de criar). O downgrade derruba os triggers antes das tabelas.

Revisão: b7c9d1e3f5a7
Anterior: 7f1c93ab52de
"""

import sqlalchemy as sa
from alembic import op

revision = "b7c9d1e3f5a7"
down_revision = "7f1c93ab52de"
branch_labels = None
depends_on = None

#: As tabelas que só aceitam INSERT.
SO_ACRESCIMO = ("gs_central_versoes", "gs_central_auditoria", "gs_central_tentativas", "gs_central_canais_historico")
#: Os canais, como DADO (o Renan, 10/12/2026: só o Telegram ligado por enquanto). A migração só INSERE o que falta:
#: rodar de novo não religa o que alguém desligou.
CANAIS = (
    ("telegram", "Telegram", True, None, 1),
    ("whatsapp", "WhatsApp (Meta)", False,
     "Desligado até o Renan ligar. Fora da janela de 24 h precisa de modelo aprovado na Meta (nenhum criado).", 2),
    ("email", "E-mail", False,
     "Desligado até o Renan ligar: falta a caixa sistema@gestao.solar (Mailcow) nas variáveis GS_SMTP_* da API.", 3),
    ("sms", "SMS", False, "Indisponível: não há provedor de SMS contratado.", 4),
    ("push", "Aplicativo (push)", False, "Desligado até o Renan ligar.", 5),
)


def _tz():
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    conexao = op.get_bind()
    ja = set(sa.inspect(conexao).get_table_names())
    if "gs_central_gatilhos" not in ja:
        op.create_table(
            "gs_central_gatilhos",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("empresa_id", sa.Integer(), sa.ForeignKey("gs_empresas.id"), nullable=False),
            sa.Column("criado_em", _tz(), server_default=sa.func.now(), nullable=False),
            sa.Column("criado_por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("versao_atual_id", sa.Integer(), nullable=True),
            sa.Column("proxima_em", _tz(), nullable=True),
            sa.Column("rodando_ate", _tz(), nullable=True),
            sa.Column("ultima_volta_em", _tz(), nullable=True),
            sa.Column("ultimo_erro", sa.Text(), nullable=True),
            sa.Column("arquivado_em", _tz(), nullable=True),
        )
        op.create_index("ix_gs_central_gatilhos_empresa_id", "gs_central_gatilhos", ["empresa_id"])
        op.create_index("ix_gs_central_gatilhos_proxima_em", "gs_central_gatilhos", ["proxima_em"])
    if "gs_central_versoes" not in ja:
        op.create_table(
            "gs_central_versoes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("gatilho_id", sa.Integer(), sa.ForeignKey("gs_central_gatilhos.id"), nullable=False),
            sa.Column("numero", sa.Integer(), nullable=False),
            sa.Column("criada_em", _tz(), nullable=False),
            sa.Column("criada_por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("criada_por_nome", sa.String(255), nullable=False),
            sa.Column("motivo", sa.Text(), nullable=False),
            sa.Column("nome", sa.String(120), nullable=False),
            sa.Column("ligado", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("tipo", sa.String(20), nullable=False),
            sa.Column("conteudo", sa.String(40), nullable=False),
            sa.Column("horarios", sa.JSON(), nullable=False),
            sa.Column("dias", sa.JSON(), nullable=False),
            sa.Column("fuso", sa.String(60), nullable=False),
            sa.Column("escopo", sa.JSON(), nullable=False),
            sa.Column("destinatarios", sa.JSON(), nullable=False),
            sa.Column("modelo", sa.JSON(), nullable=False),
            sa.Column("modelo_meta", sa.JSON(), nullable=True),
            sa.Column("parametros", sa.JSON(), nullable=False),
            sa.Column("hash", sa.String(64), nullable=False),
            sa.UniqueConstraint("gatilho_id", "numero", name="uq_gs_central_versao_numero"),
        )
        op.create_index("ix_gs_central_versoes_gatilho_id", "gs_central_versoes", ["gatilho_id"])
        if conexao.dialect.name == "postgresql":
            op.create_foreign_key("fk_gs_central_gatilhos_versao_atual", "gs_central_gatilhos", "gs_central_versoes",
                                  ["versao_atual_id"], ["id"])
    if "gs_central_auditoria" not in ja:
        op.create_table(
            "gs_central_auditoria",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("empresa_id", sa.Integer(), sa.ForeignKey("gs_empresas.id"), nullable=False),
            sa.Column("gatilho_id", sa.Integer(), sa.ForeignKey("gs_central_gatilhos.id"), nullable=True),
            sa.Column("acao", sa.String(30), nullable=False),
            sa.Column("por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("por_nome", sa.String(255), nullable=False),
            sa.Column("alvo_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("motivo", sa.Text(), nullable=False),
            sa.Column("versao_antes_id", sa.Integer(), sa.ForeignKey("gs_central_versoes.id"), nullable=True),
            sa.Column("versao_depois_id", sa.Integer(), sa.ForeignKey("gs_central_versoes.id"), nullable=True),
            sa.Column("diferencas", sa.JSON(), nullable=True),
            sa.Column("ip", sa.String(64), nullable=True),
            sa.Column("aparelho", sa.String(300), nullable=True),
            sa.Column("hash_anterior", sa.String(64), nullable=False),
            sa.Column("hash", sa.String(64), nullable=False),
            sa.UniqueConstraint("empresa_id", "hash_anterior", name="uq_gs_central_auditoria_cadeia"),
        )
        op.create_index("ix_gs_central_auditoria_em", "gs_central_auditoria", ["em"])
        op.create_index("ix_gs_central_auditoria_empresa_id", "gs_central_auditoria", ["empresa_id"])
        op.create_index("ix_gs_central_auditoria_gatilho_id", "gs_central_auditoria", ["gatilho_id"])
    if "gs_central_envios" not in ja:
        op.create_table(
            "gs_central_envios",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("gatilho_id", sa.Integer(), sa.ForeignKey("gs_central_gatilhos.id"), nullable=False),
            sa.Column("versao_id", sa.Integer(), sa.ForeignKey("gs_central_versoes.id"), nullable=False),
            sa.Column("empresa_id", sa.Integer(), sa.ForeignKey("gs_empresas.id"), nullable=False),
            sa.Column("agendado_para", _tz(), nullable=False),
            sa.Column("destinatario_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=False),
            sa.Column("canal", sa.String(20), nullable=False),
            sa.Column("teste", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("estado", sa.String(30), nullable=False),
            sa.Column("atrasado", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("atraso_s", sa.Integer(), nullable=True),
            sa.Column("texto", sa.Text(), nullable=True),
            sa.Column("leitura", sa.JSON(), nullable=True),
            sa.Column("evento_em", _tz(), nullable=True),
            sa.Column("composto_em", _tz(), nullable=True),
            sa.Column("proxima_tentativa_em", _tz(), nullable=True),
            sa.Column("rodando_ate", _tz(), nullable=True),
            sa.Column("tentativas", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("reenvios", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("canal_final", sa.String(30), nullable=True),
            sa.Column("detalhe_pendente", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("notificacao_id", sa.Integer(), nullable=True),
            sa.Column("entregue_em", _tz(), nullable=True),
            sa.Column("lido_em", _tz(), nullable=True),
            sa.Column("erro", sa.Text(), nullable=True),
            sa.Column("criado_em", _tz(), server_default=sa.func.now(), nullable=False),
            sa.Column("atualizado_em", _tz(), nullable=True),
            sa.UniqueConstraint("gatilho_id", "agendado_para", "destinatario_id", "canal", name="uq_gs_central_envio"),
        )
        for col in ("gatilho_id", "empresa_id", "agendado_para", "destinatario_id", "estado",
                    "proxima_tentativa_em", "notificacao_id"):
            op.create_index(f"ix_gs_central_envios_{col}", "gs_central_envios", [col])
    if "gs_central_tentativas" not in ja:
        op.create_table(
            "gs_central_tentativas",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("envio_id", sa.Integer(), sa.ForeignKey("gs_central_envios.id"), nullable=False),
            sa.Column("n", sa.Integer(), nullable=False),
            sa.Column("fase", sa.String(10), nullable=False),
            sa.Column("canal", sa.String(30), nullable=False),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("resultado", sa.String(30), nullable=True),
            sa.Column("erro", sa.Text(), nullable=True),
            sa.Column("wamid", sa.String(255), nullable=True),
            sa.Column("notificacao_id", sa.Integer(), nullable=True),
            sa.UniqueConstraint("envio_id", "n", "fase", name="uq_gs_central_tentativa"),
        )
        op.create_index("ix_gs_central_tentativas_envio_id", "gs_central_tentativas", ["envio_id"])
    if "gs_central_permissoes" not in ja:
        op.create_table(
            "gs_central_permissoes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=False),
            sa.Column("empresa_id", sa.Integer(), sa.ForeignKey("gs_empresas.id"), nullable=False),
            sa.Column("chave", sa.String(40), nullable=False),
            sa.Column("concedido_por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("concedido_em", _tz(), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("user_id", "empresa_id", "chave", name="uq_gs_central_permissao"),
        )
        op.create_index("ix_gs_central_permissoes_user_id", "gs_central_permissoes", ["user_id"])
        op.create_index("ix_gs_central_permissoes_empresa_id", "gs_central_permissoes", ["empresa_id"])

    if "gs_central_canais" not in ja:
        op.create_table(
            "gs_central_canais",
            sa.Column("chave", sa.String(20), primary_key=True),
            sa.Column("nome", sa.String(60), nullable=False),
            sa.Column("habilitado", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("motivo", sa.Text(), nullable=True),
            sa.Column("ordem", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cursor", sa.Integer(), nullable=True),
            sa.Column("rodando_ate", _tz(), nullable=True),
            sa.Column("atualizado_em", _tz(), nullable=True),
            sa.Column("atualizado_por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
        )
    existentes = set(conexao.execute(sa.text("SELECT chave FROM gs_central_canais")).scalars().all())
    for chave, nome, habilitado, motivo, ordem in CANAIS:
        if chave not in existentes:
            conexao.execute(sa.text("INSERT INTO gs_central_canais (chave, nome, habilitado, motivo, ordem) "
                                    "VALUES (:c, :n, :h, :m, :o)"),
                            {"c": chave, "n": nome, "h": habilitado, "m": motivo, "o": ordem})
    if "gs_central_canais_historico" not in ja:
        # ligar/desligar canal vale para TODAS as empresas: cada mudança é uma linha só de acréscimo (M2 da revisão)
        op.create_table(
            "gs_central_canais_historico",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("chave", sa.String(20), sa.ForeignKey("gs_central_canais.chave"), nullable=False),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
            sa.Column("por_nome", sa.String(255), nullable=False),
            sa.Column("habilitado_antes", sa.Boolean(), nullable=False),
            sa.Column("habilitado_depois", sa.Boolean(), nullable=False),
            sa.Column("motivo", sa.Text(), nullable=False),
            sa.Column("ip", sa.String(64), nullable=True),
        )
        op.create_index("ix_gs_central_canais_historico_chave", "gs_central_canais_historico", ["chave"])
    if "gs_central_telegram" not in ja:
        op.create_table(
            "gs_central_telegram",
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("gs_users.id"), primary_key=True),
            sa.Column("chat_id", sa.String(40), nullable=True),
            sa.Column("nome_no_telegram", sa.Text(), nullable=True),
            sa.Column("vinculado_em", _tz(), nullable=True),
            sa.Column("codigo_hash", sa.String(64), nullable=True, unique=True),
            sa.Column("codigo_expira_em", _tz(), nullable=True),
            sa.Column("codigo_por_id", sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=True),
        )

    if conexao.dialect.name == "postgresql":
        op.execute("""
            CREATE OR REPLACE FUNCTION gs_so_acrescimo() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'a tabela % é só de acréscimo (% recusado)', TG_TABLE_NAME, TG_OP;
            END $$;
        """)
        for tabela in SO_ACRESCIMO:
            op.execute(f"DROP TRIGGER IF EXISTS {tabela}_so_acrescimo ON {tabela}")
            op.execute(f"DROP TRIGGER IF EXISTS {tabela}_sem_truncate ON {tabela}")
            op.execute(f"CREATE TRIGGER {tabela}_so_acrescimo BEFORE UPDATE OR DELETE ON {tabela} "
                       "FOR EACH ROW EXECUTE FUNCTION gs_so_acrescimo()")
            op.execute(f"CREATE TRIGGER {tabela}_sem_truncate BEFORE TRUNCATE ON {tabela} "
                       "FOR EACH STATEMENT EXECUTE FUNCTION gs_so_acrescimo()")


def downgrade() -> None:
    conexao = op.get_bind()
    if conexao.dialect.name == "postgresql":
        for tabela in SO_ACRESCIMO:
            op.execute(f"DROP TRIGGER IF EXISTS {tabela}_so_acrescimo ON {tabela}")
            op.execute(f"DROP TRIGGER IF EXISTS {tabela}_sem_truncate ON {tabela}")
        op.execute("DROP FUNCTION IF EXISTS gs_so_acrescimo()")
        op.execute("ALTER TABLE gs_central_gatilhos DROP CONSTRAINT IF EXISTS fk_gs_central_gatilhos_versao_atual")
    for tabela in ("gs_central_telegram", "gs_central_canais_historico", "gs_central_canais", "gs_central_permissoes", "gs_central_tentativas", "gs_central_envios", "gs_central_auditoria",
                   "gs_central_versoes", "gs_central_gatilhos"):
        op.drop_table(tabela)
