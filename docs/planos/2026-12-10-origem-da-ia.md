# Plano: a ORIGEM DA IA (qual ponte Claude atende os sistemas)

10/12/2026 · planejador autônomo · estado: **plano, nada implementado** · contrato: `docs/CONTRATO_ORIGEM_DA_IA.md`

> O Renan: hoje tudo gasta a conta dele; quando o Gabriel disser "assumo", passa a gastar a conta do Gabriel, e depois
> volta. "Nada fixo em código, tudo em dados, auditável, versionado, com permissão." Redesenho do mesmo dia: **o GS
> nunca guarda token Claude**. Cada conta é uma PONTE (o `llm-claude.py` rodando com o login da VM dela), e o GS só
> escolhe para qual ponte o `bot-filtro` encaminha.

Regra zero: o que este plano afirma vem com `arquivo:linha`, conferido em 10/12/2026 na `main` (`39e1a8c`), no worktree
da Central (`.claude/worktrees/agent-a2f6509254fedc2cd`, citado como **[central]**) e na cópia da ponte em
`/tmp/llm-claude.py` (fora do repositório; citada como **[ponte]**). O que não deu para conferir daqui está marcado
**[a conferir]**.

---

## 0. Dependência: entra DEPOIS da Central de notificações na `main`

| Peça da Central **[central]** | Onde | Para quê aqui |
|---|---|---|
| Função `gs_so_acrescimo()` + triggers `*_so_acrescimo` (UPDATE/DELETE por linha) e `*_sem_truncate` | `bff/alembic/versions/b7c9d1e3f5a7_central_de_notificacoes.py:216-227` | As tabelas só de acréscimo daqui recebem os mesmos triggers, sem recriar a função |
| Trilha encadeada por hash (`registrar`, `conferir`) | `bff/app/services/central/auditoria.py` | Mesmo desenho na auditoria da IA (cadeia global, sem empresa) |
| Adaptador do Telegram (`_tg`, `_partes`, filtro `_SemToken`) e o Telegram de cada pessoa (`gs_central_telegram.chat_id`) | `bff/app/services/central/canais.py:89-131, 270-331`; `bff/app/models/central.py:202-214` | O aviso ao Renan sai pelo bot do GS, no `chat_id` que ele ligou na Central |
| O molde da permissão com linha explícita (`permissoes.py`, `exige_permissao_empresa`) | `bff/app/services/central/permissoes.py`; `bff/app/core/security.py:517` | A permissão `ia.trocar`/`ia.gerir`, sem empresa |

- A migração daqui tem `down_revision = "b7c9d1e3f5a7"` (a cabeça do BFF no branch da Central). Se a Central ganhar
  outra migração antes do merge, acompanha a cabeça.
- **Nenhum commit vai à `main` antes do merge da Central.** Desenvolve-se num branch a partir do dela; rebase depois.
- Sem o Telegram ligado pelo Renan na Central, a troca é gravada do mesmo jeito e a tela diz "aviso não saiu: o Renan
  ainda não ligou o Telegram" (ausência dita, nunca silêncio).

---

## 1. O que existe hoje (conferido)

**O caminho da IA.** **[ponte]** `llm-claude.py:13-16`: contêiner na KingHost → `http://10.0.1.1:18080/llm/v1/chat/completions`
(túnel reverso `tunel-bot`) → `bot-filtro` (127.0.0.1:18080, repassa só `/llm/*`) → ponte (127.0.0.1:18090). A ponte
escuta só em 127.0.0.1 (`llm-claude.py:41, 382`), confere `Authorization: Bearer` contra o arquivo
`/root/.segredos/llm-paliativo-chave` (`:42`, `:333`) e roda `claude -p` com o login da VM, sem sessão guardada
(`--no-session-persistence`, `:231`), no máximo 3 por vez (`:50`).

**Quem passa por ela.** O bot do GS: `bff/app/services/assistente.py:1212-1236` (`_llm`) faz `POST
{llm_base_url}/chat/completions` com `Bearer {deepseek_api_key}` (`:1224-1227`); os nomes vêm de
`bff/app/core/config.py:191-193` e o docstring da ponte (`:15-16`) diz que essas duas variáveis do Coolify apontam
para ela. O código do GS já fala da ponte (`assistente.py:948, 1217, 1228`). Também o meuPlano (mesmo docstring) e o
**TermoVision** (`llm-claude.py:22-26`: a "IA do sistema" das empresas, `TV_IA_SISTEMA_URL`). Trocar a origem muda a
conta dos três.

