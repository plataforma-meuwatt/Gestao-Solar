"""Central de notificações de automação (plano `docs/planos/2026-12-10-central-de-notificacoes.md`).

Os gatilhos de disparo da EMPRESA (o primeiro: "Status das usinas", por horário), com destinatários, canais, modelo da
mensagem, liga/desliga e o histórico de cada envio. Cinco regras que o desenho carrega, e que não devem ser
"simplificadas":

* **Nada que a pessoa edita mora no gatilho.** `gs_central_gatilhos` é a identidade e o relógio (`proxima_em`, a
  trava); toda a configuração é uma linha IMUTÁVEL de `gs_central_versoes`, e mudar (inclusive ligar e desligar) é uma
  versão nova com motivo. O gatilho só aponta a versão atual.
* **Só de acréscimo:** `gs_central_versoes`, `gs_central_auditoria` e `gs_central_tentativas` recusam UPDATE, DELETE
  e TRUNCATE no Postgres (triggers da migração `b7c9d1e3f5a7`). Por isso nenhuma FK que aponta PARA elas, nem DELAS,
  tem `ON DELETE` (a ação da FK é um UPDATE/DELETE que o trigger recusaria): a conta no GS se desativa, não se apaga.
* **A auditoria é uma cadeia de hash por empresa** (`hash` = sha256 do anterior + a linha canônica), com a única
  `(empresa_id, hash_anterior)`: duas gravações ao mesmo tempo não bifurcam a cadeia (a segunda bate na única e relê
  o fim). O dono do banco ainda pode apagar o trigger; a cadeia torna a adulteração DETECTÁVEL.
* **Um envio por (gatilho, horário agendado, destinatário, canal)** — a única de `gs_central_envios` é o que impede o
  mesmo horário de sair duas vezes pelo mesmo canal, com reinício, deploy (o antigo e o novo de pé) ou dois processos.
* **Os canais são DADO** (`gs_central_canais`): Telegram, WhatsApp, e-mail, SMS e push, cada um com liga/desliga e o
  motivo de estar indisponível. O canal desligado não manda: o envio dele fica `sem_canal`, visível na tela.
* **Uma tentativa é DUAS linhas** (`fase` `iniciada` e `desfecho`): o processo que morre no meio deixa a `iniciada`
  sem o desfecho, e a volta seguinte sabe que PODE ter saído (WhatsApp: repete com a mesma chave de idempotência e o
  gateway devolve o da primeira; push: `incerto`, sem repetir).
"""

