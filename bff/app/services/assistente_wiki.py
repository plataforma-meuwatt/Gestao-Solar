"""ENSINAR O BOT (10/12/2026, pedido do Renan; plano `docs/planos/2026-12-10-ensinar-o-bot-wiki.md`).

A pessoa manda, em linguagem natural (texto ou áudio), um aprendizado ou procedimento ("Ensina o bot: o procedimento
de programação das SKCs dos trackers…"), com fotos, vídeos, ZIP, RAR, PDF e links. O bot:

1. a IA dá TÍTULO e ESTRUTURA (`ensinar_bot`) — e o CÓDIGO confere que ela não inventou: toda palavra com número,
   sigla em maiúscula e nome próprio da estrutura tem de estar no ORIGINAL (`fiel`). Errou, refaz uma vez; na
   segunda, grava só o original com o título;
2. grava um RASCUNHO no wiki central do meuPlano, com o token PESSOAL de quem fala (`so_proprio`), autor, canal,
   origem e o texto original inteiro; rascunho fica FORA do índice da IA;
3. sobe os anexos (lá o tipo é decidido pelos bytes, os tetos são dado, zip/rar nunca são abertos);
4. relê a página e manda a PROVA montada pelo código (não pela IA): título, contagem e os 3 primeiros passos, a
   classificação com o porquê ("MODELO 1 (genérico), a confirmar" quando só a família é certa), os anexos e as
   falhas, o link — com os botões «Está certo» · «Corrigir» · «Descartar» (`wk:<tok>:<ação>`);
5. «Está certo» VALIDA (indexa): daí em diante o bot (pela `manutencao`) e o site respondem com ela, citando o link.

O estado da conversa mora em `gs_wiki_ensinos` (um por pessoa, 12 h); o conteúdo, só no meuPlano.

Decisões provisórias (o Renan ainda não respondeu as perguntas do plano): a prova vai só ao autor e não é quiz; dono
de usina não ensina (a ferramenta não existe para ele); o conhecimento é da EMPRESA; sem antivírus, zip/rar guardados
sem abrir; o rascunho só o autor e a equipe veem.
"""

import json
import logging
import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients import whatsapp
from app.core import cripto
from app.models.ensino_wiki import EnsinoWiki
from app.models.user import Perfil
from app.services import assistente_fotos as fotos

log = logging.getLogger(__name__)

PREFIXO = "wk:"
VALIDADE = timedelta(hours=12)
#: O texto livre (título novo, a correção) só vale até isto depois da pergunta; depois é outro assunto.
CORRIGIR_EM = timedelta(minutes=30)
#: Os arquivos (ZIP, RAR, Word, PDF…) que chegaram e ainda não foram anexados, como as fotos (`assistente_fotos`).
#: ponytail: em memória; um deploy esquece, e a pessoa manda de novo.
_RECEBIDOS: dict[str, list[dict]] = {}
VALIDADE_S = 30 * 60
TETO = 20
#: A estrutura recusada uma vez neste pedido (a 2ª grava só o original).
_RECUSADAS: dict[tuple[int, int], float] = {}
#: Só quem é da EQUIPE ensina (decisão provisória P2: dono de usina não).
PERFIS = (Perfil.GESTOR_EMPRESA, Perfil.TECNICO)

SEM_TOKEN = ("Para ensinar o bot, a sua conta precisa do token do meuPlano (o gerente cola em oem-gs → Bot do "
             "WhatsApp).")
SEM_PERMISSAO = "Ensinar o bot é da equipe da O&M; o seu papel no meuPlano não edita o wiki."
FORA_DO_AR = ("Não consegui falar com o meuPlano agora. Guardei o seu texto: mande «tentar de novo» quando quiser.")
TENTAR_DE_NOVO = {"tentar de novo", "tenta de novo", "tente de novo", "tentar novamente", "tenta novamente"}


# =========================================================================== arquivos e links
def e_arquivo(evento: dict) -> bool:
    """Documento que não é foto nem vídeo (ZIP, RAR, Word, PDF, outro): guardado na chegada."""
    return evento.get("tipo") == "document" and not fotos.e_foto(evento)


def _nome(evento: dict) -> str:
    return str((evento.get("midia") or {}).get("nome") or "").strip() or "arquivo"