**Consequência: o GS NÃO muda o jeito de chamar a IA.** Ele continua chamando o `bot-filtro`; quem troca o destino é o
`bot-filtro`. O GS é dono da ESCOLHA, não do tráfego.

**A saúde de hoje.** `GET /saude` e `/v1/saude` da ponte respondem `{"ok": true, "modelo": …}` SEM chave
(`llm-claude.py:324-327`). Ela prova que o processo está de pé, não que o login Claude funciona nem que a conta tem
limite. A ponte do Gabriel ganha o `/saude` autenticado (§2, item A).

**Chave de sistema hoje é AMBIENTE.** `acessos.chave_do_sistema` (`bff/app/services/acessos.py:117-122`) lê
`*_chave_interna` de `config.py:141-152`; `acessos.repasse` compara com `hmac.compare_digest` (`acessos.py:125-133`). O
pedido exige chave por consumidor **em dados e revogável**: tabela nova, sem mexer na porta dos sistemas.

**Prefixo das rotas internas.** `/api/v1/interno` (`bff/app/api/v1/interno_sistemas.py:57`; `interno_fichas.py:42`;
`interno_whatsapp.py:27`). O pedido falou em `/api/ia/origem`; proponho **`/api/v1/interno/ia/origem`** para seguir o
padrão de todas as portas de máquina (e a sonda de rotas e a leitura de quem é interno já contam com esse prefixo).
Se o Renan preferir o caminho curto, é só o `prefix` do roteador.

**Painel.** Catálogo de áreas `bff/app/services/areas_painel.py:46-128`; `exige_area` em `bff/app/core/security.py:484`;
o administrador abre toda área por perfil (`areas_painel.py:150-158`); menu da plataforma `MENU` em
`painel/src/shell/Layout.tsx:88` (grupo `Sistema`, `:101-115`); `SoArea` em `Layout.tsx:740`; `Seletor` em
`painel/src/components/base.tsx:162`.

---

## 2. O desenho

**(A) A segunda ponte (quem faz: o coordenador; aqui só a descrição).** O mesmo `llm-claude.py` na VM do Gabriel
(srvmwhelpoer, 10.200.20.34), com o login Claude do usuário `splendor`, escutando em `10.200.20.34:18091` (só pela VPN),
com chave própria e `GET /saude` **autenticado** (o mesmo Bearer). O Gabriel não faz mais nada (item D).

**(B) O GS guarda a ESCOLHA.** Perfis em dados (nome, endereço da ponte visto pelo `bot-filtro`), a escolha ativa com
versão, quem pode trocar, o log das trocas, a saúde de cada ponte, o fallback.

**(C) O `bot-filtro` (srvclaude, adaptado pelo terminal Nuvem) é o único consumidor.** A cada 15 s lê a origem no GS e
encaminha `/llm/*` para a ponte ativa, trocando o `Authorization` pela chave DAQUELA ponte. Na mesma volta sonda o
`/saude` de cada perfil e manda o resultado ao GS.

### Decisões

1. **O GS não entrega segredo nenhum.** O `bot-filtro` já precisa da chave de cada ponte para encaminhar (cada ponte
   tem a sua, e quem chama manda a chave antiga, `llm-claude.py:15-16`). As chaves das pontes vêm do **cofre** para o
   `bot-filtro`, mapeadas por endereço. Se o GS as entregasse, o segredo passaria a morar em dois lugares e a cruzar a
   internet a cada 15 s, sem ganho: o `bot-filtro` não teria como usar uma ponte nova sem a chave dela de qualquer jeito.
   Endereço que chega do GS e não tem chave no cofre do `bot-filtro` = ele NÃO troca e reporta `sem_chave` (o GS não
   consegue mandar o tráfego para um lugar arbitrário: proteção contra quem invadir a tela).
