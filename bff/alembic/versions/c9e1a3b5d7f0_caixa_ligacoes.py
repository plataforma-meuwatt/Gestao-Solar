"""GS: `gs_caixa_ligacoes`, a conversa da caixa pessoal ligada a um assunto do help-desk do meuPlano (01/12/2026).

Aditiva: nasce a tabela, vazia. Idempotente: confere antes de criar.

Revisão: c9e1a3b5d7f0
Anterior: b8d0f2a4c6e9
"""

import sqlalchemy as sa
from alembic import op

revision = "c9e1a3b5d7f0"
down_revision = "b8d0f2a4c6e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "gs_caixa_ligacoes" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "gs_caixa_ligacoes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("gs_user_id", sa.Integer(), sa.ForeignKey("gs_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phone_number_id", sa.String(40), nullable=False),
        sa.Column("wa_id", sa.String(32), nullable=False),
        sa.Column("assunto_id", sa.String(64), nullable=False),
        sa.Column("ligada_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("gs_user_id", "phone_number_id", "wa_id"),
    )
    op.create_index("ix_gs_caixa_ligacoes_gs_user_id", "gs_caixa_ligacoes", ["gs_user_id"])


def downgrade() -> None:
    op.drop_table("gs_caixa_ligacoes")
