# Plano — Central de notificações de automação (10/12/2026)

> Plano, não implementação. Escrito pelo planejador em 10/12/2026, na VM srvmwhelpoer, **sem acesso ao banco de
> produção nem ao cofre**. Toda referência `arquivo:linha` foi conferida no código nesta data (repo `Gestao-Solar`,
> `main` em `1cad9d2`; o contrato do meuWatt em `~/meuwatt/mw-api`). O que não pôde ser conferido está marcado
> **[a conferir]**.

## 0. O pedido, nas palavras do dono

Uma CENTRAL DE NOTIFICAÇÕES DE AUTOMAÇÃO: os gatilhos de disparo de mensagens (por horário e, onde já houver evento,
por evento), cada um com nome, destinatários, canal, modelo da mensagem, liga/desliga e histórico de envios (quando,
para quem, texto, entregue ou não, tentativas). Primeiro gatilho: **"Status das usinas", todo dia 08:00, 12:00,
15:00 e 17:00 (Brasília)**, para o Renan e o "Kevin" (provavelmente o Kewyn: o nome aparece no código em
`bff/app/services/cadastro.py:187`, "as 17 do Kewyn"; a conta não pôde ser conferida daqui).

## 1. O que já existe e o que falta (conferido)

| Peça | Onde | Serve? |
|---|---|---|
| Regra de automação (uma linha, JSON) | `bff/app/models/automacao.py:21` (`gs_automacoes`) | Parcial: é de UMA pessoa (`user_id` = quem lê com o token dela e quem recebe, `:25-26`), mutável no lugar, sem versão nem auditoria |
| Registro de saída | `bff/app/models/automacao.py:56-58` (`gs_automacao_disparos`, única `automacao_id, chave, user_id, ensaio`) | Parcial: uma linha por saída, sem tentativas; ver a falha abaixo |
| Motor de 1 min | `bff/app/main.py:199-217` (`_rodar_automacoes_de_minuto_em_minuto`), ligado em `:227-230` só com `GS_MOTOR_MINUTOS>0` e sem `GS_AUTOMACOES_DESLIGADAS` | Sim: a volta onde a central entra |
| Trava por linha | `bff/app/services/automacoes.py:352` (`pegar_devidas`: `UPDATE … WHERE … RETURNING`, `rodando_ate`, `TRAVA` 10 min em `:45`) | Sim: o mesmo padrão de reivindicação |
| Próxima hora marcada | `automacoes.py:162` (`proxima_execucao`, UMA hora por regra, Brasília via `core/datas.BRT`) | Reaproveitar a ideia; precisa aceitar várias horas |
| Atraso | `automacoes.py:47` (`ATRASO_MAX` 60 min) e `:953-978` (`_avaliar_horario`: atrasada dispara com "(era para HH:MM; atrasou)", acima disso `perdida`) | Sim: mesma régua |
| Janela de 24 h do WhatsApp | `automacoes.py:1145` (`na_janela`, folga `JANELA` 23h50 em `:59`) e `avisos.py:688` (`na_janela_do_whatsapp`) | Sim |
| Entrega WhatsApp/push/adiada | `automacoes.py:1185` (`_entregar`), `:1219` (`_whatsapp`), `:1249` (`entregar_adiadas`) | Sim, como peças |
| Trava de horário | `bff/app/services/trava_de_horario.py:24` (`LIMITE` 1 h), `:28` (`PROATIVAS`), `:43` (`motivo`) | Sim: a central é aviso proativo |
| Modelo da Meta | `bff/app/clients/whatsapp.py:168` (`templates()`), `:176` (`enviar_template`, exige `evento_em`); `motor.py:59` (`TEMPLATE_POR_TIPO`, nomes fixos em código) | Sim o envio; o nome do modelo passa a ser DADO |
| Status da Meta (entregue/lida) | `motor.py:584` (`registrar_status`, por `wamid` em `gs_notificacoes_enviadas`), chamado de `api/v1/interno_whatsapp.py:96` | Sim: o "entregue" vem daqui |
| Leitura do meuWatt | `clients/meuwatt.py:275` (`monitoramento_atual` → `/plants/{slug}/monitoring/current`), `:347` (`leituras` → `/plants/{slug}/readings`) | Sim |
| Régua dos relés | `assistente_geracao.py:535` (`reles`: proteção = sem `is_temperature_relay` e sem modelo `abs*`; estado pela tela Leituras, `comm`), `diagnostico.py:238` (`ultima_leitura`), `:327` (`_da_reserva`), `:355` (`_cegueira`) | Sim |
| Régua de frescor | `assistente_geracao.py:210` (`VELHO_S` = 20 min), `:1281` (`_fresca`); `diagnostico.py:233` (`FRESCO` 20 min) | Sim |
| Inversor parado | `avisos.py:211` (`_parados`: `down`/`fault`, sem `ignored` e sem `bedtime`) | Sim |
| Tela | `painel/src/features/empresa/Automacoes.tsx` (384 linhas), menu `painel/src/shell/Layout.tsx:141`, rota `painel/src/App.tsx:202`, API `bff/app/api/v1/empresa_automacoes.py` (guarda `gestor_empresa_atual`, recorte `empresas.no_escopo`) | Modelo de tela; a central é tela própria |

**A falha que o modelo atual tem e a central não pode ter.** `_disparar` grava a linha `pendente` e dá commit
(`automacoes.py:1161-1166`) ANTES de entregar; se o processo morre entre o commit e `_entregar`, a linha fica
`pendente` para sempre (nenhum código a retoma) e a única impede o reenvio: **o aviso se perde sem aparecer como
falha**. E o inverso: morrer depois de o gateway aceitar e antes do commit do status deixa `pendente` uma mensagem que
saiu. A central resolve as duas (§4).

**Por que não reaproveitar `gs_automacoes` como está (decisão):** (1) a regra é de uma pessoa e lê com o token DELA
(`automacoes.py:11-12`, `_mw` em `:465`); a central é da EMPRESA, com vários destinatários; (2) o pedido exige versão
imutável e auditoria append-only, e `gs_automacoes` é editada no lugar (`mudar`, `:290`); (3) `gs_automacao_disparos`
não tem tentativas nem recuperação. Enfiar isso em `gs_automacoes` mudaria o comportamento das regras do bot que estão
no ar. **Decisão: tabelas novas (prefixo `gs_central_`), reaproveitando as FUNÇÕES** (janela, push, gateway, trava,
leituras, `registrar_status`) e a volta de 1 min. As regras do bot seguem como estão; a tela da central mostra um
atalho para Automações (unificar as duas fica como pergunta, §12).

## 2. Canais

> **Decidido pelo Renan em 10/12/2026 (substitui o texto abaixo, que fica como registro):** os canais são
> enviadores plugáveis DEFINIDOS EM DADO (`gs_central_canais`: Telegram, WhatsApp/Meta, e-mail, SMS e push, cada um
> com liga/desliga e o motivo de estar indisponível). Cada destinatário escolhe UM ou VÁRIOS canais no gatilho. **Só
> o Telegram nasce habilitado**; os outros aparecem "indisponível / desligado" com o motivo até o Renan ligar
> (adm-gs, `PUT /api/painel/central/canais/{chave}`). **Nenhum modelo da Meta é criado.** Ver §16 para o que foi
> construído e as pendências de cada canal.