2. **Quem sonda é o `bot-filtro`, e o GS só recebe o resultado.** Alternativa descartada: o GS sondar direto. O
   contêiner da KingHost só alcança o srvclaude pelo túnel `10.0.1.1:18080` (`bff/app/clients/helper_bot.py:9`); chegar
   a `10.200.20.34` exigiria túnel novo **[a conferir]** e daria ao GS a chave de cada ponte (o `/saude` do Gabriel é
   autenticado). E a saúde que importa é a vista de quem encaminha: ponte que o GS alcança e o `bot-filtro` não é ponte
   fora do ar. A sonda usa a chave da ponte que o `bot-filtro` já tem.
3. **"Ao vivo" = notícia de até 45 s.** Verde: a última notícia do `bot-filtro` tem até 45 s (três voltas) E aquele
   perfil respondeu `/saude` com 200 nela. Vermelho: respondeu outra coisa ou não respondeu. Cinza "sem notícia do
   `bot-filtro` desde HH:MM": nenhuma notícia em 45 s (aí toda a IA está em dúvida, e a tela diz isso, não "verde").
4. **A troca é confirmada pela leitura.** O consumidor grava `ultima_versao_lida` a cada leitura; a tela mostra
   "aplicada pelo bot-filtro às 14:02:09" quando ele leu a versão nova. Sem isso, "Assumir" seria uma promessa.
5. **Permissão explícita, que nem o administrador tem por perfil.** `ia.trocar` (assumir) e `ia.gerir` (perfis,
   consumidores, fallback, conceder). O pedido é "Renan e Gabriel têm"; um administrador futuro não ganha o poder de
   mudar de qual conta a empresa gasta sem alguém conceder. Ver a tela é a ÁREA `ia` (régua comum das áreas).
6. **Bootstrap por script, uma vez**: `bff/scripts/ia_conceder.py <apelido> ia.trocar,ia.gerir` (rodado com o cofre,
   como `criar_gestor.py`). Depois, quem tem `ia.gerir` concede pela tela. Nenhum apelido em código ou migração.
7. **Ponte fora do ar fica vermelha e NUNCA troca sozinha**, a não ser com o fallback ligado (§4).
8. **A escolha nasce vazia, de propósito**: a migração não sabe endereço. Até a 1ª escolha pela tela, a
   rota responde 503 e o `bot-filtro` segue o padrão local dele (o de hoje: a ponte da srvclaude). A 1ª escolha é a
   do Renan, pela tela, depois de cadastrar os dois perfis.

---

## 3. Modelo de dados (migração `<nova>_origem_da_ia.py`, `down_revision = "b7c9d1e3f5a7"`)

Prefixo `gs_ia_`. **SA** = só de acréscimo no Postgres (os triggers da Central).

