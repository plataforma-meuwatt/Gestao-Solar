"""GS: a Origem da IA (plano `docs/planos/2026-12-10-origem-da-ia.md`, contrato `docs/CONTRATO_ORIGEM_DA_IA.md`).

Aditiva: nascem oito tabelas `gs_ia_*`, VAZIAS menos a config, que nasce com UMA linha inerte (fallback desligado, sem
reserva, sem avisados). Nenhum perfil, nenhuma escolha, nenhum consumidor, nenhuma permissão: a migração não sabe
endereço nem id de conta. A escolha inicial (o estado real) é gravada por `bff/scripts/ia_conceder.py`, com argumento
explícito.

No Postgres, `gs_ia_escolhas`, `gs_ia_config`, `gs_ia_saude_eventos` e `gs_ia_auditoria` ficam SÓ DE ACRÉSCIMO com
a função `gs_so_acrescimo()` da Central (recriada aqui com `CREATE OR REPLACE`, o mesmo corpo: a migração não depende
da ordem de quem roda). Limite honesto: o dono das tabelas pode `DROP TRIGGER`; a cadeia de hash torna a adulteração
visível (`GET /api/painel/ia/auditoria/conferir`).

Revisão: e3a5c7d9f1b2
Anterior: b7c9d1e3f5a7
"""

import sqlalchemy as sa
from alembic import op

revision = "e3a5c7d9f1b2"
down_revision = "b7c9d1e3f5a7"
branch_labels = None
depends_on = None

SO_ACRESCIMO = ("gs_ia_escolhas", "gs_ia_config", "gs_ia_saude_eventos", "gs_ia_auditoria")


def _tz():
    return sa.DateTime(timezone=True)


def _user(nome: str, nulo: bool = True):
    return sa.Column(nome, sa.Integer(), sa.ForeignKey("gs_users.id"), nullable=nulo)


