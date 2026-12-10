# Contrato: a Origem da IA (GS ↔ bot-filtro)

Versão 1 · 10/12/2026 · plano: `docs/planos/2026-12-10-origem-da-ia.md` · estado: **implementado no GS** (migração
`e3a5c7d9f1b2`, `bff/app/api/v1/interno_ia.py`, `bff/app/services/ia_origem.py`); o `bot-filtro` ainda lê
`/var/lib/llm-origem` até o terminal Nuvem trocar pela rota

O Gestão Solar (GS) guarda QUAL ponte Claude atende os sistemas. O consumidor (hoje um só: o `bot-filtro` da srvclaude,
adaptado pelo terminal Nuvem) lê a escolha, encaminha `/llm/*` para a ponte ativa e conta ao GS a saúde de cada ponte.
**O GS não guarda nem entrega nenhuma chave de ponte.** Quem muda este contrato avisa o outro lado.

---

## 1. Papéis

| Quem | Faz | Guarda |
|---|---|---|
| GS (`api.gestao.solar`) | Perfis, escolha ativa com versão, permissão, log, saúde, fallback | O hash da chave de cada consumidor. Nenhuma chave de ponte |
| `bot-filtro` (srvclaude, 127.0.0.1:18080) | Lê a origem a cada 15 s; encaminha `/llm/*`; sonda o `/saude` de cada perfil; manda a notícia | A chave de consumidor dele e a chave de CADA ponte, do cofre, mapeadas por endereço |
| Ponte (`llm-claude.py`) | `POST /v1/chat/completions` e `GET /saude`, com `Authorization: Bearer <chave da ponte>` | A própria chave |

Pontes de partida (perfis cadastrados pela tela, não por código):

| Perfil | Endereço (visto pelo `bot-filtro`) |
|---|---|
| Renan | `http://127.0.0.1:18090` **[a conferir: o destino que o `bot-filtro` usa hoje]** |
| Gabriel | `http://10.200.20.34:18091` (só pela VPN; `/saude` autenticado) |

**Bootstrap (uma vez, com o banco do cofre; nada disso nasce por migração):**

```bash
cd bff && cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python scripts/ia_conceder.py \
    renan.marquezini ia.trocar,ia.gerir --avisar \
    --perfil "Renan=http://127.0.0.1:18090" --perfil "Gabriel=http://10.200.20.34:18091" \
    --escolha-inicial Gabriel
```

`--escolha-inicial` só grava se ainda não há escolha (motivo "estado herdado do arquivo /var/lib/llm-origem"; o estado
real em 10/12/2026 é `gabriel`), para a troca de fonte do bot-filtro não mudar a conta sem ninguém pedir. Depois, a
chave do consumidor nasce em adm-gs › Origem da IA › Consumidores › Criar (quem tem `ia.gerir`) e vai ao cofre.

---

## 2. Autenticação

Todas as rotas de `/api/v1/interno/ia/*` exigem:

```
X-Consumidor: bot-filtro-srvclaude
X-Chave-Consumidor: <a chave do consumidor, do cofre>
```

- A chave nasce em adm-gs › Origem da IA › Consumidores › Criar, aparece UMA vez e vai ao cofre (item sugerido
  `gestaosolar-ia-origem-bot-filtro`). O GS guarda só o `sha256` e os 8 primeiros caracteres.
- Consumidor desconhecido, chave errada ou revogada: **401** `{"detail": "Consumidor ou chave inválidos."}` (a mesma
  frase nos três casos). Revogar vale no pedido seguinte.
- A sessão do painel e as chaves dos sistemas da família (`X-Sistema`/`X-Chave-Interna`) NÃO servem aqui (401).
- Só HTTPS (`https://api.gestao.solar`). Nunca escrever a chave em log, URL ou linha de comando.

---

## 3. `GET /api/v1/interno/ia/origem`

A escolha ativa.

```bash
curl -s https://api.gestao.solar/api/v1/interno/ia/origem \
  -H 'X-Consumidor: bot-filtro-srvclaude' \
  -H "X-Chave-Consumidor: $(cat /caminho/da/chave)" \
  -H 'If-None-Match: "v16"'
```

**200**
```json
{
  "perfil": "Gabriel",
  "endereco": "http://10.200.20.34:18091",
  "versao": 17,
  "atualizado_em": "2026-12-10T17:02:03Z",
  "cache_s": 15
}
```
Cabeçalhos: `ETag: "v17"`, `Cache-Control: no-store`.

