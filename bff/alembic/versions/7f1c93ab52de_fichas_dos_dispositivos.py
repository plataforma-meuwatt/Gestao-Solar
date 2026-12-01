"""GS: as fichas dos dispositivos (`gs_device_cards`), o contador delas e a volta de cada sistema. Guarda-chuva, fase 6,
30/11/2026.

Aditiva: nascem três tabelas, vazias (o contador com a linha única dele, `(1, 0)`). Cada sistema deixa no GS uma ficha
por dispositivo (um JSON pequeno de fatos) e o GS guarda só a ÚLTIMA de cada sistema; nada do que já existe muda de
forma. As rotas que escrevem e leem nascem desligadas (`FICHAS_GRAVAR`, `FICHAS_LER`). Idempotente: confere antes de
criar cada tabela e antes de pôr a linha do contador.

Desfazer não perde nada: toda ficha é uma cópia que o sistema de origem monta de novo.

Revisão: 7f1c93ab52de
Anterior: fc2e0083ba94
"""

import sqlalchemy as sa
from alembic import op

revision = "7f1c93ab52de"
down_revision = "fc2e0083ba94"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conexao = op.get_bind()
    ja = set(sa.inspect(conexao).get_table_names())
    if "gs_device_cards" not in ja:
        op.create_table(
            "gs_device_cards",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("plant_link_id", sa.Integer(), sa.ForeignKey("gs_plant_links.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("device_link_id", sa.Integer(), sa.ForeignKey("gs_device_links.id", ondelete="CASCADE"),
                      nullable=True),
            sa.Column("no_id", sa.Integer(), nullable=True),
            sa.Column("sistema", sa.String(20), nullable=False),
            sa.Column("ref", sa.String(60), nullable=False),
            sa.Column("v", sa.Integer(), nullable=False),
            sa.Column("gerada_em", sa.DateTime(timezone=True), nullable=False),
            sa.Column("recebida_em", sa.DateTime(timezone=True), nullable=False),
            sa.Column("mudou_em", sa.DateTime(timezone=True), nullable=False),
            sa.Column("rev", sa.BigInteger(), nullable=False),
            sa.Column("resumo", sa.String(64), nullable=False),
            sa.Column("fatos", sa.JSON(), nullable=True),
            sa.Column("links", sa.JSON(), nullable=True),
            sa.Column("removida", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index("ux_gs_device_cards_dono", "gs_device_cards", ["plant_link_id", "sistema", "ref"], unique=True)
        op.create_index("ix_gs_device_cards_plant_rev", "gs_device_cards", ["plant_link_id", "rev"])
        op.create_index("ix_gs_device_cards_device_link_id", "gs_device_cards", ["device_link_id"])
        op.create_index("ix_gs_device_cards_no_id", "gs_device_cards", ["no_id"])
    if "gs_device_cards_rev" not in ja:
        op.create_table(
            "gs_device_cards_rev",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column("rev", sa.BigInteger(), nullable=False),
        )
    # a linha única do contador: sem ela a gravação responde 503 (nunca dá um `rev` nulo)
    if conexao.execute(sa.text("SELECT 1 FROM gs_device_cards_rev WHERE id = 1")).first() is None:
        conexao.execute(sa.text("INSERT INTO gs_device_cards_rev (id, rev) VALUES (1, 0)"))
    if "gs_device_cards_sync" not in ja:
        op.create_table(
            "gs_device_cards_sync",
            sa.Column("plant_link_id", sa.Integer(), sa.ForeignKey("gs_plant_links.id", ondelete="CASCADE"),
                      primary_key=True),
            sa.Column("sistema", sa.String(20), primary_key=True),
            sa.Column("ultima_volta_em", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_evento_em", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    op.drop_table("gs_device_cards")
    op.drop_table("gs_device_cards_sync")
    op.drop_table("gs_device_cards_rev")