def upgrade() -> None:
    conexao = op.get_bind()
    ja = set(sa.inspect(conexao).get_table_names())
    if "gs_ia_perfis" not in ja:
        op.create_table(
            "gs_ia_perfis",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("nome", sa.String(60), nullable=False, unique=True),
            sa.Column("endereco", sa.String(255), nullable=False),
            sa.Column("descricao", sa.Text(), nullable=True),
            sa.Column("arquivado_em", _tz(), nullable=True),
            sa.Column("criado_em", _tz(), server_default=sa.func.now(), nullable=False),
            _user("criado_por_id"),
        )
    if "gs_ia_escolhas" not in ja:
        op.create_table(
            "gs_ia_escolhas",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("versao_anterior", sa.Integer(), nullable=False, unique=True),
            sa.Column("de_perfil_id", sa.Integer(), sa.ForeignKey("gs_ia_perfis.id"), nullable=True),
            sa.Column("para_perfil_id", sa.Integer(), sa.ForeignKey("gs_ia_perfis.id"), nullable=False),
            _user("por_id"),
            sa.Column("por_nome", sa.String(255), nullable=False),
            sa.Column("origem", sa.String(20), nullable=False),
            sa.Column("motivo", sa.Text(), nullable=True),
            sa.Column("ip", sa.String(64), nullable=True),
        )
    if "gs_ia_config" not in ja:
        op.create_table(
            "gs_ia_config",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("em", _tz(), nullable=False),
            _user("por_id"),
            sa.Column("fallback_ligado", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("perfil_reserva_id", sa.Integer(), sa.ForeignKey("gs_ia_perfis.id"), nullable=True),
            sa.Column("vermelho_por_s", sa.Integer(), nullable=False, server_default="90"),
            sa.Column("trava_min", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("cache_s", sa.Integer(), nullable=False, server_default="15"),
            sa.Column("noticia_max_s", sa.Integer(), nullable=False, server_default="45"),
            sa.Column("avisar_user_ids", sa.JSON(), nullable=True),
        )
        conexao.execute(sa.text("INSERT INTO gs_ia_config (em, fallback_ligado, vermelho_por_s, trava_min, cache_s, "
                                "noticia_max_s) VALUES (CURRENT_TIMESTAMP, :f, 90, 60, 15, 45)"), {"f": False})
    if "gs_ia_consumidores" not in ja:
        op.create_table(
            "gs_ia_consumidores",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("nome", sa.String(60), nullable=False, unique=True),
            sa.Column("chave_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("prefixo", sa.String(8), nullable=False),
            sa.Column("criado_em", _tz(), server_default=sa.func.now(), nullable=False),
            _user("criado_por_id"),
            sa.Column("revogado_em", _tz(), nullable=True),
            _user("revogado_por_id"),
            sa.Column("ultima_leitura_em", _tz(), nullable=True),
            sa.Column("ultima_versao_lida", sa.Integer(), nullable=True),
            sa.Column("ultima_noticia_em", _tz(), nullable=True),
            sa.Column("versao_aplicada", sa.Integer(), nullable=True),
            sa.Column("versao_aplicada_em", _tz(), nullable=True),
        )
    if "gs_ia_saude" not in ja:
        op.create_table(
            "gs_ia_saude",
            sa.Column("perfil_id", sa.Integer(), sa.ForeignKey("gs_ia_perfis.id"), primary_key=True),
            sa.Column("estado", sa.String(10), nullable=False),
            sa.Column("desde", _tz(), nullable=False),
            sa.Column("ultima_sonda_em", _tz(), nullable=False),
            sa.Column("ultimo_ok_em", _tz(), nullable=True),
            sa.Column("ultimo_erro", sa.String(20), nullable=True),
            sa.Column("http", sa.Integer(), nullable=True),
            sa.Column("ms", sa.Integer(), nullable=True),
            sa.Column("avisado_desde", _tz(), nullable=True),
        )
    if "gs_ia_saude_eventos" not in ja:
        op.create_table(
            "gs_ia_saude_eventos",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("perfil_id", sa.Integer(), sa.ForeignKey("gs_ia_perfis.id"), nullable=False),
            sa.Column("de_estado", sa.String(10), nullable=True),
            sa.Column("para_estado", sa.String(10), nullable=False),
            sa.Column("erro", sa.String(20), nullable=True),
            sa.Column("consumidor_id", sa.Integer(), sa.ForeignKey("gs_ia_consumidores.id"), nullable=True),
        )
        op.create_index("ix_gs_ia_saude_eventos_perfil_id", "gs_ia_saude_eventos", ["perfil_id"])
    if "gs_ia_permissoes" not in ja:
        op.create_table(
            "gs_ia_permissoes",
            sa.Column("id", sa.Integer(), primary_key=True),
            _user("user_id", nulo=False),
            sa.Column("chave", sa.String(20), nullable=False),
            _user("concedido_por_id"),
            sa.Column("em", _tz(), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("user_id", "chave", name="uq_gs_ia_permissao"),
        )
        op.create_index("ix_gs_ia_permissoes_user_id", "gs_ia_permissoes", ["user_id"])
    if "gs_ia_auditoria" not in ja:
        op.create_table(
            "gs_ia_auditoria",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("em", _tz(), nullable=False),
            sa.Column("acao", sa.String(30), nullable=False),
            _user("por_id"),
            sa.Column("por_nome", sa.String(255), nullable=False),
            sa.Column("alvo", sa.String(40), nullable=True),
            sa.Column("motivo", sa.Text(), nullable=True),
            sa.Column("diferencas", sa.JSON(), nullable=True),
            sa.Column("ip", sa.String(64), nullable=True),
            sa.Column("aparelho", sa.String(300), nullable=True),
            sa.Column("hash_anterior", sa.String(64), nullable=False, unique=True),
            sa.Column("hash", sa.String(64), nullable=False),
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
        # a função é da Central (b7c9d1e3f5a7): fica
    for tabela in ("gs_ia_auditoria", "gs_ia_permissoes", "gs_ia_saude_eventos", "gs_ia_saude", "gs_ia_consumidores",
                   "gs_ia_config", "gs_ia_escolhas", "gs_ia_perfis"):
        op.drop_table(tabela)
