# Revisão independente — Central de notificações, rodada 1 (10/12/2026)

Revisor sem contexto anterior. Objeto: os 8 commits de `worktree-agent-a2f6509254fedc2cd` acima de `origin/main`
(`9201968` … `39de27e`) e o script de main `bff/scripts/confirmar_usinas_fora_do_gs.py` com o teste dele. Régua: o
plano `docs/planos/2026-12-10-central-de-notificacoes.md` (§15 e §16–§18) e o `CLAUDE.md`.

**Veredito: REPROVADO.** A nota geral é 8,1, mas um critério ficou abaixo de 7: (i), porque a mensagem corta o
texto, o que o `CLAUDE.md` proíbe com ⛔. O núcleo (não perder nem duplicar, atraso, teto, tentativas, imutabilidade,
permissão) passou em todos os testes de verdade que fiz. A correção do defeito alto é pequena.

## Como verifiquei (de verdade, não só lendo)

Ambiente: Postgres 17 próprio (cluster novo, porta 55491), `alembic upgrade head` até `b7c9d1e3f5a7`. API do branch
com uvicorn (portas 18710 e 18711, os dois processos no mesmo banco). Telegram FALSO e meuWatt FALSO locais (`fakes.py`,
portas 18701 e 18702; `GS_TELEGRAM_API_URL` e `base_url` da integração apontando para eles). Token falso
`987654:SEGREDO-TOKEN-FALSO-xyz`. Nenhuma API real foi chamada. Os scripts, os logs e o banco ficaram em
`/tmp/claude-1000/s/401570778233/scratchpad/revisor1/`.

| # | Verificação | Resultado |
|---|---|---|
| 1 | Destinatários Renan e Kewyn. Links por `POST /telegram/{uid}/link`; `/start <código>` injetado no `getUpdates` falso. Gatilho criado pela API (nasce **desligado** mesmo pedindo `ligado:true`), ligado por versão nova, horário de agora +3 min | `chat_id` gravado (5001/5002); o mesmo código reusado por outro chat e um código inventado receberam "Este link não vale mais". No horário, **1 mensagem por pessoa** no Telegram falso. Histórico: `enviado`, tentativa 1 `iniciada` + `desfecho aceita` com `message_id`, texto guardado |
| 2a | `kill -9` antes de 09:45 e 09:52 (teto 5 min); API de volta às 09:55 | 09:45 `perdido` ("o servidor não rodou a tempo: às 09:55 o horário de 09:45 já tinha passado do teto de 5 min"), uma linha por pessoa. 09:52 saiu **uma vez**, `atrasado`, com o cabeçalho "· saiu 09:55, atrasou". `proxima_em` foi para amanhã |
| 2b | `kill -9` NO MEIO do `sendMessage` (Telegram falso com 15 s de atraso). O falso completou o envio ao Renan | Depois de o arrendamento vencer, o envio do Renan ficou `incerto` ("PODE ter saído — confira") e **não foi repetido**. O do Kewyn, preso pelo mesmo arrendamento, saiu depois, 5,5 min atrasado (ver o defeito M1) |
| 3 | Dois processos da API **e** 10 processos chamando `motor.rodar_tique` no mesmo instante do horário | Só 2 mensagens (uma por pessoa). `GROUP BY gatilho, agendado, destinatário, canal HAVING count>1` voltou vazio. 6 `PUT` concorrentes com a mesma `base`: 1 deu 200, 5 deram 409. 6 "reenviar" concorrentes do mesmo envio: 1 deu 200, 5 deram 409, 1 reenvio |
| 4 | Telegram falso devolvendo 500 três vezes | Renan: tentativas 1 e 2 com `erro_transitorio` (+1 min, +2 min), a 3ª `aceita`. Kewyn: 1 erro e depois aceita. Tudo nas tentativas e no `erro`. Também houve um `ReadTimeout` (o meu falso travou, defeito meu), e o motor marcou `incerto` sem repetir |
| 5 | psql: UPDATE, DELETE e TRUNCATE em `gs_central_versoes`, `gs_central_auditoria` e `gs_central_tentativas` | Os 9 foram recusados pelo trigger ("é só de acréscimo"). Com o trigger desligado, adulterei a linha 7 e `GET /auditoria` respondeu `integra: false, quebra_id: 7`. As edições criam a versão N+1, e a auditoria guarda quem, motivo, `versao_antes/depois` e `diferencas`. O Kewyn sem permissão recebeu 403 com a frase. O gerente que tentou se conceder recebeu 403; o técnico, 400; a conta de outra empresa, 404 |
| 6 | meuWatt falso: dado de 3 h, 500 numa usina, Leituras 503, todas as usinas em 500, integração desligada | Usina velha: "⚪ sem dado desde 07:05 … não sei dizer se gera". Usina com erro: ⚪ "não consegui ler". Todas falhando: a mensagem sai com "Nada aqui afirma estado". A usina parada vem primeiro (🔴). Ver o defeito A1 sobre o texto do motivo |
| 7 | Procura do token em `api*.log`, nas respostas de `/api/empresa/central*` e `/api/painel/central/canais`, no banco (`erro`, `texto`) e no `dist` do painel | 0 ocorrências. Com o httpx em DEBUG, a linha sai `…/bot<token>/getMe` |
| 8 | `npm run build` do painel | Passou (`tsc -b`, vite e `classes.mjs`). A tela foi lida inteira. Não consegui renderizá-la: o chromium desta VM não tem a `libatk`. Seletores são lista suspensa pesquisável com caixas; não há chips |
| 9 | Suíte do BFF inteira, com `GS_PG_TESTE_URL` apontando o meu Postgres | `8 failed, 2293 passed, 2 skipped` (15 min 31 s). As 8 falhas são as já conhecidas de `origin/main`: 5 em `test_automacoes.py`, 1 em `test_fonte_do_bot.py`, 2 em `test_sonda.py`. Os testes da Central, incluindo `test_central_postgres.py` contra o Postgres: 81 passaram. Suíte do `whatsapp/`: 106 passaram |
| 10 | `confirmar_usinas_fora_do_gs.py` contra o **Postgres** (`conf_pg.py`), com 7 pedidos, Itatiba-Ineer criada pelo TermoVision e "Conchas" só com TermoVision e sem histórico | O ensaio não gravou nada (estado idêntico). `--aplicar`: 2 vínculos, 3 criadas; 852→Itatiba e 2471→Conchas entraram **novas**, marcadas "possível duplicata", sem ligar à usina de origem TermoVision; os 2 pedidos TermoVision ficaram `descartada`. Rodado de novo: "0 feitas, 7 já decididas", estado idêntico. O `usinas_fora_do_gs.py` só lê: nenhum `commit`/`add`, termina em `rollback` |