def recebidos(telefone: str) -> list[dict]:
    agora = monotonic()
    return [a for a in _RECEBIDOS.get(telefone, []) if agora - a["em"] < VALIDADE_S]


def guardar(telefone: str, evento: dict) -> None:
    agora = monotonic()
    for velho in [t for t, xs in _RECEBIDOS.items() if not xs or agora - xs[-1]["em"] >= VALIDADE_S]:
        del _RECEBIDOS[velho]
    m = evento.get("midia") or {}
    _RECEBIDOS[telefone] = [*recebidos(telefone), {
        "id": evento.get("id"), "nome": _nome(evento), "mime": m.get("mime"),
        "legenda": str(m.get("legenda") or "").strip(), "em": agora}][-TETO:]


def _tirar(telefone: str, mensagem_id: Any) -> None:
    _RECEBIDOS[telefone] = [a for a in _RECEBIDOS.get(telefone, []) if a["id"] != mensagem_id]


def mensagem(evento: dict) -> str:
    """O que a IA lê no lugar do arquivo (ela não o abre, ninguém abre)."""
    legenda = str((evento.get("midia") or {}).get("legenda") or "").strip()
    return f"[📎 arquivo «{_nome(evento)}» recebido, ainda não anexado]" + (f" {legenda}" if legenda else "")


def sem_pedido(evento: dict) -> str:
    """O arquivo sem legenda: guardado 30 min, à espera do pedido de ensinar."""
    return (f"Recebi o arquivo «{_nome(evento)}», mas pelo WhatsApp eu ainda não abro esse tipo de arquivo. Se for "
            "para o wiki, diga «ensina o bot: …» com o procedimento nos próximos 30 minutos, que ele vai junto. Se "
            "era outro pedido, escreva ou mande em áudio.")


_LINK = re.compile(r"https?://[^\s<>«»\"']+", re.I)
_MAPA = re.compile(r"(?i)^https?://(?:maps\.app\.goo\.gl|goo\.gl/maps|(?:www\.)?google\.[a-z.]+/maps|maps\.google\.)")


def links(texto: str) -> list[str]:
    """Os links da mensagem (fora os do Google Maps, que o `assistente_local` já lê). Ninguém os busca: vão como
    texto para a página."""
    out = []
    for u in _LINK.findall(texto or ""):
        u = u.rstrip(".,;:!?)]")
        if not _MAPA.match(u) and u not in out:
            out.append(u)
    return out


# =========================================================================== fidelidade
#: As palavras que a ESTRUTURA pode ter sem estarem no original: o esqueleto do procedimento.
_DO_FORMATO = {"passos", "passo", "pre-requisitos", "prerequisitos", "requisitos", "avisos", "aviso", "atencao",
               "importante", "observacoes", "observacao", "objetivo", "materiais", "procedimento", "resumo",
               "aprendizado", "dica", "dicas", "como", "foi", "enviado", "nota", "notas", "ferramentas", "seguranca"}
_MARCAS = re.compile(r"\[(?:📎|📷|📄|🎙️|📍|👤|✏️)[^\]]*\]")


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def _a_conferir(estrutura: str) -> set[str]:
    """Os tokens que NÃO podem ser inventados: com dígito, sigla em maiúscula (2+ letras) e nome próprio (Maiúscula no
    meio da frase). A primeira palavra de cada frase/linha não conta como nome próprio; o esqueleto também não."""
    out: set[str] = set()
    for linha in (estrutura or "").splitlines():
        linha = re.sub(r"^\s*(?:#+|[-*•]|\d+[.)]|[a-z][.)])\s*", "", linha).replace("**", "").replace("__", "")
        for frase in re.split(r"[.!?;:]\s+|\n", linha):
            palavras = re.findall(r"[\w][\w\-/.,]*\w|\w", frase)
            for i, p in enumerate(palavras):
                n = _norm(p).strip(".,-/")
                if not n or n in _DO_FORMATO or (len(n) == 1 and not n.isdigit()):   # a unidade solta ("24 V")
                    continue
                if any(c.isdigit() for c in p):
                    out.add(n)
                elif len(p) >= 2 and p.isupper():
                    out.add(n)
                elif i > 0 and p[:1].isupper():
                    out.add(n)
    return out