- **Não existe bot de Telegram no GS** (nem `@Gestaosolar_bot` em nenhum repositório). O bot do GS é o **WhatsApp**
  (`whatsapp/`, gateway). Canais propostos: **WhatsApp** e **push do aplicativo** (`services/push.enviar`,
  `push.py:49`, exige `evento_em`). **E-mail** fica no catálogo como canal *indisponível* até haver remetente
  (`GS_SMTP_*`; o CLAUDE.md diz que não há caixa do GS) — a tela o mostra cinza com o motivo.
- **WhatsApp fora da janela de 24 h só com MODELO aprovado pela Meta.** O repositório registrou zero modelos em
  26/11/2026; daqui não dá para conferir o estado atual (o catálogo vem do gateway, `GET /interno/templates`,
  `whatsapp/gateway/api/interno.py:136`) **[a conferir na tela adm-gs › WhatsApp]**. A Meta recusa variável de modelo
  com quebra de linha, então o status inteiro não cabe num modelo. Proposta: modelo curto de utilidade
  `gs_status_usinas` ("Status das usinas {{1}}: {{2}}. Responda esta mensagem para ver o detalhe."), cujo nome é DADO
  na versão do gatilho, nunca código. A resposta da pessoa abre a janela e o detalhe guardado sai antes da resposta
  do bot (o mesmo caminho de `entregar_adiadas`, `automacoes.py:1249`).
- **O que acontece às 08:00 com quem não falou com o bot em 24 h**, por ordem: (1) push, se a pessoa tem o aplicativo
  com aviso (`avisos.tokens_do_usuario`, `avisos.py:706`); (2) o modelo da Meta, se a versão tiver um e ele estiver
  aprovado; (3) senão o WhatsApp fica **adiado** até a próxima mensagem dela, no máximo até o teto (§5), e depois
  **venceu**. A tela diz exatamente isso por destinatário ("Esperando a pessoa falar", "Venceu sem chegar"). Nunca se
  marca "entregue" sem o status `delivered` da Meta ou o push aceito pelo Expo.
- **Passo do Renan:** criar o modelo `gs_status_usinas` na Meta (categoria Utilidade) e esperar a aprovação. Sem ele,
  o canal funciona só na janela.

## 3. Modelo de dados

Migração Alembic nova em `bff/alembic/versions/` com `down_revision` = a cabeça atual (pela leitura dos arquivos,
`7f1c93ab52de`; **conferir com `alembic heads` antes**). Tudo com `empresa_id` (o recorte de `empresas.no_escopo`).

### 3.1 `gs_central_gatilhos` — a identidade e o relógio (mutável, só o motor e o apontador)
`id`, `empresa_id` (FK `gs_empresas`, NOT NULL), `criado_em`, `criado_por_id`, `versao_atual_id` (FK para 3.2),
`proxima_em` (timestamptz: o próximo horário agendado ainda não materializado), `rodando_ate` (a trava),
`ultima_volta_em`, `ultimo_erro`, `arquivado_em` (apagar = arquivar; o histórico fica).
**Nenhum campo editável pela pessoa mora aqui**: tudo o que a tela muda vira versão nova.

### 3.2 `gs_central_versoes` — a configuração, IMUTÁVEL
`id`, `gatilho_id`, `numero` (único por gatilho), `criada_em`, `criada_por_id` + `criada_por_nome` (retrato: a conta
pode mudar de nome), `motivo` (obrigatório, ≥ 5 caracteres) e a configuração inteira:
- `nome` ("Status das usinas"), `ligado` (bool: **ligar/desligar é versão nova**, com motivo);
- `tipo` = `horario` (fase 1) | `evento` (fase futura, §11); `conteudo` = `status_usinas` (o compositor, §6);
- `horarios` (`["08:00","12:00","15:00","17:00"]`), `dias` (0–6, vazio = todos), `fuso` (`America/Sao_Paulo`,
  gravado para a versão dizer em que fuso foi pensada; o cálculo usa `core/datas.BRT`, `datas.py:38/45`);
- `escopo` (`{"todas": true, "menos": [...]}` ou `{"usinas": [ids]}` de `gs_plant_links` da empresa);
- `destinatarios` (`[{"user_id": 12, "canais": ["whatsapp","push"]}]`, só contas de `empresas.contas_da_empresa`,
  `empresas.py:69`, conferidas ao salvar E a cada envio);
- `modelo` (os blocos de texto, §6.4) e `modelo_meta` (`{"nome": "gs_status_usinas", "idioma": "pt_BR"}` ou nulo);
- `parametros` (`frescor_min` 20, `teto_atraso_min` 60, `tentativas_max` 5 — com mínimos e máximos validados);
- `hash` (sha256 do JSON canônico da configuração) — a tela mostra "antes → depois" pela diferença das duas.

### 3.3 `gs_central_auditoria` — APPEND-ONLY
`id`, `em`, `empresa_id`, `gatilho_id`, `acao` (`criou | editou | ligou | desligou | arquivou | testou |
concedeu_permissao | tirou_permissao | reenviou`), `por_id` + `por_nome`, `motivo`, `versao_antes_id`,
`versao_depois_id`, `diferencas` (JSON `{campo: [antes, depois]}`), `ip`, `aparelho`, `hash_anterior`, `hash`
(cadeia: `sha256(hash_anterior || linha canônica)`). A cadeia não impede adulteração por quem é dono do banco, mas a
torna **detectável** (rota de conferência, §7). Também vai uma linha em `gs_acessos` pela regra do repositório
(`acessos.retrato`/`acessos.mudou`) quando a mudança for de PERMISSÃO.

### 3.4 `gs_central_envios` — uma linha por (gatilho, horário agendado, destinatário)
`id`, `gatilho_id`, `versao_id` (a versão que valia na materialização), `empresa_id`, `agendado_para` (UTC),
`destinatario_id`, **única `(gatilho_id, agendado_para, destinatario_id)`** — é ela que impede duplicar;
`estado` (§4), `atrasado` (bool) e `atraso_s`, `texto` (o que foi composto), `leitura` (JSON: de cada usina, a hora
de cada dado usado — a prova), `evento_em` (a hora passada à trava), `composto_em`, `proxima_tentativa_em`,
`rodando_ate`, `tentativas` (contador), `canal_final`, `entregue_em`, `erro`.

### 3.5 `gs_central_tentativas` — APPEND-ONLY
`id`, `envio_id`, `n`, `canal` (`whatsapp_texto | whatsapp_modelo | push`), `iniciada_em`, `terminada_em`,
`resultado` (`aceita | recusada | erro_transitorio | erro_permanente | barrada_trava | incerta`), `erro`,
`wamid`, `notificacao_id` (FK `gs_notificacoes_enviadas`, para o `delivered/read` da Meta voltar por
`motor.registrar_status`, `motor.py:584`). **Uma tentativa nasce `iniciada` (linha 1) e o desfecho é OUTRA linha**
(`n` igual, `fase = desfecho`): assim a tabela é só de acréscimo e o "morreu no meio" fica visível.

### 3.6 `gs_central_permissoes` — quem edita
`(user_id, empresa_id, chave)` única, `concedido_por_id`, `concedido_em`. Chave única hoje: `central.editar`. Motivo:
`exige_area` (`security.py:484`) é das áreas do STAFF da plataforma (`gestor_atual`), e o oem-gs não tem área por
pessoa — todo gerente abre tudo. Conceder/tirar gera linha na auditoria 3.3 e em `gs_acessos`.