## Notas por critério (§15)

| Critério | Nota | Por quê |
|---|---|---|
| (a) não perde nem duplica; cobre todas as usinas do GS e avisa as pendentes | 8 | Provado com `kill -9` na hora e no meio, dois processos, 10 voltas concorrentes e reenviar concorrente. A usina só do TermoVision fica fora da mensagem. A sem meuWatt sai numa linha. A tela diz "0 usinas aguardam confirmação" lendo a fila. Desconto: o arrendamento de 5 min prende todos os envios da volta depois de uma queda (M1) |
| (a2) canais plugáveis como dado, só o Telegram ligado | 8 | São 5 linhas na tabela e só o Telegram ligado. Vários canais por pessoa. `sem_canal` aparece com o motivo. O token não vaza. Testei só contra o servidor falso. Desconto: ligar e desligar canal não tem trilha (M2); os adaptadores WhatsApp e push não têm nenhum teste (M4) |
| (a3) scripts de usinas | 9 | Ensaio, idempotência, regra do TermoVision e dispensa: tudo conferido no Postgres |
| (b) nada fixo; versão imutável; auditoria só de acréscimo | 8 | Triggers, versão N+1, 409 de concorrência e cadeia de hash que detecta adulteração. Desconto: a tela não mostra "antes → depois" (M3); a troca de canal fica sem trilha (M2) |
| (c) Brasília, atraso uma vez, teto `perdido`, trava | 9 | Provado em 09:45/09:52. A origem `central` está em `PROATIVAS`, com `evento_em` = consulta |
| (d) nunca afirma estado sem dado fresco | 8 | Cada linha leva a hora do dado; sem leitura sai ⚪; a falha total avisa. Desconto: relé lido pela reserva e "ok" sai 🟢 sem dizer que foi pela reserva (B1) |
| (e) todo envio registrado, backoff, estado em frase, entregue só com prova | 8 | Tentativas `iniciada` e `desfecho`, backoff 1 e 2 min, "Enviado (aceito pelo canal)" em vez de "entregue". Desconto: o carimbo do desfecho é a hora do início da volta, não a real (B2) |
| (f) multiempresa e permissão | 9 | 404 sem nome para outra empresa. `central.editar` só pelo administrador. O gerente não se concede. Destinatário só da empresa, com o recorte `usinas_do_bot` |
| (g) reuso, regras do bot intactas | 9 | Reusa `usinas_do_bot`, `_da_reserva`, `na_janela`, `push.enviar`, o gateway, a trava, `aviso_na_conversa` e a volta de 1 min. A suíte só tem as falhas antigas |
| (h) testes da §9 e roteiro §10 | 7 | 81 testes da Central verdes, incluindo o Postgres. Faltam itens da §9: WhatsApp com a mesma chave, janela/adiado, status da Meta, push `incerto`, `GS_CENTRAL_DESLIGADA`, inversor `ignored` e a lista com mais de 8 (M4) |
| (i) mensagem curta e legível; texto nunca cortado | **6** | Os problemas vêm primeiro e "tudo normal" sai certo. Mas o motivo da falha é a exceção crua do httpx, com a URL interna, **fatiada em 120 caracteres no meio da palavra** ("For more infor"). Isso fere o ⛔ "Texto NUNCA é cortado" (A1) |
| (j) segurança operacional | 9 | Nenhum `.env` novo. O token só vai em variável. O gatilho nasce desligado e sem destinatários. Nenhum id de produção em migração |
| **Geral** | **8,1** | Média simples. REPROVADO por (i) < 7 |

