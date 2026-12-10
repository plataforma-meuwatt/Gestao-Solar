"""A Origem da IA: qual ponte Claude atende os sistemas (plano `docs/planos/2026-12-10-origem-da-ia.md`, contrato
`docs/CONTRATO_ORIGEM_DA_IA.md`).

O GS guarda a ESCOLHA, nunca um token Claude nem a chave de uma ponte. Quem encaminha o tráfego é o `bot-filtro`
(o consumidor), que lê a escolha e conta a saúde de cada ponte.

Só de acréscimo no Postgres (trigger `gs_so_acrescimo` da Central): escolhas, config, eventos de saúde e auditoria.
Perfis, consumidores, permissões e a saúde de agora mudam, e toda mudança deles vira linha na auditoria encadeada.
"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class IaPerfil(Base):
    """Uma ponte: o nome que a tela mostra e o endereço base dela COMO O CONSUMIDOR A VÊ."""

    __tablename__ = "gs_ia_perfis"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(60), unique=True)
    endereco: Mapped[str] = mapped_column(String(255))
    descricao: Mapped[str | None] = mapped_column(Text, nullable=True)
    arquivado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    criado_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)


class IaEscolha(Base):
    """Uma troca. O id é a VERSÃO; a ativa é a última linha. `versao_anterior` única: duas trocas que viram a mesma
    versão não gravam as duas (a segunda bate na única e vira 409)."""

    __tablename__ = "gs_ia_escolhas"

    id: Mapped[int] = mapped_column(primary_key=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    versao_anterior: Mapped[int] = mapped_column(Integer, unique=True)
    de_perfil_id: Mapped[int | None] = mapped_column(ForeignKey("gs_ia_perfis.id"), nullable=True)
    para_perfil_id: Mapped[int] = mapped_column(ForeignKey("gs_ia_perfis.id"))
    por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    por_nome: Mapped[str] = mapped_column(String(255))
    #: `pessoa` | `fallback` | `script`
    origem: Mapped[str] = mapped_column(String(20))
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class IaConfig(Base):
    """A configuração do fallback. A vigente é a última linha; sem linha, os padrões (fallback DESLIGADO)."""

    __tablename__ = "gs_ia_config"

    id: Mapped[int] = mapped_column(primary_key=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    fallback_ligado: Mapped[bool] = mapped_column(Boolean, server_default=false(), default=False)
    perfil_reserva_id: Mapped[int | None] = mapped_column(ForeignKey("gs_ia_perfis.id"), nullable=True)
    vermelho_por_s: Mapped[int] = mapped_column(Integer, default=90)
    trava_min: Mapped[int] = mapped_column(Integer, default=60)
    cache_s: Mapped[int] = mapped_column(Integer, default=15)
    noticia_max_s: Mapped[int] = mapped_column(Integer, default=45)
    #: Quem recebe o aviso de troca no Telegram do GS (ids de `gs_users`).
    avisar_user_ids: Mapped[list] = mapped_column(JSON, default=list)


class IaConsumidor(Base):
    """Quem lê a origem (o `bot-filtro`). Só o sha256 da chave fica; a chave aparece uma vez, na criação."""

    __tablename__ = "gs_ia_consumidores"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(60), unique=True)
    chave_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefixo: Mapped[str] = mapped_column(String(8))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    criado_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    revogado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revogado_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    ultima_leitura_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultima_versao_lida: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ultima_noticia_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: A versão para a qual o consumidor diz que encaminha AGORA (o "aplicada" da tela).
    versao_aplicada: Mapped[int | None] = mapped_column(Integer, nullable=True)
    versao_aplicada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IaSaude(Base):
    """O estado de AGORA de uma ponte, sobrescrito a cada notícia (o histórico é `IaSaudeEvento`)."""

    __tablename__ = "gs_ia_saude"

    perfil_id: Mapped[int] = mapped_column(ForeignKey("gs_ia_perfis.id"), primary_key=True)
    estado: Mapped[str] = mapped_column(String(10))
    desde: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ultima_sonda_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ultimo_ok_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultimo_erro: Mapped[str | None] = mapped_column(String(20), nullable=True)
    http: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: O aviso "fora do ar e não troquei" sai UMA vez por episódio vermelho: o `desde` do episódio avisado.
    avisado_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IaSaudeEvento(Base):
    """Só as MUDANÇAS de estado (uma linha por sonda seriam 5.760 por perfil por dia)."""

    __tablename__ = "gs_ia_saude_eventos"

    id: Mapped[int] = mapped_column(primary_key=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    perfil_id: Mapped[int] = mapped_column(ForeignKey("gs_ia_perfis.id"), index=True)
    de_estado: Mapped[str | None] = mapped_column(String(10), nullable=True)
    para_estado: Mapped[str] = mapped_column(String(10))
    erro: Mapped[str | None] = mapped_column(String(20), nullable=True)
    consumidor_id: Mapped[int | None] = mapped_column(ForeignKey("gs_ia_consumidores.id"), nullable=True)


class IaPermissao(Base):
    """`ia.trocar` (assumir) e `ia.gerir` (perfis, consumidores, fallback). Explícita: o administrador NÃO tem por
    perfil."""

    __tablename__ = "gs_ia_permissoes"
    __table_args__ = (UniqueConstraint("user_id", "chave", name="uq_gs_ia_permissao"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("gs_users.id"), index=True)
    chave: Mapped[str] = mapped_column(String(20))
    concedido_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IaAuditoria(Base):
    """A trilha encadeada por hash, global (sem empresa), como a da Central."""

    __tablename__ = "gs_ia_auditoria"

    id: Mapped[int] = mapped_column(primary_key=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acao: Mapped[str] = mapped_column(String(30))
    por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    por_nome: Mapped[str] = mapped_column(String(255))
    alvo: Mapped[str | None] = mapped_column(String(40), nullable=True)
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    diferencas: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    aparelho: Mapped[str | None] = mapped_column(String(300), nullable=True)
    hash_anterior: Mapped[str] = mapped_column(String(64), unique=True)
    hash: Mapped[str] = mapped_column(String(64))