def fiel(original: str, estrutura: str) -> list[str]:
    """As palavras da estrutura que o original não tem (vazio = fiel). Compara sem acento e sem caixa; o número vale
    também colado ("24V" × "24 V")."""
    orig = _norm(original)
    tokens = set(re.findall(r"[\w][\w\-/.,]*\w|\w", orig)) | {t.strip(".,-/") for t in re.findall(r"\S+", orig)}
    colado = re.sub(r"\s+", "", orig)
    faltam = []
    for t in sorted(_a_conferir(estrutura)):
        if t in tokens or (any(c.isdigit() for c in t) and t.replace(" ", "") in colado):
            continue
        if re.sub(r"s$", "", t) in tokens or f"{t}s" in tokens:       # o plural ("SKCs" × "SKC")
            continue
        faltam.append(t)
    return faltam


def _original_do_pedido(pedido: str) -> str:
    """O texto como a pessoa mandou (escrito ou o áudio transcrito), sem as marcas do sistema."""
    t = _MARCAS.sub("", pedido or "")
    audio = "🎙️" in (pedido or "")
    t = t.replace("🎙️", "").strip()
    return t + ("\n\n(enviado por áudio, transcrito)" if audio and t else "")


# =========================================================================== estado
def _agora() -> datetime:
    return datetime.now(UTC)


def _carregar(db: Session, user_id: int) -> tuple[EnsinoWiki, dict] | None:
    e = db.scalar(select(EnsinoWiki).where(EnsinoWiki.gs_user_id == user_id))
    if e is None:
        return None
    expira = e.expira_em if e.expira_em.tzinfo else e.expira_em.replace(tzinfo=UTC)
    if expira < _agora():
        return None
    try:
        return e, json.loads(cripto.decifrar(e.dados_cifrados))
    except Exception:                                      # noqa: BLE001 — chave trocada: o ensino recomeça
        return None


def _salvar(db: Session, user, telefone: str, estado: str, dados: dict, wiki_id: int | None) -> str:
    e = db.scalar(select(EnsinoWiki).where(EnsinoWiki.gs_user_id == user.id))
    if e is None:
        e = EnsinoWiki(gs_user_id=user.id)
        db.add(e)
    tok = secrets.token_hex(3)
    e.empresa_id, e.telefone, e.mp_wiki_id, e.estado, e.tok = user.empresa_id, telefone, wiki_id, estado, tok
    e.dados_cifrados = cripto.cifrar(json.dumps(dados, ensure_ascii=False))
    e.expira_em = _agora() + VALIDADE
    db.commit()
    return tok


# =========================================================================== a prova
def _secao(conteudo: str, nomes: tuple[str, ...]) -> list[str]:
    """As linhas de lista debaixo do título de uma seção ("Pré-requisitos", "Avisos")."""
    dentro, out = False, []
    for linha in (conteudo or "").splitlines():
        if re.match(r"^\s*#+\s*", linha) or (linha.strip().endswith(":") and len(linha) < 40):
            dentro = _norm(linha).strip("#: ").strip() in nomes
            continue
        if dentro and (m := re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)", linha)):
            out.append(m.group(1).strip())
    return out


def _passos(conteudo: str) -> list[str]:
    secao = _secao(conteudo, ("passos", "passo a passo", "procedimento"))
    if secao:
        return secao
    return [m.group(1).strip() for linha in (conteudo or "").splitlines()
            if (m := re.match(r"^\s*\d+[.)]\s+(.+)", linha))]


def _rotulo_anexo(a: dict) -> str:
    return a.get("url") if a.get("tipo") == "link" else f"{a.get('tipo')} «{a.get('filename')}»"


