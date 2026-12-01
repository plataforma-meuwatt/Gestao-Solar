"""GS: o dispositivo que nasce no GS e desce para o meuWatt (`gs_device_nascimentos`). Guarda-chuva, fase 5, 30/11/2026.

Aditiva: nasce a tabela, vazia. Uma linha por dispositivo que o gerente cadastra no GS antes de existir no sistema: os
atributos que o sistema precisa para criar, o estado (aguardando, criado, recusado, cancelado) e a frase da recusa. O
número do dispositivo é o de uma linha de `gs_device_links`, que nasce junto, sem referência. Nenhuma linha que já
existe muda. Idempotente: confere antes de criar.

Revisão: fc2e0083ba94
Anterior: b8d0f2a4c6e9
"""

import sqlalchemy as sa
from alembic import op

revision = "fc2e0083ba94"
down_revision = "b8d0f2a4c6e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "gs_device_nascimentos" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    agora = sa.func.now()
    op.create_table(
        "gs_device_nascimentos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("device_link_id", sa.Integer(), sa.ForeignKey("gs_device_links.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("plant_link_id", sa.Integer(), sa.ForeignKey("gs_plant_links.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sistema", sa.String(20), nullable=False),
        sa.Column("atributos", sa.JSON(), nullable=False),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("recusa_status", sa.Integer(), nullable=True),
        sa.Column("motivo", sa.String(500), nullable=True),
        sa.Column("pedido_por_id", sa.Integer(), sa.ForeignKey("gs_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cancelado_por_id", sa.Integer(), sa.ForeignKey("gs_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=agora, nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=agora, nullable=False),
    )
    op.create_index("ix_gs_device_nascimentos_plant_link_id", "gs_device_nascimentos", ["plant_link_id"])
    op.create_index("ix_gs_device_nascimentos_estado", "gs_device_nascimentos", ["estado"])


def downgrade() -> None:
    op.drop_table("gs_device_nascimentos")
