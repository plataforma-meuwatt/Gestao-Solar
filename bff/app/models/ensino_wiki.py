"""ENSINAR O BOT (10/12/2026): o ensino em andamento de cada pessoa — um por pessoa (`assistente_wiki`).

O conteúdo da página mora no wiki do meuPlano (`general_wiki`); aqui fica o passo da conversa (a prova esperando o
"Está certo", a correção pedida, o texto guardado quando o meuPlano não respondeu) e o id da página. `dados_cifrados`
é um JSON cifrado (`core.cripto`): o original, a correção, a estrutura e as opções da pergunta. Vale
`assistente_wiki.VALIDADE` (12 h) desde o último passo; o rascunho continua no meuPlano depois disso.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class EnsinoWiki(Base):
    __tablename__ = "gs_wiki_ensinos"

    id: Mapped[int] = mapped_column(primary_key=True)
    gs_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("gs_users.id", ondelete="CASCADE"), unique=True)
    empresa_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    telefone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mp_wiki_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: aguardando_meuplano (o antigo sem_conexao) | arquivos_soltos | pergunta_classificacao | prova | corrigir |
    #: corrigindo_titulo | corrigindo_classificacao | corrigindo_texto | validado | descartado
    estado: Mapped[str] = mapped_column(String(32))
    #: muda a cada pergunta: o toque num botão de uma prova antiga não mexe na de agora
    tok: Mapped[str] = mapped_column(String(16))
    dados_cifrados: Mapped[str] = mapped_column(Text)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