### 3.7 Proteção no banco (Postgres 17)
Na migração, só se `op.get_bind().dialect.name == "postgresql"` (a suíte roda em SQLite, §9):
```sql
CREATE FUNCTION gs_so_acrescimo() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'a tabela % é só de acréscimo (% recusado)', TG_TABLE_NAME, TG_OP; END $$;
CREATE TRIGGER gs_central_versoes_so_acrescimo BEFORE UPDATE OR DELETE ON gs_central_versoes
  FOR EACH ROW EXECUTE FUNCTION gs_so_acrescimo();
CREATE TRIGGER gs_central_versoes_sem_truncate BEFORE TRUNCATE ON gs_central_versoes
  FOR EACH STATEMENT EXECUTE FUNCTION gs_so_acrescimo();
-- o mesmo para gs_central_auditoria e gs_central_tentativas
```
Consequências que o desenho respeita: **nenhuma FK dessas três tabelas pode ter `ON DELETE CASCADE/SET NULL`** (a
ação da FK é um UPDATE/DELETE e o trigger a recusaria) — as FKs ficam `NO ACTION` e conta de usuário não se apaga
(no GS, conta se DESATIVA). O `downgrade` derruba os triggers antes das tabelas. **Limite honesto:** o papel dono das
tabelas (o da `DATABASE_URL`) pode `DROP TRIGGER`; separar papéis (dono × aplicação com `REVOKE UPDATE, DELETE`) é o
endurecimento seguinte e fica como pergunta (§12). A cadeia de hash (3.3) cobre a detecção.

## 4. Máquina de estados do envio

```
                materializar (única por gatilho+agendado+destinatário)
                          │
                      agendado ──(passou do teto antes de compor)──► perdido
                          │ reivindicar (UPDATE…RETURNING, rodando_ate = agora+3 min)
                      enviando
          ┌───────────────┼──────────────────────┬─────────────────────┐
     aceito pelo     erro transitório        fora da janela,       destinatário inativo / sem
     canal (WA ok    (gateway fora, 5xx,     sem modelo e sem       canal / trava recusou
     ou push ok)     timeout, Expo fora)     push                   │
          │               │                      │               descartado (motivo)
       enviado      a_tentar (próxima =       adiado ──próxima mensagem──► entregue_na_conversa
          │          backoff) ──► enviando       └──passou do teto──► venceu
   status Meta:      └─esgotou tentativas ou teto──► falhou
   entregue / lido / falhou
   (reivindicação vencida com tentativa "iniciada" sem desfecho) ──► incerto ("PODE ter saído — confira")
```
- **Reivindicação atômica:** `UPDATE gs_central_envios SET estado='enviando', rodando_ate=:t WHERE id IN (…) AND
  estado IN ('agendado','a_tentar') AND (proxima_tentativa_em IS NULL OR proxima_tentativa_em <= :agora) AND
  (rodando_ate IS NULL OR rodando_ate < :agora) RETURNING id` — o mesmo padrão de `pegar_devidas`
  (`automacoes.py:355-363`), que funciona em SQLite e Postgres (o `SKIP LOCKED` não existe em SQLite).
- **Recuperação depois de queda:** a linha `enviando` com `rodando_ate` vencido é retomada. Se a última tentativa
  dela tem só a fase `iniciada`: no WhatsApp, reenviar com a MESMA chave de idempotência (abaixo) — o gateway devolve
  o resultado da primeira sem mandar de novo; no push (o Expo não tem idempotência), **não reenviar**: estado
  `incerto`, visível na tela. Preferimos "no máximo uma vez" a "pelo menos uma vez".
- **Idempotência no gateway (mudança pequena em `whatsapp/`):** campo opcional `idempotencia` em `ConteudoIn` e
  `TemplateIn` (`whatsapp/gateway/api/interno.py:274`, `:150`) e coluna única nula em `wa_mensagens`
  (`whatsapp/gateway/models/mensagem.py:67`, migração na cadeia `alembic_version_gateway`). Repetida, a rota devolve
  `{ok, wamid}` da linha existente sem ir à Meta. A chave é `central:{envio_id}`.
- **Backoff:** tentativas em +1, +2, +4, +8, +16 min (`tentativas_max` 5, editável de 1 a 8), **nunca além do teto**
  (60 min desde `agendado_para`): o que não saiu até ali é `falhou`. Erro permanente (número inválido, recusa 4xx da
  Meta que não é a janela) vai direto a `falhou`. A janela fechada não é erro: é `adiado`.
- **O texto não é recomposto entre tentativas** (o histórico mostra o que foi tentado); ele carrega a hora de cada
  leitura, e o teto de 60 min mantém `evento_em` dentro da trava.

## 5. Agendador, fuso e atraso

- **Onde roda:** na volta de 1 min de `main.py:199-217`, num `try` próprio DEPOIS de `automacoes.rodar_tique` (uma
  falha de um não cala o outro), com interruptor próprio `GS_CENTRAL_DESLIGADA` (padrão falso) e `ULTIMA_VOLTA` /
  `INICIADO_EM` para a tela (como `empresa_automacoes.py:227-228`). Atenção: a volta só existe com
  `GS_MOTOR_MINUTOS>0` (`main.py:227`) — conferir no Coolify que está ligado **[a conferir]**.
- **Multi-instância e deploy:** o Dockerfile roda um uvicorn por contêiner (`bff/Dockerfile:65`), mas no deploy o
  antigo e o novo coexistem. Toda decisão passa por reivindicação no banco + a única de 3.4: dois processos nunca
  mandam o mesmo envio.
- **Materializar (passo 1 da volta):** reivindicar os gatilhos com `proxima_em <= agora` (UPDATE…RETURNING,
  `rodando_ate` = agora + 2 min); para cada um, calcular TODOS os horários agendados entre `proxima_em` e agora; numa
  transação, inserir os envios (`INSERT … ON CONFLICT DO NOTHING` no Postgres; no SQLite, `IntegrityError` por linha
  com savepoint) e avançar `proxima_em` para o próximo horário futuro; commit. Horário mais velho que o teto entra já
  como `perdido` (uma linha por destinatário: o histórico responde "por que não recebi às 08:00"); só o MAIS RECENTE
  dentro do teto é enviado, marcado `atrasado` se passou de 2 min (a mesma folga de `automacoes.py:964`).
- **Processar (passo 2):** reivindicar envios devidos (§4), no máximo 50 por volta; a leitura do meuWatt é feita UMA
  vez por usina por horário (cache da volta, como `_Volta.lidos` em `automacoes.py:345`) e serve a todos os
  destinatários.
- **Cálculo do horário:** `proxima_hora(horarios, dias, depois)` — generalização de `proxima_execucao`
  (`automacoes.py:162-179`) para várias horas: para cada dia de `depois` (em `BRT`) a `depois+8 dias`, cada hora da
  lista, `datetime.combine(dia, hora, tzinfo=BRT)`, a primeira estritamente maior; guardado em UTC. Brasília não tem
  horário de verão desde 2019 e `BRT` cai para UTC-3 fixo sem a base IANA (`datas.py:26-45`, `tzdata` em
  `requirements.txt:34`); mesmo assim, o teste cobre `ZoneInfo` para o dia em que voltar.
