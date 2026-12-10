"""`wa_mensagens.idempotencia`: o envio pedido duas vezes com a mesma chave sai uma vez só (10/12/2026).

A Central de notificações do BFF repete a tentativa que ficou pela metade (o BFF caiu entre pedir e saber o resultado)
com a MESMA chave; o gateway devolve a mensagem da primeira vez. Coluna nula, única: as linhas de antes ficam nulas.

Revisão: a7c9e1b3d5f6
Anterior: f4a6c8e0b2d4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c9e1b3d5f6"
down_revision: Union[str, None] = "f4a6c8e0b2d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("wa_mensagens", sa.Column("idempotencia", sa.String(120), nullable=True))
    op.create_index("ux_wa_mensagens_idempotencia", "wa_mensagens", ["idempotencia"], unique=True)


def downgrade() -> None:
    op.drop_index("ux_wa_mensagens_idempotencia", table_name="wa_mensagens")
    op.drop_column("wa_mensagens", "idempotencia")