| Código | Quando | O que o consumidor faz |
|---|---|---|
| 200 | Há escolha | Guarda `{endereco, versao}`; passa a encaminhar para `endereco` (se tiver a chave dele, §6) |
| 304 | `If-None-Match` igual à versão ativa | Nada muda; renova o relógio do cache |
| 401 | Chave inválida/revogada | Mantém o último valor conhecido, registra "chave recusada" (sem a chave) e avisa quem opera; não tenta em laço (próxima tentativa na volta seguinte) |
| 503 | Nenhuma escolha ainda (`{"detail": "Nenhuma origem escolhida ainda."}`) | Mantém o último valor conhecido; sem nenhum, usa o padrão local dele (§5) |
| 5xx, tempo esgotado, rede | GS fora | Mantém o último valor conhecido (§5) |

`versao` só cresce. Versão MENOR que a guardada nunca é aplicada (resposta atrasada de uma volta anterior).
O 304 também leva `ETag` e grava a leitura (`ultima_leitura_em`, `ultima_versao_lida`), como o 200. O GS não cacheia:
a troca pela tela aparece no pedido seguinte.

---

## 4. `GET /api/v1/interno/ia/perfis`

Os perfis não arquivados, para a sonda.

**200** `{"perfis": [{"perfil": "Renan", "endereco": "http://127.0.0.1:18090"}, {"perfil": "Gabriel", "endereco": "http://10.200.20.34:18091"}], "versao_perfis": 4}`

Lido na mesma volta da origem (pode usar `If-None-Match: "p4"` → 304). Erros: os mesmos da §3.

---

## 5. Cache e GS fora do ar

- **Cache de 15 s** (`cache_s`; o GS pode mudar o número pela config). A cada volta: `GET /origem` com `If-None-Match`.
- **GS fora (rede, 5xx, tempo > 5 s): usar o ÚLTIMO VALOR CONHECIDO**, sem limite de idade. Uma ponte que funcionava não
  é abandonada porque o GS caiu.
- O último valor conhecido fica também num **arquivo local** do `bot-filtro` (só `{perfil, endereco, versao}`; nenhum
  segredo), para sobreviver a um reinício com o GS fora.
- Sem GS e sem arquivo (primeiro boot): o **padrão local** do `bot-filtro`, da configuração dele (hoje: a ponte da
  própria srvclaude, o comportamento de antes deste contrato).
- A troca vale para o PRÓXIMO pedido. Pedido em curso termina na ponte em que começou.

---

## 6. Encaminhar `/llm/*`

1. Quem chama (GS, meuPlano, TermoVision) continua mandando `POST http://10.0.1.1:18080/llm/v1/chat/completions` com a
   chave antiga, como hoje. Nada muda para eles.
2. O `bot-filtro` confere a chave de quem chama como já confere (ou repassa à ponte local, como hoje **[a conferir]**).
3. Encaminha para `<endereco ativo>/v1/chat/completions`, **trocando** o `Authorization` por `Bearer <chave da ponte
   ativa>`, lida do cofre pelo endereço. `X-Teto-S` e o corpo passam como vieram. O tempo de espera do encaminhamento
   respeita o `X-Teto-S` (até 240 s).
4. **Endereço sem chave no cofre do `bot-filtro`: NÃO troca.** Continua na ponte anterior e manda `sem_chave` na sonda
   daquele perfil (§7). É a trava que impede o GS de mandar o tráfego para um endereço arbitrário.
5. Nunca logar `Authorization`, corpo, nem a chave de consumidor. Log permitido: método, caminho sem query, código, ms,
   perfil.

---

## 7. `POST /api/v1/interno/ia/saude` (a notícia)

A cada volta (15 s), o `bot-filtro` sonda `GET <endereco>/saude` de CADA perfil (tempo máximo 5 s; com `Authorization:
Bearer <chave daquela ponte>`) e manda:

```bash
curl -s -X POST https://api.gestao.solar/api/v1/interno/ia/saude \
  -H 'X-Consumidor: bot-filtro-srvclaude' -H "X-Chave-Consumidor: $(cat /caminho/da/chave)" \
  -H 'Content-Type: application/json' -d '{
    "versao_aplicada": 17,
    "sondas": [
      {"perfil": "Renan",   "endereco": "http://127.0.0.1:18090",    "ok": true,  "http": 200,  "ms": 4},
      {"perfil": "Gabriel", "endereco": "http://10.200.20.34:18091", "ok": false, "http": null, "ms": 5000, "erro": "sem_resposta"}
    ],
    "erros_5xx_ultimo_min": 0
  }'
```

