"""A foto do ZELADOR AUTÔNOMO, quase sem conversa (pedido do Renan, 07/12/2026: "quando eles mandarem foto roçando a
usina, que o bot NÃO negue, não faça perguntas, só fala: Foto salva … POUCA interação. Aí o bot se vira, se tiver OS de
roçagem aberta ele coloca a foto, senão tiver ele abre … ISSO SÓ FUNCIONA para zelador autônomo"; 08/12: "Pede: Roçada
ou veneno. Roçada: Antes, depois ou durante").

O zelador é técnico da O&M com UMA usina concedida (Jaime/Pirapozinho, David/Ouro Fino, Marcos/Tietê). Chegou a foto,
o bot pergunta com botões "Roçada ou veneno?" e, na roçada, "Antes, durante ou depois?" (a legenda que já diz pula a
pergunta). Respondido, a foto vai ao meuPlano com o token DELE (`foto_do_zelador`), e lá a regra decide: acha a OS
aberta dele daquele serviço ou abre uma; uma automação de lá a fecha com 7 dias. Sem IA e sem Sim. Se o meuPlano
disser, pela legenda completa, que a pessoa não é zelador daquela usina (403/404), a foto segue o caminho de sempre.
"""

import logging
import re
import unicodedata
from time import monotonic

import httpx
from sqlalchemy import select

from app.clients import whatsapp
from app.models.plant import PlantLink
from app.models.user import Perfil, UserPlantAccess
from app.services import assistente_fotos as fotos

log = logging.getLogger(__name__)

SERVICOS = {"rocada": "Roçada", "veneno": "Veneno"}
MOMENTOS = {"antes": "Antes", "durante": "Durante", "depois": "Depois"}
PREFIXO = "zl:"
#: A pergunta em aberto de cada número: o serviço já dito e quando. Vale o mesmo que as fotos guardadas (30 min).
#: ponytail: em memória, como as fotos; o deploy esquece, e ele manda de novo.
_ESTADO: dict[str, dict] = {}
VENCIDA = "Essas fotos já foram salvas ou passaram de 30 minutos. Se faltou alguma, mande de novo."
NAO_RECONHECIDO = "⚠️ O meuPlano não reconheceu você como zelador desta usina. Nada foi salvo: fale com a Splendor."


def usina_do_zelador(db, user) -> int | None:
    """A usina do meuPlano do zelador: técnico com UMA usina concedida, ligada ao meuPlano e com o bot do meuPlano."""
    if user.perfil is not Perfil.TECNICO or "bot_meuplano" not in user.bot_ativo:
        return None
    ids = db.scalars(select(PlantLink.mp_usina_id).join(UserPlantAccess, UserPlantAccess.plant_link_id == PlantLink.id)
                     .where(UserPlantAccess.user_id == user.id, PlantLink.ativo)).all()
    return ids[0] if len(ids) == 1 and ids[0] else None


def _sem_acento(texto: str | None) -> str:
    return unicodedata.normalize("NFKD", (texto or "").lower()).encode("ascii", "ignore").decode()


def _ler(texto: str | None) -> tuple[str | None, str | None]:
    """O serviço e o momento ditos num texto ("antes da roçada", "veneno")."""
    t = _sem_acento(texto)
    servico = "veneno" if "venen" in t else "rocada" if re.search(r"\broc[ae]", t) else None
    return servico, next((m for m in MOMENTOS if re.search(rf"\b{m}\b", t)), None)


def _pergunta(servico: str | None) -> tuple[str, list[dict]]:
    if servico is None:
        return "📷 Roçada ou veneno?", [{"id": PREFIXO + k, "titulo": v} for k, v in SERVICOS.items()]
    return "📷 Antes, durante ou depois?", [{"id": PREFIXO + k, "titulo": v} for k, v in MOMENTOS.items()]


def _completo(st: dict) -> bool:
    return st["servico"] == "veneno" or (st["servico"] == "rocada" and st["momento"] is not None)


async def ao_receber(db, user, telefone: str) -> tuple[str, list[dict] | None] | None:
    """Na última foto do álbum: salva (a legenda já disse tudo) ou pergunta. None = o caminho de sempre."""
    lista = fotos.recebidas(telefone)
    servico, momento = _ler(" ".join(f["legenda"] for f in lista))
    st = {"servico": servico, "momento": momento if servico != "veneno" else None, "em": monotonic()}
    if _completo(st):
        if (curta := await _salvar(db, user, telefone, st)) is not None:
            return curta, None
        return None
    _ESTADO[telefone] = st
    return _pergunta(st["servico"])


