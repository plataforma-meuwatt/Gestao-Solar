"""ENSINAR O BOT (10/12/2026): o procedimento do WhatsApp vira rascunho no wiki do meuPlano, com os anexos; a prova
(montada pelo código, relida de lá) vai a quem mandou com «Está certo» · «Corrigir» · «Descartar»; o "Está certo"
valida. A IA estrutura, o CÓDIGO confere que ela não inventou. IA, gateway e meuPlano de mentira."""

import json
from types import SimpleNamespace

import httpx
import pytest

from app.models.conversa_whatsapp import RegistroBot
from app.models.ensino_wiki import EnsinoWiki
from app.models.user import Perfil
from app.services import assistente
from app.services import assistente_fotos as fotos
from app.services import assistente_geracao as ger
from app.services import assistente_wiki as wiki
from app.services import vinculos
from tests.test_assistente_whatsapp import _conta, bot_local  # noqa: F401 (bot_local é fixture)

ORIGINAL = ("Ensina o bot: procedimento de programação das SKCs dos trackers. 1) desligar o disjuntor do tracker "
            "2) ligar o cabo USB na porta 3 da SKC 3) gravar com 24 V. Cuidado: nunca com o motor girando. "
            "Manual: https://exemplo.invalid/manual")
FIEL = {"titulo": "Programação das SKCs dos trackers", "categoria": "procedimento", "familia": "SKC",
        "tipo": "trackers",
        "conteudo": ("## Passos\n1. Desligar o disjuntor do tracker.\n2. Ligar o cabo USB na porta 3 da SKC.\n"
                     "3. Gravar com 24 V.\n## Avisos\n- Nunca com o motor girando.")}
INVENTADO = {**FIEL, "conteudo": FIEL["conteudo"].replace("24 V", "12 V").replace("porta 3", "porta COM4")}


def _erro(codigo, detalhe=""):
    req = httpx.Request("POST", "http://meuplano")
    return httpx.HTTPStatusError(str(codigo), request=req,
                                 response=httpx.Response(codigo, json={"detail": detalhe}, request=req))