from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, false,
                        func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class CentralGatilho(Base):
    __tablename__ = "gs_central_gatilhos"

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("gs_empresas.id"), index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    criado_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    #: A versão que vale agora (a configuração inteira mora lá).
    versao_atual_id: Mapped[int | None] = mapped_column(
        ForeignKey("gs_central_versoes.id", use_alter=True, name="fk_gs_central_gatilhos_versao_atual"),
        nullable=True)
    #: O próximo horário agendado ainda não materializado (UTC). Nulo = desligado ou sem horário.
    proxima_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    #: A trava da materialização: a volta que pegou o gatilho o segura até aqui.
    rodando_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultima_volta_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultimo_erro: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Apagar = arquivar: o histórico fica.
    arquivado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CentralVersao(Base):
    """A configuração de um gatilho, IMUTÁVEL. Ligar/desligar também é versão nova."""

    __tablename__ = "gs_central_versoes"
    __table_args__ = (UniqueConstraint("gatilho_id", "numero", name="uq_gs_central_versao_numero"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    gatilho_id: Mapped[int] = mapped_column(ForeignKey("gs_central_gatilhos.id"), index=True)
    numero: Mapped[int] = mapped_column(Integer)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    criada_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    #: Retrato: a conta pode mudar de nome, a versão diz quem era.
    criada_por_nome: Mapped[str] = mapped_column(String(255))
    motivo: Mapped[str] = mapped_column(Text)
    nome: Mapped[str] = mapped_column(String(120))
    ligado: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: horario (hoje) | evento (fase futura)
    tipo: Mapped[str] = mapped_column(String(20))
    #: o compositor: status_usinas
    conteudo: Mapped[str] = mapped_column(String(40))
    horarios: Mapped[list] = mapped_column(JSON)
    dias: Mapped[list] = mapped_column(JSON)
    fuso: Mapped[str] = mapped_column(String(60))
    escopo: Mapped[dict] = mapped_column(JSON)
    destinatarios: Mapped[list] = mapped_column(JSON)
    modelo: Mapped[dict] = mapped_column(JSON)
    modelo_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    parametros: Mapped[dict] = mapped_column(JSON)
    #: sha256 do JSON canônico da configuração (a tela compara duas versões por ele).
    hash: Mapped[str] = mapped_column(String(64))


class CentralAuditoria(Base):
    """A trilha, só de acréscimo e encadeada por hash (por empresa)."""

    __tablename__ = "gs_central_auditoria"
    __table_args__ = (UniqueConstraint("empresa_id", "hash_anterior", name="uq_gs_central_auditoria_cadeia"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("gs_empresas.id"), index=True)
    gatilho_id: Mapped[int | None] = mapped_column(ForeignKey("gs_central_gatilhos.id"), nullable=True, index=True)
    #: criou | editou | ligou | desligou | arquivou | testou | previa | concedeu_permissao | tirou_permissao | reenviou
    acao: Mapped[str] = mapped_column(String(30))
    por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    por_nome: Mapped[str] = mapped_column(String(255))
    #: A conta de quem a ação trata (a permissão concedida, o destinatário do teste).
    alvo_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    motivo: Mapped[str] = mapped_column(Text, default="")
    versao_antes_id: Mapped[int | None] = mapped_column(ForeignKey("gs_central_versoes.id"), nullable=True)
    versao_depois_id: Mapped[int | None] = mapped_column(ForeignKey("gs_central_versoes.id"), nullable=True)
    #: {campo: [antes, depois]}
    diferencas: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    aparelho: Mapped[str | None] = mapped_column(String(300), nullable=True)
    hash_anterior: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class CentralEnvio(Base):
    """Um horário agendado para UM destinatário. A única é o que impede duplicar."""

    __tablename__ = "gs_central_envios"
    __table_args__ = (UniqueConstraint("gatilho_id", "agendado_para", "destinatario_id", "canal",
                                       name="uq_gs_central_envio"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    gatilho_id: Mapped[int] = mapped_column(ForeignKey("gs_central_gatilhos.id"), index=True)
    #: A versão que valia na materialização (o texto, os canais e os limites saem dela).
    versao_id: Mapped[int] = mapped_column(ForeignKey("gs_central_versoes.id"))
    empresa_id: Mapped[int] = mapped_column(ForeignKey("gs_empresas.id"), index=True)
    agendado_para: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    destinatario_id: Mapped[int] = mapped_column(ForeignKey("gs_users.id"), index=True)
    #: telegram | whatsapp | email | sms | push (a chave de `gs_central_canais`)
    canal: Mapped[str] = mapped_column(String(20))
    #: O "Testar" da tela: manda só a um destinatário, na hora do pedido.
    teste: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: agendado | enviando | a_tentar | enviado | entregue | lido | adiado | entregue_na_conversa | venceu | falhou |
    #: perdido | descartado | sem_canal | incerto | cancelado
    estado: Mapped[str] = mapped_column(String(30), index=True)
    atrasado: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    atraso_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: A prova: de cada usina, a hora de cada dado usado (e o que não se leu, com o motivo).
    leitura: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: A hora passada à trava de horário: a da CONSULTA que compôs o texto.
    evento_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    composto_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proxima_tentativa_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    rodando_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tentativas: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: Cada "Reenviar" da tela dá UMA tentativa a mais além do teto da versão.
    reenvios: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: Como saiu: telegram | whatsapp_texto | whatsapp_modelo | push | email | sms | conversa
    canal_final: Mapped[str | None] = mapped_column(String(30), nullable=True)
    #: O modelo da Meta saiu e o texto inteiro espera a pessoa responder (sai antes da resposta do bot, até o teto).
    detalhe_pendente: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: A linha em `gs_notificacoes_enviadas` (o `delivered`/`read` da Meta volta por ela, `motor.registrar_status`).
    notificacao_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    entregue_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erro: Mapped[str | None] = mapped_column(Text, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CentralTentativa(Base):
    """Só de acréscimo: a `iniciada` e o `desfecho` de cada tentativa são linhas separadas."""

    __tablename__ = "gs_central_tentativas"
    __table_args__ = (UniqueConstraint("envio_id", "n", "fase", name="uq_gs_central_tentativa"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    envio_id: Mapped[int] = mapped_column(ForeignKey("gs_central_envios.id"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    #: iniciada | desfecho
    fase: Mapped[str] = mapped_column(String(10))
    #: telegram | whatsapp_texto | whatsapp_modelo | push | email | sms | conversa
    canal: Mapped[str] = mapped_column(String(30))
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    #: (no desfecho) aceita | recusada | erro_transitorio | erro_permanente | barrada_trava | incerta
    resultado: Mapped[str | None] = mapped_column(String(30), nullable=True)
    erro: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: O id que o canal devolveu ao aceitar (o `wamid` da Meta, o `message_id` do Telegram).
    wamid: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notificacao_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CentralCanal(Base):
    """Um canal de envio, como DADO: liga/desliga e o motivo de estar indisponível. O adaptador de cada um mora em
    `services/central/canais.py`; o que liga é esta linha (o administrador da plataforma, no adm-gs). `cursor` e
    `rodando_ate` são do Telegram: o `offset` do `getUpdates` e a trava de quem lê."""

    __tablename__ = "gs_central_canais"

    chave: Mapped[str] = mapped_column(String(20), primary_key=True)
    nome: Mapped[str] = mapped_column(String(60))
    habilitado: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: Por que está desligado (a tela mostra): "aguarda a aprovação do modelo na Meta", "sem provedor de SMS"…
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    ordem: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cursor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rodando_ate: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    atualizado_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)


class CentralCanalHistorico(Base):
    """Cada vez que o administrador liga ou desliga um canal (vale para todas as empresas): quem, quando, o motivo e
    antes → depois. Só de acréscimo (trigger no Postgres), como a auditoria dos gatilhos."""

    __tablename__ = "gs_central_canais_historico"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chave: Mapped[str] = mapped_column(String(20), ForeignKey("gs_central_canais.chave"), index=True)
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    por_nome: Mapped[str] = mapped_column(String(255))
    habilitado_antes: Mapped[bool] = mapped_column(Boolean)
    habilitado_depois: Mapped[bool] = mapped_column(Boolean)
    motivo: Mapped[str] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CentralTelegram(Base):
    """O Telegram de UMA conta do GS: o `chat_id` gravado quando a pessoa abre o link `t.me/<bot>?start=<código>` e
    o bot lê o `/start` (por `getUpdates`). O código é de uso único, vale 30 min e só o hash fica aqui."""

    __tablename__ = "gs_central_telegram"

    user_id: Mapped[int] = mapped_column(ForeignKey("gs_users.id"), primary_key=True)
    chat_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    nome_no_telegram: Mapped[str | None] = mapped_column(Text, nullable=True)
    vinculado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    codigo_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    codigo_expira_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    codigo_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)


class CentralPermissao(Base):
    """Quem da empresa EDITA a Central. Concede o administrador da plataforma (adm-gs): quem dá o poder não é quem o
    usa. Ausência de linha = só leitura."""

    __tablename__ = "gs_central_permissoes"
    __table_args__ = (UniqueConstraint("user_id", "empresa_id", "chave", name="uq_gs_central_permissao"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("gs_users.id"), index=True)
    empresa_id: Mapped[int] = mapped_column(ForeignKey("gs_empresas.id"), index=True)
    chave: Mapped[str] = mapped_column(String(40))
    concedido_por_id: Mapped[int | None] = mapped_column(ForeignKey("gs_users.id"), nullable=True)
    concedido_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
