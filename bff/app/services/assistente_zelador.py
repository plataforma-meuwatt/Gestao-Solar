"""O ZELADOR AUTÔNOMO pelo WhatsApp: as fotos da roçagem e do veneno salvas sem burocracia, num tom de gente.

Pedidos do Renan: "quando eles mandarem foto roçando a usina, que o bot NÃO negue, não faça perguntas … POUCA
interação … ISSO SÓ FUNCIONA para zelador autônomo" (07/12/2026); "Pede: Roçada ou veneno. Roçada: Antes, depois ou
durante" e "Acabei usina, aí o bot entende se foi veneno ou roçagem ou ambos e finaliza a OS" (08/12); e, no mesmo dia:
"se o cara enviar uma foto agora, outra depois, vai salvando, aí de vez em quando você pede: essa foto é de antes ainda
ou mudou? … uma IA analisando horários, forma do cara responder … o bot imite mais um humano … trate cada um dos
zeladores conforme seu perfil".

Quem DECIDE é o código: o serviço (roçada | veneno) e o momento (antes | durante | depois) de cada foto, salvar ou
perguntar, quando conferir, quando fechar. O contexto vem do meuPlano (as OS abertas pelo fluxo, com a última foto e o
último momento, no `/rocagem/zelador/eu`) e do que o zelador disse por último. A IA só faz duas coisas:
- ENTENDER o texto livre dele com a conversa aberta (`_entender`, uma ferramenta obrigatória): o serviço, o momento,
  se acabou, ou outro assunto (que segue para o bot de sempre);
- FALAR (`_falar`): escreve a resposta a partir dos FATOS que o código montou, no jeito dele (as últimas mensagens dele
  do Log do bot, com a hora). Ela não acrescenta fato; sem ela (lenta, fora do ar), vai a frase fixa — a foto já foi
  salva antes.

O zelador é técnico da O&M com UMA usina concedida (Jaime/Pirapozinho, David/Ouro Fino, Marcos/Tietê). Se o meuPlano
disser que a pessoa não é zelador daquela usina (403/404), a foto segue o caminho de sempre.
"""

import asyncio
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from app.clients import whatsapp
from app.models.plant import PlantLink
from app.models.user import Perfil, UserPlantAccess
from app.services import assistente_fotos as fotos

log = logging.getLogger(__name__)

BRT = ZoneInfo("America/Sao_Paulo")
SERVICOS = {"rocada": "Roçada", "veneno": "Veneno"}
MOMENTOS = {"antes": "Antes", "durante": "Durante", "depois": "Depois"}
_NOME = {"rocada": "roçada", "veneno": "veneno"}
PREFIXO = "zl:"
#: ponytail: os prazos do primeiro dia, a ajustar com o uso: conferir o momento depois de 45 min no mesmo; o contexto
#: (o serviço e o momento da última foto) vale 6 h; a pergunta em aberto, 30 min (o tempo das fotos guardadas).
CONFERIR_APOS = timedelta(minutes=45)
CONTEXTO_VALE = timedelta(hours=6)
PERGUNTA_VALE = timedelta(minutes=30)
TETO_IA_S = 15
_DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

#: Em memória (o deploy esquece; o contexto que importa mora no meuPlano): a pergunta em aberto, o que o zelador disse
#: por último e desde quando o momento de agora não é conferido.
_PERGUNTA: dict[str, dict] = {}
_DITO: dict[str, dict] = {}
_CONFERIDO: dict[str, datetime] = {}