class _MeuPlano:
    """O wiki de lá, de mentira: guarda o que chega e devolve a página como a rota real."""

    def __init__(self):
        self.paginas, self.anexos, self.links, self.chamadas = {}, [], [], []
        self.falha = None                    # exceção para a próxima chamada de ensinar
        self.recusar_anexo = {}              # nome → detalhe 422
        self.fora = False                    # o meuPlano em deploy: tudo 502
        self.mascarado = None                # o aviso_mascarado que a rota devolve

    def _pagina(self, wid):
        p = self.paginas[wid]
        return {**p, "anexos": [a for a in self.anexos if a["wiki"] == wid] + [
            {"tipo": "link", "url": u} for w, u in self.links if w == wid],
            "link": f"https://app.meuplano.solar/wiki/geral/{wid}"}

    async def wiki_ensinar(self, corpo):
        self.chamadas.append(("ensinar", corpo))
        if self.fora:
            raise _erro(502, "Bad Gateway")
        if self.falha is not None:
            e, self.falha = self.falha, None
            raise e
        wid = 40 + len(self.paginas)
        self.paginas[wid] = {"id": wid, "titulo": corpo["titulo"], "conteudo": corpo["conteudo"],
                             "texto_original": corpo["texto_original"], "situacao": "rascunho",
                             "classificacao": {"familia": "Solar SKC Ensaio", "modelo": "MODELO 1 (genérico), a "
                                               "confirmar", "tipo": "Tracker", "modelo_a_confirmar": True}}
        return {**self._pagina(wid), "resolucao": {"porque": ["«SKC» casou com a família SKC Ensaio pelo nome"],
                                                   "pergunta": None, "opcoes": []},
                "mascarados": [{"motivo": "senha", "onde": "texto"}] if self.mascarado else [],
                "aviso_mascarado": self.mascarado}

    async def wiki_pagina(self, wid):
        if self.fora:
            raise _erro(502, "Bad Gateway")
        return self._pagina(wid)

    async def wiki_anexar(self, wid, nome, conteudo, tipo, legenda):
        if self.fora:
            raise _erro(502, "Bad Gateway")
        if nome in self.recusar_anexo:
            raise _erro(422, self.recusar_anexo[nome])
        t = ("zip" if nome.endswith(".zip") else "executavel" if conteudo[:2] == b"MZ" else
             "video" if (tipo or "").startswith("video/") else "foto")
        risco = {"zip": "arquivo compactado: guardado sem abrir e sem antivírus",
                 "executavel": "programa executável: guardado sem abrir e sem antivírus"}.get(t)
        self.anexos.append({"wiki": wid, "tipo": t, "filename": nome, "risco": risco})
        return {"id": len(self.anexos), "tipo": t, "risco": risco}

    async def wiki_link(self, wid, url, legenda=None):
        if self.fora:
            raise _erro(502, "Bad Gateway")
        self.links.append((wid, url))
        return {"id": 1}

    async def wiki_validar(self, wid):
        self.chamadas.append(("validar", wid))
        self.paginas[wid]["situacao"] = "validado"
        return self._pagina(wid)

    async def wiki_descartar(self, wid):
        self.chamadas.append(("descartar", wid))
        self.paginas[wid]["situacao"] = "descartado"
        return self._pagina(wid)

    async def wiki_alterar(self, wid, corpo):
        self.chamadas.append(("alterar", wid, corpo))
        self.paginas[wid].update({k: v for k, v in corpo.items() if k in ("titulo", "conteudo", "texto_original")})
        return self._pagina(wid)

    async def wiki_classificar(self, wid, corpo):
        self.chamadas.append(("classificar", wid, corpo))
        return {**self._pagina(wid), "resolucao": {"porque": [], "pergunta": None, "opcoes": []}}


@pytest.fixture
def cenario(db, bot_local, monkeypatch):
    mp = _MeuPlano()
    fila: list[dict] = []
    monkeypatch.setattr(vinculos, "cliente_meuplano", lambda db_, uid, so_proprio=False: mp)

    async def _baixar(mid):
        if mid == 666:
            raise assistente.whatsapp.GatewayIndisponivel("O gateway não entregou o arquivo (413).", status=413)
        if mid >= 200:
            return b"MZ\x90\x00exe", "application/x-msdownload"
        if mid >= 100:
            return b"PK\x03\x04zip", "application/zip"
        return (b"\x00\x00\x00\x18ftypmp42", "video/mp4") if mid >= 50 else (b"\xff\xd8\xff", "image/jpeg")

    async def _nada(*a, **k):
        return None

    async def _llm(msgs, ferramentas=None, obrigatoria=False, **k):
        ultima = msgs[-1]
        if ultima["role"] == "tool":
            r = json.loads(ultima["content"])
            if "não disse" in (r.get("erro") or "").lower() and fila:
                return _chamar(fila.pop(0))
            return {"content": r.get("erro") or "Pronto."}
        bot_local.llm.append(ultima["content"])
        if ("ensina o bot" in ultima["content"].lower() or "correção do texto" in ultima["content"]) and fila:
            return _chamar(fila.pop(0))
        return {"content": "resposta da IA"}

    def _chamar(args):
        return {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "ensinar_bot", "arguments": json.dumps(args)}}]}

    monkeypatch.setattr(assistente.whatsapp, "baixar_midia", _baixar)
    monkeypatch.setattr(assistente, "_llm", _llm)
    monkeypatch.setattr(ger, "preparar", _nada)
    monkeypatch.setattr(fotos, "JUNTAR_S", 0)
    fotos._RECEBIDAS.clear()
    wiki._RECEBIDOS.clear()
    wiki._RECUSADAS.clear()
    return SimpleNamespace(mp=mp, fila=fila, bot=bot_local)


