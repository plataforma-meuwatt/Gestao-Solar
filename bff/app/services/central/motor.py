"""A volta de um minuto da Central: materializar sem duplicar, reivindicar, compor, enviar com tentativas, recuperar.

Garantias, e de onde vêm:

* **Não duplica** — a única `(gatilho, agendado_para, destinatário, canal)` de `gs_central_envios`, a reivindicação
  atômica (`UPDATE … WHERE <ainda devido> RETURNING`, o mesmo padrão de `automacoes.pegar_devidas`, que funciona no
  SQLite e no Postgres) e o arrendamento: quem reivindicou grava `rodando_ate` e só segue enquanto ele for o SEU
  (`_renovar`). A tentativa `n` também é única (`envio, n, fase`).
* **Não perde** — o processo que morre depois de reivindicar deixa o envio `enviando` com o arrendamento vencido, e a
  volta seguinte (deste ou de outro processo) o retoma. Morreu no MEIO da tentativa (a `iniciada` sem `desfecho`):
  no canal idempotente (WhatsApp, pelo gateway) repete com a MESMA chave; nos outros (Telegram, push, e-mail) vira
  `incerto` — "PODE ter saído, confira" — e não repete: no máximo uma vez.
* **Atraso** — o servidor fora na hora: na volta seguinte, todo horário que passou do teto da versão (padrão 60 min)
  vira `perdido`, uma linha por destinatário e canal (o histórico responde "por que não recebi às 08:00"); só o MAIS
  RECENTE dentro do teto sai, UMA vez, marcado "atrasou" (folga de 2 min). Nunca dois horários na mesma volta.
* **Trava de horário** — o status é relido na hora de compor; `evento_em` é a hora dessa CONSULTA, e a origem
  `central` está em `trava_de_horario.PROATIVAS`. Cada linha do texto diz a hora do seu dado.
* **Tentativas** — erro transitório tenta de novo em +1, +2, +4, +8, +16 min, até `tentativas_max`, nunca além do teto;
  erro permanente para na hora. O texto não é recomposto entre tentativas.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.datas import BRT
from app.models.central import CentralEnvio, CentralGatilho, CentralTentativa, CentralVersao
from app.models.plant import PlantLink
from app.models.user import User

log = logging.getLogger("gs.central")

VOLTA_S = 60
TRAVA_GATILHO = timedelta(minutes=2)
TRAVA_ENVIO = timedelta(minutes=2)
#: Até isto depois do horário não é "atrasou" (o relógio da KingHost anda ~17 s atrás; a volta é de 1 min).
FOLGA = timedelta(minutes=2)
MAX_ENVIOS_POR_VOLTA = 50

ULTIMA_VOLTA: datetime | None = None
INICIADO_EM: datetime | None = None
#: A frase do erro quando as tabelas não existem (a migração falhou e a API subiu sem elas): a tela mostra.
SEM_TABELAS: str | None = None

#: estado → (rótulo para a tela, é final?)
ESTADOS = {
    "agendado": ("Agendado", False), "enviando": ("Enviando", False), "a_tentar": ("Vai tentar de novo", False),
    "enviado": ("Enviado (aceito pelo canal)", True), "entregue": ("Entregue", True), "lido": ("Lido", True),
    "adiado": ("Esperando a pessoa falar com o bot", False),
    "entregue_na_conversa": ("Entregue quando a pessoa falou", True), "venceu": ("Venceu sem chegar", True),
    "falhou": ("Falhou", True), "perdido": ("Perdido (passou do horário)", True),
    "descartado": ("Não mandado", True), "sem_canal": ("Sem canal", True),
    "incerto": ("Incerto: PODE ter saído — confira", True), "cancelado": ("Cancelado", True),
}


def _agora() -> datetime:
    return datetime.now(UTC)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _hhmm(dt: datetime | None) -> str:
    return _utc(dt).astimezone(BRT).strftime("%d/%m %H:%M") if dt else "—"


def _teto(v: CentralVersao) -> timedelta:
    return timedelta(minutes=int((v.parametros or {}).get("teto_atraso_min", 60)))


def usinas_do_escopo(db: Session, empresa_id: int, escopo: dict) -> list[PlantLink]:
    """Todas as usinas ATIVAS do GS da empresa no escopo, com meuWatt ou meuPlano. A que só tem o TermoVision não
    entra (o Renan, 10/12/2026: o TermoVision é a única exceção ao GS como fonte única; ela nasce `ativo=False`, e
    mesmo ligada à mão não é usina de status)."""
    q = select(PlantLink).where(PlantLink.empresa_id == empresa_id, PlantLink.ativo,
                                or_(PlantLink.mw_plant_slug.is_not(None), PlantLink.mp_usina_id.is_not(None)))
    if escopo.get("todas"):
        if escopo.get("menos"):
            q = q.where(PlantLink.id.not_in(escopo["menos"]))
    else:
        q = q.where(PlantLink.id.in_(escopo.get("usinas") or []))
    return list(db.scalars(q.order_by(PlantLink.nome)).all())


# ── 1. materializar ─────────────────────────────────────────────────────────


def _pegar_gatilhos(db: Session, agora: datetime) -> list[int]:
    q = (update(CentralGatilho)
         .where(CentralGatilho.arquivado_em.is_(None), CentralGatilho.proxima_em.is_not(None),
                CentralGatilho.proxima_em <= agora,
                or_(CentralGatilho.rodando_ate.is_(None), CentralGatilho.rodando_ate < agora))
         .values(rodando_ate=agora + TRAVA_GATILHO)
         .returning(CentralGatilho.id)
         .execution_options(synchronize_session=False))
    ids = sorted(db.execute(q).scalars().all())
    db.commit()
    return ids


def _inserir(db: Session, envio: CentralEnvio) -> bool:
    """INSERT num savepoint: a única barra o repetido (outra volta, outro processo) sem desfazer o resto."""
    try:
        with db.begin_nested():
            db.add(envio)
        return True
    except IntegrityError:
        return False


def materializar(db: Session, agora: datetime) -> dict:
    """Os horários que chegaram viram envios (um por destinatário e canal), e o relógio do gatilho anda."""
    from app.services.central import canais as svc_canais

    criados = perdidos = 0
    for gid in _pegar_gatilhos(db, agora):
        g = db.get(CentralGatilho, gid)
        db.refresh(g)
        lida = g.versao_atual_id
        proxima = g.proxima_em
        erro_interno = None
        try:
            v = db.get(CentralVersao, g.versao_atual_id) if g.versao_atual_id else None
            if v is None or not v.ligado:
                proxima = None
            else:
                catalogo = svc_canais.todos(db)
                teto = _teto(v)
                horas = __import__("app.services.central.agenda", fromlist=["x"]).horarios_entre(
                    v.horarios, v.dias, _utc(g.proxima_em), agora)
                dentro = [h for h in horas if agora - h <= teto]
                vale = dentro[-1] if dentro else None
                for h in horas:
                    atraso = agora - h
                    for d in v.destinatarios:
                        for canal in d.get("canais") or []:
                            c = catalogo.get(canal)
                            if h == vale and (c is None or not c.habilitado):
                                estado = "sem_canal"
                                erro = (f"o canal {c.nome if c else canal} está desligado"
                                        + (f": {c.motivo}" if c and c.motivo else ""))
                            elif h == vale:
                                estado, erro = "agendado", None
                            else:
                                estado = "perdido"
                                erro = (f"o servidor não rodou a tempo: às {_hhmm(agora)} o horário de {_hhmm(h)} "
                                        f"já tinha passado do teto de {int(teto.total_seconds() // 60)} min"
                                        if atraso > teto else
                                        f"o horário de {_hhmm(vale)} já ia sair: dois horários nunca saem na "
                                        "mesma volta")
                            e = CentralEnvio(gatilho_id=g.id, versao_id=v.id, empresa_id=g.empresa_id,
                                             agendado_para=h, destinatario_id=d["user_id"], canal=canal,
                                             estado=estado, erro=erro, atraso_s=int(atraso.total_seconds()),
                                             atualizado_em=agora)
                            if _inserir(db, e):
                                criados += estado == "agendado"
                                perdidos += estado == "perdido"
                from app.services.central import agenda
                proxima = agenda.proxima_hora(v.horarios, v.dias, agora)
        except Exception as e:                             # noqa: BLE001 — um gatilho quebrado não para os outros
            log.exception("central: materializar o gatilho %s falhou", gid)
            db.rollback()
            erro_interno = f"erro interno ao preparar os envios ({type(e).__name__}); veja o log da API"
        # B6 da revisão: o relógio só anda se a versão é a que esta volta leu (quem salvou no meio já gravou o dele)
        mudou = db.execute(update(CentralGatilho).where(CentralGatilho.id == gid,
                                                        CentralGatilho.versao_atual_id == lida)
                           .values(proxima_em=proxima, ultimo_erro=erro_interno, ultima_volta_em=agora,
                                   rodando_ate=None)
                           .returning(CentralGatilho.id).execution_options(synchronize_session=False)).first() is None
        if mudou:
            db.execute(update(CentralGatilho).where(CentralGatilho.id == gid)
                       .values(ultimo_erro=erro_interno, ultima_volta_em=agora, rodando_ate=None)
                       .execution_options(synchronize_session=False))
        db.commit()
        db.expire(g)
    return {"agendados": criados, "perdidos": perdidos}


# ── 2. processar ────────────────────────────────────────────────────────────


@dataclass
class Volta:
    agora: datetime
    #: o relógio de verdade (B2 da revisão): os carimbos da tentativa, da composição e da entrega são a hora em que
    #: aconteceram, não a do início da volta. Falso nos testes que fixam `agora`.
    real: bool = False
    #: (gatilho, agendado) → (fatos de cada usina, hora da consulta): uma leitura por horário, para todos
    lidos: dict = field(default_factory=dict)

    def relogio(self) -> datetime:
        return _agora() if self.real else self.agora


def _devido(agora: datetime):
    return or_(
        and_(CentralEnvio.estado.in_(("agendado", "a_tentar")),
             or_(CentralEnvio.proxima_tentativa_em.is_(None), CentralEnvio.proxima_tentativa_em <= agora),
             or_(CentralEnvio.rodando_ate.is_(None), CentralEnvio.rodando_ate < agora)),
        and_(CentralEnvio.estado == "enviando", CentralEnvio.rodando_ate < agora))


def candidatos(db: Session, agora: datetime, ids: list[int] | None = None) -> list[int]:
    """Os envios devidos agora, SEM travar: cada um é reivindicado só na hora de ser processado (`reivindicar`)."""
    q = select(CentralEnvio.id).where(_devido(agora))
    if ids is not None:
        q = q.where(CentralEnvio.id.in_(ids))
    return list(db.scalars(q.order_by(CentralEnvio.agendado_para, CentralEnvio.id)
                           .limit(MAX_ENVIOS_POR_VOLTA)).all())


def reivindicar(db: Session, envio_id: int, agora: datetime) -> datetime | None:
    """Trava UM envio, no momento de processá-lo (M1 da revisão de 10/12/2026: travar a volta inteira de uma vez
    prendia por todo o arrendamento os envios que nem foram tentados quando o processo caía no primeiro). A condição
    inteira vai no WHERE do UPDATE: dois processos não pegam o mesmo (no Postgres o segundo espera a linha e a
    reavalia; no SQLite o banco serializa). Devolve o token do arrendamento, ou None se outro pegou."""
    token = agora + TRAVA_ENVIO
    pegou = db.execute(update(CentralEnvio).where(CentralEnvio.id == envio_id, _devido(agora))
                       .values(estado="enviando", rodando_ate=token)
                       .returning(CentralEnvio.id).execution_options(synchronize_session=False)).first()
    db.commit()
    return token if pegou else None


def _renovar(db: Session, envio_id: int, token: datetime, agora: datetime, **valores) -> datetime | None:
    """Renova o arrendamento SE ele ainda é deste processo (grava `valores` junto). Devolve o token novo, ou None se
    outro processo o tomou (aí este para). Não faz commit."""
    novo = agora + TRAVA_ENVIO
    r = db.execute(update(CentralEnvio).where(CentralEnvio.id == envio_id, CentralEnvio.estado == "enviando",
                                              CentralEnvio.rodando_ate == token)
                   .values(rodando_ate=novo, atualizado_em=agora, **valores)
                   .returning(CentralEnvio.id).execution_options(synchronize_session=False)).scalars().all()
    return novo if r else None


def _encerrar(db: Session, envio_id: int, agora: datetime, estado: str, **valores) -> None:
    """O estado final (ou `a_tentar`/`adiado`) e solta a trava. Não faz commit."""
    db.execute(update(CentralEnvio).where(CentralEnvio.id == envio_id)
               .values(estado=estado, rodando_ate=None, atualizado_em=agora, **valores)
               .execution_options(synchronize_session=False))


def _pendente(db: Session, envio_id: int) -> tuple[int, str] | None:
    """A última tentativa INICIADA sem desfecho (o processo morreu no meio): (n, canal)."""
    linhas = db.execute(select(CentralTentativa.n, CentralTentativa.fase, CentralTentativa.canal)
                        .where(CentralTentativa.envio_id == envio_id)
                        .order_by(CentralTentativa.n.desc(), CentralTentativa.id.desc())).all()
    if not linhas:
        return None
    n = linhas[0].n
    fases = {ln.fase for ln in linhas if ln.n == n}
    return (n, linhas[0].canal) if "desfecho" not in fases else None


def _tentativa(db: Session, envio_id: int, n: int, fase: str, canal: str, agora: datetime, **campos) -> bool:
    try:
        with db.begin_nested():
            db.add(CentralTentativa(envio_id=envio_id, n=n, fase=fase, canal=canal, em=agora, **campos))
        return True
    except IntegrityError:
        return False


async def processar(db: Session, agora: datetime, volta: Volta | None = None,
                    ids: list[int] | None = None) -> dict:
    volta = volta or Volta(agora)
    _vencer(db, agora)
    feitos = 0
    for eid in candidatos(db, agora, ids):
        quando = volta.relogio()
        token = reivindicar(db, eid, quando)
        if token is None:                                  # outro processo pegou (ou já não é devido)
            continue
        try:
            await _processar(db, eid, token, volta, quando)
            feitos += 1
        except Exception:                                  # noqa: BLE001 — um envio quebrado não para os outros
            log.exception("central: o envio %s falhou ao processar", eid)
            db.rollback()
            # a trava fica SÓ neste envio: vence em TRAVA_ENVIO e a volta seguinte o retoma (com a tentativa pela
            # metade, se houver); os outros da volta não foram travados e seguem
    return {"processados": feitos}


def _vencer(db: Session, agora: datetime) -> None:
    """`adiado` e o detalhe do modelo que passaram do teto: venceram sem chegar."""
    for e in db.scalars(select(CentralEnvio).where(or_(CentralEnvio.estado == "adiado",
                                                       CentralEnvio.detalhe_pendente.is_(True)))).all():
        v = db.get(CentralVersao, e.versao_id)
        if agora <= _utc(e.agendado_para) + _teto(v):
            continue
        if e.estado == "adiado":
            db.execute(update(CentralEnvio).where(CentralEnvio.id == e.id, CentralEnvio.estado == "adiado")
                       .values(estado="venceu", atualizado_em=agora,
                               erro="a pessoa não falou com o bot até o teto: a mensagem não chegou")
                       .execution_options(synchronize_session=False))
        else:
            db.execute(update(CentralEnvio).where(CentralEnvio.id == e.id)
                       .values(detalhe_pendente=False, atualizado_em=agora)
                       .execution_options(synchronize_session=False))
    db.commit()


async def _compor(db: Session, e: CentralEnvio, v: CentralVersao, u: User, volta: Volta,
                  agora: datetime) -> tuple[str, dict, datetime] | None:
    """O texto para ESTE destinatário (as usinas do recorte dele), com a leitura do horário (uma para todos)."""
    from app.services import assistente_geracao
    from app.services.central import status_usinas

    chave = (e.gatilho_id, _utc(e.agendado_para))
    usinas = usinas_do_escopo(db, e.empresa_id, v.escopo or {})
    if chave not in volta.lidos:
        frescor = timedelta(minutes=int((v.parametros or {}).get("frescor_min", 20)))
        consulta = volta.relogio()
        volta.lidos[chave] = (await status_usinas.ler(db, e.empresa_id, usinas, consulta, frescor), consulta)
    fatos, consulta = volta.lidos[chave]
    recorte = {p.id for p in assistente_geracao.usinas_do_bot(db, u)}
    meus = [fatos[p.id] for p in usinas if p.id in recorte and p.id in fatos]
    if not meus:
        return None
    atrasado = consulta - _utc(e.agendado_para) > FOLGA and not e.teste
    texto, prova, _ = status_usinas.compor(v.modelo, meus, _utc(e.agendado_para), consulta, atrasado)
    return texto, prova, consulta


async def _processar(db: Session, eid: int, token: datetime, volta: Volta, agora: datetime) -> None:
    from app.services import empresas
    from app.services.central import canais as svc_canais

    e = db.get(CentralEnvio, eid)
    db.refresh(e)
    v = db.get(CentralVersao, e.versao_id)
    g = db.get(CentralGatilho, e.gatilho_id)
    u = db.get(User, e.destinatario_id)
    adapt = svc_canais.ADAPTADORES.get(e.canal)
    teto_em = _utc(e.agendado_para) + _teto(v)

    # 1. o processo de antes morreu NO MEIO de uma tentativa?
    forcado = None
    if (pend := _pendente(db, e.id)) is not None:
        n, sub = pend
        idempotente = svc_canais.ADAPTADORES[svc_canais.DO_SUBCANAL[sub]].idempotente
        if not idempotente:
            _tentativa(db, e.id, n, "desfecho", sub, agora, resultado="incerta",
                       erro="o servidor caiu durante o envio: PODE ter saído (este canal não repete com segurança)")
            _encerrar(db, e.id, agora, "incerto", erro="o servidor caiu durante o envio: PODE ter saído — confira "
                                                       "com a pessoa antes de reenviar")
            db.commit()
            return
        _tentativa(db, e.id, n, "desfecho", sub, agora, resultado="incerta",
                   erro="retomada depois de uma queda: repete com a mesma chave (o gateway não manda duas vezes)")
        db.commit()
        forcado = sub

    # 2. ainda vale mandar?
    if u is None or not u.ativo or e.empresa_id not in empresas.empresas_da_conta(db, u):
        _encerrar(db, e.id, agora, "descartado", erro="a conta não é mais uma conta ativa desta empresa")
        db.commit()
        return
    atual = db.get(CentralVersao, g.versao_atual_id) if g.versao_atual_id else None
    if not e.teste and e.tentativas == 0 and forcado is None and (
            g.arquivado_em is not None or atual is None or not atual.ligado):
        _encerrar(db, e.id, agora, "cancelado", erro="o gatilho foi desligado antes do envio")
        db.commit()
        return
    if agora > teto_em:
        inicio = e.tentativas == 0 and e.texto is None
        _encerrar(db, e.id, agora, "perdido" if inicio else "falhou",
                  erro=f"passou do teto de {int(_teto(v).total_seconds() // 60)} min (agendado {_hhmm(e.agendado_para)})"
                       + (f"; último erro: {e.erro}" if e.erro and not inicio else ""))
        db.commit()
        return
    canal = svc_canais.habilitado(db, e.canal)
    if canal is None or adapt is None:
        c = svc_canais.todos(db).get(e.canal)
        _encerrar(db, e.id, agora, "sem_canal", erro=f"o canal {c.nome if c else e.canal} está desligado"
                                                     + (f": {c.motivo}" if c and c.motivo else ""))
        db.commit()
        return

    # 3. compor (uma vez: as tentativas seguintes mandam o MESMO texto)
    if e.texto is None:
        composto = await _compor(db, e, v, u, volta, agora)
        if composto is None:
            _encerrar(db, e.id, agora, "descartado", erro="nenhuma usina do gatilho está no recorte desta pessoa")
            db.commit()
            return
        texto, prova, consulta = composto
        atraso = consulta - _utc(e.agendado_para)
        agora = volta.relogio()
        token = _renovar(db, e.id, token, agora, texto=texto, leitura=prova, composto_em=consulta,
                         evento_em=consulta, atrasado=atraso > FOLGA and not e.teste,
                         atraso_s=int(atraso.total_seconds()))
        if token is None:
            db.rollback()
            return
        db.commit()
        db.refresh(e)

    # 4. o canal tem para onde mandar?
    if forcado:
        sub, motivo = forcado, None
    else:
        sub, motivo = adapt.destino(db, u, v, agora)
    if sub is None:
        _encerrar(db, e.id, agora, "sem_canal", erro=motivo)
        db.commit()
        return
    if sub == "adiado":
        _encerrar(db, e.id, agora, "adiado", erro="fora da janela de 24 h do WhatsApp e sem modelo da Meta: sai "
                                                  "quando a pessoa falar com o bot, até o teto")
        db.commit()
        return

    # 5. a tentativa: `iniciada` gravada ANTES de mandar
    n = e.tentativas + 1
    agora = volta.relogio()
    token = _renovar(db, e.id, token, agora, tentativas=n)
    if token is None or not _tentativa(db, e.id, n, "iniciada", sub, agora):
        db.rollback()
        return
    db.commit()
    chave = f"central:{e.id}:{sub}"
    saida = await adapt.enviar(db, e, u, v, sub, chave)
    fim = volta.relogio()
    _tentativa(db, e.id, n, "desfecho", sub, fim, resultado=saida.resultado, erro=saida.erro, wamid=saida.ref,
               notificacao_id=saida.notificacao_id)
    p = v.parametros or {}
    if saida.resultado == "aceita":
        _encerrar(db, e.id, fim, "enviado", canal_final=sub, erro=None, proxima_tentativa_em=None,
                  notificacao_id=saida.notificacao_id, detalhe_pendente=sub == "whatsapp_modelo")
    elif saida.resultado == "incerta":
        _encerrar(db, e.id, fim, "incerto", canal_final=sub, erro=saida.erro)
    elif saida.resultado == "erro_transitorio":
        maximo = int(p.get("tentativas_max", 5)) + int(e.reenvios or 0)
        proxima = fim + timedelta(minutes=2 ** (n - 1))
        if n >= maximo:
            _encerrar(db, e.id, fim, "falhou", erro=f"esgotou as {maximo} tentativas; último erro: {saida.erro}")
        elif proxima > teto_em:
            _encerrar(db, e.id, fim, "falhou", erro=f"a próxima tentativa ({_hhmm(proxima)}) passaria do teto; "
                                                    f"último erro: {saida.erro}")
        else:
            _encerrar(db, e.id, fim, "a_tentar", proxima_tentativa_em=proxima, erro=saida.erro)
    else:                                                  # erro_permanente, barrada_trava
        _encerrar(db, e.id, fim, "falhou", erro=saida.erro)
    db.commit()


# ── 3. o que vem de fora: o status da Meta e a pessoa que falou com o bot ───


def status_da_meta(db: Session, wamid: str, status: str) -> bool:
    """A Meta disse entregue/lida/falhou de uma mensagem nossa: o envio da Central anda junto (só para frente)."""
    from app.models.notificacao import NotificacaoEnviada

    n = db.scalar(select(NotificacaoEnviada).where(NotificacaoEnviada.wamid == wamid,
                                                   NotificacaoEnviada.tipo == "central"))
    if n is None:
        return False
    e = db.scalar(select(CentralEnvio).where(CentralEnvio.notificacao_id == n.id))
    if e is None:
        return False
    agora = _agora()
    ordem = {"enviado": 1, "entregue_na_conversa": 2, "entregue": 2, "lido": 3}
    if status == "entregue" and ordem.get(e.estado, 0) == 1:
        e.estado, e.entregue_em = "entregue", agora
    elif status == "lida" and ordem.get(e.estado, 0) in (1, 2):
        e.estado, e.lido_em = ("lido" if e.estado != "entregue_na_conversa" else e.estado), agora
        e.entregue_em = e.entregue_em or agora
    elif status == "falhou" and e.estado == "enviado":
        e.estado, e.erro = "falhou", "a Meta aceitou e depois não entregou"
    else:
        return False
    e.atualizado_em = agora
    db.commit()
    return True


async def entregar_adiadas(db: Session, user: User) -> int:
    """A pessoa falou com o bot (a janela abriu): o que esperava por ela sai ANTES da resposta — o envio `adiado` e o
    texto inteiro de quem recebeu só o modelo da Meta —, se ainda dentro do teto e da trava de horário."""
    from app.services import trava_de_horario
    from app.services.central import canais as svc_canais

    if not user.telefone or svc_canais.habilitado(db, "whatsapp") is None:
        return 0
    agora = _agora()
    feitos = 0
    for e in db.scalars(select(CentralEnvio).where(
            CentralEnvio.destinatario_id == user.id, CentralEnvio.canal == "whatsapp",
            or_(CentralEnvio.estado == "adiado", CentralEnvio.detalhe_pendente.is_(True)))
            .order_by(CentralEnvio.agendado_para)).all():
        v = db.get(CentralVersao, e.versao_id)
        if agora > _utc(e.agendado_para) + _teto(v) or trava_de_horario.motivo(e.evento_em, agora):
            continue                                       # a volta o vence (`_vencer`)
        era_adiado = e.estado == "adiado"
        cond = (CentralEnvio.estado == "adiado") if era_adiado else CentralEnvio.detalhe_pendente.is_(True)
        pegou = db.execute(update(CentralEnvio).where(CentralEnvio.id == e.id, cond)
                           .values(estado="enviando" if era_adiado else e.estado, detalhe_pendente=False,
                                   rodando_ate=agora + TRAVA_ENVIO, tentativas=CentralEnvio.tentativas + 1)
                           .returning(CentralEnvio.tentativas).execution_options(synchronize_session=False)).first()
        if pegou is None:
            db.rollback()
            continue
        n = pegou[0]
        _tentativa(db, e.id, n, "iniciada", "conversa", agora)
        db.commit()
        db.refresh(e)
        saida = await svc_canais.ADAPTADORES["whatsapp"].enviar(db, e, user, v, "whatsapp_texto",
                                                                 f"central:{e.id}:conversa")
        agora = _agora()
        _tentativa(db, e.id, n, "desfecho", "conversa", agora, resultado=saida.resultado, erro=saida.erro,
                   wamid=saida.ref)
        if saida.resultado == "aceita":
            feitos += 1
            if era_adiado:
                _encerrar(db, e.id, agora, "entregue_na_conversa", canal_final="conversa", entregue_em=agora,
                          erro=None, notificacao_id=saida.notificacao_id)
        elif era_adiado:
            _encerrar(db, e.id, agora, "adiado", erro=saida.erro)
        db.commit()
    return feitos


# ── a volta ─────────────────────────────────────────────────────────────────


async def rodar_tique(db: Session, agora: datetime | None = None) -> dict:
    """Uma volta: o Telegram (os vínculos novos), materializar, processar. Sem as tabelas, cala com a frase."""
    global ULTIMA_VOLTA, SEM_TABELAS
    from app.services.central import canais as svc_canais

    real = agora is None
    agora = agora or _agora()
    try:
        try:
            await svc_canais.ler_vinculos(db, agora)
        except (OperationalError, ProgrammingError):
            raise
        except Exception:                                  # noqa: BLE001 — o Telegram fora não para os envios
            log.exception("central: ler os vínculos do Telegram falhou")
            db.rollback()
        m = materializar(db, agora)
        p = await processar(db, agora, Volta(agora, real=real))
    except (OperationalError, ProgrammingError) as e:
        db.rollback()
        if "gs_central" in str(e):
            SEM_TABELAS = "As tabelas da Central não existem neste banco (a migração não rodou)."
            log.error("central: %s", SEM_TABELAS)
            return {"sem_tabelas": True}
        raise
    SEM_TABELAS = None
    ULTIMA_VOLTA = agora
    return {**m, **p}


def rotulo(estado: str) -> str:
    return ESTADOS.get(estado, (estado, False))[0]