VENCIDA = "Essas fotos já foram salvas ou passaram de 30 minutos. Se faltou alguma, mande de novo."
NAO_RECONHECIDO = "⚠️ O meuPlano não reconheceu você como zelador desta usina. Nada foi salvo: fale com a Splendor."
FALHOU = "⚠️ Não consegui salvar agora. Mande a foto de novo daqui a pouco."
#: A pergunta "você ainda está na usina?" do meuGuarda (a central de automação de lá, 08/12/2026): telefone → (execução, quando).
_MG_PERGUNTA: dict[str, tuple[str, datetime]] = {}
_SIM = re.compile(r"^(sim|s|to|tô|estou|sim estou|to aqui|tô aqui|estou aqui|ainda estou|ainda to|ainda tô)\b")
_NAO = re.compile(r"^(nao|não|n|ja sai|já saí|ja saí|sai|saí|nao estou|não estou)\b")
_ACABEI = re.compile(r"\b(acabei|acabamos|terminei|terminamos|finalizei|finalizamos|conclui|concluimos|encerrei)\b")


def _agora() -> datetime:
    return datetime.now(BRT)


def _sem_acento(texto: str | None) -> str:
    return unicodedata.normalize("NFKD", (texto or "").lower()).encode("ascii", "ignore").decode()


def _ler(texto: str | None) -> tuple[str | None, str | None]:
    """O serviço e o momento ditos com todas as letras ("antes da roçada", "veneno")."""
    t = _sem_acento(texto)
    servico = "veneno" if "venen" in t else "rocada" if re.search(r"\broc[ae]", t) else None
    return servico, next((m for m in MOMENTOS if re.search(rf"\b{m}\b", t)), None)


def _quando(iso: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=BRT)
    except (TypeError, ValueError):
        return None


def usina_do_zelador(db, user) -> int | None:
    """A usina do meuPlano do zelador: técnico com UMA usina concedida, ligada ao meuPlano e com o bot do meuPlano."""
    return (_usina(db, user) or (None, None))[0]


def _usina(db, user) -> tuple[int, str] | None:
    if user.perfil is not Perfil.TECNICO or "bot_meuplano" not in user.bot_ativo:
        return None
    linhas = db.execute(select(PlantLink.mp_usina_id, PlantLink.nome)
                        .join(UserPlantAccess, UserPlantAccess.plant_link_id == PlantLink.id)
                        .where(UserPlantAccess.user_id == user.id, PlantLink.ativo)).all()
    return (linhas[0][0], linhas[0][1]) if len(linhas) == 1 and linhas[0][0] else None


def _mp(db, user):
    from app.services.vinculos import SemConexao, cliente_meuplano
    try:
        mp = cliente_meuplano(db, user.id, so_proprio=True)
    except SemConexao:
        return None
    db.commit()                                           # solta a conexão enquanto o meuPlano responde
    return mp


async def _contexto(mp, telefone: str, usina: int) -> dict:
    """O serviço e o momento de agora: a última foto das OS abertas (meuPlano) ou o que ele disse depois dela."""
    ctx: dict = {"servico": None, "momento": None, "em": None}
    try:
        eu = await mp.zelador_eu()
    except Exception:                                     # noqa: BLE001 (sem o contexto de lá, pergunta)
        log.info("zelador: o /eu não respondeu")
        eu = {}
    for u in eu.get("usinas") or []:
        if u.get("id") != usina:
            continue
        for a in u.get("abertas") or []:
            em = _quando(a.get("ultima_foto_em")) or _quando(a.get("aberta_em"))
            if em and (ctx["em"] is None or em > ctx["em"]):
                ctx = {"servico": a.get("servico"), "momento": a.get("ultimo_momento"), "em": em}
    if (d := _DITO.get(telefone)) and (ctx["em"] is None or d["em"] >= ctx["em"]):
        mesmo = d["servico"] in (None, ctx["servico"])
        ctx = {"servico": d["servico"] or ctx["servico"],
               "momento": d["momento"] or (ctx["momento"] if mesmo else None), "em": d["em"]}
    if ctx["em"] is not None and _agora() - ctx["em"] > CONTEXTO_VALE:
        ctx["momento"] = None                             # outro turno: o "antes" de ontem não vale hoje
    if ctx["servico"] != "rocada":
        ctx["momento"] = None
    return ctx