def _pessoa(db, perfil=Perfil.TECNICO):
    p = _conta(db, "kewyn", "+5517997367733")
    p.perfil = perfil
    db.commit()
    return p


def _texto(p, n, texto):
    return {"id": n, "telefone": p.telefone, "wa_id": "1", "tipo": "text", "texto": texto}


def _toque(p, n, botao):
    return {"id": n, "telefone": p.telefone, "wa_id": "1", "tipo": "interactive", "texto": "x", "botao": botao}


def _arquivo(p, n, nome, legenda=""):
    return {"id": n, "telefone": p.telefone, "wa_id": "1", "tipo": "document", "texto": None,
            "midia": {"mime": "application/zip", "nome": nome, "legenda": legenda}}


def _botoes(cen):
    return cen.bot.botoes[-1]


# --------------------------------------------------------------------------- fidelidade (pura)
def test_fiel_aceita_o_que_foi_dito_e_acusa_o_inventado():
    original = wiki._original_do_pedido(ORIGINAL)
    assert wiki.fiel(original, FIEL["titulo"] + "\n" + FIEL["conteudo"]) == []
    faltam = wiki.fiel(original, INVENTADO["conteudo"])
    assert "12" in faltam and "com4" in faltam
    assert wiki.fiel("gravar com 24V", "Gravar com 24 V") == []                  # o número colado vale


def test_links_nao_pegam_o_google_maps():
    assert wiki.links("veja https://exemplo.invalid/a e https://maps.app.goo.gl/x.") == ["https://exemplo.invalid/a"]


# --------------------------------------------------------------------------- ponta a ponta
async def test_texto_foto_zip_e_link_viram_rascunho_com_a_prova_e_o_esta_certo_valida(db, cenario):
    p = _pessoa(db)
    await assistente.atender({"id": 1, "telefone": p.telefone, "wa_id": "1", "tipo": "image", "texto": None,
                              "midia": {"mime": "image/jpeg", "legenda": ""}})
    await assistente.atender(_arquivo(p, 100, "pacote.zip"))          # sem legenda: guardado, com a pergunta curta
    assert "«pacote.zip»" in cenario.bot.enviados[-1] and "Quer guardar no wiki de quê?" in cenario.bot.enviados[-1]
    assert "não abro" not in cenario.bot.enviados[-1]
    assert db.query(EnsinoWiki).one().estado == "arquivos_soltos"      # no BANCO: sobrevive a um deploy
    cenario.fila.append(FIEL)
    await assistente.atender(_texto(p, 2, ORIGINAL))
    assert cenario.mp.chamadas, (cenario.bot.enviados, cenario.bot.llm)
    corpo = next(c for k, c in [(x[0], x[1]) for x in cenario.mp.chamadas] if k == "ensinar")
    assert corpo["texto_original"] == ORIGINAL and corpo["canal"] == "whatsapp" and corpo["origem_ref"] == "gs:wa:2"
    assert corpo["nomes"] == {"familia": "SKC", "tipo": "trackers"}
    assert sorted(a["filename"] for a in cenario.mp.anexos) == ["pacote.zip", "whatsapp-1.jpeg"]
    assert cenario.mp.links == [(40, "https://exemplo.invalid/manual")]
    prova = cenario.bot.enviados[-1]
    assert prova.startswith("📘 *Rascunho no wiki do meuPlano*") and "3 passo(s)" in prova
    assert "1. Desligar o disjuntor do tracker." in prova and "⚠️ Nunca com o motor girando." in prova
    assert "Modelo: MODELO 1 (genérico), a confirmar" in prova and "casou com a família SKC Ensaio" in prova
    assert "📎 3 anexo(s)" in prova and "https://app.meuplano.solar/wiki/geral/40" in prova
    assert [b.split(":")[-1] for b in _botoes(cenario)] == ["ok", "corrigir", "descartar"]
    assert fotos.recebidas(p.telefone) == [] and wiki.recebidos(p.telefone) == []   # anexados saem da memória
    ok = _botoes(cenario)[0]
    await assistente.atender(_toque(p, 3, ok))
    assert ("validar", 40) in cenario.mp.chamadas and cenario.bot.enviados[-1].startswith("✅ Validado")
    await assistente.atender(_toque(p, 4, ok))                         # a mesma prova, de novo: o tok mudou
    assert "prova antiga" in cenario.bot.enviados[-1]
    assert [c for c in cenario.mp.chamadas if c[0] == "validar"] == [("validar", 40)]
    log = db.query(RegistroBot).order_by(RegistroBot.id.desc()).first()
    assert log.ferramentas and "ensinar_bot" in log.ferramentas


