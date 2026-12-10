"""Bot: ENSINAR O BOT (10/12/2026, plano `docs/planos/2026-12-10-ensinar-o-bot-wiki.md`). O estado do ensino de cada
pessoa (a prova "Está certo?", o que ela está corrigindo, o texto guardado quando o meuPlano não respondeu). O
CONTEÚDO mora no wiki do meuPlano; aqui só o id da página e o passo da conversa. O texto vai cifrado (pode ter dado
sensível e só serve para "tentar de novo" e para refazer a estrutura com a correção). Aditiva: nasce uma tabela.

Revisão: c1e3a5b7d9f2
Anterior: e3a5c7d9f1b2
"""

import sqlalchemy as sa
from alembic import op

revision = "c1e3a5b7d9f2"
down_revision = "e3a5c7d9f1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gs_wiki_ensinos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("gs_user_id", sa.Integer(), sa.ForeignKey("gs_users.id", ondelete="CASCADE"), nullable=False,
                  unique=True),
        sa.Column("empresa_id", sa.Integer(), nullable=True),
        sa.Column("telefone", sa.String(32), nullable=True),
        sa.Column("mp_wiki_id", sa.Integer(), nullable=True),
        sa.Column("estado", sa.String(32), nullable=False),
        sa.Column("tok", sa.String(16), nullable=False),
        sa.Column("dados_cifrados", sa.Text(), nullable=False),
        sa.Column("expira_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("gs_wiki_ensinos")
