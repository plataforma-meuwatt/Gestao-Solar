# Plano: a OS que o bot abre sem GERENTE

10/12/2026 · investigador/planejador autônomo · estado: **diagnóstico e plano, nada implementado, nada executado em
produção**.

> O Renan, ~10:32 (Brasília), pelo WhatsApp do GS: pediu para abrir uma OS. O bot propôs "Vou abrir a OS em *Ibitinga*
> com a tarefa *Troca da SKC 7*, com o Diogo como líder e o Michel como auxiliar. O Renan (gerente) não apareceu na
> proposta, então confira o resumo abaixo." Ele tocou em Sim; a OS nasceu **sem o Renan de gerente**.

Regra zero: tudo o que segue foi conferido no código em 10/12/2026 — Gestão Solar `main` (`0d94c0f`) e meuPlano
`main` (`a38c66f9`). Caminhos do meuPlano são relativos a `meuPlano/`. **Não conferido** (sem acesso ao banco, por
decisão): o texto exato da mensagem do Renan, o id da OS e se o Renan está em `gestores_da_usina` de Ibitinga — a §4
traz as consultas que respondem isso.

---

## 1. O caminho "abrir OS" e por que o gerente ficou de fora

**Quem monta a proposta.** O bot do GS chama a ferramenta `manutencao` (`bff/app/services/assistente.py:174`), que
fala com o assistente do meuPlano. Lá, a IA escolhe a ferramenta `criar_ordem_servico`
(`backend/app/services/meuacesso/assistant/tools_om.py:514`); como é `kind == "action"`, o motor roda só a PRÉVIA e
encerra o turno com a proposta (`assistant/engine.py:288-295`). O GS transforma isso em `Pendente` com Sim
(`assistente.py:385-454`, `helper.propor` em `assistente_helper.py:951`). No Sim, o GS chama `/assistant/apply` com o
token do Renan (`assistente.py:405-410`); o meuPlano revalida o escopo, **roda a prévia de novo** e chama o handler
(`engine.py:495-520`).

**Campos que a ferramenta aceita** (`CriarOSArgs`, `tools_om.py:80-89`): `usina_id`, `contrato_numero`,
`scheduled_date`, `tecnico_nome` (o LÍDER), `auxiliares`, `classification`, `tarefas`. **Não há campo de gerente.** A
IA do meuPlano não tem como passar "Renan gerente", nem que quisesse.

**Onde a prévia é montada:** `preview_criar_os` (`tools_om.py:234-248`) — usina, data, "com <líder> e <auxiliares>" e
as tarefas. O gerente não aparece porque não existe no args nem é calculado.

**Onde o apply grava:** `handler_criar_os` (`tools_om.py:251-325`) monta `so_payload` com `changed_by=ACTOR`
(`tools_om.py:268-269`; `ACTOR = "Assistente IA"`, `tools_om.py:21`) e só põe `responsavel_ids` quando quem chama de
dentro o passa (`tools_om.py:272-273` — hoje só a OS de roçagem do `usar_maquina`, `tools_frota.py:511`). Depois chama a
função da rota `create_service_order` (`tools_om.py:282`).

**A causa raiz (o padrão não usa o solicitante).** Na rota:

- `author = payload.changed_by or actor_name(db, principal)` → `"Assistente IA"` (`api/v1/meuacesso/service_orders.py:1331`);
- `resp_ids = payload.responsavel_ids if … is not None else _default_os_responsavel_ids(db, author, plant_id)`
  (`service_orders.py:1365`);
- `_default_os_responsavel_ids` casa `created_by` com `AppUser.email` ou `AppUser.name` (`service_orders.py:627-642`):
  nenhum usuário se chama "Assistente IA" → `[]` → `_set_os_assignees(..., "responsavel", [])`
  (`service_orders.py:1366`). **Toda OS criada pelo bot nasce sem gerente**, não só esta.

O papel "responsavel" **é** o Gerente: `_PAPEL_LABEL = {"responsavel": "Gerente", …}` (`service_orders.py:208`), e a
tela o mostra como "Gerente — quem responde pela OS no escritório (o criador entra automático)"
(`frontend/src/features/meuAcesso/tasks/OSPanel.tsx:1077-1079`). A regra escrita do assistente diz o contrário do que o
código faz: "A **atribuição é por OS**: gerente (quem pediu), técnico líder e técnicos auxiliares" (`IA.MD:842`). O
"criador entra automático" veio no commit `37a55a52` e nunca valeu para o bot, porque o criador do bot é a string
`ACTOR`. O mesmo vale para `_mount_one` (`service_orders.py:1457`), também chamado com `changed_by=ACTOR`.

