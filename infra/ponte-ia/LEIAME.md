# Ponte de IA (`llm-claude.py`) — a mesma nas duas VMs ("Origem da IA", 10/12/2026)

O `llm-claude.py` da srvclaude (cópia de `/tmp/llm-claude.py`), versionado aqui com o mínimo para servir às duas VMs sem
mudar o comportamento:

- endereço, porta, chave e pasta vêm do ambiente (`LLM_CLAUDE_HOST`, `LLM_CLAUDE_PORTA`, `LLM_CLAUDE_CHAVE`,
  `LLM_CLAUDE_CWD`); o padrão continua o da srvclaude (127.0.0.1:18090, `/root/.segredos/llm-paliativo-chave`);
- aceita `/llm/v1/chat/completions` além de `/v1/chat/completions`;
- `GET /saude` EXIGE a chave e responde se o `claude` da VM está logado e quanto levou uma chamada mínima (guardada
  60 s, `LLM_CLAUDE_SAUDE_CACHE_S`; nunca diz qual conta). ⚠ O original respondia `/saude` sem chave: trocar a versão
  rodando é combinado com quem mantém o bot-filtro (ele sonda essa rota).

Onde roda:

| VM | Serviço | Escuta | Chave |
|---|---|---|---|
| srvclaude (Renan) | `llm-claude.service` | 127.0.0.1:18090 | `/root/.segredos/llm-paliativo-chave` |
| srvmwhelpoer (Gabriel) | `llm-claude-ponte.service` (unit de sistema, `User=splendor`, criada pelo terminal Nuvem) | 10.200.20.34:18091 (VPN) | `/home/splendor/llm-claude/chave` (cofre: `llm-ponte-gabriel`) |

Na VM do Gabriel o código em uso é `/home/splendor/llm-claude/llm-claude.py`; atualizar = copiar este arquivo para lá
e reiniciar a unit (root). Modelo e esforço: os do original (sonnet / low; `LLM_CLAUDE_MODELO`, `LLM_CLAUDE_ESFORCO`).
Conferir o leitor da resposta sem chamar o modelo: `LLM_CLAUDE_CWD=$(mktemp -d) python3 llm-claude.py --confere`.
