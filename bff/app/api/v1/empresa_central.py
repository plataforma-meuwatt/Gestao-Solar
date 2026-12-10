"""oem-gs › Central de notificações (plano docs/planos/2026-12-10-central-de-notificacoes.md).

VER é de qualquer gerente da empresa; EDITAR (criar, mudar, ligar, desligar, arquivar, testar, reenviar, ligar o
Telegram de alguém) só de quem tem `central.editar`, concedida pelo administrador no adm-gs. O recorte sai da SESSÃO
(`empresas.empresa_exigida` e `no_escopo`): gatilho de outra empresa é 404 sem nome, e nenhuma rota aceita empresa de
quem chama. Toda frase que a tela mostra sai daqui.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import exige_permissao_empresa, gestor_empresa_atual
from app.models.central import CentralAuditoria, CentralEnvio, CentralGatilho, CentralTentativa, CentralVersao
from app.models.plant import PlantLink, UsinaAConfirmar
from app.models.user import User
from app.services import empresas
from app.services.central import auditoria, canais, config, modelo_texto, motor, permissoes, versoes

router = APIRouter(prefix="/api/empresa/central", tags=["empresa · central de notificações"])
EDITA = exige_permissao_empresa("central.editar")
NAO_ACHOU = "Gatilho não encontrado."
DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


# ── leitura ─────────────────────────────────────────────────────────────────


def _gatilho(db: Session, usuario: User, gid: int) -> CentralGatilho:
    g = db.scalar(empresas.no_escopo(select(CentralGatilho).where(CentralGatilho.id == gid),
                                     CentralGatilho.empresa_id, usuario))
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NAO_ACHOU)
    return g


def _quando(cfg: dict) -> str:
    dias = cfg.get("dias") or []
    d = "todo dia" if not dias or len(dias) == 7 else ", ".join(DIAS[x] for x in sorted(dias))
    return f"{d} às " + ", ".join(cfg.get("horarios") or []) + " (Brasília)"


#: O nome de cada campo na tela "antes → depois" (rótulo que a pessoa lê é dado da API).
ROTULO_DO_CAMPO = {"nome": "Nome", "ligado": "Situação", "tipo": "Tipo", "conteudo": "Conteúdo", "horarios": "Horários",
                   "dias": "Dias", "fuso": "Fuso", "escopo": "Usinas", "destinatarios": "Quem recebe", "estado": "Estado do envio",
                   "modelo_meta": "Modelo da Meta", "parametros": "Parâmetros"}


def _valor_em_texto(db: Session, campo: str, v) -> str:
    """Um valor da configuração como a pessoa lê (nomes, não ids). Inteiro: nada é cortado."""
    import json

    if v is None or v == [] or v == {}:
        return "—"
    if campo == "ligado":
        return "ligado" if v else "desligado"
    if campo == "estado":
        return motor.rotulo(str(v))
    if campo == "horarios":
        return ", ".join(v)
    if campo == "dias":
        return "todo dia" if len(v) == 7 else ", ".join(DIAS[x] for x in sorted(v))
    if campo == "escopo":
        nomes = lambda ids: ", ".join(p.nome for p in db.scalars(select(PlantLink).where(PlantLink.id.in_(ids))  # noqa: E731
                                                                  .order_by(PlantLink.nome)).all()) or "—"
        if v.get("todas"):
            return "todas" + (f", menos {nomes(v['menos'])}" if v.get("menos") else "")
        return nomes(v.get("usinas") or [])
    if campo == "destinatarios":
        cat = canais.todos(db)
        return "; ".join(f"{(db.get(User, d['user_id']).nome if db.get(User, d['user_id']) else d['user_id'])} ("
                         + ", ".join(cat[c].nome if c in cat else c for c in d.get("canais") or []) + ")" for d in v)
    if campo == "parametros":
        return " · ".join(f"{config.PARAMETROS[k][3] if k in config.PARAMETROS else k}: {x}" for k, x in v.items())
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False)


def mudancas(db: Session, diferencas: dict | None) -> list[dict]:
    """`{campo: [antes, depois]}` (o de `config.diferencas` e o da auditoria) → [{campo, antes, depois}] em texto, para
    a tela desenhar "antes → depois" (M3 da revisão de 10/12/2026)."""
    saida = []
    for campo, par in (diferencas or {}).items():
        a, d = (par[0], par[1]) if isinstance(par, list) and len(par) == 2 else (None, par)
        if campo.startswith("modelo."):
            bloco = campo.split(".", 1)[1]
            rotulo = "Texto: " + (modelo_texto.BLOCOS[bloco][1].rstrip(".") if bloco in modelo_texto.BLOCOS
                                  else "os ícones" if bloco == "icones" else bloco)
            base = "modelo"
        else:
            rotulo, base = ROTULO_DO_CAMPO.get(campo, campo.capitalize()), campo
        saida.append({"campo": rotulo, "antes": _valor_em_texto(db, base, a), "depois": _valor_em_texto(db, base, d)})
    return saida


def _versao_out(db: Session, v: CentralVersao, anterior: CentralVersao | None) -> dict:
    cfg = config.da_versao(v)
    return {"numero": v.numero, "criada_em": v.criada_em, "criada_por": v.criada_por_nome, "motivo": v.motivo,
            "config": cfg, "quando": _quando(cfg),
            "mudancas": mudancas(db, config.diferencas(config.da_versao(anterior), cfg)) if anterior else []}


def _gatilho_out(db: Session, g: CentralGatilho, contas: dict[int, User]) -> dict:
    v = versoes.versao_atual(db, g)
    cfg = config.da_versao(v) if v else None
    cat = canais.todos(db)
    return {
        "id": g.id, "versao": v.numero if v else None, "config": cfg, "quando": _quando(cfg) if cfg else None,
        "ligado": bool(cfg and cfg["ligado"]), "arquivado_em": g.arquivado_em, "proxima_em": g.proxima_em,
        "ultima_volta_em": g.ultima_volta_em, "ultimo_erro": g.ultimo_erro,
        "destinatarios_rotulo": [
            {"user_id": d["user_id"], "nome": contas[d["user_id"]].nome if d["user_id"] in contas else "—",
             "canais": [{"chave": c, "nome": cat[c].nome if c in cat else c,
                         "desligado": c not in cat or not cat[c].habilitado} for c in d["canais"]]}
            for d in (cfg or {}).get("destinatarios") or []],
    }


def _motor_out() -> dict:
    s = get_settings()
    return {"ligado": s.gs_motor_minutos > 0 and not s.gs_central_desligada, "ultima_volta": motor.ULTIMA_VOLTA,
            "iniciado_em": motor.INICIADO_EM, "agora": datetime.now(UTC), "sem_tabelas": motor.SEM_TABELAS}


@router.get("")
def estado(db: Session = Depends(get_db), usuario: User = Depends(gestor_empresa_atual)) -> dict:
    """Tudo o que a tela precisa: os gatilhos, os canais, as pessoas (com o Telegram de cada uma), as usinas, as
    pendentes de confirmação, o catálogo do modelo e dos parâmetros, e se esta conta edita."""
    empresa_id = empresas.empresa_exigida(usuario)
    contas = config.contas_validas(db, empresa_id)
    gatilhos = db.scalars(empresas.no_escopo(select(CentralGatilho), CentralGatilho.empresa_id, usuario)
                          .order_by(CentralGatilho.arquivado_em.is_not(None), CentralGatilho.id)).all()
    pendentes = db.scalar(select(func.count(UsinaAConfirmar.id)).where(UsinaAConfirmar.empresa_id == empresa_id,
                                                                       UsinaAConfirmar.decisao.is_(None))) or 0
    usinas = config.usinas_da_empresa(db, empresa_id)
    return {
        "pode_editar": permissoes.pode(db, usuario, empresa_id),
        "motor": _motor_out(),
        "gatilhos": [_gatilho_out(db, g, contas) for g in gatilhos],
        "canais": [{"chave": c.chave, "nome": c.nome, "habilitado": c.habilitado, "motivo": c.motivo,
                    "situacao": "Ligado" if c.habilitado else "Indisponível / desligado"}
                   for c in canais.todos(db).values()],
        "pessoas": [{"id": u.id, "nome": u.nome, "apelido": u.apelido, "telegram": _telegram_out(db, u)}
                    for u in contas.values()],
        "usinas": [{"id": p.id, "nome": p.nome, "monitorada": bool(p.mw_plant_slug)} for p in usinas],
        "usinas_a_confirmar": pendentes,
        # lido da fila a cada abertura (nada guardado): esvaziou, diz 0
        "usinas_a_confirmar_aviso": (f"{pendentes} usina(s) aguardam confirmação e não entram na mensagem."
                                     if pendentes else "0 usinas aguardam confirmação: todas as usinas ativas do GS "
                                                       "entram na mensagem."),
        "usinas_a_confirmar_link": "/minha-empresa/usinas",
        "modelo_blocos": [{"bloco": b, "chaves": sorted(k), "descricao": d} for b, (k, d) in modelo_texto.BLOCOS.items()],
        "modelo_padrao": modelo_texto.PADRAO,
        "parametros": [{"chave": k, "padrao": p, "minimo": mi, "maximo": ma, "rotulo": r}
                       for k, (p, mi, ma, r) in config.PARAMETROS.items()],
        "rascunho": config.rascunho(),
        "dias": DIAS,
    }


def _telegram_out(db: Session, u: User) -> dict:
    t = canais.telegram_de(db, u.id)
    ligado = bool(t and t.chat_id)
    return {"ligado": ligado, "nome": t.nome_no_telegram if ligado else None,
            "desde": t.vinculado_em if ligado else None,
            "rotulo": f"Telegram ligado ({t.nome_no_telegram})" if ligado else "Telegram não ligado",
            "link_aguardando": bool(t and t.codigo_hash and t.codigo_expira_em
                                    and motor._utc(t.codigo_expira_em) > datetime.now(UTC))}


@router.get("/gatilhos/{gid}/versoes")
def listar_versoes(gid: int, db: Session = Depends(get_db),
                   usuario: User = Depends(gestor_empresa_atual)) -> list[dict]:
    vs = versoes.versoes(db, _gatilho(db, usuario, gid))                  # da mais nova para a mais velha
    return [_versao_out(db, v, vs[i + 1] if i + 1 < len(vs) else None) for i, v in enumerate(vs)]


@router.get("/gatilhos/{gid}/envios")
def listar_envios(gid: int, dias: int = 7, db: Session = Depends(get_db),
                  usuario: User = Depends(gestor_empresa_atual)) -> list[dict]:
    """O histórico: cada envio com o estado em palavras, o atraso, o erro e cada tentativa."""
    g = _gatilho(db, usuario, gid)
    desde = datetime.now(UTC) - timedelta(days=max(1, min(dias, 60)))
    es = db.scalars(select(CentralEnvio).where(CentralEnvio.gatilho_id == g.id, CentralEnvio.agendado_para >= desde)
                    .order_by(CentralEnvio.agendado_para.desc(), CentralEnvio.id).limit(500)).all()
    ids = [e.id for e in es]
    tents: dict[int, list] = {}
    for t in db.scalars(select(CentralTentativa).where(CentralTentativa.envio_id.in_(ids))
                        .order_by(CentralTentativa.envio_id, CentralTentativa.n, CentralTentativa.id)).all() if ids else []:
        tents.setdefault(t.envio_id, []).append({
            "n": t.n, "fase": t.fase, "canal": canais.ROTULO.get(t.canal, t.canal), "em": t.em,
            "resultado": t.resultado, "erro": t.erro})
    nomes = {u.id: u.nome for u in db.scalars(select(User).where(User.id.in_({e.destinatario_id for e in es}))).all()}
    cat = canais.todos(db)
    return [{
        "id": e.id, "agendado_para": e.agendado_para, "destinatario": nomes.get(e.destinatario_id, "—"),
        "canal": cat[e.canal].nome if e.canal in cat else e.canal, "estado": e.estado,
        "estado_rotulo": motor.rotulo(e.estado), "final": motor.ESTADOS.get(e.estado, ("", False))[1],
        "atrasado": e.atrasado, "atraso_min": (e.atraso_s or 0) // 60 if e.atrasado else None,
        "teste": e.teste, "tentativas": e.tentativas, "erro": e.erro,
        "como_saiu": canais.ROTULO.get(e.canal_final or "", None), "texto": e.texto, "leitura": e.leitura,
        "entregue_em": e.entregue_em, "lido_em": e.lido_em,
        "pode_reenviar": e.estado in ("falhou", "sem_canal", "incerto") and not e.teste,
        "tentativas_detalhe": tents.get(e.id, []),
    } for e in es]


@router.get("/auditoria")
def ver_auditoria(db: Session = Depends(get_db), usuario: User = Depends(gestor_empresa_atual)) -> dict:
    empresa_id = empresas.empresa_exigida(usuario)
    linhas = db.scalars(select(CentralAuditoria).where(CentralAuditoria.empresa_id == empresa_id)
                        .order_by(CentralAuditoria.id.desc()).limit(300)).all()
    return {"integridade": auditoria.conferir(db, empresa_id), "linhas": [{
        "id": a.id, "em": a.em, "acao": a.acao, "acao_rotulo": auditoria.ACOES.get(a.acao, a.acao),
        "por": a.por_nome, "gatilho_id": a.gatilho_id, "motivo": a.motivo, "diferencas": a.diferencas,
        "mudancas": mudancas(db, a.diferencas if isinstance(a.diferencas, dict) else None)}
        for a in linhas]}


# ── edição (central.editar) ─────────────────────────────────────────────────


class SalvarIn(BaseModel):
    config: dict[str, Any]
    motivo: str = Field(max_length=1000)
    #: o número da versão que a pessoa editou (409 se outra pessoa salvou no meio)
    base: int | None = None


class MotivoIn(BaseModel):
    motivo: str = Field(max_length=1000)


class TestarIn(BaseModel):
    user_id: int
    motivo: str = Field(max_length=1000)
    #: o canal do teste; sem ele, o primeiro canal ligado da pessoa no gatilho
    canal: str | None = None


def _erro(e: Exception):
    if isinstance(e, config.ConfigInvalida):
        raise HTTPException(422, str(e)) from None
    if isinstance(e, versoes.Conflito):
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    raise e


@router.post("/gatilhos")
def criar(body: SalvarIn, request: Request, db: Session = Depends(get_db), usuario: User = Depends(EDITA)) -> dict:
    """Nasce DESLIGADO, qualquer que seja o pedido."""
    try:
        g = versoes.criar(db, empresas.empresa_exigida(usuario), usuario, body.config, body.motivo, request)
    except (config.ConfigInvalida, versoes.Conflito) as e:
        _erro(e)
    return _gatilho_out(db, g, config.contas_validas(db, g.empresa_id))


@router.put("/gatilhos/{gid}")
def salvar(gid: int, body: SalvarIn, request: Request, db: Session = Depends(get_db),
           usuario: User = Depends(EDITA)) -> dict:
    g = _gatilho(db, usuario, gid)
    try:
        versoes.nova_versao(db, g, usuario, body.config, body.motivo, body.base, request)
    except (config.ConfigInvalida, versoes.Conflito) as e:
        _erro(e)
    return _gatilho_out(db, g, config.contas_validas(db, g.empresa_id))


@router.post("/gatilhos/{gid}/arquivar")
def arquivar(gid: int, body: MotivoIn, request: Request, db: Session = Depends(get_db),
             usuario: User = Depends(EDITA)) -> dict:
    g = _gatilho(db, usuario, gid)
    try:
        versoes.arquivar(db, g, usuario, body.motivo, request)
    except (config.ConfigInvalida, versoes.Conflito) as e:
        _erro(e)
    return {"ok": True}


@router.post("/gatilhos/{gid}/previa")
async def previa(gid: int, body: TestarIn, request: Request, db: Session = Depends(get_db),
                 usuario: User = Depends(EDITA)) -> dict:
    """O texto que ESTA pessoa receberia agora, lido do meuWatt agora. Nada é mandado."""
    from app.services.central import status_usinas

    g = _gatilho(db, usuario, gid)
    v = versoes.versao_atual(db, g)
    alvo = config.contas_validas(db, g.empresa_id).get(body.user_id)
    if alvo is None or v is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Escolha uma conta ativa desta empresa.")
    try:
        versoes._motivo(body.motivo)
    except config.ConfigInvalida as e:
        _erro(e)
    agora = datetime.now(UTC)
    e = CentralEnvio(gatilho_id=g.id, versao_id=v.id, empresa_id=g.empresa_id, agendado_para=agora,
                     destinatario_id=alvo.id, canal="previa", teste=True)
    composto = await motor._compor(db, e, v, alvo, motor.Volta(agora), agora)
    auditoria.registrar(db, empresa_id=g.empresa_id, acao="previa", por=usuario, gatilho_id=g.id, alvo_id=alvo.id,
                        motivo=body.motivo, request=request)
    db.commit()
    if composto is None:
        return {"texto": None, "aviso": "Nenhuma usina do gatilho está no recorte desta pessoa: ela não receberia nada."}
    texto, prova, _ = composto
    return {"texto": texto, "leitura": prova, "fonte": status_usinas.FONTE}


@router.post("/gatilhos/{gid}/testar")
async def testar(gid: int, body: TestarIn, request: Request, db: Session = Depends(get_db),
                 usuario: User = Depends(EDITA)) -> dict:
    """Manda AGORA a uma pessoa, pelo canal escolhido, marcado como teste (não conta como o horário)."""
    g = _gatilho(db, usuario, gid)
    v = versoes.versao_atual(db, g)
    alvo = config.contas_validas(db, g.empresa_id).get(body.user_id)
    if alvo is None or v is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Escolha uma conta ativa desta empresa.")
    try:
        versoes._motivo(body.motivo)
    except config.ConfigInvalida as e:
        _erro(e)
    cat = canais.todos(db)
    canal = body.canal or next((c for c in cat if cat[c].habilitado), None)
    if canal not in cat or not cat[canal].habilitado:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"O canal {cat[canal].nome if canal in cat else canal} está desligado.")
    agora = datetime.now(UTC).replace(microsecond=0)
    e = CentralEnvio(gatilho_id=g.id, versao_id=v.id, empresa_id=g.empresa_id, agendado_para=agora,
                     destinatario_id=alvo.id, canal=canal, teste=True, estado="agendado", atualizado_em=agora)
    if not motor._inserir(db, e):
        raise HTTPException(status.HTTP_409_CONFLICT, "Um teste para esta pessoa já saiu neste segundo.")
    auditoria.registrar(db, empresa_id=g.empresa_id, acao="testou", por=usuario, gatilho_id=g.id, alvo_id=alvo.id,
                        motivo=body.motivo, request=request)
    db.commit()
    await motor.processar(db, agora, ids=[e.id])
    db.refresh(e)
    return {"envio_id": e.id, "estado": e.estado, "estado_rotulo": motor.rotulo(e.estado), "erro": e.erro,
            "texto": e.texto}


@router.post("/envios/{eid}/reenviar")
async def reenviar(eid: int, body: MotivoIn, request: Request, db: Session = Depends(get_db),
                   usuario: User = Depends(EDITA)) -> dict:
    """O que falhou, ficou sem canal ou incerto volta a tentar AGORA (uma tentativa a mais), dentro do teto.
    O incerto pode ter saído: quem reenvia aceita o risco de a pessoa receber duas vezes (o motivo fica registrado)."""
    e = db.scalar(empresas.no_escopo(select(CentralEnvio).where(CentralEnvio.id == eid), CentralEnvio.empresa_id,
                                     usuario))
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Envio não encontrado.")
    try:
        versoes._motivo(body.motivo)
    except config.ConfigInvalida as x:
        _erro(x)
    if e.estado not in ("falhou", "sem_canal", "incerto") or e.teste:
        raise HTTPException(status.HTTP_409_CONFLICT, "Só se reenvia o que falhou, ficou sem canal ou incerto.")
    v = db.get(CentralVersao, e.versao_id)
    agora = datetime.now(UTC)
    if agora > motor._utc(e.agendado_para) + motor._teto(v):
        raise HTTPException(status.HTTP_409_CONFLICT, "Passou do teto de atraso deste horário: o status de agora "
                                                      "seria outro. Use o Testar para mandar o de agora.")
    antes = e.estado
    # B5 da revisão: a condição vai no UPDATE; dois cliques ao mesmo tempo dão um reenvio e um 409
    pegou = db.execute(update(CentralEnvio).where(CentralEnvio.id == e.id,
                                                  CentralEnvio.estado.in_(("falhou", "sem_canal", "incerto")))
                       .values(estado="a_tentar", reenvios=func.coalesce(CentralEnvio.reenvios, 0) + 1,
                               proxima_tentativa_em=None, rodando_ate=None, atualizado_em=agora)
                       .returning(CentralEnvio.id).execution_options(synchronize_session=False)).first()
    if pegou is None:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Este envio já foi reenviado por outra pessoa agora mesmo.")
    auditoria.registrar(db, empresa_id=e.empresa_id, acao="reenviou", por=usuario, gatilho_id=e.gatilho_id,
                        alvo_id=e.destinatario_id, motivo=body.motivo, diferencas={"estado": [antes, "a_tentar"]},
                        request=request)
    db.commit()
    await motor.processar(db, agora, ids=[e.id])
    db.refresh(e)
    return {"estado": e.estado, "estado_rotulo": motor.rotulo(e.estado), "erro": e.erro}


# ── o Telegram de cada pessoa ───────────────────────────────────────────────


@router.post("/telegram/{uid}/link")
async def link_do_telegram(uid: int, request: Request, db: Session = Depends(get_db),
                           usuario: User = Depends(gestor_empresa_atual)) -> dict:
    """O link de uso único (30 min) que liga o Telegram da pessoa. A própria pessoa gera o dela; o de outra, só quem
    edita a Central. O link vai à tela de quem pediu, que o passa à pessoa; ele não liga nada até ela abrir."""
    empresa_id = empresas.empresa_exigida(usuario)
    alvo = config.contas_validas(db, empresa_id).get(uid)
    if alvo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conta não encontrada nesta empresa.")
    if alvo.id != usuario.id and not permissoes.pode(db, usuario, empresa_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Só quem edita a Central gera o link de outra pessoa.")
    try:
        link, vale_ate = await canais.gerar_link(db, alvo, usuario)
    except RuntimeError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    auditoria.registrar(db, empresa_id=empresa_id, acao="gerou_link_telegram", por=usuario, alvo_id=alvo.id,
                        motivo="link de uso único para ligar o Telegram", request=request)
    db.commit()
    return {"link": link, "vale_ate": vale_ate}


@router.delete("/telegram/{uid}")
def desligar_telegram(uid: int, request: Request, db: Session = Depends(get_db),
                      usuario: User = Depends(gestor_empresa_atual)) -> dict:
    empresa_id = empresas.empresa_exigida(usuario)
    alvo = config.contas_validas(db, empresa_id).get(uid)
    if alvo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conta não encontrada nesta empresa.")
    if alvo.id != usuario.id and not permissoes.pode(db, usuario, empresa_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Só quem edita a Central desliga o Telegram de outra pessoa.")
    if canais.desligar_telegram(db, alvo):
        auditoria.registrar(db, empresa_id=empresa_id, acao="desligou_telegram", por=usuario, alvo_id=alvo.id,
                            motivo="Telegram desligado pela tela", request=request)
    db.commit()
    return {"ok": True}