async def test_a_estrutura_inventada_e_recusada_e_na_segunda_grava_so_o_original(db, cenario):
    p = _pessoa(db)
    cenario.fila.extend([INVENTADO, INVENTADO])
    await assistente.atender(_texto(p, 1, ORIGINAL))
    corpo = [c for c in cenario.mp.chamadas if c[0] == "ensinar"][0][1]
    assert corpo["conteudo"] == ORIGINAL                               # só o original, nada inventado


async def test_a_estrutura_corrigida_na_segunda_vez_e_gravada(db, cenario):
    p = _pessoa(db)
    cenario.fila.extend([INVENTADO, FIEL])
    await assistente.atender(_texto(p, 1, ORIGINAL))
    assert [c for c in cenario.mp.chamadas if c[0] == "ensinar"][0][1]["conteudo"] == FIEL["conteudo"]


async def test_dono_de_usina_nao_tem_a_ferramenta(db, cenario):
    p = _pessoa(db, Perfil.CLIENTE)
    assert "ensinar_bot" not in assistente.permitidas(p)
    assert "ensinar_bot" in assistente.permitidas(_pessoa_outra(db))


def _pessoa_outra(db):
    q = _conta(db, "gerente", "+5517990000001")
    q.perfil = Perfil.GESTOR_EMPRESA
    db.commit()
    return q


async def test_sem_permissao_no_meuplano_a_frase_da_equipe(db, cenario):
    p = _pessoa(db)
    cenario.mp.falha = _erro(403, "Sem permissão")
    cenario.fila.append(FIEL)
    await assistente.atender(_texto(p, 1, ORIGINAL))
    assert wiki.SEM_PERMISSAO in cenario.bot.enviados[-1]
    assert db.query(EnsinoWiki).count() == 0


async def test_meuplano_fora_guarda_o_texto_cifrado_e_tentar_de_novo_recupera(db, cenario):
    p = _pessoa(db)
    cenario.mp.falha = httpx.ConnectError("fora")
    cenario.fila.append(FIEL)
    await assistente.atender(_texto(p, 1, ORIGINAL))
    assert cenario.bot.enviados[-1].startswith("⏳ O meuPlano está fora do ar agora")
    assert "Guardei o seu texto" in cenario.bot.enviados[-1]
    e = db.query(EnsinoWiki).one()
    assert e.estado == "aguardando_meuplano" and "SKC" not in e.dados_cifrados    # cifrado
    await assistente.atender(_texto(p, 2, "tentar de novo"))
    assert len([c for c in cenario.mp.chamadas if c[0] == "ensinar"]) == 2
    assert cenario.bot.enviados[-1].startswith("📘") and "Correção" not in cenario.bot.enviados[-1]


async def test_anexo_recusado_e_arquivo_grande_aparecem_na_prova(db, cenario):
    p = _pessoa(db)
    cenario.mp.recusar_anexo["foto.zip"] = "«foto.zip» não foi anexado: o conteúdo é um ZIP, não uma imagem."
    await assistente.atender(_arquivo(p, 101, "foto.zip"))
    await assistente.atender(_arquivo(p, 666, "grande.zip"))
    cenario.fila.append(FIEL)
    await assistente.atender(_texto(p, 2, ORIGINAL))
    prova = cenario.bot.enviados[-1]
    assert "Não entraram:" in prova and "o conteúdo é um ZIP, não uma imagem" in prova
    assert "«grande.zip»: passa de 16 MB" in prova and "Mande o LINK" in prova