def _botoes(o_que: str, momento: str | None = None) -> list[dict]:
    if o_que == "servico":
        return [{"id": PREFIXO + k, "titulo": v} for k, v in SERVICOS.items()]
    return [{"id": PREFIXO + k, "titulo": ("Ainda antes" if k == "antes" == momento else v)}
            for k, v in MOMENTOS.items()]


def _perguntar(telefone: str, o_que: str, servico: str | None = None) -> None:
    _PERGUNTA[telefone] = {"o_que": o_que, "servico": servico, "em": _agora()}


# --------------------------------------------------------------------------- o meuGuarda (alarmes da usina)
async def _entrada_mg(db, user, acao: str, motivo: str | None = None, resposta: str | None = None, ref: str | None = None) -> str | None:
    """A regra "Entrada na usina" do meuGuarda, com a sessão do próprio zelador: a foto da roçagem desliga os alarmes da
    usina ("entrou"), o «acabei» ativa ("saiu"). Devolve o texto de lá só quando há o que dizer (a entrada começou agora, ou
    terminou); falha não atrapalha a foto (vai ao log)."""
    from app.services import assistente_meuguarda as mgs
    if not mgs.disponivel(user):
        return None
    db.commit()                                           # solta a conexão enquanto o meuGuarda responde
    try:
        r = await mgs.cliente(user).entrada(acao, motivo, resposta, ref)
    except httpx.HTTPStatusError as e:
        log.info("zelador: meuGuarda %s deu %s", acao, e.response.status_code)
        return None
    except httpx.HTTPError as e:                          # fora do ar: os alarmes ficam como estão (ligados), a foto segue
        log.warning("zelador: meuGuarda %s: %s", acao, type(e).__name__)
        return None
    if acao == "entrou" and not r.get("nova"):
        return None
    if acao == "saiu" and str(r.get("texto", "")).startswith("Não há entrada"):
        return None
    return r.get("texto")


async def pergunta_mg(user, ref: str, texto: str, opcoes: list[tuple[str, str]] | None = None) -> bool:
    """O meuGuarda pergunta (a central de automação de lá): "chegando, desligar os alarmes?", "ainda está na usina?", "ativar?".
    Os botões e a referência vêm de lá; o toque (ou "sim"/"não" escrito) volta com a referência."""
    if not user.telefone:
        return False
    opcoes = opcoes or [("sim", "Sim, estou"), ("nao", "Não, já saí")]
    ok = await enviar(user.telefone, texto, [{"id": f"{PREFIXO}mg:{v}:{ref}", "titulo": t} for v, t in opcoes])
    if ok:
        _MG_PERGUNTA[user.telefone] = (str(ref), _agora())
    return ok