| Tabela | SA | Colunas | Notas |
|---|---|---|---|
| `gs_ia_perfis` | não | `id`, `nome` (único), `endereco` (URL base da ponte vista pelo consumidor), `descricao`, `dono_user_id` (FK `gs_users`, opcional), `arquivado_em`, `criado_em`, `criado_por_id` | Mudar endereço ou nome = linha na auditoria com antes/depois. Perfil ativo não arquiva (409). Os dois primeiros nascem pela TELA: "Renan" = `http://127.0.0.1:18090` **[a conferir]** (o destino que o `bot-filtro` usa hoje; a ponte só escuta em 127.0.0.1, `llm-claude.py:382`), "Gabriel" = `http://10.200.20.34:18091` |
| `gs_ia_escolhas` | **sim** | `id` (= **versão**), `em`, `de_perfil_id`, `para_perfil_id`, `por_id` (nulo = o sistema), `origem` (`pessoa` \| `fallback`), `motivo`, `ip`, `aparelho` | O ativo = a última linha. O log das trocas É esta tabela |
| `gs_ia_config` | **sim** | `id` (versão), `em`, `por_id`, `fallback_ligado` (padrão **falso**), `perfil_reserva_id`, `vermelho_por_s` (90), `trava_min` (60), `cache_s` (15), `noticia_max_s` (45), `avisar_user_ids` (lista) | Vigente = a última. A migração grava UMA linha inerte (`fallback_ligado=false`, sem reserva, sem avisados); quem é avisado entra pela tela |
| `gs_ia_consumidores` | não | `id`, `nome` (único, ex. `bot-filtro-srvclaude`), `chave_hash` (sha256), `prefixo` (8 chars), `criado_em`, `criado_por_id`, `revogado_em`, `revogado_por_id`, `ultima_leitura_em`, `ultima_versao_lida`, `ultima_noticia_em` | A chave nasce na tela, aparece UMA vez (vai ao cofre), só o hash fica. Revogar vale no pedido seguinte |
| `gs_ia_saude` | não | `perfil_id` (PK), `estado` (`verde` \| `vermelho`), `desde`, `ultima_sonda_em`, `ultimo_ok_em`, `ultimo_erro` (código curto: `sem_resposta`, `http_401`, `http_5xx`, `sem_chave`), `ms` | O estado de agora, sobrescrito a cada notícia |
| `gs_ia_saude_eventos` | **sim** | `id`, `em`, `perfil_id`, `de_estado`, `para_estado`, `erro`, `consumidor_id` | Só nas MUDANÇAS de estado (não uma linha por sonda: seriam 5.760 por perfil por dia) |
| `gs_ia_permissoes` | não | `id`, `user_id`, `chave` (`ia.trocar` \| `ia.gerir`), `concedido_por_id`, `em`; único `(user_id, chave)` | Conceder/tirar vai à auditoria e ao Registro de acessos (`acessos.mudou`, `acessos.py:371`) |
| `gs_ia_auditoria` | **sim** | `id`, `em`, `acao`, `por_id`, `por_nome`, `alvo` (`perfil:3`, `consumidor:1`…), `motivo`, `diferencas` (JSON), `ip`, `aparelho`, `hash_anterior` (único), `hash` | Cadeia global como `central/auditoria.py`. Ações: `criou_perfil`, `editou_perfil`, `arquivou_perfil`, `trocou`, `config`, `criou_consumidor`, `revogou_consumidor`, `concedeu`, `tirou`, `avisou`, `aviso_falhou`, `fallback_recusado` |

Versionado de verdade: escolhas, config, eventos de saúde e auditoria só recebem INSERT; perfis, consumidores e
permissões mudam, mas toda mudança gera linha encadeada na auditoria. `GET /api/painel/ia/auditoria/conferir` refaz a
cadeia (limite honesto da Central: o dono do banco pode `DROP TRIGGER`; a cadeia torna a adulteração visível).

---

## 4. Fallback: máquina de estados (padrão DESLIGADO)

Estados derivados dos dados (nenhuma coluna de estado):

```
 ATIVA_VERDE ── ponte ativa vermelha ──▶ ATIVA_VERMELHA ── vermelha há ≥ vermelho_por_s ──┐
      ▲              (avisa o Renan uma vez por episódio)                                  │
      │                                                                                    ▼
      │                     fallback DESLIGADO: fica aqui, vermelho, sem troca (só aviso)  │
      │                     fallback LIGADO e reserva VERDE e última troca automática      │
      │                     há > trava_min: nova escolha origem=fallback → reserva          │
      │                                                                                    │
      └─────────── pessoa "Assumir" (de qualquer estado; a volta é SEMPRE de pessoa) ◀────┘
                   reserva também vermelha: não troca; aviso "as duas pontes estão fora"
```

- **Quem detecta:** o `bot-filtro`, pela sonda de 15 s. **Quem decide:** o GS, dentro do `POST …/saude`, numa
  transação com `SELECT … FOR UPDATE` na última linha de `gs_ia_config` (notícias simultâneas não criam duas trocas).
- Ponte fora do ar sem fallback: fica vermelha e **não troca** (decisão 7). Com fallback: só troca para reserva VERDE.
- **Sem volta automática.** Voltar é decisão de pessoa; `trava_min` impede oscilação mesmo com config errada.
- O `/saude` não prova que a conta tem limite (`llm-claude.py:324-327`). Limite de assinatura aparece como 502 da ponte
  com o texto do `claude -p` (`llm-claude.py:353`). Fase 1 NÃO troca por isso; o `bot-filtro` pode mandar, na notícia,
  `erros_5xx_ultimo_min` da ponte ativa, que a tela mostra. Trocar por limite fica como pergunta (§10).