async def test_corrigir_titulo_e_texto_e_descartar(db, cenario):
    p = _pessoa(db)
    cenario.fila.append(FIEL)
    await assistente.atender(_texto(p, 1, ORIGINAL))
    await assistente.atender(_toque(p, 2, _botoes(cenario)[1]))             # Corrigir
    assert cenario.bot.tipos[-1][1] == ["Título", "Classificação", "Texto"]
    await assistente.atender(_toque(p, 3, _botoes(cenario)[0]))             # Título
    await assistente.atender(_texto(p, 4, "SKC: como programar"))
    alt = [c for c in cenario.mp.chamadas if c[0] == "alterar"][-1]
    assert alt[2] == {"titulo": "SKC: como programar", "canal": "whatsapp", "motivo": "corrigido_titulo"}
    assert "*SKC: como programar*" in cenario.bot.enviados[-1]
    # o texto: a correção vai à IA com o original, e a estrutura nova é conferida contra os dois
    await assistente.atender(_toque(p, 5, _botoes(cenario)[1]))
    await assistente.atender(_toque(p, 6, _botoes(cenario)[2]))             # Texto
    cenario.fila.append({**FIEL, "wiki_id": 40,
                         "conteudo": FIEL["conteudo"].replace("24 V", "48 V")})
    await assistente.atender(_texto(p, 7, "é 48 V, não 24"))
    assert "correção do texto da página 40" in cenario.bot.llm[-1]
    alt = [c for c in cenario.mp.chamadas if c[0] == "alterar"][-1][2]
    assert "48 V" in alt["conteudo"] and alt["motivo"] == "corrigido_texto"
    assert alt["texto_original"].endswith("Correção: é 48 V, não 24")
    await assistente.atender(_toque(p, 8, _botoes(cenario)[2]))             # Descartar
    assert ("descartar", 40) in cenario.mp.chamadas and cenario.bot.enviados[-1].startswith("🗑️ Descartado")


async def test_arquivo_sem_ensino_continua_com_a_resposta_de_sempre_e_a_foto_segue_em_anexar_fotos(db, cenario):
    p = _pessoa(db)
    await assistente.atender(_arquivo(p, 102, "planilha.zip"))
    assert cenario.mp.chamadas == [] and "«planilha.zip»" in cenario.bot.enviados[-1]
    await assistente.atender(_texto(p, 3, "qual a geração de hoje?"))
    assert cenario.mp.chamadas == [] and cenario.bot.enviados[-1].startswith("resposta da IA")


# --------------------------------------------------------------------------- o caso do Renan (10/12/2026, 13:00)
SKC = ("Ensina o bot: programação das SKCs dos trackers de Ibitinga. 1) Abrir o C:\\SKC\\Service Console\\SKC.exe "
       "v2.3.1 2) conectar o cabo RS-232 na COM3 a 9600 baud 3) no prompt digitar `skc --write cfg.ini` "
       "4) conferir o IP 192.168.0.10:502")
SKC_FIEL = {"titulo": "Programação das SKCs dos trackers de Ibitinga", "categoria": "procedimento",
            "familia": "SKC", "tipo": "trackers", "usina": "Ibitinga",
            "conteudo": "## Passos\n1. Abrir o SKC.exe v2.3.1.\n2. Cabo RS-232 na COM3 a 9600 baud.\n"
                        "3. Digitar `skc --write cfg.ini`.\n4. Conferir o IP 192.168.0.10:502."}