# --------------------------------------------------------------------------- as fotos
async def ao_receber(db, user, telefone: str) -> tuple[str, list[dict] | None] | None:
    """Na última foto do álbum: salva com o contexto de agora (e às vezes confere se mudou) ou pergunta o que falta.
    None = o caminho de sempre."""
    if (u := _usina(db, user)) is None or not (lista := fotos.recebidas(telefone)) or (mp := _mp(db, user)) is None:
        return None
    usina, nome = u
    legenda = " ".join(f["legenda"] for f in lista if f["legenda"])
    servico, momento = _ler(legenda)
    if legenda and not (servico and (momento or servico == "veneno")):
        e = await _entender(db, user, legenda, nome, None)
        servico, momento = servico or e.get("servico"), momento or e.get("momento")
    ctx = await _contexto(mp, telefone, usina)
    if servico or momento:
        _DITO[telefone] = {"servico": servico, "momento": momento, "em": _agora()}
        _CONFERIDO[telefone] = _agora()                   # ele acabou de dizer: não precisa conferir
    servico = servico or ctx["servico"] or ("rocada" if momento else None)
    momento = None if servico == "veneno" else momento or (ctx["momento"] if servico == ctx["servico"] else None)
    if servico is None:
        _perguntar(telefone, "servico")
        return await _falar(db, user, nome, [f"chegaram {fotos.quantos(lista)}, ainda não salvas"],
                            "é roçada ou veneno?", "📷 Roçada ou veneno?"), _botoes("servico")
    if servico == "rocada" and momento is None:
        _perguntar(telefone, "momento", servico)
        return await _falar(db, user, nome, [f"chegaram {fotos.quantos(lista)} da roçada, ainda não salvas"],
                            "é de antes, durante ou depois da roçada?", "📷 Antes, durante ou depois?"), _botoes("momento")
    feito = await _salvar(mp, usina, telefone, servico, momento)
    if feito is None:
        return None
    fatos = [feito["fato"]]
    pergunta = padrao = None
    desde = _CONFERIDO.setdefault(telefone, _agora())
    if feito["salvas"] and momento in ("antes", "durante") and _agora() - desde >= CONFERIR_APOS:
        _CONFERIDO[telefone] = _agora()
        _perguntar(telefone, "mudou", servico)
        pergunta = f"as fotos continuam sendo de {momento} da roçada ou já mudou?"
        padrao = f"Ainda é {momento} ou já mudou?"
    texto = await _falar(db, user, nome, fatos, pergunta, feito["frase"] + (f" {padrao}" if padrao else ""))
    if feito["salvas"] and (mg := await _entrada_mg(db, user, "entrou", f"{_NOME[servico]}{f', {momento}' if momento else ''} (fotos pelo WhatsApp)")):
        texto = f"{texto}\n{mg}"
    return texto, (_botoes("momento", momento) if pergunta else None)


async def _salvar(mp, usina: int, telefone: str, servico: str, momento: str | None) -> dict | None:
    """Sobe as fotos guardadas. None = o meuPlano não o reconhece como zelador (antes de salvar qualquer uma)."""
    lista = fotos.recebidas(telefone)
    salvas = falhas = 0
    for i, f in enumerate(lista, 1):
        try:
            conteudo, tipo = await whatsapp.baixar_midia(f["id"])
            tipo = tipo or ("video/mp4" if f.get("video") else "image/jpeg")
            await mp.foto_do_zelador(usina, f"zelador-{i}.{tipo.split('/')[-1].split(';')[0]}", conteudo, tipo,
                                     f["legenda"], servico, momento)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (403, 404) and not salvas:
                return None
            log.warning("zelador: o meuPlano deu %s", e.response.status_code)
            falhas += 1
            continue
        except (whatsapp.GatewayIndisponivel, httpx.HTTPError) as e:
            log.warning("zelador: %s", type(e).__name__)
            falhas += 1
            continue
        salvas += 1
        fotos._tirar(telefone, f["id"])
    como = _NOME[servico] + (f", {momento}" if momento else "")
    if not salvas:
        return {"salvas": 0, "frase": FALHOU, "fato": f"NENHUMA foto foi salva ({falhas} falharam): ele deve mandar de novo"}
    frase = ("📷 Foto salva." if salvas == 1 else f"📷 {salvas} fotos salvas.") + (
        f" {falhas} não salvou: mande de novo." if falhas else "")
    fato = f"{salvas} foto(s) salva(s) como {como}" + (f"; {falhas} NÃO salvaram, ele deve mandar de novo" if falhas else "")
    return {"salvas": salvas, "frase": frase, "fato": fato}