def prova(pagina: dict, resolucao: dict | None, falhas: list[str]) -> str:
    """A prova é do que FICOU gravado (relido do meuPlano), montada pelo código."""
    c = pagina.get("classificacao") or {}
    conteudo = pagina.get("conteudo") or ""
    passos = _passos(conteudo)
    pre = _secao(conteudo, ("pre-requisitos", "prerequisitos", "requisitos"))
    avisos = _secao(conteudo, ("avisos", "aviso", "atencao", "importante"))
    linhas = [f"📘 *Rascunho no wiki do meuPlano* (o bot ainda não usa)\n*{pagina.get('titulo')}*"]
    contagem = " · ".join(x for x in (f"{len(pre)} pré-requisito(s)" if pre else "",
                                      f"{len(passos)} passo(s)" if passos else "") if x)
    if contagem:
        linhas.append(contagem)
    linhas += [f"{i}. {p}" for i, p in enumerate(passos[:3], 1)]
    if len(passos) > 3:
        linhas.append(f"… e mais {len(passos) - 3} no link")
    if not passos:
        primeira = next((ln.strip() for ln in conteudo.splitlines() if ln.strip() and not ln.startswith("#")), "")
        if primeira:
            linhas.append(primeira)
    linhas += [f"⚠️ {a}" for a in avisos[:2]]
    classe = " · ".join(x for x in (
        f"Tipo: {c['tipo']}" if c.get("tipo") else "", f"Família: {c['familia']}" if c.get("familia") else "",
        f"Modelo: {c['modelo']}" if c.get("modelo") else "", f"Usina: {c['usina']}" if c.get("usina") else "") if x)
    linhas.append(f"🏷️ {classe or 'Sem classificação (conhecimento geral da empresa)'}")
    porque = [p for p in (resolucao or {}).get("porque") or []]
    if porque:
        linhas.append("Por quê: " + "; ".join(porque))
    anexos = pagina.get("anexos") or []
    if anexos:
        linhas.append(f"📎 {len(anexos)} anexo(s): " + ", ".join(_rotulo_anexo(a) for a in anexos))
    if falhas:
        linhas.append("Não entraram:" + "".join(f"\n• {f}" for f in falhas))
    linhas.append(f"🔗 {pagina.get('link')}")
    linhas.append("Está certo?")
    return "\n".join(linhas)


def _botoes(tok: str, pares: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(f"{PREFIXO}{tok}:{a}", t) for a, t in pares]


def _msg(texto: str, botoes: list[tuple[str, str]] | None = None, lista: dict | None = None) -> dict:
    m: dict[str, Any] = {"texto": texto}
    if botoes:
        m["botoes"] = botoes
        m["alternativa"] = "Responda: " + " ou ".join(f"«{t}»" for _, t in botoes) + "."
    if lista:
        m["lista"] = lista
    return m


PROVA = [("ok", "✅ Está certo"), ("corrigir", "✏️ Corrigir"), ("descartar", "🗑️ Descartar")]


def _saida_da_prova(db, user, telefone, pagina: dict, resolucao: dict | None, falhas: list[str],
                    dados: dict) -> list[dict]:
    """A prova com os botões — ou, se a classificação ficou ambígua, UMA pergunta com as opções antes."""
    opcoes = (resolucao or {}).get("opcoes") or []
    texto = prova(pagina, resolucao, falhas)
    if (resolucao or {}).get("pergunta") and opcoes:
        dados = {**dados, "opcoes": opcoes}
        tok = _salvar(db, user, telefone, "pergunta_classificacao", dados, pagina["id"])
        campo = resolucao["pergunta"]
        linhas = [{"id": f"{PREFIXO}{tok}:op{i}", "titulo": o["rotulo"][:24],
                   "descricao": o["rotulo"] if len(o["rotulo"]) > 24 else ""} for i, o in enumerate(opcoes[:10])]
        pergunta = f"Qual {campo} é? Escolha na lista."
        return [_msg(texto.rsplit("\nEstá certo?", 1)[0]),
                {**_msg(pergunta, lista={"botao": "Ver opções", "secao": campo.capitalize()[:24], "linhas": linhas}),
                 "alternativa": "\n".join(f"{i + 1}. {o['rotulo']}" for i, o in enumerate(opcoes[:10]))}]
    tok = _salvar(db, user, telefone, "prova", dados, pagina["id"])
    return [_msg(texto, _botoes(tok, PROVA))]