- `ok` = o `/saude` respondeu 200 com JSON `{"ok": true, …}`.
- `erro` (só quando `ok` é falso), um destes: `sem_resposta` (tempo/conexão), `http_401`, `http_4xx`, `http_5xx`,
  `sem_chave` (o `bot-filtro` não tem a chave deste endereço), `resposta_invalida`. Nunca texto livre: nada que possa
  carregar um segredo.
- `versao_aplicada`: a versão para a qual o `bot-filtro` está encaminhando AGORA (é o que a tela mostra como "aplicada").
- `erros_5xx_ultimo_min` (opcional): quantos 5xx a ponte ATIVA devolveu no último minuto. Só informativo na fase 1.

- Uma sonda só vale se `perfil` E `endereco` casam com um perfil não arquivado (o endereço é comparado sem a `/` final);
  a que não casa é ignorada e contada em `ignoradas` (endereço antigo depois de uma edição, perfil arquivado).
- `erros_5xx_ultimo_min` é aceito e ainda NÃO é guardado nem mostrado (fase 1).
- Até 50 sondas por notícia.

**202** `{"versao_atual": 17, "ignoradas": 0}`. Se `versao_atual` > a guardada, o consumidor pede `GET /origem` na hora (não espera a
próxima volta): é por aqui que uma troca automática do fallback chega em segundos.

| Código | O que o consumidor faz |
|---|---|
| 202 | Segue |
| 400 | Corpo fora do formato: corrigir o código; não repetir em laço |
| 401 | Como na §3 |
| 5xx/rede | Descartar a notícia (a próxima volta manda outra); nunca enfileirar |

### O que o GS faz com a notícia

- Verde: a notícia tem até 45 s e aquele perfil veio `ok`. Vermelho: veio `ok: false`. Cinza ("sem notícia"): nenhuma
  notícia em 45 s.
- Ponte vermelha NUNCA troca sozinha, a não ser com o fallback ligado na tela (padrão desligado), a reserva verde, a
  ativa vermelha há `vermelho_por_s` (90 s) e nenhuma troca automática na última hora. A volta é sempre de pessoa.
- Toda troca (de pessoa ou do fallback) avisa o Renan no Telegram do GS.

---

## 8. A ponte do Gabriel (`/saude` autenticado)

`GET /saude` sem `Authorization: Bearer <chave da ponte>` correta → **401** `{"error": {"message": "chave inválida"}}`,
como o `POST`. Com a chave → `200 {"ok": true, "modelo": "<modelo>"}`. A ponte do Renan hoje responde `/saude` sem
chave (`llm-claude.py:324-327`); mandar o Bearer para ela é inofensivo e deixa as duas iguais.

---

## 9. Algoritmo de referência do consumidor

```
estado = ler_arquivo() or padrao_local          # {perfil, endereco, versao}
a cada 15 s (ou na hora, quando /saude devolver versao_atual maior):
    r = GET /origem (If-None-Match "v{estado.versao}", tempo 5 s)
    se r == 200 e r.versao > estado.versao:
        se chave_da_ponte(r.endereco) existe: estado = r; gravar_arquivo(estado)
        senão: manter estado; marcar sem_chave para r.endereco
    # 304, 401, 503, erro: manter estado
    perfis = GET /perfis (cache pelo ETag)
    sondas = [sondar(p) para p em perfis]         # paralelo, 5 s cada
    POST /saude {versao_aplicada: estado.versao, sondas}
cada pedido /llm/*: encaminhar para estado.endereco com a chave dele
```

---

## 9b. Conferência local (10/12/2026, sem segredo)

```bash
B=http://127.0.0.1:8199; C='X-Consumidor: bot-filtro-srvclaude'; K="X-Chave-Consumidor: $(cat /caminho/da/chave)"
curl -s -i $B/api/v1/interno/ia/origem -H "$C" -H "$K"                          # 200, ETag "v1", perfil Gabriel
curl -s -o /dev/null -w '%{http_code}\n' $B/api/v1/interno/ia/origem -H "$C" -H "$K" -H 'If-None-Match: "v1"'  # 304
curl -s $B/api/v1/interno/ia/perfis -H "$C" -H "$K"                             # {"perfis": [...], "versao_perfis": 5}
# Assumir pela tela (Renan) e o mesmo GET com If-None-Match "v1" → 200, versao 2, perfil Renan
# revogar o consumidor → o pedido seguinte é 401 {"detail": "Consumidor ou chave inválidos."}
```

## 10. Mudanças neste contrato

Campo novo nas respostas pode aparecer sem aviso (o consumidor ignora o que não conhece). Remover ou mudar o sentido de
um campo, mudar códigos de erro ou a autenticação: nova versão deste documento, avisando o terminal Nuvem antes.