# --------------------------------------------------------------------------- as respostas dele
async def responder(db, user, telefone: str, evento: dict, texto: str | None) -> tuple[str, list[dict] | None] | None:
    """O botão, a palavra exata ou o texto livre do zelador com a conversa da roçagem aberta. None = não é dela."""
    botao = str(evento.get("botao") or "")
    pend = _PERGUNTA.get(telefone)
    if pend is not None and _agora() - pend["em"] >= PERGUNTA_VALE:
        _PERGUNTA.pop(telefone, None)
        pend = None
    if botao.startswith(PREFIXO + "mg:") or (telefone in _MG_PERGUNTA and not botao and evento.get("tipo") == "text"):
        r = await _responde_mg(db, user, telefone, botao, texto)
        if r is not None:
            return r, None
    if not botao.startswith(PREFIXO) and evento.get("tipo") not in ("text", "audio", "voice"):
        return None
    if (u := _usina(db, user)) is None:
        return (VENCIDA, None) if botao.startswith(PREFIXO) else None
    usina, nome = u
    t = _sem_acento(texto)
    if botao.startswith(PREFIXO):
        if pend is None:
            return VENCIDA, None
        valor = botao[len(PREFIXO):]
        e = {"servico": valor if valor in SERVICOS else None, "momento": valor if valor in MOMENTOS else None}
    elif _ACABEI.search(t) and len(t.split()) <= 8:
        both = "venen" in t and re.search(r"\broc[ae]", t)
        e = {"acabou": True, "acabou_servico": None if both else _ler(t)[0]}
    else:
        servico, momento = _ler(t)
        recente = (d := _DITO.get(telefone)) is not None and _agora() - d["em"] < CONTEXTO_VALE
        if pend is not None and len(t.split()) <= 4 and (servico or momento):
            e = {"servico": servico, "momento": momento}
        elif (pend is not None or recente) and 0 < len(t.split()) <= 20:
            e = await _entender(db, user, texto or "", nome, pend)
            if e.get("outro_assunto") or not (e.get("acabou") or e.get("servico") or e.get("momento")):
                return None
        else:
            return None
    if (mp := _mp(db, user)) is None:
        return None
    if e.get("acabou"):
        return await _acabar(db, user, mp, usina, nome, telefone, e.get("acabou_servico")), None
    ctx = await _contexto(mp, telefone, usina)
    servico = e.get("servico") or (pend or {}).get("servico") or ctx["servico"] or ("rocada" if e.get("momento") else None)
    momento = None if servico == "veneno" else e.get("momento") or (ctx["momento"] if servico == ctx["servico"] else None)
    _DITO[telefone] = {"servico": servico, "momento": momento, "em": _agora()}
    _CONFERIDO[telefone] = _agora()
    _PERGUNTA.pop(telefone, None)
    if not fotos.recebidas(telefone):                     # sem foto esperando: vale para as próximas
        como = _NOME.get(servico or "", "") + (f", {momento}" if momento else "")
        return await _falar(db, user, nome, [f"anotado: as próximas fotos vão como {como}"], None,
                            f"Beleza, as próximas vão como {como}."), None
    if servico is None:
        _perguntar(telefone, "servico")
        return await _falar(db, user, nome, ["as fotos ainda não foram salvas"], "é roçada ou veneno?",
                            "📷 Roçada ou veneno?"), _botoes("servico")
    if servico == "rocada" and momento is None:
        _perguntar(telefone, "momento", servico)
        return await _falar(db, user, nome, ["as fotos da roçada ainda não foram salvas"],
                            "é de antes, durante ou depois da roçada?", "📷 Antes, durante ou depois?"), _botoes("momento")
    feito = await _salvar(mp, usina, telefone, servico, momento)
    if feito is None:
        return NAO_RECONHECIDO, None
    texto = await _falar(db, user, nome, [feito["fato"]], None, feito["frase"])
    if feito["salvas"] and (mg := await _entrada_mg(db, user, "entrou", f"{_NOME[servico]}{f', {momento}' if momento else ''} (fotos pelo WhatsApp)")):
        texto = f"{texto}\n{mg}"
    return texto, None