# =========================================================================== a ferramenta
FERRAMENTA = {"type": "function", "function": {
    "name": "ensinar_bot",
    "description": (
        "ENSINAR O BOT: grava no wiki do meuPlano um aprendizado ou PROCEDIMENTO que a pessoa mandou em linguagem "
        "natural, quando ela pede explicitamente («ensina o bot», «aprenda isso», «salva no wiki», «registra o "
        "procedimento»). Você dá o TÍTULO e a ESTRUTURA em markdown (## Pré-requisitos, ## Passos numerados, ## Avisos) "
        "usando SÓ o que ela disse: nenhum número, sigla, nome, valor ou passo que não esteja no texto dela (o sistema "
        "confere e recusa). Passe os NOMES como ela disse para a classificação (tipo, família, modelo, usina, "
        "equipamento): quem decide o que eles são é o catálogo do meuPlano. Os arquivos, fotos e links que ela mandou "
        "vão junto sozinhos. O sistema manda a prova com os botões; escreva no máximo uma linha. Nota curta de usina "
        "(\"as chaves ficam com o vigia\") NÃO é aqui: é `manutencao`. Com `wiki_id` (a marca «[✏️ correção do "
        "texto…]»), refaz a estrutura daquela página com a correção."),
    "parameters": {"type": "object", "properties": {
        "titulo": {"type": "string", "description": "título curto (até 200), com as palavras dela"},
        "conteudo": {"type": "string", "description": "a estrutura em markdown, só com o que ela disse"},
        "categoria": {"type": "string", "enum": ["procedimento", "aprendizado", "aviso"]},
        "tipo": {"type": "string", "description": "tipo de equipamento dito (\"tracker\", \"relé\")"},
        "familia": {"type": "string", "description": "família/linha dita (\"SKC\", \"7SR51\")"},
        "modelo": {"type": "string", "description": "modelo exato dito, se ela disse"},
        "usina": {"type": "string", "description": "usina dita, se o aprendizado é de uma usina"},
        "equipamento": {"type": "string", "description": "equipamento dito (com a usina)"},
        "wiki_id": {"type": "integer", "description": "só na correção do texto: o número da página"}},
        "required": ["titulo", "conteudo"]}}}


def disponivel(user) -> bool:
    return user.perfil in PERFIS


def _nomes(a: dict) -> dict:
    return {k: str(a[k]).strip() for k in ("tipo", "familia", "modelo", "usina", "equipamento")
            if str(a.get(k) or "").strip()}


async def ensinar_bot(ctx, a: dict) -> dict:
    from app.services.vinculos import SemConexao, cliente_meuplano
    if not disponivel(ctx.user):
        return {"erro": "Ensinar o bot é da equipe da O&M: peça ao gerente."}
    titulo, conteudo = str(a.get("titulo") or "").strip()[:200], str(a.get("conteudo") or "").strip()
    if not titulo or not conteudo:
        return {"erro": "Falta o título ou a estrutura."}
    correcao = None
    if a.get("wiki_id"):
        aberto = _carregar(ctx.db, ctx.user.id)
        if aberto is None or aberto[0].mp_wiki_id != int(a["wiki_id"]) or "correcao" not in aberto[1]:
            return {"erro": "Essa correção não está mais aberta: peça para a pessoa tocar em «Corrigir» de novo."}
        dados = aberto[1]
        correcao = dados["correcao"]
        original = f"{dados['original']}\n\nCorreção: {correcao}"
    else:
        original = _original_do_pedido(ctx.pedido)
        dados = {}
    if not original.strip():
        return {"erro": "Não há texto da pessoa para guardar: peça que ela escreva ou mande em áudio o procedimento."}
    chave = (ctx.user.id, hash(original))
    if faltam := fiel(original, f"{titulo}\n{conteudo}"):
        if chave not in _RECUSADAS:
            _RECUSADAS[chave] = monotonic()
            return {"erro": ("A estrutura tem o que a pessoa NÃO disse: " + ", ".join(faltam[:12]) + ". Refaça SÓ com "
                             "o que está no texto dela e chame `ensinar_bot` de novo.")}
        # a 2ª: grava o ORIGINAL, com o título se ele for fiel
        conteudo = original
        if fiel(original, titulo):
            titulo = original.strip().splitlines()[0][:120]
    _RECUSADAS.pop(chave, None)
    try:
        mp = cliente_meuplano(ctx.db, ctx.user.id, so_proprio=True)
    except SemConexao:
        return {"erro": SEM_TOKEN}
    ctx.db.commit()
    args = {"titulo": titulo, "conteudo": conteudo, "categoria": a.get("categoria"), "nomes": _nomes(a)}
    if correcao is not None:
        saidas = await _corrigir_texto(ctx.db, ctx.user, ctx.telefone, mp, aberto[0].mp_wiki_id, dados, args,
                                       original)
    else:
        origem = f"gs:wa:{ctx.mensagem_id}" if getattr(ctx, "mensagem_id", None) else f"gs:user:{ctx.user.id}"
        saidas = await _criar(ctx.db, ctx.user, ctx.telefone, mp, args, original, origem, ctx.pedido)
    if isinstance(saidas, dict):
        return saidas
    ctx.fluxo = saidas
    return {"ok": True, "nota": "O sistema mandou a prova com os botões. Escreva no máximo uma linha."}