O meuPlano já sabe quem pede: `requester_user_id` por ContextVar (`assistant/escopo.py:10`, `escopo.py:23-43`,
`api/deps.py:229`), e já sabe calcular o gerente de alguém: `maquina_uso.gerente_de` (o `user_owners.gerente_id` da
pessoa na empresa, senão o `owners.gerente_padrao_id`; `services/meuacesso/maquina_uso.py:79-90`), configurado na tela
Organização → "Gerente padrão da empresa … Responsável pelas OS que o bot abre para quem não tem gerente próprio"
(`frontend/src/features/organizacao/OrganizacaoFicha.tsx:1087-1094`). Só a roçagem usa isso
(`tools_frota.py:455-458`), e ela já faz o certo: **sem gerente, recusa a prévia com a pergunta**
(`tools_frota.py:456-458`: "Quem é o gerente responsável pela OS? …").

## 2. De onde veio "O Renan (gerente) não apareceu na proposta" e por que não bloqueou

A frase é texto livre da **IA do GS**. Ela leu a prévia do meuPlano (sem o Renan) e o pedido (com o Renan) e notou a
falta. Mas:

- a instrução que ela recebe ao propor é "diga em uma linha o que será feito e não repita o resumo"
  (`assistente_helper.py:984-989`); nada a manda (nem a deixa) desfazer a proposta;
- ela não consegue corrigir no mesmo turno: uma segunda chamada recebe "Uma ação por vez: já há uma esperando o Sim"
  (`assistente_helper.py:976-981`);
- o bloco que a pessoa confirma é do sistema (`bloco_da_proposta`, `assistente_helper.py:1000-1009`) e é montado só do
  resumo, das linhas e dos avisos da prévia (`_escopo`, `assistente_helper.py:1012-1014`) — o aviso da IA fica fora
  dele e não tem efeito nenhum sobre o Sim;
- no meuPlano, a prévia não tinha o que recusar: sem campo de gerente, o pedido "Renan gerente" sumiu em silêncio.

Resultado: um aviso em prosa no lugar de uma pergunta, e um botão Sim que executa exatamente o que o aviso dizia estar
errado.

### Conserto pela raiz (meuPlano, `tools_om.py`)

**Quem tem papel de gestão.** A régua única do meuPlano é `manutencao.ordens.editar` no VÍNCULO com a empresa que
manda na usina, mais `admin_sistema` nessa empresa: `os_autorizacao.gestores_da_usina(db, usina_id)`
(`services/meuacesso/os_autorizacao.py:175-191`, a mesma de `e_gestor_de_os`, `os_autorizacao.py:69-88`). Usar ela,
não o papel global (o próprio módulo explica por quê, `os_autorizacao.py:75-81`).