async def test_zip_e_exe_soltos_e_depois_o_assunto_viram_uma_pagina_com_a_marca_de_risco(db, cenario):
    p = _pessoa(db, Perfil.GESTOR_EMPRESA)
    await assistente.atender(_arquivo(p, 100, "Drives RS-232.zip"))
    assert "Quer guardar no wiki de quê?" in cenario.bot.enviados[-1]
    await assistente.atender({**_arquivo(p, 200, "SKC_Service_Console.exe"),
                              "midia": {"mime": "application/x-msdownload", "nome": "SKC_Service_Console.exe"}})
    assert cenario.bot.enviados[-1] == "📎 Guardei «SKC_Service_Console.exe» junto."
    wiki._RECEBIDOS.clear()                                            # um deploy do GS: a memória se vai, o banco fica
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 3, SKC))
    assert "guardados à espera de um assunto do wiki" in cenario.bot.llm[-1]
    corpo = [c for c in cenario.mp.chamadas if c[0] == "ensinar"][0][1]
    assert corpo["texto_original"] == SKC
    assert [(a["filename"], a["tipo"]) for a in cenario.mp.anexos] == [("Drives RS-232.zip", "zip"),
                                                                       ("SKC_Service_Console.exe", "executavel")]
    prova = cenario.bot.enviados[-1]
    assert "programa «SKC_Service_Console.exe» (⚠️ programa executável" in prova
    assert "ZIP «Drives RS-232.zip» (⚠️ arquivo compactado" in prova


async def test_o_que_chega_depois_da_prova_entra_na_mesma_pagina_e_o_video_pergunta_pelo_seletor(db, cenario,
                                                                                                  monkeypatch):
    p = _pessoa(db)

    async def _os(db_, user, mp):
        return {"id": 9001, "os_id": 2097, "plant_name": "Ibitinga"}
    monkeypatch.setattr(fotos, "os_atual", _os)
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 1, SKC))
    prova_tok = _botoes(cenario)[0]
    await assistente.atender(_arquivo(p, 101, "Drives RS-232.zip"))      # sem frase: entra já na página aberta
    assert cenario.bot.enviados[-1].startswith("📎 Entrou na página «Programação das SKCs dos trackers de Ibitinga»")
    await assistente.atender(_texto(p, 2, "https://exemplo.invalid/manual-skc.pdf"))
    assert cenario.mp.links[-1] == (40, "https://exemplo.invalid/manual-skc.pdf")
    await assistente.atender({"id": 51, "telefone": p.telefone, "wa_id": "1", "tipo": "video", "texto": None,
                              "midia": {"mime": "video/mp4", "legenda": ""}})
    assert "Onde guardo 1 vídeo(s)?" in cenario.bot.enviados[-1] and "OS 2097 de Ibitinga" in cenario.bot.enviados[-1]
    sel = _botoes(cenario)
    assert [b.split(":")[-1] for b in sel] == ["mw", "mo", "mx"]
    await assistente.atender(_toque(p, 3, sel[0]))                       # No wiki: salvo já, sem pedir de novo
    assert cenario.mp.anexos[-1]["tipo"] == "video" and cenario.bot.enviados[-1].startswith("📎 Entrou na página")
    assert "• vídeo «whatsapp-51.mp4»" in cenario.bot.enviados[-1]
    assert fotos.recebidas(p.telefone) == []
    await assistente.atender(_toque(p, 4, prova_tok))                    # a prova segue valendo depois do seletor
    assert ("validar", 40) in cenario.mp.chamadas


async def test_video_para_a_os_do_dia_vai_a_ia_com_o_alvo(db, cenario, monkeypatch):
    p = _pessoa(db)

    async def _os(db_, user, mp):
        return {"id": 9001, "os_id": 2097, "plant_name": "Ibitinga"}
    monkeypatch.setattr(fotos, "os_atual", _os)
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 1, SKC))
    await assistente.atender({"id": 52, "telefone": p.telefone, "wa_id": "1", "tipo": "video", "texto": None,
                              "midia": {"mime": "video/mp4", "legenda": ""}})
    await assistente.atender(_toque(p, 2, _botoes(cenario)[1]))
    assert "Anexar na OS 2097, tarefa 9001" in cenario.bot.llm[-1]