## Defeitos

### Alto

**A1. O motivo da falha na mensagem é cru, leva a URL interna e é cortado no meio da palavra.**
`bff/app/services/central/status_usinas.py::_motivo` devolve `str(e)[:120]`. Prévia com o meuWatt em 500:
```
⚪ Não consegui ler o meuWatt às 10:13 (Server error '500 Internal Server Error' for url
'http://127.0.0.1:18702/plants/ouro-fino/monitoring/current'
For more i; Server error '500 Internal Server Error' for url '…/plants/pirapozinho/monitoring/current'
For more; Server error … 'http://127.0.0.1:18702/plants/tiete/monitoring/current'
For more infor). Nada aqui afirma estado.
```
O mesmo texto aparece na linha da usina e de novo em "Problemas" (envio 9 de `gs_central_envios`). Isso fere o ⛔ "Texto
NUNCA é cortado … nem de fatiar a string para caber". O texto também é ilegível no celular e expõe o endereço do
upstream (em produção, `https://api.meuwatt.com.br/plants/<slug>/…`). Acontece justamente no caso que a mensagem
existe para cobrir: o meuWatt fora.
**Correção:** traduzir a exceção para uma frase curta e inteira, sem URL nem fatia. Por exemplo: `HTTPStatusError` →
"o meuWatt respondeu erro 500"; `TimeoutException` → "o meuWatt não respondeu a tempo"; `ConnectError` → "não consegui
falar com o meuWatt"; `RuntimeError` da integração → a frase que ela já traz. Na falha total, juntar os motivos
iguais, que hoje se repetem uma vez por usina. Falta também um teste que exija nenhuma URL e nenhuma palavra cortada.

### Médio

**M1. O arrendamento do envio (5 min) é igual ao teto mínimo (5 min), e uma queda prende todos os envios da volta.**
`motor.reivindicar` trava até 50 envios com o mesmo `rodando_ate = agora + 5 min`. Se o processo morre no primeiro,
os outros já reivindicados (e ainda sem tentativa) só voltam 5 min depois. No teste 2b, o Kewyn recebeu às 10:03 o
status das 09:57, marcado "atrasou", embora nada tivesse sido tentado para ele. Com `teto_atraso_min = 5` (o mínimo
aceito), esses envios viram `perdido`/`falhou` sem nunca ter saído.
**Correção:** arrendamento curto (ex.: 90 s) renovado durante a composição; ou reivindicar um envio por vez; ou
teto mínimo bem acima do arrendamento.

**M2. Ligar e desligar canal não deixa trilha.** `PUT /api/painel/central/canais/{chave}` muda a linha no lugar e
guarda só o último `atualizado_por_id`/`atualizado_em`. Ligar não pede motivo. Desligar o Telegram cala a Central de
todas as empresas, e depois não há como saber quem fez, quando nem antes → depois. Isso vai contra "nada fixo …
auditoria só de acréscimo".
**Correção:** uma linha só de acréscimo por mudança de canal (tabela própria com trigger, ou `gs_acessos`), com motivo
também ao ligar.

