#!/usr/bin/env python3
"""PALIATIVO (04/11/2026, pedido do Renan: "use o terminal da VM de IA para rodar essas coisas temporariamente"):
a IA do meuPlano (assistente do site/app, bot) e a do bot do Gestão Solar pelo Claude DESTA VM, enquanto a conta
da DeepSeek — a MESMA chave …4643 nos dois — está sem saldo (402).

Fala o dialeto que os dois já usam (POST /v1/chat/completions da OpenAI, com ferramentas) e responde com
`claude -p` (login desta VM; NENHUMA ferramenta do Claude Code: `--tools ""`). As ferramentas do sistema vão no
prompt (enxutas: sem `title`, sem espaço); a resposta é um JSON fixo, lido do texto, que vira `tool_calls`, como a
DeepSeek devolveria. Sem `--json-schema` de propósito: com ele o Claude Code dá DUAS voltas (≈360 mil tokens de
entrada por chamada no meuPlano, medido em 04/11/2026). O sistema
que chamou executa as ferramentas e manda o resultado na chamada seguinte — aqui nada é executado.

Caminho: contêiner na KingHost → http://10.0.1.1:18080/llm/v1/chat/completions (túnel reverso `tunel-bot`) →
`bot-filtro` (127.0.0.1:18080, repassa só /llm/*) → este serviço (127.0.0.1:18090). Quem chama manda
`Authorization: Bearer <chave>`, a de /root/.segredos/llm-paliativo-chave (posta como DEEPSEEK_API_KEY nos dois
apps do Coolify, com LLM_BASE_URL apontando para cá). Gasta do limite da assinatura dos terminais.

  llm-claude.py                      serviço (llm-claude.service)
  llm-claude.py --teste corpo.json   uma chamada, sem HTTP (imprime a resposta e o tempo)
  llm-claude.py --confere            confere o leitor da resposta (sem chamar o modelo)

⚠️ DESDE 06/11/2026 O TERMOVISION TAMBÉM USA ESTE SERVIÇO, e não como paliativo: é a "IA do sistema" que o
administrador libera por empresa (repo termosolar, `src/tv_core/ia.py`; no Coolify do termovision-cliente,
TV_IA_SISTEMA_URL=http://10.0.1.1:18080/llm/v1 e TV_IA_SISTEMA_CHAVE = a chave daqui). Desligar este serviço deixa as
empresas com a IA do sistema sem IA: só com o OK do Renan.

DESLIGAR (meuPlano e Gestão Solar) quando a DeepSeek tiver saldo: devolver DEEPSEEK_API_KEY e LLM_BASE_URL dos dois apps a partir de
/root/.segredos/llm-paliativo-backup.json, reiniciar os dois e `systemctl disable --now llm-claude`.
"""
import hmac
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid

# A 2ª ponte (VM do Gabriel, srvmwhelpoer, 10/12/2026: "Origem da IA" do Gestão Solar): o MESMO código, com o login
# Claude DESTA VM; só o endereço, a chave e a pasta vêm do ambiente (o padrão continua o da srvclaude).
HOST = os.getenv("LLM_CLAUDE_HOST", "127.0.0.1")
PORTA = int(os.getenv("LLM_CLAUDE_PORTA", "18090"))
CHAVE = os.getenv("LLM_CLAUDE_CHAVE", "/root/.segredos/llm-paliativo-chave")
CWD = os.getenv("LLM_CLAUDE_CWD", "/root/llm-claude")   # pasta vazia: nenhum CLAUDE.md de projeto entra no contexto
SAUDE_CACHE_S = int(os.getenv("LLM_CLAUDE_SAUDE_CACHE_S", "60"))   # a sonda não gasta a assinatura a cada pedido
MODELO = os.getenv("LLM_CLAUDE_MODELO", "sonnet")
# esforço das CONVERSAS (bot e assistente): "low" (dono, 07/11/2026: "coloca o bot em low"; medido ~20% mais rápido com a
# mesma resposta). O pedido longo (relatório com IA, que manda X-Teto-S acima do teto) fica no padrão do modelo.
ESFORCO = os.getenv("LLM_CLAUDE_ESFORCO", "low")
TETO_S = int(os.getenv("LLM_CLAUDE_TETO_S", "85"))   # o bot do Gestão Solar desiste em 90 s
TETO_MAX_S = 240     # quem roda em segundo plano (o relatório com IA do meuPlano) pede mais pelo X-Teto-S
VAGAS_N = int(os.getenv("LLM_CLAUDE_VAGAS", "3"))   # 4 vCPU: no máximo 3 `claude` juntos
VAGAS = threading.Semaphore(VAGAS_N)
MIN_RODAR_S = 20          # com menos que isto do teto, nem começa: o `claude` não termina a tempo
# Sem a telemetria do Claude Code: ela custava 3,5 s por chamada FORA da IA (abrir e fechar o `claude`), 0,5 s sem ela
# (medido em 05/11/2026 com o mesmo comando daqui; o bot faz de 4 a 10 chamadas por resposta)
ENV_CLAUDE = dict(os.environ, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")


class Lotado(Exception):
    """As vagas ficaram ocupadas até perto do teto de quem chamou (vira 503)."""
MAX_CORPO = 12_000_000    # as imagens dos fatos relevantes do relatório com IA (até 6, ~1568 px) vêm em base64



def _enxuto(x):
    """O JSON Schema das ferramentas sem o que só pesa: `title` (o pydantic põe em todo campo) e `default: null`."""
    if isinstance(x, dict):
        return {k: _enxuto(v) for k, v in x.items() if k != "title" and not (k == "default" and v is None)}
    if isinstance(x, list):
        return [_enxuto(v) for v in x]
    return x


def _reparar(s: str) -> str | None:
    """JSON quase certo: aspas sem escape dentro de um texto ("Potência "diária" de PF") — o erro "Expecting ','
    delimiter" que derrubava a mensagem (17/11/2026, duas vezes no mesmo caractere: repetir o pedido não resolvia).
    Escapa a aspa logo antes do erro, até 8 vezes."""
    for _ in range(8):
        try:
            json.loads(s)
            return s
        except json.JSONDecodeError as e:
            if e.msg not in ("Expecting ',' delimiter", "Expecting ':' delimiter"):
                return None
            q = s.rfind('"', 0, e.pos)
            if q <= 0:
                return None
            s = s[:q] + '\\"' + s[q + 1:]
    return None


def _json_da_resposta(bruto: str) -> dict:
    s = (bruto or "").strip()
    if s.startswith("```"):
        s = s.strip("`").removeprefix("json").strip()
    if "{" not in s:
        return {"tipo": "mensagem", "texto": s}
    # o modelo às vezes manda MAIS de um objeto, um atrás do outro, apesar da regra "UM objeto" (05/11/2026: o
    # "Extra data" derrubava a resposta inteira com 502). Vale o 1º que chama ferramenta — o que vem depois dele foi
    # escrito sem o resultado, que seria inventado —, senão o 1º.
    objs, i, dec = [], s.index("{"), json.JSONDecoder()
    while i != -1:
        try:
            o, fim = dec.raw_decode(s, i)
        except ValueError:
            if objs:
                break
            consertado = _reparar(s[i:s.rfind("}") + 1])
            if consertado is None:
                raise
            print("aviso: JSON com aspas sem escape: consertado", flush=True)
            objs.append(json.loads(consertado))
            break
        if isinstance(o, dict):
            objs.append(o)
        i = s.find("{", fim)
    if not objs:
        raise ValueError("resposta sem objeto JSON")
    chama = [o for o in objs if o.get("tipo") == "ferramentas" and o.get("chamadas")]
    escolhido = chama[0] if chama else objs[0]
    if len(objs) > 1:
        print(f"aviso: {len(objs)} objetos JSON na resposta ({', '.join(str(o.get('tipo', 'próprio')) for o in objs)}); "
              f"valeu o {objs.index(escolhido) + 1}º", flush=True)
    return escolhido


def _texto(conteudo) -> str:
    if isinstance(conteudo, list):          # partes (texto + imagem): a imagem não passa por aqui
        return "\n".join(p.get("text", "") if p.get("type") == "text" else "[imagem não disponível neste modo]"
                         for p in conteudo if isinstance(p, dict))
    return conteudo or ""


def _montar(corpo: dict):
    """(sistema, conversa, imagens) para o `claude -p` a partir do corpo da OpenAI. As IMAGENS da pessoa (partes
    `image_url` com `data:image/...;base64,`, 04/11/2026: os prints dos fatos relevantes do relatório com IA) saem do
    texto — fica a marca "[imagem N]" no lugar — e vão ao Claude como imagem."""
    msgs = corpo.get("messages") or []
    imagens = []

    def da_pessoa(conteudo) -> str:
        if not isinstance(conteudo, list):
            return conteudo or ""
        out = []
        for p in conteudo:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "text":
                out.append(p.get("text", ""))
            elif p.get("type") == "image_url":
                url = str((p.get("image_url") or {}).get("url") or "")
                if url.startswith("data:image/") and ";base64," in url:
                    tipo, dado = url[5:].split(";base64,", 1)
                    imagens.append((tipo, dado))
                    out.append(f"[imagem {len(imagens)} — vai junto desta mensagem]")
                else:
                    out.append("[imagem por link: não disponível neste modo]")
        return "\n".join(out)

    ferramentas = [t.get("function") or t for t in (corpo.get("tools") or [])]
    escolha = corpo.get("tool_choice") or "auto"
    if escolha == "none":
        ferramentas = []
    nomes = {}
    partes = []
    for m in msgs:
        papel = m.get("role")
        if papel == "system":
            continue
        if papel == "user":
            partes.append(f"### PESSOA\n{da_pessoa(m.get('content'))}")
        elif papel == "assistant":
            if _texto(m.get("content")).strip():
                partes.append(f"### VOCÊ (assistente)\n{_texto(m.get('content'))}")
            for c in m.get("tool_calls") or []:
                f = c.get("function") or {}
                nomes[c.get("id")] = f.get("name")
                partes.append(f"### VOCÊ chamou a ferramenta {f.get('name')} (id {c.get('id')})\n"
                              f"argumentos: {f.get('arguments') or '{}'}")
        elif papel == "tool":
            nome = nomes.get(m.get("tool_call_id")) or m.get("name") or "?"
            partes.append(f"### RESULTADO da ferramenta {nome} (id {m.get('tool_call_id')})\n{_texto(m.get('content'))}")
    sistema_orig = "\n\n".join(_texto(m.get("content")) for m in msgs if m.get("role") == "system")
    if isinstance(escolha, dict):
        regra = f"Nesta resposta você DEVE chamar a ferramenta {(escolha.get('function') or {}).get('name')}."
    elif escolha == "required":
        regra = "Nesta resposta você DEVE chamar ao menos uma ferramenta (tipo \"ferramentas\")."
    elif not ferramentas:
        regra = "Nesta resposta NÃO chame ferramenta: responda à pessoa (tipo \"mensagem\")."
    else:
        regra = ("Chame ferramentas quando precisar de dado ou de ação; quando já puder responder, responda "
                 "(tipo \"mensagem\").")
    sistema = (
        "Você é o modelo de linguagem por trás de uma API de chat de um sistema de manutenção de usinas solares. "
        "Siga as INSTRUÇÕES DO SISTEMA abaixo como se fossem suas.\n\n"
        "=== INSTRUÇÕES DO SISTEMA ===\n" + sistema_orig
        + ("\n\n=== FERRAMENTAS DO SISTEMA (nome, descrição e parâmetros em JSON Schema) ===\n"
           + json.dumps(_enxuto(ferramentas), ensure_ascii=False, separators=(",", ":")) if ferramentas else "")
        + "\n\n=== COMO RESPONDER ===\n"
          "Você NÃO executa nada: quem executa as ferramentas é o sistema, que devolve o resultado na próxima "
          "mensagem (\"RESULTADO da ferramenta\"). Nunca invente resultado de ferramenta.\n"
          "Responda SEMPRE com UM objeto JSON e nada mais (sem texto antes ou depois, sem bloco de código):\n"
          "- para falar com a pessoa: {\"tipo\": \"mensagem\", \"texto\": \"...\"}\n"
          "- para chamar ferramentas: {\"tipo\": \"ferramentas\", \"chamadas\": [{\"nome\": \"<nome exato da lista>\", "
          "\"argumentos\": {...}}]} — os argumentos seguem o JSON Schema da ferramenta; pode chamar várias de uma vez "
          "quando não dependem uma da outra.\n" + regra)
    conversa = "\n\n".join(partes) or "### PESSOA\n(sem mensagem)"
    conversa += "\n\n### AGORA\nResponda à última mensagem acima: só o objeto JSON."
    return sistema, conversa, imagens


def _resultado_do_stream(stdout: str) -> dict:
    """A linha `{"type": "result", ...}` da saída stream-json — os mesmos campos da saída json."""
    for linha in reversed((stdout or "").splitlines()):
        linha = linha.strip()
        if linha.startswith("{"):
            try:
                e = json.loads(linha)
            except ValueError:
                continue
            if e.get("type") == "result":
                return e
    raise RuntimeError(f"claude -p sem resultado: {(stdout or '')[-300:]}")


def completar(corpo: dict, teto_s: int = TETO_S) -> dict:
    sistema, conversa, imagens = _montar(corpo)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", dir=CWD, delete=False, encoding="utf-8") as f:
        f.write(sistema)
        arq = f.name
    base = ["claude", "-p", "--tools", "", "--model", MODELO, "--system-prompt-file", arq,
            "--no-session-persistence", "--setting-sources", ""]
    if ESFORCO and teto_s <= TETO_S:
        base += ["--effort", ESFORCO]
    if imagens:        # imagem só entra pela entrada stream-json (blocos de conteúdo, como na API)
        cmd = base + ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
        entrada = json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": conversa}] + [
            {"type": "image", "source": {"type": "base64", "media_type": t, "data": d}} for t, d in imagens]}})
    else:
        cmd, entrada = base + ["--output-format", "json"], conversa
    t0 = time.monotonic()

    def rodar() -> dict:
        # a espera pela vaga CONTA no teto (revisão adversarial, 05/11/2026): quem chamou desiste no teto dele (o bot em
        # 90 s); sem prazo aqui, o pedido abandonado ainda rodava o `claude` quando a vaga abria, gastando a assinatura
        # e alongando a fila de quem ainda espera
        if not VAGAS.acquire(timeout=max(0, teto_s - (time.monotonic() - t0) - MIN_RODAR_S)):
            raise Lotado(f"as {VAGAS_N} vagas da IA ficaram ocupadas: tente de novo em instantes")
        try:
            r = subprocess.run(cmd, input=entrada, capture_output=True, text=True, cwd=CWD, env=ENV_CLAUDE,
                               timeout=teto_s - (time.monotonic() - t0))
        finally:
            VAGAS.release()
        if r.returncode != 0:
            raise RuntimeError(f"claude -p saiu com {r.returncode}: {(r.stderr or r.stdout)[-400:]}")
        saida = _resultado_do_stream(r.stdout) if imagens else json.loads(r.stdout)
        if saida.get("is_error"):
            raise RuntimeError(f"claude -p: {str(saida.get('result'))[:300]}")
        return saida

    try:
        saida = rodar()
        try:
            estr = _json_da_resposta(saida.get("result"))
        except ValueError as e:
            # JSON torto (17/11/2026: uma vírgula faltando nos argumentos aninhados do gráfico do bot do Gestão Solar
            # virava 502 e a mensagem inteira caía): uma 2ª vez, se o teto deixa
            if teto_s - (time.monotonic() - t0) < MIN_RODAR_S + 10:
                raise
            print(f"aviso: resposta sem JSON válido ({str(e)[:80]}): 2ª tentativa", flush=True)
            with open(arq, "a", encoding="utf-8") as f:
                f.write(f"\n\nATENÇÃO: a sua resposta anterior não era JSON válido ({str(e)[:80]}). Responda de novo "
                        "com UM objeto JSON válido: aspas dentro de texto escapadas (\\\"), nada de aspas soltas.")
            saida = rodar()
            estr = _json_da_resposta(saida.get("result"))
    finally:
        os.unlink(arq)
    dur = time.monotonic() - t0
    if estr.get("tipo") == "ferramentas" and estr.get("chamadas"):
        msg = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"call_{uuid.uuid4().hex[:24]}", "type": "function",
             "function": {"name": c.get("nome"), "arguments": json.dumps(c.get("argumentos") or {}, ensure_ascii=False)}}
            for c in estr["chamadas"]]}
        fim = "tool_calls"
    elif "tipo" not in estr and "texto" not in estr:
        # quem chamou pediu um JSON PRÓPRIO (ex.: o relatório com IA do meuPlano, 04/11/2026) e o modelo respondeu
        # nele, sem o envelope daqui: vai inteiro no content — como a DeepSeek devolve com response_format json
        msg, fim = {"role": "assistant", "content": json.dumps(estr, ensure_ascii=False)}, "stop"
    else:
        msg, fim = {"role": "assistant", "content": estr.get("texto") or ""}, "stop"
    uso = saida.get("usage") or {}
    entrada = sum(int(uso.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    print(f"{MODELO}/{ESFORCO if ESFORCO and teto_s <= TETO_S else 'padrão'} {fim} {len(msg.get('tool_calls') or [])} chamada(s) · {len(imagens)} imagem(ns) · {dur:.1f}s "
          f"(IA {int(saida.get('duration_ms') or 0) / 1000:.1f}s) · entrada {entrada} "
          f"(cache {uso.get('cache_read_input_tokens', 0)}) · saída {uso.get('output_tokens', 0)}", flush=True)
    return {"id": f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion", "created": int(time.time()),
            "model": corpo.get("model") or MODELO,
            "choices": [{"index": 0, "message": msg, "finish_reason": fim}],
            "usage": {"prompt_tokens": entrada, "completion_tokens": int(uso.get("output_tokens") or 0),
                      "total_tokens": entrada + int(uso.get("output_tokens") or 0),
                      # a parte da entrada que veio do cache (o medidor de tokens do Gestão Solar a mostra)
                      "prompt_tokens_details": {"cached_tokens": int(uso.get("cache_read_input_tokens") or 0)}}}


_SAUDE: dict = {}
_SAUDE_TRAVA = threading.Lock()


def saude() -> dict:
    """O `claude` desta VM está logado, e quanto leva uma chamada mínima (no mesmo modelo, esforço baixo). Guardada por
    SAUDE_CACHE_S: quem sonda de minuto em minuto não gasta a assinatura a cada pedido. Nunca diz QUAL conta (e-mail)."""
    with _SAUDE_TRAVA:
        agora = time.time()
        if _SAUDE and agora - _SAUDE["_em"] < SAUDE_CACHE_S:
            return {k: v for k, v in _SAUDE.items() if k != "_em"} | {"cache_s": int(agora - _SAUDE["_em"])}
        r = {"ok": False, "logado": None, "modelo": MODELO, "chamada_s": None, "erro": None,
             "em": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        try:
            st = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=20,
                                cwd=CWD, env=ENV_CLAUDE)
            r["logado"] = bool(json.loads(st.stdout or "{}").get("loggedIn"))
        except Exception as e:  # noqa: BLE001
            r["erro"] = f"auth status: {type(e).__name__}"
        if r["logado"]:
            t0 = time.monotonic()
            try:
                c = subprocess.run(["claude", "-p", "--tools", "", "--model", MODELO, "--effort", "low",
                                    "--no-session-persistence", "--setting-sources", "", "--output-format", "json"],
                                   input="Responda só: ok", capture_output=True, text=True, timeout=60, cwd=CWD,
                                   env=ENV_CLAUDE)
                saida = json.loads(c.stdout or "{}") if c.returncode == 0 else {}
                if c.returncode != 0 or saida.get("is_error"):
                    r["erro"] = f"claude -p: {str(saida.get('result') or c.stderr or c.stdout)[-200:]}"
                else:
                    r["ok"] = True
            except subprocess.TimeoutExpired:
                r["erro"] = "claude -p passou de 60 s"
            except Exception as e:  # noqa: BLE001
                r["erro"] = f"claude -p: {type(e).__name__}"
            r["chamada_s"] = round(time.monotonic() - t0, 1)
        elif r["erro"] is None:
            r["erro"] = "o claude desta VM não está logado"
        print(f"saude: ok={r['ok']} logado={r['logado']} chamada={r['chamada_s']}s erro={r['erro']}", flush=True)
        _SAUDE.clear()
        _SAUDE.update(r, _em=agora)
        return r | {"cache_s": 0}


def _chave() -> str:
    with open(CHAVE, encoding="utf-8") as f:
        return f.read().strip()


class Porta(http.server.BaseHTTPRequestHandler):
    timeout = 60      # socket (ler o pedido); o tempo do Claude é o teto do pedido, não este
    def log_message(self, fmt, *a):          # sem corpo: tem conversa de gente
        # sem a linha do pedido (conexão parada até o timeout) não há `command` nem `path`
        print(f"{getattr(self, 'command', None) or '-'} {(getattr(self, 'path', None) or '-').split('?')[0]} -> "
              f"{a[1] if len(a) > 1 else ''}", flush=True)

    def _json(self, code: int, dados: dict):
        data = json.dumps(dados, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _autorizado(self) -> bool:
        dado = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        return bool(dado) and hmac.compare_digest(dado.encode(), _chave().encode())

    def do_GET(self):
        if self.path.split("?")[0] in ("/saude", "/v1/saude", "/llm/saude", "/llm/v1/saude"):
            if not self._autorizado():
                return self._json(401, {"error": {"message": "chave inválida", "type": "invalid_request_error"}})
            s = saude()
            return self._json(200 if s["ok"] else 503, s)
        self._json(404, {"error": {"message": "rota inexistente"}})

    def do_POST(self):
        # o bot-filtro repassa /llm/* tirando o prefixo; aceitar com ele também não muda nada
        if self.path.split("?")[0] not in ("/v1/chat/completions", "/llm/v1/chat/completions"):
            return self._json(404, {"error": {"message": "rota inexistente"}})
        if not self._autorizado():
            return self._json(401, {"error": {"message": "chave inválida", "type": "invalid_request_error"}})
        try:
            n = int(self.headers.get("Content-Length", ""))
            if not 0 <= n <= MAX_CORPO:             # -1 passava no `n > teto` e o read(-1) lia até o cliente fechar
                return self._json(413, {"error": {"message": "corpo grande demais (ou sem tamanho)"}})
            corpo = json.loads(self.rfile.read(n) or b"{}")
            try:
                teto = max(30, min(TETO_MAX_S, int(self.headers.get("X-Teto-S") or TETO_S)))
            except ValueError:
                teto = TETO_S
            return self._json(200, completar(corpo, teto))
        except Lotado as e:
            print(f"LOTADO: {e}", flush=True)
            return self._json(503, {"error": {"message": str(e), "type": "server_busy"}})
        except subprocess.TimeoutExpired as e:
            print(f"TETO de {int(e.timeout)}s estourado", flush=True)
            return self._json(504, {"error": {"message": f"o Claude da VM passou de {int(e.timeout)}s", "type": "timeout"}})
        except Exception as e:  # noqa: BLE001 — devolve o motivo, como a DeepSeek devolveria
            print(f"ERRO {type(e).__name__}: {str(e)[:300]}", flush=True)
            return self._json(502, {"error": {"message": f"{type(e).__name__}: {str(e)[:300]}", "type": "server_error"}})


if __name__ == "__main__":
    os.makedirs(CWD, exist_ok=True)
    if sys.argv[1:] == ["--confere"]:      # o leitor da resposta, sem chamar o modelo
        m = '{"tipo": "mensagem", "texto": "oi"}'
        f = '{"tipo": "ferramentas", "chamadas": [{"nome": "a", "argumentos": {"x": {"y": 1}}}]}'
        assert _json_da_resposta(m) == {"tipo": "mensagem", "texto": "oi"}
        assert _json_da_resposta("```json\n" + f + "\n```")["chamadas"][0]["nome"] == "a"
        assert _json_da_resposta(f + "\n\n" + m)["tipo"] == "ferramentas"           # o "Extra data" de 04-05/11
        torto = '{"tipo": "ferramentas", "chamadas": [{"nome": "g", "argumentos": {"titulo": "Pico "dia" de PF"}}]}'
        assert _json_da_resposta(torto)["chamadas"][0]["argumentos"]["titulo"] == 'Pico "dia" de PF'   # 17/11
        assert _json_da_resposta(m + "\n\n" + f)["tipo"] == "ferramentas"           # promessa + chamada: vale a chamada
        assert _json_da_resposta(f + "\n" + f.replace('"a"', '"b"'))["chamadas"][0]["nome"] == "a"
        assert _json_da_resposta(m + "\n" + m.replace("oi", "tchau"))["texto"] == "oi"
        assert _json_da_resposta('{"subtitulo": "s", "secoes": []} fim')["subtitulo"] == "s"
        assert _json_da_resposta("só texto") == {"tipo": "mensagem", "texto": "só texto"}
        try:
            _json_da_resposta('{"tipo": "mensagem", "texto": ')
            raise AssertionError("JSON quebrado tem de falhar")
        except ValueError:
            pass
        print("ok")
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "--teste":
        with open(sys.argv[2], encoding="utf-8") as f:
            print(json.dumps(completar(json.load(f)), ensure_ascii=False)[:1500])
        sys.exit(0)
    http.server.ThreadingHTTPServer((HOST, PORTA), Porta).serve_forever()