async def test_meuplano_em_deploy_guarda_no_banco_e_a_volta_de_um_minuto_salva_e_manda_a_prova(db, cenario):
    from datetime import UTC, datetime, timedelta
    p = _pessoa(db)
    await assistente.atender(_arquivo(p, 100, "Drives RS-232.zip"))
    cenario.mp.fora = True
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 2, SKC))
    assert cenario.bot.enviados[-1].startswith("⏳ O meuPlano está fora do ar agora") and "1 anexo(s)" in \
        cenario.bot.enviados[-1]
    await assistente.atender({**_arquivo(p, 200, "SKC_Service_Console.exe")})     # chega durante: vai junto
    assert "vai quando o meuPlano voltar" in cenario.bot.enviados[-1]
    wiki._RECEBIDOS.clear()
    fotos._RECEBIDAS.clear()                                           # deploy do GS no meio: só o banco sabe
    assert await wiki.reenviar_pendentes(db) == 0                      # ainda não é a hora
    e = db.query(EnsinoWiki).one()
    d = json.loads(wiki.cripto.decifrar(e.dados_cifrados))
    d["proxima_em"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    e.dados_cifrados = wiki.cripto.cifrar(json.dumps(d))
    db.commit()
    assert await wiki.reenviar_pendentes(db) == 1                      # ainda fora: reagenda, sem mensagem nova
    assert db.query(EnsinoWiki).one().estado == "aguardando_meuplano"
    cenario.mp.fora = False
    e = db.query(EnsinoWiki).one()
    d = json.loads(wiki.cripto.decifrar(e.dados_cifrados))
    assert d["tentativas"] == 1
    d["proxima_em"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    e.dados_cifrados = wiki.cripto.cifrar(json.dumps(d))
    db.commit()
    assert await wiki.reenviar_pendentes(db) == 1
    assert cenario.bot.enviados[-1].startswith("📘 *Rascunho no wiki do meuPlano*")
    assert sorted(a["filename"] for a in cenario.mp.anexos) == ["Drives RS-232.zip", "SKC_Service_Console.exe"]
    assert db.query(EnsinoWiki).one().estado == "prova"
    assert len([c for c in cenario.mp.chamadas if c[0] == "ensinar"]) == 3   # 2 fora + 1 que salvou
    log = db.query(RegistroBot).order_by(RegistroBot.id.desc()).first()
    assert log.pergunta.startswith("[⏳") and "ensinar_bot" in log.ferramentas


async def test_desiste_depois_das_esperas_e_avisa(db, cenario):
    from datetime import UTC, datetime, timedelta
    p = _pessoa(db)
    cenario.mp.fora = True
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 2, SKC))
    for _ in wiki.ESPERAS_S:
        e = db.query(EnsinoWiki).one()
        d = json.loads(wiki.cripto.decifrar(e.dados_cifrados))
        d["proxima_em"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        e.dados_cifrados = wiki.cripto.cifrar(json.dumps(d))
        db.commit()
        await wiki.reenviar_pendentes(db)
    assert cenario.bot.enviados[-1] == wiki.DESISTI
    cenario.mp.fora = False
    await assistente.atender(_texto(p, 3, "tentar de novo"))
    assert cenario.bot.enviados[-1].startswith("📘")


async def test_so_credencial_e_a_frase_de_la_e_os_arquivos_ficam_guardados(db, cenario):
    p = _pessoa(db)
    await assistente.atender(_arquivo(p, 100, "Drives RS-232.zip"))
    cenario.mp.falha = _erro(400, "O texto é só uma credencial: cadastre em Acessos da usina.")
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 2, SKC))
    assert cenario.bot.enviados[-1].startswith("❌ O meuPlano não gravou: O texto é só uma credencial")
    assert "Guardei 1 anexo(s)" in cenario.bot.enviados[-1]
    assert len([c for c in cenario.mp.chamadas if c[0] == "ensinar"]) == 1        # a IA não tenta três vezes
    assert db.query(EnsinoWiki).one().estado == "arquivos_soltos"