**M3. A tela não mostra "antes → depois".** O plano (§3.2, §8) diz que a tela mostra a diferença. Em `Central.tsx`, as
Versões listam número, quem, quando e motivo; a Auditoria lista ação, quem e motivo. O campo `diferencas`, que a API
devolve em `GET /auditoria`, não é desenhado, e `GET /gatilhos/{id}/versoes` nem o calcula.
**Correção:** desenhar `diferencas` como linhas "campo: antes → depois".

**M4. Testes da §9 que faltam**, e o código correspondente roda no dia em que o Renan ligar os canais:
- WhatsApp: a retomada com a mesma `idempotencia` (item 5), o `adiado` e a janela com `entregar_adiadas` (item 8) e
  `status_da_meta` (item 9);
- push `incerto` depois de queda;
- `GS_CENTRAL_DESLIGADA` (item 17);
- inversor `ignored` fora da conta e a lista com mais de 8 e "… e mais N" (item 11).

A grep em `tests/test_central_*.py` não acha `adiado`, `status_da_meta`, `entregar_adiadas`, `ignored`, `e mais` nem
`GS_CENTRAL_DESLIGADA`.

### Baixo

- **B1.** Os relés lidos pela reserva e "ok" não aparecem na mensagem. Com Leituras em 503, Ouro Fino saiu 🟢 sem
  dizer "relés pela reserva". A §6.1 pede que a mensagem diga. Só `prova.reles.fonte` registra.
- **B2.** Os carimbos usam a hora do início da volta. Em `_processar`, `fim = _agora() if agora is None else agora`
  é sempre `agora`. Por isso o desfecho tem o mesmo `em` da iniciada, e `entregue_em`/`composto_em`/`evento_em` não
  são a hora real.
- **B3.** A usina ativa só do TermoVision aparece na lista de usinas do editor (`config.usinas_da_empresa`) e nunca
  entra na mensagem (`usinas_do_escopo`). No meu cenário, "SoTermo Ativa" aparecia como opção. Usar o mesmo filtro, ou
  marcá-la como "não entra no status".
- **B4.** Na tela: os horários são texto livre separado por vírgula (o plano pede lista pesquisável e "adicionar"); o
  modelo é JSON cru num `textarea`; o carregamento mostra "Carregando…" em vez de esqueleto (regra dos quatro estados).
- **B5.** `reenviar` faz `e.estado = "a_tentar"` por chave primária, sem condição de estado. Há uma corrida teórica
  entre dois cliques. Não a reproduzi (6 pedidos concorrentes deram 1 reenvio). Correção: `UPDATE … WHERE estado IN
  ('falhou','sem_canal','incerto') RETURNING`.
- **B6.** `versoes._relogio` zera `rodando_ate` ao salvar e pode soltar a trava de um `materializar` em curso. A
  janela é de milissegundos e a única da tabela segura a duplicata, mas o `proxima_em` pode ser regravado com a versão
  velha.
- **B7.** A cadeia de hash não detecta a remoção das ÚLTIMAS linhas (não há âncora fora do banco). Isso só acontece
  com o trigger desligado. Vale anotar junto da pergunta 7 da §12.
- **B8.** `ConfigInvalida` responde 400; o plano diz 422. Cosmético.

## O que está bom (para não se perder na correção)

- A reivindicação atômica, a única por (gatilho, horário, destinatário, canal) e o par `iniciada`/`desfecho`
  aguentaram tudo o que tentei: `kill -9` na hora e no meio do envio, dois uvicorns e dez voltas simultâneas.
- O canal sem idempotência vira `incerto`, nunca é repetido em silêncio. O `ReadTimeout` também vira `incerto`.
- O atraso dentro do teto sai uma vez com "saiu HH:MM, atrasou". O que passou do teto fica `perdido` com a frase.
- Triggers só de acréscimo no Postgres, cadeia de hash por empresa e 409 nas edições concorrentes.
- O vínculo do Telegram é de uso único, guarda só o hash e responde quem usa link vencido ou inventado.
- O script de confirmação faz o ensaio sem gravar, é idempotente, não liga usina do meuPlano à de origem TermoVision e
  dispensa as do TermoVision.