- Todo passo vira linha: o evento de saúde, a escolha (`motivo` "Renan vermelha há 95 s (sem_resposta); reserva Gabriel
  verde"), o aviso (auditoria).

---

## 5. Rotas

### 5.1 Tela (adm-gs; `bff/app/api/v1/painel_ia.py`, prefixo `/api/painel/ia`)

| Método e caminho | Guarda | O quê |
|---|---|---|
| `GET /` | área `ia` | Perfis com saúde (estado, desde, última sonda, erro, ms), ativo + versão + quando + por quem, "aplicada pelo consumidor às …", config vigente, consumidores (sem hash), últimas 50 trocas, `pode_trocar`, `pode_gerir`, frases prontas |
| `POST /escolhas` `{para_perfil_id, motivo?, versao_vista}` | `ia.trocar` | Assumir. `versao_vista` ≠ ativa = 409 "a origem mudou enquanto você olhava". Trocar para a ponte vermelha é permitido com aviso na confirmação (a pessoa pode saber mais que a sonda) |
| `POST /perfis` · `PATCH /perfis/{id}` · `POST /perfis/{id}/arquivar` | `ia.gerir` | Endereço só `http(s)://`, sem usuário/senha na URL |
| `PUT /config` | `ia.gerir` | Nova linha de config |
| `POST /consumidores` · `POST /consumidores/{id}/revogar` | `ia.gerir` | A chave aparece uma vez |
| `PUT /permissoes/{user_id}` | `ia.gerir` | Tirar de si o último `ia.gerir` = 409 |
| `GET /trocas` · `GET /saude/eventos` · `GET /auditoria` · `GET /auditoria/conferir` | área `ia` | Paginado |

A tela relê `GET /` a cada 10 s enquanto aberta (o "ao vivo" é o da notícia, decisão 3).

### 5.2 Interna (o consumidor; `bff/app/api/v1/interno_ia.py`, prefixo `/api/v1/interno/ia`)

Chave em `X-Consumidor` + `X-Chave-Consumidor`; desconhecido, errado ou revogado = **401** com a mesma frase.

- `GET /origem` → `200 {perfil, endereco, versao, atualizado_em, cache_s}`, `ETag: "v<versao>"`, `304` com
  `If-None-Match`; `503` sem escolha. Grava `ultima_leitura_em`/`ultima_versao_lida` (UPDATE de uma linha, sem
  histórico por leitura). Não devolve nenhuma chave.
- `GET /perfis` → os endereços NÃO arquivados, para a sonda (`[{perfil, endereco}]`).
- `POST /saude` `{sondas: [{perfil, endereco, ok, http, ms, erro?}], versao_aplicada, erros_5xx_ultimo_min?}` →
  `202 {versao_atual}`. Atualiza `gs_ia_saude`, grava evento na mudança, roda a decisão do fallback.

Contrato completo em `docs/CONTRATO_ORIGEM_DA_IA.md`.

---

## 6. A tela (`painel/src/features/ia/OrigemDaIa.tsx`, rota `/ia`, item do `MENU` no grupo `Sistema`)

- **Topo:** "A IA dos sistemas gasta a conta de **Renan** desde 10/12 14:02 (versão 17), por Renan · aplicada pelo
  bot-filtro às 14:02:09". Se ainda não aplicada: "esperando o bot-filtro ler (última leitura há 12 s)".
- **Perfis:** nome, endereço, bolinha verde/vermelha/cinza com "respondeu há 8 s (41 ms)" ou "sem resposta desde 14:10
  (sem_resposta)"; "—" para o que nunca aconteceu.
- **Assumir:** `Seletor` (`base.tsx:162`) com os perfis não arquivados + motivo opcional + "Trocar". Confirmação:
  "A partir de agora a IA gasta a conta de **Gabriel**. Confirma?" (com "A ponte de Gabriel está VERMELHA agora." quando
  estiver). Sem `ia.trocar`: seletor desabilitado com "Trocar pede a permissão Origem da IA › trocar". Sem fileira de
  botões nem chips.
- **Fallback:** interruptor, seletor da reserva e os números; a frase do que ele faz vem da API.
- **Consumidores:** nome, prefixo, última leitura, versão lida, última notícia; Criar / Revogar.
- **Histórico:** trocas (quando, quem ou "o sistema (fallback)", de → para, motivo, aviso enviado?) e eventos de saúde.
- Os quatro estados (esqueleto, vazio, erro, dado). Os rótulos vêm prontos da API.

O aviso no Telegram, a cada troca: "IA dos sistemas: a partir de 14:02 gasta a conta de Gabriel (antes: Renan). Por:
Gabriel. Motivo: …". No fallback: "… trocada AUTOMATICAMENTE: a ponte do Renan não responde há 95 s." Vai aos
`avisar_user_ids` da config, pelo adaptador da Central, depois do commit (falhar o aviso não desfaz a troca; vira linha
`aviso_falhou`).

---

## 7. Do lado do Gabriel (D)

Nada além de estar logado no Claude da VM dele (usuário `splendor`) e a ponte no ar. Nenhum token sai da VM e não há
script a rodar.

---

## 8. Testes automatizados (`bff/tests/test_ia_origem.py`; Postgres real em `test_ia_origem_postgres.py`, pulado sem `GS_PG_TESTE_URL`)

1. **Troca ao vivo:** `GET /origem` → versão N, Renan; `POST /api/painel/ia/escolhas` para Gabriel; `GET /origem` com
   `If-None-Match: "vN"` → 200, versão N+1, Gabriel (o servidor não cacheia). Consumidor de referência
   (`bff/tests/ia_consumidor_falso.py`, o algoritmo do contrato) com relógio falso: até 15 s depois encaminha para o
   endereço novo; a tela passa a mostrar "aplicada".
2. **Ponte do Gabriel fora do ar = vermelho e sem troca:** notícia com Gabriel `ok=false` → `gs_ia_saude` vermelho, um
   evento, tela vermelha; com Gabriel ATIVO e fallback desligado, 10 notícias vermelhas em 5 min → nenhuma escolha
   nova, um aviso só. Com fallback ligado e Renan verde: troca depois de `vermelho_por_s`, `origem=fallback`, aviso.
   Reserva vermelha → não troca. Segunda troca dentro de `trava_min` → não troca. Sem notícia há 45 s → cinza, não
   verde.
3. **Chave errada = 401:** chave errada, consumidor desconhecido, revogado (no pedido seguinte), sessão do painel no
   lugar da chave, chave de sistema da família (`X-Chave-Interna`) → 401 com a mesma frase, nas três rotas internas.
4. **Nada de segredo em log:** com a chave do consumidor conhecida, varrer `caplog` de todos os testes, as respostas da
   tela (inclusive 4xx/5xx forçados), as linhas `gs_ia_*` e a mensagem do Telegram falso → a chave não aparece (só o
   prefixo de 8). Endereço com `usuario:senha@` é recusado no cadastro (sem ecoar).
5. **Permissão:** administrador sem `ia.trocar` → 403; atendimento com a área vê e não troca; `ia.gerir` concede;
   tirar de si o último `ia.gerir` → 409; chave fora do catálogo estoura na importação.
6. **Append-only (Postgres):** UPDATE, DELETE e TRUNCATE em `gs_ia_escolhas`, `gs_ia_config`, `gs_ia_saude_eventos`,
   `gs_ia_auditoria` → "só de acréscimo"; `conferir` aponta a linha adulterada com o trigger desligado; duas trocas com
   o mesmo `versao_vista` ao mesmo tempo → uma 201, outra 409; duas notícias vermelhas simultâneas com fallback → uma
   troca só.
7. **Telegram:** servidor falso de `tests/central_apoio.py` **[central]**; Renan sem `chat_id` → troca gravada e
   `aviso_falhou`; Telegram fora → a troca fica.
8. **Sem escolha:** `GET /origem` → 503 com a frase; a tela diz "nenhuma origem escolhida".

Rodar o arquivo da mudança, a suíte inteira antes do push (CLAUDE.md §3); `npx tsc --noEmit` e `npm run build` no
painel (inclui o `classes.mjs`).

---

## 9. Roteiro do revisor (manual)

1. `alembic upgrade head` num Postgres descartável; `\d gs_ia_escolhas` mostra os triggers; `UPDATE` recusa.
2. `bff/scripts/ia_conceder.py` concede a uma conta de teste; o Registro de acessos mostra a linha.
3. Painel local: criar "Renan" e "Gabriel", criar o consumidor, guardar a chave num arquivo temporário.
4. Rodar `bff/tests/ia_consumidor_falso.py` contra o BFF local com duas "pontes" falsas (`python -m http.server` em duas
   portas com `/saude`); derrubar uma → vermelho em ≤ 45 s, nada troca.
5. Assumir pela tela; o consumidor falso passa a apontar para a outra em ≤ 15 s; a tela mostra "aplicada às …".
6. Ligar o fallback, derrubar a ativa: troca depois de `vermelho_por_s`, uma vez; o Telegram falso recebe.
7. Revogar o consumidor: o pedido seguinte é 401.
8. `grep` da chave do consumidor nos logs do uvicorn e no `pg_dump`: zero.
9. Ler o contrato como o terminal Nuvem: dá para adaptar o `bot-filtro` sem perguntar?

---

## 10. Riscos e perguntas

**Riscos (com recomendação):**
- **(a) Termos de uso.** Uma assinatura pessoal Claude (Pro/Max) por trás de sistemas que atendem outras pessoas (o bot
  dos clientes, o meuPlano, as empresas do TermoVision) pode não ser permitida pelos termos da assinatura; o caminho
  suportado para uso de empresa é a chave de API com pagamento por uso. **Pergunta ao Renan, sem bloquear.** O desenho
  já acomoda: uma ponte com `ANTHROPIC_API_KEY` vira mais um perfil.
- **(b) Concentração.** As chaves das duas pontes passam a morar no `bot-filtro` (cofre). O GS não guarda nenhuma; quem
  invadir a tela só escolhe entre endereços que o `bot-filtro` já conhece (decisão 1).
- **(c) Troca no meio de uma conversa.** Cada chamada é independente (a conversa vai inteira no corpo e a ponte roda sem
  sessão, `llm-claude.py:231`): a chamada em curso termina na ponte antiga, a próxima vai à nova. Perde-se o cache de
  prompt da conta anterior (a 1ª chamada custa mais).
- **(d) Vazamento por log.** A ponte não loga corpo (`llm-claude.py:311-315`); o `bot-filtro` não pode logar
  `Authorization` nem a chave do consumidor (contrato). A ponte devolve no 502 até 300 caracteres do erro do `claude -p`
  (`:353`): conferir que ali não sai caminho de credencial **[a conferir]**.
- **(e) O TermoVision troca junto** (`llm-claude.py:22-26`): a "IA do sistema" das empresas passa a gastar a conta do
  Gabriel. O aviso do Telegram diz "IA dos sistemas", não "do bot".
- **(f) Capacidade.** A ponte tem 3 vagas para 4 vCPU (`:50`); a VM do Gabriel precisa de folga equivalente **[a
  conferir]**. VPN caída = ponte do Gabriel vermelha (esperado).

**Perguntas ao Renan:**
1. Termos de uso: seguimos com assinaturas ou nasce um perfil de chave de API da empresa? (risco a)
2. O Gabriel tem conta no GS? (o bootstrap concede a uma conta que exista; não conferi no banco, que é a produção.)
3. Quem recebe o aviso: só o Renan, ou também quem trocou?
4. Trocar também por LIMITE da conta (502 com o texto de limite), não só por ponte fora do ar? Pediria um
   `/saude?profundo=1` que roda um `claude -p` mínimo (custa uma chamada por sonda).
5. `/api/v1/interno/ia/origem` (padrão das portas de máquina) ou o `/api/ia/origem` do pedido?

---

## 11. Ordem dos commits (depois do merge da Central)

1. `feat(ia): tabelas da Origem da IA, só de acréscimo no Postgres` — migração, modelos, triggers, teste Postgres.
2. `feat(ia): serviço da origem (escolha com versão, saúde, auditoria encadeada)` — `services/ia_origem.py` + testes.
3. `feat(ia): permissões ia.trocar/ia.gerir e o script de concessão` — guarda, `bff/scripts/ia_conceder.py`.
4. `feat(ia): porta interna /api/v1/interno/ia e o contrato` — rotas, ETag, `docs/CONTRATO_ORIGEM_DA_IA.md`, testes de
   chave e de log.
5. `feat(ia): fallback em dados e o aviso pelo Telegram da Central` — máquina de estados + testes.
6. `feat(painel): adm-gs › Origem da IA` — área no catálogo, item no menu, `SoArea`, tela.
7. `docs: Origem da IA no CLAUDE.md`.

---

## 12. Critérios do revisor (0 a 10 cada)

- **(a)** O segredo nunca vaza e só serviço autorizado recebe o que lhe cabe: o GS não guarda nem entrega chave de
  ponte; a chave do consumidor só existe como hash, aparece uma vez, nunca em log, tela ou erro; chave errada ou
  revogada = 401.
- **(b)** Nada fixo em código: perfis, endereços, ativo, consumidores, config do fallback, avisados e permissões são
  DADOS; escolhas, config, eventos e auditoria são imutáveis no Postgres e versionados; permissão própria, que o
  administrador não tem por perfil.
3. A troca pela tela chega ao `bot-filtro` em até 15 s, sem reiniciar, e a tela mostra quando foi aplicada.
4. Saúde honesta: verde só com notícia de até 45 s e `/saude` 200; vermelho e cinza distintos; quem sonda e com que
  chave está definido.
5. Ponte fora do ar nunca troca sozinha com o fallback desligado; ligado, segue §4 sem oscilar e sempre avisa.
6. O contrato basta para o terminal Nuvem adaptar o `bot-filtro`, inclusive com o GS fora do ar.
7. A tela segue as regras da casa: seletor + confirmação com o texto pedido, frases da API, "—" para ausência.
8. A dependência da Central é respeitada (migração em cima, aviso pelo adaptador dela, nada na `main` antes).
9. Os testes da §8 existem e passam, inclusive os de Postgres real.
10. Riscos e perguntas registrados com recomendação; o não conferido está marcado.


## Estado provisório em produção (aviso do terminal Nuvem, 10/12/2026)

A pedido do Renan, a IA JÁ está chaveada para a conta do Gabriel, sem o GS:

- **A ponte do Gabriel ADOTADA** é a que o Nuvem criou: `llm-claude-ponte.service` (unit de SISTEMA em
  `/etc/systemd/system/`, `User=splendor`, `Restart=always`), código em `/home/splendor/llm-claude/llm-claude.py`
  (cópia de `/tmp/llm-claude.py`), escutando em `10.200.20.34:18091` (VPN), chave em `/home/splendor/llm-claude/chave`
  (no cofre: `llm-ponte-gabriel`). Não se cria outra ponte: a 2ª que este terminal tinha subido na 18090 (serviço de
  usuário) foi DESLIGADA e a chave dela destruída (`shred`), sem nunca ter recebido tráfego.
- **O bot-filtro da srvclaude** lê hoje o arquivo `/var/lib/llm-origem` (`renan` | `gabriel`) a cada pedido e encaminha
  `/llm/*` para a ponte escolhida, trocando a chave; está em `gabriel`. Quando a rota do GS estiver no ar, o Nuvem troca
  a leitura do arquivo pela do `GET …/ia/origem` (este contrato); o arquivo passa a ser o "último valor conhecido" do
  item 8 (GS fora do ar).
- **A primeira escolha gravada pelo GS** tem de ser `Gabriel` (o estado real), para a migração da fonte não trocar a
  conta sem ninguém pedir. O script de concessão (`ia_conceder.py`) grava a escolha inicial lida de um argumento
  explícito, com motivo "estado herdado do arquivo /var/lib/llm-origem".
- **`/saude` autenticado:** a ponte adotada responde `GET /saude` (o Nuvem testou); se ainda é a versão sem chave do
  original, a troca para a versão com chave (que diz se o `claude` está logado e o tempo de uma chamada mínima, com
  cache de 60 s) é COMBINADA com o Nuvem antes, porque o bot-filtro sonda essa rota: o código pronto está em
  `infra/ponte-ia/llm-claude.py` deste repositório (variáveis `LLM_CLAUDE_HOST/PORTA/CHAVE/CWD`; padrão = srvclaude).
  Reiniciar a unit de sistema exige root (o Nuvem), e a ponte está servindo a produção.