- **Editar o gatilho:** nova versão recalcula `proxima_em` a partir de AGORA (horário novo das 12:00 criado às 12:05
  não dispara retroativo). Desligar não apaga envios `a_tentar`/`adiado` já materializados: eles seguem (decisão) —
  **pergunta ao Renan** se desligar deve cancelar os pendentes (§12).
- **Política de atraso e a trava de horário (conciliação):** o teto da central é **60 min** desde `agendado_para`
  (igual a `ATRASO_MAX`). O status é RELIDO na hora do envio, então o "evento" é a própria leitura: `evento_em` =
  **a hora da consulta** feita para compor (`composto_em`), passada a `push.enviar` / `enviar_conteudo` /
  `enviar_template`, com a origem nova `"central"` acrescentada a `trava_de_horario.PROATIVAS`
  (`trava_de_horario.py:28`; o teste de lá varre o código). Não se usa a hora do dado da usina porque a mensagem que
  diz "Pirapozinho sem dado desde 05:10" é notícia AGORA, e a hora velha impediria justamente o aviso de dado velho;
  em troca, **cada linha diz a hora do seu dado** (§6). Atrasado: o cabeçalho diz `Status 08:00 (saiu 08:37,
  atrasou)`.

## 6. A mensagem "Status das usinas"

### 6.1 De onde vem cada dado (por usina, uma vez por horário)
Credencial: o token da **EMPRESA** (`integracoes.cliente_meuwatt(db, empresa_id)`, `integracoes.py:146`) — o gatilho é
da empresa e tem vários destinatários. Cada destinatário só recebe as usinas que ELE vê:
`escopo ∩ assistente_geracao.usinas_do_bot(db, destinatario)` (`assistente_geracao.py:99`). Usina sem
`mw_plant_slug` sai com "sem monitoramento". (Alternativa — token de cada destinatário, como as regras do bot — fica
como pergunta, §12.)

1. `GET /plants/{slug}/monitoring/current` (`meuwatt.py:275`). Campos do contrato (`mw-api/src/monitoring/
   schemas.py`): `in_solar_window` (`:421`), `plant_sleeping`, `data_at` (`:450`, máx. `last_read_at` dos
   inversores), `inverters[]` com `status` ∈ normal|alert|fault|bedtime|communication_error (`:38`), `active_power`
   (W), `timestamp`, `down`, `down_cause`, `ignored`.
2. `GET /plants/{slug}/readings` (`meuwatt.py:347`): `relays[]` com `readings[]` (chave `comm`, `status`
   ok|no_comm|unknown, `last_valid_at`, `mark.ignored`) — a régua da tela Leituras que `diagnostico.py:31-36` descreve
   (15 min sem leitura válida E duas voltas do coletor). Falhou: a reserva `diagnostico._da_reserva` (`:327`) e a
   mensagem diz "relés pela reserva".

### 6.2 As três perguntas, com régua
- **(a) Gerando?** `frescor_min` (padrão 20 = `VELHO_S`, `assistente_geracao.py:210`). `data_at` ausente ou mais
  velho que o frescor → **"sem dado desde HH:MM"** (nunca afirma ligada/parada). Fresco e fora da janela solar →
  "fora da janela solar" (não é problema). Fresco, na janela: potência = soma de `active_power` dos inversores não
  `ignored` com `timestamp` fresco; parados por `avisos._parados(mon)` (`avisos.py:211`). Todos parados ou potência
  < 1 kW → **PARADA**; alguns parados → **gerando com N parados**; senão **gerando X kW**.
- **(b) Relés lendo?** Só os de proteção (sem `is_temperature_relay`, sem modelo `abs*`, como `reles`,
  `assistente_geracao.py:541-542`). `comm.status == ok` → lendo; `no_comm` → "sem leitura há N min" (de
  `comm.last_valid_at`, `diagnostico._cegueira` `:355-363`); `unknown` → "não conferido"; com `mark.ignored` →
  "conhecido" (não conta como problema; uma linha discreta). Leituras não vieram → "relés: não consegui ler".
- **(c) Inversores comunicando:** dos não `ignored`, comunicando = `timestamp` fresco e `status !=
  communication_error`; caídos listados pelo nome (`name`), até 8 e "… e mais N" (regra do texto nunca cortado: a
  lista curta diz quantos faltam). À noite (`in_solar_window` falso) o inversor que dorme não conta como caído
  (`bedtime`; a mesma régua `noite_perdoa` do mw-api, `gs_device_cards.py:264-273`).
- **Ícone por usina:** 🟢 tudo ok · 🟡 parcial (inversores caídos, relé sem leitura, N parados) · 🔴 parada ·
  ⚪ sem dado / não li. **Ordem:** 🔴, 🟡, ⚪, 🟢; dentro de cada, por nome.

### 6.3 Exemplo (12:00, um problema)
```
☀️ Status das usinas · 12:00 (10/12)
🔴 Pirapozinho — PARADA (leitura 11:58)
🟡 Tietê — 7 de 8 inversores (leitura 11:59)
⚪ Ibitinga — sem dado desde 10:41
🟢 Ouro Fino · 🟢 Pereiras · 🟢 Porto Ferreira

Problemas
• Pirapozinho: 0 kW na janela solar; relés: Skid 1 e Skid 2 sem leitura há 34 min
• Tietê: Inv 13 sem comunicar desde 11:20
• Ibitinga: o meuWatt não tem dado novo; não sei dizer se gera
Fonte: meuWatt (Leituras e Monitoramento), consulta das 12:00.
```
Tudo normal: `☀️ Status das usinas · 08:00 (10/12)` / `🟢 Tudo normal nas 6 usinas (leituras 07:57–07:59)`.

### 6.4 O modelo editável (sem eval)
O compositor (`services/central/status_usinas.py`) calcula os FATOS; o TEXTO vem da versão, em blocos:
`cabecalho`, `linha_usina`, `linha_ok_agrupada`, `titulo_problemas`, `linha_problema`, `tudo_normal`, `rodape`,
`icones` (mapa estado → emoji). Linguagem: **chaves `{nome}` de uma lista branca por bloco** (`{hora}`, `{data}`,
`{atraso}`, `{usina}`, `{icone}`, `{resumo}`, `{leitura_hora}`, `{problema}`, `{n_usinas}`, `{fonte}`), trocadas por
uma regex `\{([a-z_]+)\}` sobre um dicionário. **Nada de `str.format`** (deixa `{x.__class__}` andar por atributo),
nada de Jinja (não está em `requirements.txt` e é linguagem demais), nada de `eval`. Chave desconhecida, chave fora do
bloco certo ou bloco acima de 300 caracteres = 422 ao salvar, com a frase. A versão nasce com o modelo padrão
(sugestão do código para o PRIMEIRO rascunho; depois é dado). Pré-visualizar compõe com a leitura real de agora, sem
mandar, e grava `testou` na auditoria.

### 6.5 Dado velho e indisponível (requisito 5)
Sem token da empresa, meuWatt fora, rota 5xx: a usina vira ⚪ "não consegui ler (motivo)", e se TODAS falharem a
mensagem sai assim mesmo ("⚪ Não consegui ler o meuWatt às 12:00 (motivo). Nada aqui afirma estado.") — o silêncio
seria lido como "tudo normal".

