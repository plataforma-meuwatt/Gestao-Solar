"""`wa_mensagens.gs_user_id` e `conteudo_cifrado`: a caixa pessoal (01/12/2026).

A mensagem que passa pelo número pessoal de alguém é só dela: o conteúdo vai cifrado com a chave da pessoa e as
colunas em claro ficam nulas. Sem linha a converter: nenhum número pessoal estava conectado.

Revisão: f4a6c8e0b2d4
Anterior: e2b4d6f8a0c1
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f4a6c8e0b2d4"
down_revision: Union[str, None] = "e2b4d6f8a0c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("wa_mensagens", sa.Column("gs_user_id", sa.Integer(), nullable=True))
    op.add_column("wa_mensagens", sa.Column("conteudo_cifrado", sa.Text(), nullable=True))
    op.create_index("ix_wa_mensagens_gs_user_id", "wa_mensagens", ["gs_user_id"])


def downgrade() -> None:
    op.drop_index("ix_wa_mensagens_gs_user_id", table_name="wa_mensagens")
    op.drop_column("wa_mensagens", "conteudo_cifrado")
    op.drop_column("wa_mensagens", "gs_user_id")