async def responder(db, user, telefone: str, evento: dict, texto: str | None) -> tuple[str, list[dict] | None] | None:
    """O toque no botão (ou "roçada", "depois" digitado) com a pergunta em aberto. None = não é resposta dela."""
    botao = str(evento.get("botao") or "")
    st = _ESTADO.get(telefone)
    if st is not None and (monotonic() - st["em"] >= fotos.VALIDADE_S or not fotos.recebidas(telefone)):
        _ESTADO.pop(telefone, None)
        st = None
    if st is None:
        return (VENCIDA, None) if botao.startswith(PREFIXO) else None
    if botao.startswith(PREFIXO):
        valor = botao[len(PREFIXO):]
    else:
        servico, momento = _ler(texto)
        if len((texto or "").split()) > 4 or not (servico or momento):
            return None                                   # outra conversa: a pergunta fica esperando
        valor = momento if st["servico"] == "rocada" and momento else servico or momento
    if valor in SERVICOS:
        st["servico"] = valor
    elif valor in MOMENTOS:
        st["servico"], st["momento"] = "rocada", valor
    else:
        return None
    if not _completo(st):
        return _pergunta(st["servico"])
    _ESTADO.pop(telefone, None)
    return (await _salvar(db, user, telefone, st)) or NAO_RECONHECIDO, None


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


async def _salvar(db, user, telefone: str, st: dict) -> str | None:
    """A resposta curta, ou None quando o meuPlano não o reconhece como zelador (antes de salvar qualquer foto)."""
    from app.services.vinculos import SemConexao, cliente_meuplano
    usina = usina_do_zelador(db, user)
    lista = fotos.recebidas(telefone)
    if usina is None or not lista:
        return None
    try:
        mp = cliente_meuplano(db, user.id, so_proprio=True)
    except SemConexao:
        return None
    db.commit()                                           # solta a conexão enquanto o meuPlano responde
    salvas = falhas = 0
    for i, f in enumerate(lista, 1):
        try:
            conteudo, tipo = await whatsapp.baixar_midia(f["id"])
            tipo = tipo or ("video/mp4" if f.get("video") else "image/jpeg")
            await mp.foto_do_zelador(usina, f"zelador-{i}.{tipo.split('/')[-1].split(';')[0]}", conteudo, tipo,
                                     f["legenda"], st["servico"], st["momento"])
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
    if not salvas:
        return "⚠️ Não consegui salvar agora. Mande a foto de novo daqui a pouco."
    feito = "📷 Foto salva." if salvas == 1 else f"📷 {salvas} fotos salvas."
    return feito + (f" {falhas} não salvou: mande de novo." if falhas else "")


#: "Acabei usina" (o Renan, 08/12/2026: "o bot entende se foi veneno ou roçagem ou ambos e finaliza a OS").
_ACABEI = re.compile(r"\b(acabei|acabamos|acabou|terminei|terminamos|terminou|finalizei|finalizamos|conclui|"
                     r"concluimos|encerrei|pronto|finalizado|terminado)\b")
_NOME = {"rocada": "roçada", "veneno": "veneno"}


async def acabou(db, user, telefone: str, texto: str | None) -> str | None:
    """Fecha a(s) OS aberta(s) do zelador na usina dele. Sem dizer qual serviço (ou dizendo os dois), fecha as que
    estiverem abertas. None = não é o "acabei" de um zelador (o caminho de sempre)."""
    from app.services.vinculos import SemConexao, cliente_meuplano
    t = _sem_acento(texto)
    if not _ACABEI.search(t) or len(t.split()) > 8:
        return None
    usina = usina_do_zelador(db, user)
    if usina is None:
        return None
    servico = None if "venen" in t and re.search(r"\broc[ae]", t) else _ler(t)[0]
    try:
        mp = cliente_meuplano(db, user.id, so_proprio=True)
    except SemConexao:
        return None
    db.commit()
    try:
        fechadas = (await mp.finalizar_do_zelador(usina, servico)).get("fechadas") or []
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (403, 404):
            return None
        log.warning("zelador: finalizar deu %s", e.response.status_code)
        return "⚠️ Não consegui finalizar agora. Mande «acabei» de novo daqui a pouco."
    except httpx.HTTPError as e:
        log.warning("zelador: finalizar: %s", type(e).__name__)
        return "⚠️ Não consegui finalizar agora. Mande «acabei» de novo daqui a pouco."
    if not fechadas:
        qual = f" de {_NOME[servico]}" if servico else ""
        return f"Não há serviço{qual} aberto seu nesta usina. Quando começar, é só mandar as fotos."
    feitos = " e ".join(dict.fromkeys(_NOME.get(f.get("servico"), "roçada") for f in fechadas))
    return f"✅ Finalizado: {feitos}. Obrigado!"