## 7. API (BFF)

Arquivo novo `bff/app/api/v1/empresa_central.py`, prefixo `/api/empresa/central` (porta do gerente; nenhuma rota
aceita `empresa_id` de quem chama — o recorte é `empresas.no_escopo` com a sessão). Guarda de leitura:
`gestor_empresa_atual` (`security.py:347`); de escrita: `exige_permissao_empresa("central.editar")` (nova, em
`core/security.py`, ao lado de `exige_area`; falha com 403 e a frase "Seu acesso não inclui editar a Central de
notificações. Peça ao administrador da plataforma.").

| Método e rota | O quê |
|---|---|
| `GET /` | gatilhos, com a versão atual em frases prontas (`agenda_rotulo`, `destinatarios_rotulo`, `canais_rotulo`, `situacao_rotulo`), o motor (`ligado`, `ultima_volta`, `agora`) e se a pessoa pode editar |
| `GET /catalogo` | tipos de conteúdo, canais (e-mail indisponível com o motivo), modelos da Meta aprovados (`whatsapp.templates()`), contas da empresa que podem ser destinatárias, usinas |
| `POST /` | cria (nasce **desligado**; exige `motivo`) |
| `POST /{id}/versoes` | nova versão (configuração inteira + `motivo`); responde a diferença |
| `GET /{id}/versoes` | todas as versões, com "antes → depois" em linhas |
| `POST /{id}/previa` | compõe agora para um destinatário, sem mandar |
| `POST /{id}/teste` | manda AGORA só a um destinatário da lista (chave `agendado_para` = a hora do pedido, marcado `teste`) |
| `GET /{id}/envios?de=&ate=&destinatario=&estado=` | histórico (texto, estado em frase, canal, tentativas, entregue/lido, erro) |
| `GET /envios/{envio_id}` | um envio com as tentativas |
| `POST /envios/{envio_id}/reenviar` | só `falhou`/`venceu`/`incerto`, dentro do teto, com motivo (auditado) |
| `GET /auditoria` e `GET /auditoria/conferir` | a trilha e a conferência da cadeia de hash |
| `POST /{id}/arquivar` | arquiva (com motivo) |

Permissão: `PUT /api/painel/empresas/{id}/usuarios/{uid}/central` no **adm-gs** (`administrador_atual`,
`security.py:472`) concede/tira `central.editar` — quem dá o poder não é quem o usa, e evita o gerente se conceder.
**Pergunta ao Renan** se prefere que o gerente conceda (§12).

## 8. Tela (painel, porta oem-gs)

- **Quem vê:** gerentes da empresa (oem-gs). **Quem edita:** quem tem `central.editar`. O adm-gs não tem a tela de
  edição (a plataforma não tem token e a leitura é com a conta da empresa); ele só concede a permissão.
- Menu `MENU_EMPRESA` (`Layout.tsx:129`) ganha "Central de notificações" (`/minha-empresa/central`, rota em
  `App.tsx` ao lado da `:202`). Arquivo `painel/src/features/empresa/Central.tsx`.
- **Lista:** nome, situação, "Próxima: hoje 12:00", destinatários, canais, último envio (estado por pessoa).
- **Editor** (só com a permissão; sem ela, os campos em leitura e a frase de quem concede): horários (lista
  pesquisável de horas + adicionar), dias (controle segmentado — **sem chips**, regra do repositório), usinas,
  destinatários (lista suspensa pesquisável das contas da empresa, canal por pessoa), modelo por bloco com a lista de
  chaves, pré-visualização, e **motivo obrigatório** no Salvar.
- **Histórico:** tabela por horário × destinatário com estado, tentativas (expande), texto enviado, hora do "entregue"
  / "lido" da Meta. **Versões** e **Auditoria** em abas.
- Os quatro estados (carregando em esqueleto, vazio, erro, e a hora do servidor). Todo rótulo vem da API.
- Gate do painel: `tsc -b && vite build && node scripts/classes.mjs` (o build do painel; `npm run typecheck`).

## 9. Testes automatizados (pytest, `bff/tests/test_central_*.py`)

A suíte troca o banco por SQLite em memória antes de importar o app (`bff/tests/conftest.py:13`, a trava em `:37`,
`create_all` em `:92-93`): os triggers do Postgres não existem lá. Lista:

1. `proxima_hora`: 07:59 → 08:00; 08:00:00 exato → 12:00; 17:01 → amanhã 08:00; dias filtrados; `BRT` fixo e
   `ZoneInfo`; resultado em UTC.
2. Materialização cria 1 envio por destinatário; rodar a volta 2× no mesmo minuto não cria outro (única).
3. **Concorrência:** duas sessões reivindicam o mesmo gatilho/envio (duas `Session` no mesmo motor de arquivo
   SQLite, e no Postgres do item 15) → só uma pega; `IntegrityError` na inserção é engolida sem duplicar.
4. **Reinício na hora:** materializa e "morre" antes de processar (descarta a sessão) → a volta seguinte processa o
   mesmo envio uma vez.
5. **Reinício no meio do envio:** tentativa `iniciada` sem desfecho e `rodando_ate` vencido → WhatsApp: reenvia com a
   mesma `idempotencia` (gateway falso conta 1 envio real); push: `incerto`, nenhum reenvio.
6. **Servidor fora:** `proxima_em` = 08:00, volta às 08:40 → envia 1 vez, `atrasado`, cabeçalho "saiu 08:40,
   atrasou"; volta às 09:30 → 08:00 `perdido` (uma linha por destinatário), nada enviado; fora das 07:00 às 12:30 →
   08:00 perdido e 12:00 enviado atrasado; nunca dois horários na mesma volta.
7. **Retry:** gateway falso falha 2× e acerta → 3 tentativas, intervalos 1 e 2 min, estado final `enviado`; falha
   sempre → `falhou` ao esgotar ou ao bater o teto, o que vier primeiro; erro permanente → `falhou` sem retry.
8. Janela: fora da janela, sem modelo e sem push → `adiado`; mensagem da pessoa dentro do teto → entregue na
   conversa; depois → `venceu`. Com modelo configurado → `enviar_template` chamado com `evento_em`.
9. Status da Meta: `registrar_status(wamid, "delivered")` move o envio para `entregue` (via `notificacao_id`).
10. **Dado velho:** `data_at` de 40 min → "sem dado desde"; relé `no_comm` → "sem leitura há N min"; meuWatt 500 →
    ⚪ "não consegui ler"; todas falham → mensagem sai e não contém "normal".
11. Compositor: ordem dos problemas, "tudo normal", inversor `ignored` fora da conta, noite não é "caído", lista >8
    com "… e mais N", nenhum texto cortado.
12. Modelo: `{x.__class__}`, `{0}`, `{hora!r}`, chave desconhecida → 422; bloco gigante → 422; renderização só por
    regex.
13. Versões: salvar cria `numero+1`, `versao_atual_id` muda, diferença correta, motivo vazio → 422; sem
    `central.editar` → 403; gerente de outra empresa → 404 sem nome; destinatário de outra empresa → 422.
14. Destinatário recebe só usinas do recorte dele (`usinas_do_bot`).
15. **Postgres real (pulado sem `GS_PG_TESTE_URL`):** `alembic upgrade head` num banco descartável; `UPDATE`/
    `DELETE`/`TRUNCATE` em versões, auditoria e tentativas → exceção; downgrade limpo; concorrência do item 3 com
    duas conexões.
16. Trava: `"central"` em `PROATIVAS`; `test_trava_de_horario.py` continua verde (a varredura de chamadas).
17. Fases desligadas: com `GS_CENTRAL_DESLIGADA=1` a volta não toca nas tabelas novas.
18. Gateway (`whatsapp/tests/`): `idempotencia` repetida devolve a 1ª linha e não chama a Meta.

## 10. Roteiro de verificação manual (revisor)

Pré: banco Postgres 17 descartável (`docker run postgres:17`), `alembic upgrade head`; para o item real, produção com
o gatilho de TESTE.
1. **Imutabilidade:** `psql`: `UPDATE gs_central_versoes SET motivo='x'` e `DELETE FROM gs_central_auditoria` →
   erro do trigger; `GET /auditoria/conferir` → íntegra; adultere com o trigger desligado → a conferência aponta a linha.
2. **Disparo real a destinatário de TESTE:** criar pelo oem-gs o gatilho "Status das usinas [teste]", desligado, com
   UM destinatário de teste (uma conta de quem verifica, com celular, que mandou mensagem ao bot na última hora);
   Pré-visualizar; Testar; conferir no celular o texto, no histórico o estado `enviado` → `entregue`/`lido`.
3. **Horário:** pôr horário = agora+3 min, ligar; conferir 1 mensagem e 1 linha.
4. **Derrubar o servidor na hora:** horário = agora+5 min; parar o contêiner da API (local) 1 min antes; subir 10 min
   depois → 1 mensagem "atrasou", estado `atrasado`; repetir subindo 70 min depois → `perdido`, nenhuma mensagem.
5. **Duplicar:** dois processos da API locais no mesmo banco com o mesmo horário → 1 mensagem; `SELECT gatilho_id,
   agendado_para, destinatario_id, count(*) … HAVING count(*)>1` vazio.
6. **Retry:** gateway local parado no horário, sobe em 3 min → tentativas 1 e 2 com erro, 3 `aceita`.
7. **Dado velho:** usina com coletor parado (ou slug de teste sem dado) → ⚪ "sem dado desde".
8. **Permissão:** gerente sem `central.editar` vê e não salva (403 com a frase); conceder no adm-gs → salva; a
   auditoria mostra quem concedeu.
9. Só depois: Renan escolhe pela tela os destinatários **`renan.marquezini` e `kewyn`** (o "Kevin" é o Kewyn, login
   `kewyn`), cada um com o canal Telegram, gera o link "Ligar o Telegram" de cada um, e liga com motivo. Nenhum id de
   produção está em migração: o gatilho nasce pela tela, desligado.
10. **Telegram contra servidor falso:** `GS_TELEGRAM_API_URL=http://127.0.0.1:<porta>` apontando para um servidor
    HTTP local (o de `tests/test_central_motor.py::Telegram` serve), `GS_TELEGRAM_BOT_TOKEN` qualquer; gerar o link,
    injetar o `/start <código>` no `getUpdates` falso, conferir o `chat_id` e o envio; nunca a API real.
11. **Usinas:** a tela mostra "N usina(s) aguardam confirmação…" lendo `gs_usinas_a_confirmar` sem decisão (contagem
    na hora de cada leitura da tela; some quando a fila esvazia) com o link para oem-gs › Usinas.

## 11. Fora desta entrega (desenho preparado)

`tipo = evento` (usina parada, relé sem comunicação, diagnóstico): os detectores já existem (`avisos`,
`diagnostico`, `meuwatt_webhook`), mas hoje mandam por caminhos próprios com travas próprias; ligá-los à central é
outra fase, para não mandar em dobro. E-mail quando houver remetente.

## 12. Perguntas abertas ao Renan

1. O "Kevin" é o **Kewyn**? Qual conta do GS (apelido)? Até a resposta, o gatilho fica **desligado e sem
   destinatários**; só a conta de teste recebe.
2. Canais: WhatsApp + push estão bons? Criar o modelo `gs_status_usinas` na Meta (texto sugerido em §2)?
3. Ler com o token da EMPRESA (proposta) ou de cada destinatário (como as regras do bot)?
4. Quem concede "editar a central": o administrador da plataforma (proposta) ou o gerente?
5. Teto de atraso de 60 min e 5 tentativas estão bons? Desligar cancela o que está pendente?
6. Quais usinas: todas da carteira da Splendor, inclusive as só do meuPlano (saem como "sem monitoramento") ou só as
   com meuWatt?
7. Endurecer o banco com papel separado (dono × aplicação, `REVOKE UPDATE, DELETE`)? É mudança no Postgres da
   KingHost, fora do código.
8. Juntar depois as regras do bot (Automações) dentro da central?

## 13. Riscos

- **Push no meio da queda** pode não sair (escolhemos `incerto` a duplicar). Aparece na tela.
- **Modelo da Meta não aprovado** = quem está fora da janela recebe só push (ou nada, sem app). A tela diz.
- **Carga no meuWatt:** 2 leituras por usina por horário (4×/dia) — desprezível; mesmo assim cache por volta.
- **Migração que falha não derruba a API** (`Dockerfile:65`: `alembic upgrade head || echo …`): a API sobe sem as
  tabelas. A volta da central confere a existência das tabelas e se cala com log, e a tela mostra "motor sem tabelas".
- **Trigger x FK:** qualquer `ON DELETE` nas tabelas só-de-acréscimo quebraria o apagar de outra tabela (teste 15).
- **SQLite na suíte** não prova o trigger nem `ON CONFLICT`: por isso o item 15 e o roteiro com Postgres.
- **Relógio:** a KingHost anda ~17 s atrás (CLAUDE.md, a senha do bot); a central usa o relógio do processo para
  `proxima_em` e a folga de 2 min absorve; o carimbo "atrasou" só passa de 2 min.

## 14. Ordem de entrega (commits pequenos, cada um com a suíte do arquivo verde; push = produção)

1. `feat(central): tabelas, versões e auditoria só de acréscimo` — modelos, migração (triggers só no Postgres),
   testes 13 (parte de dados) e 15.
2. `feat(central): horários em Brasília e materialização sem duplicar` — `proxima_hora`, materializar, testes 1–4, 6.
3. `feat(whatsapp): idempotência no envio interno` — gateway, migração `alembic_version_gateway`, teste 18. (Antes do
   4, e publicado antes: BFF depois do gateway.)
4. `feat(central): envio com tentativas, adiado e status da Meta` — máquina de estados, `"central"` em `PROATIVAS`,
   testes 5, 7–9, 16, 17; volta em `main.py` com `GS_CENTRAL_DESLIGADA`.
5. `feat(central): compositor do status das usinas e modelo sem eval` — testes 10–12, 14.
6. `feat(central): API da empresa e permissão central.editar` — rotas, guarda, concessão no adm-gs, auditoria +
   `gs_acessos`, teste 13 (rotas).
7. `feat(painel): Central de notificações no oem-gs` — tela, menu, rota; `npm run typecheck` e build.
8. `docs: central de notificações no CLAUDE.md` — seção nova em §5 (o guia exige mudança estrutural documentada).
Nada de gatilho criado por migração: o primeiro nasce pela tela, desligado.

## 15. Critérios de avaliação do revisor (cada um 0–10)

- **(a)** Não perde nem duplica disparo, inclusive com reinício, deploy com dois processos e queda no meio do envio
  (única + reivindicação atômica + idempotência + `incerto`); **cobre todas as usinas do GS** (ativas no escopo, com
  ou sem meuWatt: a sem monitoramento numa linha) **e avisa as pendentes** de confirmação na tela.
- **(a2)** Canais plugáveis em dado: Telegram, WhatsApp, e-mail, SMS e push na tabela, **só o Telegram habilitado**;
  um ou vários por destinatário; canal desligado ou sem `chat_id` vira `sem_canal` visível, nunca entrega fingida;
  token do bot só em variável (do cofre), fora de log e tela; teste só contra servidor HTTP falso local.
- **(a3)** `bff/scripts/usinas_fora_do_gs.py` é só leitura (não confirma, não põe na fila, termina em rollback); e o
  script de main `bff/scripts/confirmar_usinas_fora_do_gs.py` (commits `4b72fd7`, `7683dac` e `39e1a8c`, não mexido aqui) aplica as decisões
  do Renan pela rota da tela, ensaio antes de `--aplicar`.
- **(b)** Nada fixo em código (horários, destinatários, canais, modelo, nome do modelo da Meta, limites são dados) +
  versão imutável por alteração e auditoria append-only protegida no banco e detectável por hash.
- **(c)** Horário em Brasília correto, atraso dentro do teto sai UMA vez marcado "atrasado", fora do teto vira
  `perdido` registrado; conciliado com a trava de horário (`evento_em` = consulta, origem em `PROATIVAS`).
- **(d)** Nunca afirma estado sem dado fresco: cada linha com a hora do dado; ⚪ quando não leu; falha total ainda
  avisa.
- **(e)** Todo envio registrado com tentativas, backoff, estado em frase na tela, e o "entregue" só com prova (Meta /
  Expo); nunca "entregue" fingido para quem está fora da janela.
- **(f)** Multiempresa e permissão: recorte pela sessão, 404 sem nome para outra empresa, `central.editar` separada,
  destinatário só da empresa e só com as usinas do recorte dele.
- **(g)** Reuso: as funções existentes (janela, push, gateway, trava, Leituras, `registrar_status`, volta de 1 min)
  usadas no lugar de cópias; regras do bot intactas.
- **(h)** Testes da §9 presentes e passando, incluindo concorrência, reinício, atraso, retry e dado velho; roteiro da
  §10 executado com destinatário de teste.
- **(i)** Mensagem curta e legível no celular (exemplo da §6.3), problemas primeiro, "tudo normal" quando tudo
  normal, texto nunca cortado.
- **(j)** Segurança operacional: segredos só no cofre (nenhum `.env` novo; `GS_CENTRAL_DESLIGADA` é interruptor, não
  segredo), gatilho nasce desligado, ninguém recebe antes da confirmação do Renan.

## 16. Canais: o que foi construído e o que falta para ligar cada um

| Canal | Estado ao nascer | Adaptador (`services/central/canais.py`) | O que falta para o Renan ligar |
|---|---|---|---|
| Telegram | **habilitado** | `sendMessage` (texto em partes por quebra de linha, até 4.096); vínculo por `https://t.me/<bot>?start=<código>` de uso único (30 min, só o hash no banco), lido por `getUpdates` na volta de 1 min (sem webhook; `offset` em `gs_central_canais.cursor`, trava `rodando_ate`); o `message_id` fica na tentativa | Pôr o token do `@Gestaosolar_bot` no cofre (**item proposto: `telegram-gestaosolar-bot`**) e dele na variável `GS_TELEGRAM_BOT_TOKEN` do Coolify (`gestaosolar-api`); opcional `GS_TELEGRAM_BOT_NOME=Gestaosolar_bot` (evita o `getMe`). Sem o token, cada envio fica "sem canal" com o motivo |
| WhatsApp (Meta) | desligado | Na janela de 24 h, texto; fora, o modelo da versão (nome é dado), senão `adiado` até a pessoa falar; idempotente pelo gateway (`wa_mensagens.idempotencia`) | Ligar no adm-gs; para fora da janela, um modelo aprovado na Meta (**nenhum criado**, decisão do Renan) |
| E-mail | desligado | SMTP do Mailcow, caixa `sistema@gestao.solar` (SSL na 465, STARTTLS nas outras) | Credencial no cofre, item **`email-sistema-gestao.solar`**, levada às variáveis `GS_SMTP_HOST`, `GS_SMTP_PORTA`, `GS_SMTP_USUARIO`, `GS_SMTP_SENHA`, `GS_SMTP_REMETENTE` do Coolify (as mesmas que o "esqueci a senha" já lê); ligar no adm-gs |
| SMS | desligado | Pronto para plugar; hoje diz "não há provedor de SMS contratado" | Contratar o provedor e escrever o `enviar` dele |
| Push (app) | desligado | `push.enviar` com `evento_em` | Ligar no adm-gs |

Nada disso está em `.env` versionado. O token do Telegram nunca vai a log (filtro no logger do httpx), a erro gravado
nem à tela; o teste confere (`test_o_token_do_bot_nao_aparece_em_log_nem_em_erro`). A chave de canal desligada que já
estava num gatilho não trava a edição do resto (o envio dela fica "sem canal"); canal desligado NOVO é recusado.

## 17. Usinas fora do GS

**A mensagem cobre as usinas do GS** (`gs_plant_links` ativas, no escopo do gatilho e no recorte de cada
destinatário). A usina sem meuWatt (só meuPlano) sai numa linha "⚪ Sem monitoramento no meuWatt: …". A que está só
num produto e ainda não entrou no GS fica de fora — e a tela da Central diz quantas aguardam confirmação, com o link
para a fila (oem-gs › Usinas, `GET /api/empresa/usinas/a-confirmar`). A contagem é lida da fila (`decisao` nula) a cada
abertura da tela, sem cache: quando a fila esvaziar, a tela diz "0 usinas aguardam confirmação".

**A regra (o Renan, main `39e1a8c`): o GS é a fonte única das usinas, com UMA exceção, o TermoVision.** As usinas
do meuPlano e do meuWatt têm de existir no GS; as do TermoVision (inclusive as da Ineer) ficam só no TermoVision.
Consequências:

- **O job e o levantamento NÃO criam usina a partir do TermoVision.**
- **O script de confirmação não liga usina do meuPlano a uma usina do GS que nasceu do TermoVision**: nesse caso ela
  entra nova e marcada (possível duplicata), e o Renan decide.
- **As usinas do GS que vieram do TermoVision são listadas só para leitura** (o `usinas_fora_do_gs.py` mostra os
  mapas com `tv_codigo` e se estão fora do aplicativo); quem decide o que fazer com elas é o Renan.
- **No Status das usinas, a usina do GS que só tem TermoVision não entra**: ela nasce `ativo=False`, e o filtro
  (`motor.usinas_do_escopo`) exige ativa E com meuWatt ou meuPlano, então nem ligada à mão ela entra (teste
  `test_usina_so_do_termovision_nao_entra_no_status`).

**O que já existe para trazer usina nova ao GS (conferido no código):**

- `POST /api/v1/interno/usinas` (`api/v1/interno_sistemas.py`): o sistema que cria a usina a registra no GS; sem
  parecida, nasce nova (201); parecida (nome ou distância, `dados_da_usina.parecidas`) vai à fila "A confirmar" (202).
  O TermoVision usa a mesma rota ("Enviar ao GS") e a usina dele nasce fora do aplicativo (`ativo=False`).
- **A conferência diária** (`services/conferencia.conferir_todas`, chamada no laço do motor em `main.py`, uma vez por
  dia e no deploy, só com `GS_MOTOR_MINUTOS > 0`): lê meuWatt e meuPlano com a conta de cada empresa e põe na fila
  "A confirmar" o que não está no GS; grava o kWp do meuWatt. **Não cria usina**: toda usina achada por ela espera o
  gerente, inclusive a que não parece nenhuma.

**O que falta (PROPOSTA, não implementada aqui):**

1. A conferência criar direto a usina do **meuPlano ou do meuWatt** que **não parece nenhuma** do GS, com a mesma
   régua do `POST /interno/usinas` (lá isso já é assim); só a parecida esperaria o gerente. Hoje a fila cresce com
   usinas óbvias. Parecida com uma usina do GS que nasceu do TermoVision não conta como "a mesma": vai à fila marcada.
2. **Nada a partir do TermoVision:** a conferência não o lê e o job não cria usina dele (a exceção do Renan). O
   registro que ele já faz (`POST /interno/usinas`, "Enviar ao GS", `ativo=False`) segue como está.
3. A Central (ou o oem-gs) avisar quando a fila tiver pedido com mais de N dias.

**Levantamento** (`bff/scripts/usinas_fora_do_gs.py`, SÓ LEITURA, rodado na srvclaude com
`cofre com ".env Gestao Solar/Gestao-Solar/bff/.env" env PYTHONPATH=. venv/bin/python scripts/usinas_fora_do_gs.py`):
por empresa, as usinas do meuWatt e do meuPlano sem vínculo no GS (nome, sistema, referência, a parecida) e a fila
"A confirmar" de todos os sistemas; do TermoVision, só os mapas já enviados ao GS. Não confirma nada e termina em
rollback (há teste). Não foi rodado nesta execução (sem acesso à produção daqui).

**As 22 da fila já foram decididas pelo Renan.** Quem aplica é o script de main
`bff/scripts/confirmar_usinas_fora_do_gs.py` (commits `4b72fd7`, `7683dac` e `39e1a8c`, com teste; esta branch não o
altera),
pela rota da tela: **18 usinas do meuPlano** (9 ligadas a usinas que já existem no GS e 9 novas, 3 delas marcadas
"possível duplicata" na observação do histórico) e **4 do TermoVision dispensadas** — elas ficam só no TermoVision e
viram "descartada", a mesma decisão do botão Descartar da tela. As usinas do GS que já existem com esses nomes não são
tocadas. Roda
pelo terminal Nuvem na srvclaude: **primeiro o ensaio** (sem argumento), conferir a saída, **depois `--aplicar`**.
Depois de aplicado, a tela da Central deve mostrar 0 aguardando (o revisor confere, critério (a3)).

## 18. Decisões provisórias da execução (10/12/2026)

- **Destinatários:** `renan.marquezini` e `kewyn`, escolhidos pela tela; nenhum id de produção em migração; o gatilho
  nasce desligado e sem destinatários.
- **Unicidade por canal:** a única de `gs_central_envios` é (gatilho, horário, destinatário, **canal**): cada canal
  escolhido é um envio com a sua história (um pode sair e o outro falhar).
- **Falhou em todos os canais ≠ silêncio:** cada envio tem o seu estado; o sem canal aparece como `sem_canal`.
- **Atraso:** folga de 2 min antes de "atrasou"; dois horários atrasados na mesma volta: só o mais recente dentro do
  teto sai, os outros viram `perdido` com o motivo.
- **Desligar** cancela só o `agendado` sem tentativa; o que está tentando, adiado ou incerto segue até o fim.
- **Queda no meio:** Telegram, push e e-mail viram `incerto` (não repetem); WhatsApp repete com a mesma chave.
- **Reenviar** (só falhou, sem canal ou incerto, dentro do teto) é uma tentativa a mais, com motivo na auditoria; o
  incerto avisa que pode duplicar.
- **Ligar/desligar canal** é do administrador da plataforma (vale para todas as empresas), com motivo nos dois
  sentidos; cada mudança é uma linha só de acréscimo em `gs_central_canais_historico` (quem, quando, IP, motivo,
  antes → depois; `GET /api/painel/central/canais/historico`), fora da auditoria da Central, que é por empresa.
- **Leitura com o token da EMPRESA**, uma vez por horário para todos; cada destinatário vê só o recorte dele
  (`usinas_do_bot`).
- **Prévia e teste** pedem motivo e vão à auditoria; o teste não conta como o horário (`teste=true`).
- **Telegram:** o link da própria pessoa qualquer gerente gera; o de outra pessoa, só quem edita a Central.

## 19. Revisão da rodada 1 (10/12/2026): o que foi corrigido e o que ficou

Revisão em `docs/revisoes/2026-12-10-central-de-notificacoes-rodada1.md` (reprovada por (i) < 7).

**Corrigido:** A1 (motivo em frase curta e inteira, sem URL, motivos iguais juntos; nenhum texto da Central fatiado,
com teste que varre os módulos), M1 (um envio reivindicado por vez, arrendamento de 2 min, teto mínimo de 10 min),
M2 (trilha só de acréscimo dos canais, motivo nos dois sentidos), M3 (antes → depois nas versões e na auditoria), M4
(WhatsApp com a mesma chave, adiado/janela, status da Meta, push incerto, `GS_CENTRAL_DESLIGADA`, inversor `ignored`,
lista longa), B1 (relés pela reserva na mensagem), B2 (carimbos com a hora real), B3 (editor com as mesmas usinas da
mensagem), B5 (reenviar com a condição no UPDATE), B6 (salvar não solta a trava do materializar, que não regrava o
relógio de uma versão que mudou), B8 (configuração inválida = 422) e o esqueleto no carregamento (parte do B4).

Mudança de decisão junto com o A1: a lista de nomes não tem mais "… e mais N" (era texto escondido sem onde ver o
resto); sai inteira, e a mensagem longa é dividida em partes pela quebra de linha (ou entre palavras), nunca cortada.

**Ficou para depois, com o motivo:**

- **B4, o resto:** horários como lista pesquisável com "adicionar" e o modelo como campos por bloco (hoje JSON num
  `textarea`). É reescrever o editor; o servidor já recusa horário e bloco inválidos com a frase, então o risco é de
  conforto, não de dado. Próxima rodada de tela.
- **B7:** a cadeia de hash não detecta a remoção das ÚLTIMAS linhas sem uma âncora fora do banco. Só acontece com o
  trigger desligado (dono do banco). Fica junto da pergunta 7 da §12 (papel separado no Postgres), que resolve os dois.
- **Tela dos canais no adm-gs:** ligar e desligar canal segue só pela API (`PUT /api/painel/central/canais/{chave}`),
  agora com trilha; a tela entra quando o Renan for ligar o segundo canal.
- **B5 sob concorrência real:** a condição está no UPDATE; o teste é sequencial (a corrida não se reproduziu nem com 6
  pedidos simultâneos na revisão).