async def _criar(db, user, telefone: str, mp, args: dict, original: str, origem: str, pedido: str):
    from app.services.integracoes import detalhe_do_upstream
    corpo = {"titulo": args["titulo"], "conteudo": args["conteudo"], "texto_original": original, "canal": "whatsapp",
             "origem_ref": origem[:120], "categoria": args.get("categoria"), "nomes": args.get("nomes") or {}}
    dados = {"original": original, "args": args, "origem": origem, "pedido": pedido}
    try:
        pagina = await mp.wiki_ensinar(corpo)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 403:
            return {"erro": SEM_PERMISSAO}
        if e.response.status_code < 500:
            return {"erro": f"O meuPlano recusou: {str(detalhe_do_upstream(e.response) or e.response.status_code)}"}
        _salvar(db, user, telefone, "sem_conexao", dados, None)
        return [_msg(FORA_DO_AR)]
    except httpx.HTTPError:
        _salvar(db, user, telefone, "sem_conexao", dados, None)
        return [_msg(FORA_DO_AR)]
    falhas = await subir_anexos(mp, pagina["id"], telefone, pedido)
    try:
        relida = await mp.wiki_pagina(pagina["id"])
    except httpx.HTTPError:
        relida = pagina
    return _saida_da_prova(db, user, telefone, relida, pagina.get("resolucao"), falhas, {**dados, "falhas": falhas})


async def subir_anexos(mp, wiki_id: int, telefone: str, pedido: str) -> list[str]:
    """Fotos e vídeos (`assistente_fotos`), arquivos (ZIP, RAR, Word; o PDF só se o pedido o cita) e os links do
    texto. Devolve o que NÃO entrou, com o motivo; o que entrou sai da memória."""
    from app.services.integracoes import detalhe_do_upstream
    falhas: list[str] = []
    citados = set(re.findall(r"«([^»]+)»", pedido or ""))
    arquivos = [("foto", f) for f in fotos.recebidas(telefone)] + [
        ("arq", a) for a in recebidos(telefone)
        if not (a["nome"].lower().endswith(".pdf") or str(a.get("mime") or "").startswith("application/pdf"))
        or a["nome"] in citados]
    for i, (de, f) in enumerate(arquivos, 1):
        nome = f.get("nome") or f"whatsapp-{i}"
        try:
            conteudo, tipo = await whatsapp.baixar_midia(f["id"])
            if de == "foto":
                tipo = tipo or ("video/mp4" if f.get("video") else "image/jpeg")
                nome = f"whatsapp-{i}.{tipo.split('/')[-1].split(';')[0]}"
            await mp.wiki_anexar(wiki_id, nome, conteudo, tipo, f.get("legenda"))
        except whatsapp.GatewayIndisponivel:
            falhas.append(f"«{nome}»: não consegui baixar do WhatsApp (ele me entrega no máximo 16 MB por arquivo; "
                          "maior que isso ainda não tem caminho pelo bot)")
            continue
        except httpx.HTTPStatusError as e:
            falhas.append(str(detalhe_do_upstream(e.response) or f"«{nome}»: o meuPlano deu erro "
                                                                 f"{e.response.status_code}"))
            continue
        except httpx.HTTPError:
            falhas.append(f"«{nome}»: o meuPlano não respondeu a tempo (pode ter entrado: confira)")
            continue
        (fotos._tirar if de == "foto" else _tirar)(telefone, f["id"])
    for u in links(pedido):
        try:
            await mp.wiki_link(wiki_id, u)
        except httpx.HTTPStatusError as e:
            falhas.append(str(detalhe_do_upstream(e.response) or f"o link {u}: erro {e.response.status_code}"))
        except httpx.HTTPError:
            falhas.append(f"o link {u}: o meuPlano não respondeu a tempo (pode ter entrado: confira)")
    return falhas