async def _responde_mg(db, user, telefone: str, botao: str, texto: str | None) -> str | None:
    """Sim/Não do "ainda está na usina?" do meuGuarda: o botão, ou "sim"/"não" escrito dentro de 30 min da pergunta."""
    perg = _MG_PERGUNTA.get(telefone)
    ref = perg[0] if perg else None
    if botao.startswith(PREFIXO + "mg:"):
        partes = botao.split(":")
        resposta, ref = partes[2], (partes[3] if len(partes) > 3 else ref)
    else:
        if perg is None or _agora() - perg[1] > PERGUNTA_VALE:
            _MG_PERGUNTA.pop(telefone, None)
            return None
        t = _sem_acento(texto).strip(" .!")
        resposta = "sim" if _SIM.match(t) else "nao" if _NAO.match(t) else None
        if resposta is None:
            return None
    _MG_PERGUNTA.pop(telefone, None)
    return await _entrada_mg(db, user, "resposta", resposta=resposta, ref=ref) or "Anotado."


async def _acabar(db, user, mp, usina: int, nome: str, telefone: str, servico: str | None) -> str:
    _DITO.pop(telefone, None)
    _CONFERIDO.pop(telefone, None)
    _PERGUNTA.pop(telefone, None)
    try:
        fechadas = (await mp.finalizar_do_zelador(usina, servico)).get("fechadas") or []
    except httpx.HTTPError as e:
        log.warning("zelador: finalizar: %s", type(e).__name__)
        return "⚠️ Não consegui finalizar agora. Mande «acabei» de novo daqui a pouco."
    if not fechadas:
        qual = f" de {_NOME[servico]}" if servico else ""
        mg = await _entrada_mg(db, user, "saiu")
        if mg:                                            # a OS já estava fechada, mas os alarmes ainda não: ativa
            return mg
        return await _falar(db, user, nome, [f"não há serviço{qual} aberto dele nesta usina; nada foi fechado"], None,
                            f"Não há serviço{qual} aberto seu nesta usina. Quando começar, é só mandar as fotos.")
    feitos = " e ".join(dict.fromkeys(_NOME.get(f.get("servico"), "roçada") for f in fechadas))
    texto = await _falar(db, user, nome, [f"finalizado e registrado hoje: {feitos}"], None,
                         f"✅ Finalizado: {feitos}. Obrigado!")
    mg = await _entrada_mg(db, user, "saiu")
    return f"{texto}\n{mg}" if mg else texto


# --------------------------------------------------------------------------- a IA: entender e falar
_ENTENDER = {"type": "function", "function": {
    "name": "entender_zelador",
    "description": "O que o zelador quis dizer sobre o serviço dele na usina.",
    "parameters": {"type": "object", "properties": {
        "servico": {"type": ["string", "null"], "enum": ["rocada", "veneno", None],
                    "description": "o serviço de que ele fala, se disse (roçar, roçagem, mato = rocada)"},
        "momento": {"type": ["string", "null"], "enum": ["antes", "durante", "depois", None],
                    "description": "antes de começar, durante (roçando, fazendo, começando) ou depois (já roçado)"},
        "acabou": {"type": "boolean", "description": "ele disse que terminou o serviço na usina"},
        "acabou_servico": {"type": ["string", "null"], "enum": ["rocada", "veneno", None],
                           "description": "qual terminou; nulo = todos ou não disse"},
        "outro_assunto": {"type": "boolean", "description": "a mensagem não é sobre roçada, veneno ou as fotos"}},
        "required": ["outro_assunto"]}}}