1. `CriarOSArgs` ganha `gerente_nome: Optional[str]` ("quem responde pela OS no escritório; vazio = quem pede, se for
   gestor").
2. Nova `_resolve_gerente(db, args, usina)` chamada por `_validate_os` (`tools_om.py:132`), com esta ordem:
   - (a) `gerente_nome` dito → `escopo.pessoas_q` (`escopo.py:436`); **um** casamento, e ele em
     `gestores_da_usina` → ele. Zero ou vários casamentos → `HTTPException(400, "Quem é o gerente da OS? …" + as
     opções)`. **Não** reaproveitar `_resolve_tecnico` (`tools_om.py:113-124`): com vários, ela escolhe o primeiro e só
     avisa — é o mesmo defeito (aviso no lugar de pergunta). Esse comportamento para o líder também deve virar pergunta
     (fora do escopo mínimo; registrar).
   - (b) sem `gerente_nome`, e `requester_user_id()` ∈ `gestores_da_usina(usina)` → o solicitante.
   - (c) senão, `maquina_uso.gerente_de(db, requester, gestora_owner_id(db, usina))` → o gerente dele / o padrão da
     empresa, dito na prévia ("Gerente: Kewyn — gerente padrão da empresa").
   - (d) nada disso → `HTTPException(400, "Quem é o gerente da OS? …")`. Pelo motor, o erro da prévia volta à IA
     (`engine.py:289-293`), que PERGUNTA à pessoa; nenhuma proposta nasce (padrão já usado em `tools_om.py:159-168` e
     `tools_frota.py:456-458`).
3. `preview_criar_os` mostra as pessoas em linhas próprias: `kind="gerente"` "Gerente: <nome>", `kind="lider"`
   "Técnico líder: <nome>|—", `kind="auxiliares"` "Técnicos auxiliares: …|—".
4. `handler_criar_os` passa `responsavel_ids=[gerente.id]` sempre (o argumento interno do `usar_maquina` continua
   valendo e tem precedência). Como o apply re-roda a prévia (`engine.py:517-518`), a mesma régua vale no Sim.
5. `IA.MD` §3.1 item 6 (`IA.MD:826-828`): "gerente = quem pediu, se gerir OS; senão o gerente dele; pessoa dita como
   gerente vai em `gerente_nome`; o sistema pergunta quando não sabe".

Não mexer no `_default_os_responsavel_ids` nem no `ACTOR` da rota agora: a rota serve a tela, e o conserto fica onde o
bot cria. (Trocar o "Criado por" de "Assistente IA" para a pessoa é outra conversa com o Renan.)

### Defesa no GS (contrato, não prosa)

6. `_proposta_do_meuplano` (`assistente.py:385`): se `acao == "criar_ordem_servico"` e a prévia não traz linha
   `kind="gerente"`, **não propõe**: devolve `{"erro": "o meuPlano não disse o gerente da OS; pergunte à pessoa"}`. Vale
   durante a janela em que o GS sobe antes do meuPlano e fica como guarda do contrato.
7. Instrução ao propor (`assistente_helper.py:984-989`): "se a prévia não traz alguém ou algo que a pessoa pediu, não
   escreva aviso: diga o que falta e peça a correção". E, para isso não deixar o Sim vivo, a resposta da IA que acompanha
   uma proposta e aponta falta não pode coexistir com ela. A forma determinística é o item 6 (o sistema decide pela
   prévia); não tentar ler a prosa da IA (o CLAUDE.md conta onde isso acabou: avaliações 22–28).

## 3. Campos de uma OS: exigidos, esperados e deduzíveis

| Campo | Banco/schema | Tela | O bot deduz? |
|---|---|---|---|
| Usina (`plant_id`) | obrigatório (`ServiceOrderCreate`, `schemas/service_orders.py:47`; rota `service_orders.py:1332`) | sim | sim, pelo nome |
| Contrato (`container_id`) | **obrigatório** (`schemas/service_orders.py:51`) | sim | sim se único (`tools_om.py:92-110`), senão pergunta |
| Classificação | default CORRETIVA (`service_orders.py:1334`) | sim | pelo pedido |
| Gerente (`responsavel`) | opcional no schema; "criador automático" (`schemas/service_orders.py:52-53`) | grupo "Gerente" (`OSPanel.tsx:1077`) | **hoje não; proposta §2** |
| Técnico líder (`technician_id`/`lider_ids`) | opcional; obrigatório para PROGRAMAR (`tools_om.py:314`) | sim | `tecnico_nome` |
| Auxiliares (`equipe`) | opcional | sim | `auxiliares` |
| Delegados | opcional | "Técnico líder" adicional | não (não pedir) |
| Data (`scheduled_date`) | opcional; obrigatória para programar (`service_orders.py:1325-1326`) | sim | pelo pedido |
| Tarefas | não exigidas para criar; OS sem tarefa não fecha (`tools_om.py:376-377`) | sim | sim |
| Nome, prioridade, centro de custo | opcionais | sim | não (fica "—") |

Proposta de prévia (resumo + linhas), toda vez: **Usina · Contrato · Classificação · Data (ou "sem data: fica
ABERTA") · Gerente · Técnico líder · Técnicos auxiliares · Tarefas numeradas**. O "sem contrato" da prévia simples de
08/12 (`tools_om.py:235-236`) foi pedido do Renan: manter o contrato fora se ele preferir, mas **pessoas nunca**. Campo
vazio aparece "—", nunca some (REGRA 0).

## 4. Achar a OS de hoje (só leitura; NÃO executar daqui)

Banco do meuPlano (tabelas: `service_orders` `tasks.py:605`, `tasks` `tasks.py:95`, `service_order_assignees`
`tasks.py:940`, `service_order_comments` `tasks.py:924`, `usinas` `meuacesso.py:71`, `app_users` `meuacesso.py:2439`;
`created_at` é UTC ingênuo, `datetime.utcnow`, `tasks.py:688`):

```sql
-- a OS: Ibitinga, criada pelo assistente hoje ~13:32 UTC, com a tarefa da SKC 7
SELECT so.id, so.status, so.created_at, so.created_by, so.technician_name, so.scheduled_date,
       (SELECT string_agg(a.papel || ':' || coalesce(u.name, a.nome_externo), ', ')
          FROM service_order_assignees a LEFT JOIN app_users u ON u.id = a.app_user_id
         WHERE a.os_id = so.id) AS pessoas,
       (SELECT string_agg(t.name, ' | ') FROM tasks t WHERE t.os_id = so.id) AS tarefas
  FROM service_orders so JOIN usinas us ON us.id = so.plant_id
 WHERE us.name ILIKE '%ibitinga%'
   AND so.created_at BETWEEN '2026-12-10 13:00' AND '2026-12-10 14:30'
   AND so.created_by = 'Assistente IA'
 ORDER BY so.created_at;
-- esperado: pessoas com 'equipe:Michel…' e SEM nenhuma linha 'responsavel:'; technician_name = Diogo…

-- o feed da OS (auditoria do que já mudou nela)
SELECT created_at, author, system, content FROM service_order_comments WHERE os_id = :os_id ORDER BY id;

-- o tamanho do defeito: OS do bot sem gerente (não corrigir sem o ok do Renan)
SELECT count(*) FROM service_orders so
 WHERE so.created_by = 'Assistente IA'
   AND NOT EXISTS (SELECT 1 FROM service_order_assignees a WHERE a.os_id = so.id AND a.papel = 'responsavel');

-- o id do Renan no meuPlano
SELECT id, name, email FROM app_users WHERE name ILIKE '%renan%' AND active;
```

Pela API (token pessoal de quem enxerga Ibitinga): `GET /api/v1/meuacesso/service-orders?plant_id=<id de Ibitinga>`
(a mesma que o bot usa em `os_sem_cadastro`) e `GET /api/v1/meuacesso/service-orders/{id}` (traz `responsaveis`, como a
tela lê em `OSPanel.tsx:1077`).

E o pedido exato, no Log do bot do GS (`gs_bot_registros`, `bff/app/models/conversa_whatsapp.py:41-59`):

```sql
SELECT id, em, pergunta, resposta, ferramentas, resultado FROM gs_bot_registros
 WHERE em >= '2026-12-10 13:00+00' AND em < '2026-12-10 14:30+00'
   AND (resposta ILIKE '%não apareceu na proposta%' OR pergunta ILIKE '%SKC 7%') ORDER BY em;
```

(Obs.: o turno que passa pelo meuPlano pode ter o texto livre omitido do log, `RESPOSTA_OMITIDA`; a `pergunta` fica.)

**Conserto da OS existente (só com o ok do Renan):** pela tela, OS → Equipe da OS → grupo "Gerente"
(`OSPanel.tsx:1077-1079`), feito pelo próprio Renan. Por baixo é `PATCH /api/v1/meuacesso/service-orders/{id}` com
`responsavel_ids` (`service_orders.py:1041`, `1082`, `1160-1161`), que passa por `_set_os_assignees`
(`service_orders.py:537-566`): grava a linha com `created_by` e um comentário de sistema "Gerente: +Renan…" no feed
(`service_orders.py:564-565`) — essa é a trilha. Cuidados: `responsavel_ids` é o conjunto INTEIRO (substitui;
`service_orders.py:539`), então mandar os atuais + o Renan; `responsavel_ids` não está em `CAMPOS_DE_EXECUCAO`, exige
`manutencao.ordens.editar` (`os_autorizacao.py:46`, `:59`); vale em qualquer estado menos CANCELADA
(`service_orders.py:1080-1081`). Nada de UPDATE direto no banco (sem feed). As outras OS do bot sem gerente (contagem
acima) são uma lista para o Renan decidir, não para corrigir em lote.

## 5. Testes a criar

**meuPlano** — `backend/tests/test_assistente_os_gerente.py` (novo; no estilo de
`tests/test_assistente_escopo_e_fechar_os.py:119-190`, com monkeypatch, sem banco):

1. `test_solicitante_gestor_vira_gerente`: `requester_user_id` em `gestores_da_usina` → prévia com linha
   `kind="gerente"` "Gerente: <ele>" e `create_service_order` recebe `responsavel_ids=[ele]`.
2. `test_sem_gestao_usa_o_gerente_dele_e_diz`: `gerente_de` devolve o Kewyn → prévia "Gerente: Kewyn".
3. `test_sem_gerente_pergunta`: nem gestor nem `gerente_de` → `preview_criar_os` levanta 400 "Quem é o gerente…" e o
   motor devolve `erro` à IA, sem `("proposal", …)` (`engine.py:288-295`).
4. `test_gerente_nome_ambiguo_pergunta`: dois casamentos → 400 com as opções; **nunca** "usei X" em `warnings`.
5. `test_gerente_nome_fora_da_gestao_pergunta`: pessoa sem `manutencao.ordens.editar` na gestora → 400.
6. `test_apply_reconfere_o_gerente`: `apply_action` re-roda a prévia; sem gerente, nada é criado.
7. `test_nenhuma_os_do_bot_sem_responsavel`: varre os caminhos que criam OS pelo assistente (`handler_criar_os`, a
   roçagem) e reprova se algum chama `create_service_order`/`_mount_one` sem `responsavel_ids`.
8. Atualizar `test_tarefa_do_cronograma_entra_na_os_e_auxiliares_vao_na_equipe` (`:173`) para o novo `responsavel_ids`.

**Gestão Solar** — `bff/tests/test_assistente_os_gerente.py` (novo; fixtures de `test_assistente_whatsapp.py`):

9. `test_criar_os_sem_linha_de_gerente_nao_vira_proposta`: resposta do meuPlano com `action="criar_ordem_servico"` e
   prévia sem `kind="gerente"` → `_proposta_do_meuplano` devolve `erro`, `PENDENTES` vazio, nenhum botão Sim.
10. `test_aviso_da_ia_nao_substitui_a_pergunta`: o caso de hoje — prévia sem o gerente + texto da IA "não apareceu na
    proposta" → a resposta não contém o bloco "Ação esperando a sua confirmação".
11. `test_gerente_aparece_no_bloco`: prévia com "Gerente: Renan" → a linha está em `bloco_da_proposta`.

**Banco de perguntas** (`testes-ia/banco.json`, regra do CLAUDE.md §5 para mudança em `assistente*.py`): o caso real
"abre OS em Ibitinga, troca da SKC 7, Diogo líder, Michel auxiliar" (`espera: ["manutencao"]`, `diz` sem "não
apareceu") e uma variante "… com o Kewyn de gerente". Rodar o banco inteiro no branch antes da `main`.

## 6. Ordem, deploy e avaliação

Ordem dos commits (os dois publicam no push da `main`):

1. **GS primeiro** — `fix(bot): OS do meuPlano sem gerente não vira proposta` (itens 6–7 + testes 9–11 + banco). É
   defensivo e compatível: até o meuPlano subir, o bot passa a PERGUNTAR o gerente em vez de criar sem ele (o pedido de
   OS fica bloqueado por algumas horas; avisar o Renan). Banco de perguntas inteiro antes da `main`.
2. **meuPlano** — `fix(assistente): OS aberta pelo bot leva o gerente (quem pede, se gestor; senão o gerente dele;
   senão pergunta)` (itens 1–5 + testes 1–8 + `IA.MD`). Ambiente único: o push publica e vale no banco real.
3. **GS** — conferir por probe/banco de perguntas que a linha `kind="gerente"` chega; atualizar `CLAUDE.md` do meuPlano
   (seção do assistente) e, se mudar o contrato da prévia, a seção do bot no `CLAUDE.md` do GS.
4. **Só com o ok do Renan:** pôr o gerente na OS de hoje pela tela (§4) e decidir sobre as demais OS do bot sem gerente.

Critérios para um revisor sem viés (nota 0–10 cada; aprovar com todos ≥ 8):

1. (a) **Gerente nunca fica de fora sem pergunta**: todo caminho do bot que cria OS grava um `responsavel` ou recusa a
   prévia com pergunta; teste 7 prova pela varredura.
2. (b) **Nenhuma OS existente alterada sem o ok do Renan**: nenhum commit, migração, backfill ou script toca
   `service_order_assignees` de OS antigas.
3. A régua de "gestão" é `gestores_da_usina` (vínculo + `admin_sistema`), não o papel global; nenhuma régua nova.
4. Ambiguidade vira pergunta, nunca "usei o primeiro" (gerente; o líder registrado como pendência).
5. A prévia mostra Gerente, Técnico líder e Auxiliares sempre, com "—" na ausência (REGRA 0).
6. O apply re-confere (a prévia roda de novo) e o GS não propõe `criar_ordem_servico` sem a linha do gerente.
7. Nenhuma decisão depende de ler a prosa da IA.
8. Testes nos dois repositórios passam; banco de perguntas inteiro no branch do GS.
9. `IA.MD` e os `CLAUDE.md` descrevem o comportamento novo, com `arquivo:linha` verdadeiros.
10. A roçagem (`usar_maquina`) segue igual (teste existente verde).