async def _corrigir_texto(db, user, telefone, mp, wiki_id: int, dados: dict, args: dict, original: str):
    from app.services.integracoes import detalhe_do_upstream
    try:
        await mp.wiki_alterar(wiki_id, {"titulo": args["titulo"], "conteudo": args["conteudo"],
                                        "texto_original": original, "canal": "whatsapp",
                                        "motivo": "corrigido_texto"})
        pagina = await mp.wiki_pagina(wiki_id)
    except httpx.HTTPStatusError as e:
        return {"erro": f"O meuPlano recusou: {str(detalhe_do_upstream(e.response) or e.response.status_code)}"}
    except httpx.HTTPError:
        return {"erro": "O meuPlano não respondeu agora; a correção não foi gravada. Peça para mandar de novo."}
    novos = {k: v for k, v in dados.items() if k not in ("correcao", "opcoes")}
    novos["original"] = original
    return _saida_da_prova(db, user, telefone, pagina, None, [], novos)


# =========================================================================== os toques e as respostas
def _cliente(db, user):
    from app.services.vinculos import SemConexao, cliente_meuplano
    try:
        mp = cliente_meuplano(db, user.id, so_proprio=True)
    except SemConexao:
        return None
    db.commit()
    return mp


_PREFIXOS_CLASSE = (("modelo", "modelo"), ("familia", "familia"), ("família", "familia"), ("tipo", "tipo"))


def _nomes_da_correcao(texto: str) -> dict:
    t = texto.strip().strip(".")
    for palavra, campo in _PREFIXOS_CLASSE:
        if _norm(t).startswith(_norm(palavra) + " "):
            return {campo: t[len(palavra):].strip(" :-")}
    return {"familia": t, "modelo": t, "tipo": t}


async def tratar(db: Session, user, telefone: str, evento: dict, texto: str | None):
    """O toque `wk:` e a resposta ao passo aberto. `None` = não é do ensino. `("saidas", [...])` = o sistema
    responde; `("ia", texto)` = segue para a IA com este texto (a correção do texto, com a marca)."""
    botao = str(evento.get("botao") or "")
    aberto = _carregar(db, user.id) if (botao.startswith(PREFIXO) or texto) else None
    if botao.startswith(PREFIXO):
        _, tok, acao = (botao.split(":", 2) + ["", ""])[:3]
        if aberto is None or aberto[0].tok != tok or aberto[0].mp_wiki_id is None:
            return "saidas", [_msg("Esse botão é de uma prova antiga do wiki — nada foi feito.")]
        return "saidas", await _tocar(db, user, telefone, aberto, acao)
    if aberto is None or not texto:
        return None
    e, dados = aberto
    t = texto.strip()
    expira = e.expira_em if e.expira_em.tzinfo else e.expira_em.replace(tzinfo=UTC)
    if e.estado.startswith("corrigindo") and _agora() - (expira - VALIDADE) > CORRIGIR_EM:
        return None                                        # a resposta da correção vale 30 min; depois é outro assunto
    if e.estado == "sem_conexao" and _norm(t).strip(" .!") in TENTAR_DE_NOVO:
        mp = _cliente(db, user)
        if mp is None:
            return "saidas", [_msg(SEM_TOKEN)]
        saidas = await _criar(db, user, telefone, mp, dados["args"], dados["original"], dados["origem"],
                              dados.get("pedido") or "")
        return "saidas", ([_msg(saidas["erro"])] if isinstance(saidas, dict) else saidas)
    if e.estado == "corrigindo_titulo":
        mp = _cliente(db, user)
        if mp is None:
            return "saidas", [_msg(SEM_TOKEN)]
        try:
            await mp.wiki_alterar(e.mp_wiki_id, {"titulo": t[:200], "canal": "whatsapp", "motivo": "corrigido_titulo"})
            pagina = await mp.wiki_pagina(e.mp_wiki_id)
        except httpx.HTTPError:
            return "saidas", [_msg("Não consegui gravar o título no meuPlano agora. Mande de novo.")]
        return "saidas", _saida_da_prova(db, user, telefone, pagina, None, [], dados)
    if e.estado == "corrigindo_classificacao":
        mp = _cliente(db, user)
        if mp is None:
            return "saidas", [_msg(SEM_TOKEN)]
        try:
            r = await mp.wiki_classificar(e.mp_wiki_id, {"nomes": _nomes_da_correcao(t)})
        except httpx.HTTPError:
            return "saidas", [_msg("Não consegui falar com o meuPlano agora. Mande de novo.")]
        return "saidas", _saida_da_prova(db, user, telefone, r, r.get("resolucao"), [], dados)
    if e.estado == "corrigindo_texto":
        _salvar(db, user, telefone, "corrigindo_texto", {**dados, "correcao": t}, e.mp_wiki_id)
        return "ia", (f"[✏️ correção do texto da página {e.mp_wiki_id} do wiki: refaça a estrutura com `ensinar_bot`, "
                      f"wiki_id={e.mp_wiki_id}, usando só o original e a correção. Original: «{dados['original']}»] "
                      f"Correção: {t}")
    return None