async def _entender(db, user, texto: str, usina: str, pend: dict | None) -> dict:
    from app.services.assistente import _llm
    aberta = {"servico": "se é roçada ou veneno", "momento": "se é antes, durante ou depois da roçada",
              "mudou": "se as fotos ainda são do mesmo momento da roçada ou mudou"}.get((pend or {}).get("o_que"))
    msgs = [{"role": "system", "content": (
        f"Você lê a mensagem de {user.nome}, zelador da usina solar {usina}, que roça e passa veneno nela e manda fotos "
        f"pelo WhatsApp. Agora: {_agora():%d/%m/%Y %H:%M} (Brasília). "
        + (f"O bot perguntou {aberta}. " if aberta else "")
        + "Chame entender_zelador. Na dúvida, outro_assunto=true.")},
        {"role": "user", "content": texto}]
    try:
        m = await asyncio.wait_for(_llm(msgs, [_ENTENDER], obrigatoria=True), TETO_IA_S)
        return json.loads(m["tool_calls"][0]["function"]["arguments"])
    except Exception:                                     # noqa: BLE001 (sem a IA, segue o bot de sempre)
        log.warning("zelador: entender falhou", exc_info=True)
        return {"outro_assunto": True}


def _jeito_dele(db, user) -> str:
    from app.models.conversa_whatsapp import RegistroBot
    linhas = db.execute(select(RegistroBot.em, RegistroBot.pergunta).where(
        RegistroBot.gs_user_id == user.id, RegistroBot.pergunta.isnot(None), ~RegistroBot.pergunta.startswith("["))
        .order_by(RegistroBot.id.desc()).limit(15)).all()
    return "\n".join(f"{em.astimezone(BRT):%d/%m %H:%M}: {p[:200]}" for em, p in reversed(linhas)) or "(nenhuma ainda)"


async def _falar(db, user, usina: str, fatos: list[str], pergunta: str | None, padrao: str) -> str:
    """A resposta de gente, a partir dos FATOS; sem a IA (ou se ela demorar), a frase fixa."""
    from app.services.assistente import _llm
    msgs = [{"role": "system", "content": (
        "Você é a equipe da Splendor O&M respondendo pelo WhatsApp a um zelador autônomo que roça e passa veneno "
        "numa usina solar e manda fotos do serviço. Fale como uma pessoa da equipe: curto (1 ou 2 frases), simples, "
        "no jeito de ele escrever (veja as mensagens dele e os horários em que costuma mandar), cordial, sem bajular, "
        "sem textão, no máximo um emoji. NUNCA acrescente fato além dos FATOS abaixo nem prometa nada; se houver "
        "PERGUNTA, faça só ela, no fim. Não use markdown.")},
        {"role": "user", "content": (
            f"Agora: {_DIAS[_agora().weekday()]}, {_agora():%d/%m/%Y %H:%M} (Brasília).\nZelador: {user.nome}, usina {usina}.\n"
            f"Mensagens recentes dele (data e hora: texto):\n{_jeito_dele(db, user)}\n\n"
            "FATOS:\n" + "\n".join(f"- {f}" for f in fatos) + (f"\n\nPERGUNTA: {pergunta}" if pergunta else ""))}]
    try:
        m = await asyncio.wait_for(_llm(msgs, []), TETO_IA_S)
        texto = (m.get("content") or "").strip()
        return texto if 0 < len(texto) <= 400 else padrao
    except Exception:                                     # noqa: BLE001 (a foto já foi salva: vai a frase fixa)
        log.warning("zelador: falar falhou", exc_info=True)
        return padrao


async def enviar(telefone: str, texto: str, botoes: list[dict] | None) -> bool:
    """Com botões (gateway que os recusa: vai em texto, e a pessoa responde escrevendo)."""
    try:
        r = await whatsapp.enviar_conteudo(telefone=telefone, tipo="botoes" if botoes else "text", texto=texto,
                                           botoes=botoes, guardar=texto)
        return bool((r or {}).get("ok"))
    except whatsapp.GatewayIndisponivel:
        if not botoes:
            return False
        r = await whatsapp.enviar_conteudo(telefone=telefone, tipo="text", guardar=texto,
                                           texto=f"{texto} ({', '.join(b['titulo'] for b in botoes)})")
        return bool((r or {}).get("ok"))
