"""A conversa da caixa pessoal LIGADA a um assunto do help-desk do meuPlano (01/12/2026).

A caixa (o WhatsApp pessoal de cada um) mora cifrada no gateway e é só da pessoa. Ligada a um assunto, a conversa vira
pública ali: tudo o que ela tinha até a ligação e o que chegar enquanto estiver ligada (`services/caixa_pessoal`).
Desligar para o envio; o que já foi fica lá. Só a própria pessoa liga e desliga.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class LigacaoDaCaixa(Base):
    __tablename__ = "gs_caixa_ligacoes"
    __table_args__ = (UniqueConstraint("gs_user_id", "phone_number_id", "wa_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    gs_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("gs_users.id", ondelete="CASCADE"), index=True)
    phone_number_id: Mapped[str] = mapped_column(String(40))
    wa_id: Mapped[str] = mapped_column(String(32))
    #: o id do assunto no meuPlano (opaco aqui)
    assunto_id: Mapped[str] = mapped_column(String(64))
    ligada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