async def _tocar(db, user, telefone: str, aberto: tuple[EnsinoWiki, dict], acao: str) -> list[dict]:
    e, dados = aberto
    wid = e.mp_wiki_id
    if acao == "corrigir":
        tok = _salvar(db, user, telefone, "corrigir", dados, wid)
        return [_msg("O que corrigir?", _botoes(tok, [("c_titulo", "Título"), ("c_classe", "Classificação"),
                                                      ("c_texto", "Texto")]))]
    if acao in ("c_titulo", "c_classe", "c_texto"):
        estado, frase = {"c_titulo": ("corrigindo_titulo", "Mande o título novo."),
                         "c_classe": ("corrigindo_classificacao",
                                      "Diga a família, o modelo ou o tipo certo (ex.: «modelo 7SR5111»)."),
                         "c_texto": ("corrigindo_texto", "Mande a correção do texto (escrita ou em áudio).")}[acao]
        _salvar(db, user, telefone, estado, dados, wid)
        return [_msg(frase)]
    mp = _cliente(db, user)
    if mp is None:
        return [_msg(SEM_TOKEN)]
    try:
        if acao == "ok":
            pagina = await mp.wiki_validar(wid)
            _salvar(db, user, telefone, "validado", dados, wid)
            return [_msg(f"✅ Validado: «{pagina.get('titulo')}». Daqui em diante eu respondo com ele.\n"
                         f"🔗 {pagina.get('link')}")]
        if acao == "descartar":
            await mp.wiki_descartar(wid)
            _salvar(db, user, telefone, "descartado", dados, wid)
            return [_msg("🗑️ Descartado. Fica no histórico do meuPlano, fora das respostas do bot.")]
        if acao.startswith("op") and acao[2:].isdigit():
            opcoes = dados.get("opcoes") or []
            i = int(acao[2:])
            if i >= len(opcoes):
                return [_msg("Essa opção não existe mais — nada foi feito.")]
            r = await mp.wiki_classificar(wid, {"campo": opcoes[i]["campo"], "id": str(opcoes[i]["id"])})
            return _saida_da_prova(db, user, telefone, r, r.get("resolucao"), [],
                                   {k: v for k, v in dados.items() if k != "opcoes"})
    except httpx.HTTPStatusError as ex:
        from app.services.integracoes import detalhe_do_upstream
        return [_msg(f"❌ O meuPlano recusou: {str(detalhe_do_upstream(ex.response) or ex.response.status_code)}")]
    except httpx.HTTPError:
        return [_msg("Não consegui falar com o meuPlano agora. Toque de novo daqui a pouco.")]
    return [_msg("Esse botão não é desta prova — nada foi feito.")]


def texto_de(saidas: list[dict]) -> str:
    return "\n\n".join(s["texto"] for s in saidas)


FERRAMENTAS = {"ensinar_bot": (ensinar_bot, FERRAMENTA)}