async def test_a_prova_diz_o_que_o_meuplano_mascarou(db, cenario):
    p = _pessoa(db)
    cenario.mp.mascarado = "Tirei do texto 1 credencial (senha), guardada como •••• — cadastre em Acessos da usina."
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 2, SKC + " A senha do SKC: 4821"))
    assert "🔒 Tirei do texto 1 credencial" in cenario.bot.enviados[-1]


async def test_meuplano_cai_com_a_pagina_aberta_e_o_novo_ensino_leva_o_que_esperava(db, cenario):
    """O ensaio local de 10/12: o ZIP chegou com a página anterior aberta e o meuPlano fora; o «ensina o bot» seguinte
    o leva (chegou há pouco: é deste aprendizado), e nada se perde."""
    p = _pessoa(db)
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 1, SKC))
    cenario.mp.fora = True
    await assistente.atender(_arquivo(p, 101, "Drives RS-232.zip"))
    assert cenario.bot.enviados[-1].startswith("⏳ O meuPlano saiu do ar no meio do envio: faltam 1 anexo(s) da página")
    await assistente.atender({**_texto(p, 2, "https://exemplo.invalid/firmware")})
    cenario.fila.append(SKC_FIEL)
    await assistente.atender(_texto(p, 3, SKC.replace("programação", "reprogramação")))
    d = json.loads(wiki.cripto.decifrar(db.query(EnsinoWiki).one().dados_cifrados))
    assert [r["nome"] for r in d["arquivos"]] == ["Drives RS-232.zip"]
    assert "https://exemplo.invalid/firmware" in d["links"] and not d.get("wiki_id")


def _dados_do_ensino():
    return {"args": {"titulo": "Programação da SKC", "conteudo": "1. Conecte o cabo RS-232."},
            "original": "programação da SKC: conecte o cabo RS-232", "origem": "whatsapp:1"}


async def test_pagina_que_ja_existe_e_atualizada_e_nao_criada_de_novo(db, cenario):
    """O meuPlano (11/12/2026): o mesmo título na mesma usina = 409 com o nº; o bot criava a 108 igual à 107."""
    p = _pessoa(db)
    cenario.mp.paginas[107] = {"id": 107, "titulo": "Programação da SKC", "conteudo": "velho", "texto_original": "",
                               "situacao": "rascunho", "classificacao": {}}
    cenario.mp.falha = _erro(409, "Já existe a página «Programação da SKC» (nº 107): atualize ela (PATCH /wiki/general/107)")
    saidas = await wiki.levar(db, p, p.telefone, cenario.mp, _dados_do_ensino())
    assert ("alterar", 107) == cenario.mp.chamadas[-1][:2] and list(cenario.mp.paginas) == [107]
    assert cenario.mp.paginas[107]["conteudo"] == "1. Conecte o cabo RS-232." and "não gravou" not in str(saidas)


async def test_recusa_ao_reler_a_pagina_nao_vira_fora_do_ar(db, cenario):
    """11/12/2026: um 400 do meuPlano ao reler a página virou "saiu do ar no meio do envio: faltam 0 anexo(s)"."""
    p = _pessoa(db)

    async def _recusa(wid):
        raise _erro(400, "owner_type inválido: general")
    cenario.mp.wiki_pagina = _recusa
    texto = str(await wiki.levar(db, p, p.telefone, cenario.mp, _dados_do_ensino()))
    assert "saiu do ar" not in texto and "faltam 0" not in texto and "owner_type inválido" in texto
    assert db.query(EnsinoWiki).one().estado not in wiki.AGUARDANDO       # não fica tentando de novo um 4xx
