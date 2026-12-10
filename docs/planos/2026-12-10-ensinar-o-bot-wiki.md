# Plano: "Ensinar o bot" — o procedimento do WhatsApp vira página do wiki do meuPlano

Data: 10/12/2026. Autor: planejador (sem implementação, sem commit). Repositórios: Gestão Solar (GS) e meuPlano (MP).
Regra zero: cada fato abaixo cita `arquivo:linha` (caminhos relativos à raiz de cada repositório). O que não pôde ser
conferido no código está marcado **[a conferir]**.

## 0. O pedido, nas palavras do dono

"ENSINAR O BOT": o Renan manda ao bot, em linguagem natural, um aprendizado ou procedimento (exemplo real: "o
procedimento de programação das SKCs dos trackers"). O bot (1) dá título e estrutura sem inventar; (2) salva no wiki do
meuPlano, no índice da IA; (3) aceita anexos (ZIP, RAR, vídeo, foto, link); (4) qualquer pessoa liberada salva, com
autoria e canal, editável e versionado; (5) classifica sozinho (família, modelo, equipamento); (6) devolve a PROVA a quem
mandou e pergunta "Está certo?"; (7) daí em diante o bot e o site respondem com aquilo, citando o wiki.

Leitura adotada: "a prova é devolvida a quem enviou" = o retrato fiel do que foi gravado, para o autor conferir. **Não é
quiz** (ninguém é testado sobre o conteúdo). Fica como pergunta P1 ao Renan.

---

## 1. O que já existe

### 1.1 meuPlano: o wiki tem três tabelas, e nenhuma tem anexo, versão nem situação

| Peça | Onde | O que faz | O que falta para o pedido |
|---|---|---|---|
| `wiki_entries` | `backend/app/models/meuacesso.py:958-974` | wiki de UM modelo, equipamento ou nó (`owner_type`/`owner_id`) | sem família, sem anexo, sem versão |
| `type_wiki_entries` | `meuacesso.py:977-1008` | wiki do TIPO (`type_code`) **ou** da FAMÍLIA (`family_id`), XOR (`:989-992`), escopo global/cliente/usina | sem modelo, sem anexo, sem versão |
| `general_wiki` | `meuacesso.py:1011-1032` | o wiki CENTRAL: título, conteúdo, origem opcional (`usina_id`, `owner_id`, `type_code`, `equipment_id`), `tags`, `created_by` texto | sem `family_id`/`model_id`, sem situação, sem anexo, sem versão; `created_by` é só um nome (`:1030`) |
| Rotas do central | `backend/app/api/v1/meuacesso/general_wiki.py:150-228` | lista, cria, altera, apaga; a criação indexa (`:189`); sem origem, a entrada é da EMPRESA ATIVA (`:179-181`) | a alteração sobrescreve no lugar (`:205-214`): não há histórico |
| Cliente não lê o central | `general_wiki.py:79-87`, `:155-156`, `:296` | o dono da usina (audiência CLIENTE) não vê o wiki geral | — |
| Permissões | `backend/app/services/meuacesso/permissions.py:95-96` (`meuacesso.wiki.ler` / `.editar`); rotas em `route_permissions.py:831-836` | POST/PATCH/DELETE do central exigem `meuacesso.wiki.editar` | — |
| Quem tem `wiki.editar` | `permissions.py:453-457` (admin, engenheiro, operador), `:500-501` (técnico de campo), `:603-609` (prestador = técnico menos financeiro/RH/excluir, então mantém) | | `leitura` (`:529`) e `cliente` (`:531`) e a proprietária (`:553-559`, só `.ler`) NÃO têm |
| Catálogo | `NodeType` (`meuacesso.py:140-166`, `code`/`label`/`categoria`), `ModelFamily` (`:418-442`), `EquipmentModel` com `family_id` (`:445-496`) | tipo → família → modelo (variante) → equipamento instalado na usina | — |
| Resolver nomes do catálogo | `assistant/tools_type_wiki.py:28` (`_resolve_type`, casa "relés" → "Relé"), `:63` (`_resolve_family`), `:49` (`_resolve_usina`) | já devolve 404/400 "ambíguo" | reaproveitar |
| Nota de usina pelo assistente | `assistant/tools_wiki_usina.py:215-250` (`anotar_wiki_usina`, grava `general_wiki` com usina e empresa de O&M `:161-170`; autor "Fulano (pelo assistente)" `:151-154`) | prévia + `/apply` | é o precedente mais próximo |
| Trava de segredo no wiki | `tools_wiki_usina.py:80-110` (`_parece_segredo`, `_sem_segredo`) | recusa senha/código em texto aberto | só nas ferramentas do assistente, não na rota do site |
| Índice da IA | `backend/app/models/documents.py:40` (`document_chunks`); `services/meuacesso/document_index.py:67-68` (`SOURCE_KINDS` com `general_wiki`), `:325-346` (`general_wiki_text`), `:534-544` (`resolve_ref`: `download_url` vazio, label "Wiki (conhecimento) — título"), `:1051` (`index_async`), `:1134-1135` (`GLOBAL_KINDS` inclui `general_wiki`) | o central já entra na busca semântica | sem link para a página; rascunho seria indexado como verdade |
| Como a IA consulta | `assistant/tools_documentos.py:93-190` (`buscar_conteudo_documentos`): sem escopo usa `search_global` com as notas de usina permitidas (`:124-125`), recorta por empresa (`:137-138`) e manda "responda SOMENTE com base nos trechos; cite a fonte" (`:149-150`) | o bot do GS chega aqui pela ferramenta `manutencao` | precisa do link da página no trecho |
| Recorte da leitura | `assistant/escopo.py:747-753` (general_wiki/type_wiki pela régua da tela) | | — |
| Armazenamento | `services/storage_core.py:457-481` (`store_bytes`, R2 > Supabase > disco local; recusa disco em servidor `:470-481`); teto por objeto `:432-444` (5 GB no R2, 50 MB no Supabase, `STORAGE_MAX_OBJETO_MB`) | | — |
| Tipo pelo CONTEÚDO | só no canivete de áudio: `api/v1/meuacesso/canivete.py:31-52` (`ASSINATURAS`, `NAO_AUDIO` com `PK\x03\x04`, `MZ`, `\x7fELF`) | | não há detector geral |
| Validação de documento | `services/meuacesso/equipment_files.py:112-118` (pelo `content_type` declarado) | | confia no que o cliente diz |
| Anexo de OS | `api/v1/meuacesso/service_orders.py:3369-3397` (grava o `content_type` que veio, sem conferir) | | idem |
| Antivírus | nenhum: `grep -ril "clamav\|clamd\|antivirus"` em `backend/app` não acha nada | | **não existe** |
| Link público de anexo | `api/public/anexos.py:1-40` (token HMAC, permanente) | | — |
| Upload público com teto | `api/public/termografia_pdf.py:38-64` (teto de bytes, cota por IP em 10 min) | | precedente de rota pública que recebe arquivo |
| Trilha de auditoria | `models/auditoria.py:25-55` + `services/auditoria.py:1-60` (um `before_flush`, autor = usuário autenticado, origem app/web/api, IP) | só OS e tarefa | padrão para versionar o wiki por listener |
| Regras em dados | `models/business_settings.py:15-21` (`business_settings`, chave/valor texto, `updated_by`) | | onde os limites moram |
| Tela | `frontend/src/features/meuAcesso/wiki/WikiCentralView.tsx` (lista, `whitespace-pre-wrap` `:113`), rota `/wiki` (`frontend/src/App.tsx:584`); `react-markdown` já é dependência (`frontend/package.json:58`) | | não existe PÁGINA de uma entrada (link para mandar) |
| Rotas públicas do front | `App.tsx:247-253` (`/publico/...`) | | modelo para a página de envio |

### 1.2 Gestão Solar: o bot já recebe mídia, mas recusa arquivo que não é foto, vídeo ou PDF

| Peça | Onde | Estado |
|---|---|---|
| Gateway baixa da Meta com teto | `whatsapp/gateway/meta/graph.py:99` (`TETO_DO_ARQUIVO = 16 MB`), `:113-121` ("Arquivo grande demais.") | o que passa de 16 MB nunca chega ao BFF |
| Tipos com arquivo | `whatsapp/gateway/meta/payload.py:163` (`audio, voice, document, image, video`), `:218` (`{id, mime, nome, legenda}`) | o `mime` é o que a Meta diz, não conferido |
| Baixar no BFF | `bff/app/clients/whatsapp.py:247-257` (`baixar_midia`, 60 s) e `whatsapp/gateway/api/interno.py:630-647` | nada fica guardado no gateway, só o id da Meta |
| Resposta com botões/lista | `interno.py:274-290` (`ConteudoIn`: até 3 botões, `lista`, `formulario`, texto ≤ 4096) | reaproveitar |
| Fotos e vídeos guardados | `bff/app/services/assistente_fotos.py:35-39` (em memória, 30 min, até 20), `:56-59` (`e_foto`), `:75-86` (`guardar`), `:89-96` (álbum) | o deploy esquece (`:34`) |
| Subir no meuPlano com o token da pessoa | `assistente_fotos.py:288-356` (por foto, falha listada, "pode ter entrado: confira") | o modelo de envio a copiar |
| Recusa de outro arquivo | `bff/app/services/assistente.py:2216-2224` ("pelo WhatsApp eu ainda não abro esse tipo de arquivo") | ZIP e RAR caem aqui hoje |
| Áudio | `assistente.py:1926-1947` (`_ouvir`: Whisper do meuPlano com o token da pessoa) | o texto transcrito segue como texto |
| Ferramentas do bot | `assistente.py:453-472` (`FERRAMENTAS`), `:174-200` (`manutencao`), `:1054` (`_sistema`) | a nova entra aqui |
| Ação com Sim | `assistente_helper.py:951-997` (`propor`, em memória `PENDENTES`) | **não** será usado para o rascunho (ver §3.2) |
| Fluxo com estado no banco e botão com token | `bff/app/models/fluxo_paradas.py:16` (`gs_fluxos_paradas`), `assistente_paradas.py:22-23`, `:54` (`pc:<tok>:<ação>`), `:394-506` (envio com lista) | o modelo da prova "Está certo?" |
| Sonda | `bff/app/services/sonda.py:667-674` (rotas de escrita com `sonda=False` e motivo) | rota nova entra no catálogo |
| Cliente do meuPlano | `bff/app/clients/meuplano.py:795-818` (`anexar_na_tarefa`, `anexar_na_os`) | métodos novos ao lado |
| Token próprio | `bff/app/services/vinculos.py:244` (`cliente_meuplano(..., so_proprio=True)`) | o bot só usa o da pessoa |
| Segredo fora do log | `assistente_geracao.py:71` (`segredos`), `:80` (`rodape`); `assistente.py:908` (`RESPOSTA_OMITIDA`) | o link de envio vai por aqui |

O GS fala com as pessoas só pelo WhatsApp; o docstring do meuPlano cita um bot de Telegram
(`tools_wiki_usina.py:2`), que é do meuPlano, não do GS. Limites da Meta para documento acima de 16 MB **[a conferir na
documentação da Meta]**: o que vale no código é o teto do gateway.

---

## 2. Decisões

1. **O conteúdo mora no meuPlano, em `general_wiki` estendida.** É o wiki central que a rota `/wiki` mostra, que já
   está no índice global (`document_index.py:1134`), que já esconde do cliente (`general_wiki.py:79-87`) e que já tem a
   origem aberta (usina, empresa, tipo, equipamento). Ganha família e modelo. Não se cria uma quarta tabela de wiki.
2. **A conversa mora no GS** (o WhatsApp, os anexos ainda no gateway, a prova, os botões). O GS não guarda o conteúdo,
   só o estado do ensino e o id da página.
3. **Grava com o token PESSOAL do meuPlano de quem fala** (`so_proprio=True`), como `anexar_fotos`. Exige
   `meuacesso.wiki.editar` (mesma régua de `route_permissions.py:833`). Quem não tem (dono de usina, "somente leitura")
   ouve: "Ensinar o bot é da equipe da O&M: peça ao gerente". Não se abre exceção (P2).
4. **Rascunho primeiro, validado depois do "Está certo".** Justificativa: (a) é o que o pedido diz ("depois de salvar…
   ao confirmar fica validado"); (b) o texto e os anexos ficam salvos no meuPlano na hora, então falha de anexo, deploy
   (as fotos em memória somem, `assistente_fotos.py:34`) ou a pessoa sumir não perdem nada; (c) a prova é do que FICOU
   gravado (relido do meuPlano), não do que a IA pretendia; (d) **rascunho não entra no índice da IA**, então o bot só
   passa a "saber" depois da validação; o risco de gravar sem Sim fica num registro marcado, descartável, sem efeito.
   O fluxo de Sim em memória (`propor`) não é usado: o rascunho é o próprio pedido de confirmação, e persiste.
5. **A IA estrutura, o CÓDIGO confere a fidelidade.** O texto original da pessoa (o que ela escreveu ou o áudio
   transcrito, tirado do evento, nunca do argumento da IA) é gravado inteiro na página, numa seção "Como foi enviado".
   Toda palavra com dígito, sigla em maiúscula, unidade ou nome próprio da versão estruturada tem de existir no
   original (normalizado sem acento); se não existir, a estrutura é recusada e a IA refaz uma vez; na segunda, grava só
   o original com o título. O resumo da prova é montado pelo código a partir do gravado (nº de pré-requisitos, de passos,
   os 3 primeiros passos, os avisos), não escrito pela IA.
6. **Classificação: o catálogo do meuPlano decide.** A IA só extrai os NOMES ditos (tipo, família, modelo, usina,
   equipamento); o meuPlano resolve com os resolvedores que já existem (`tools_type_wiki.py:28,49,63`) e devolve o
   achado, o porquê ("'SKC' casou com a família X pelo nome") e, se ambíguo, até 10 opções. Família clara e modelo não:
   `model_id` nulo e `modelo_a_confirmar = true`; a página mostra "MODELO 1 (genérico) — modelo a confirmar". **Não se
   cria um `EquipmentModel` falso** (seria um modelo inventado no catálogo); mover depois é trocar duas colunas, com versão.
7. **Família = `ModelFamily` quando houver; senão, o TIPO (`NodeType`).** A pergunta P3 confirma.
8. **Anexo nunca é aberto.** ZIP e RAR são guardados como vieram: não se descompacta, não se lista, não se executa. O
   tipo é decidido pelos primeiros bytes; extensão e `mime` declarados só servem para recusar quando discordam.
9. **Limites, tipos aceitos e categorias são DADOS** (`business_settings`, chave `wiki_ensino`, JSON validado), lidos
   pelo meuPlano e devolvidos ao GS numa rota (`GET /wiki/ensino/regras`), para o bot dizer os números certos.
10. **Versão por listener**, como a auditoria (`services/auditoria.py:1-60`): todo INSERT/UPDATE de `general_wiki`,
    venha do site, do assistente do meuPlano ou do GS, grava uma linha de versão no mesmo commit.

---

## 3. Fluxo de ponta a ponta

```
pessoa ── texto/áudio ("Ensina o bot: procedimento de programação das SKCs…") + fotos/vídeo/zip/rar/link
  │  áudio → _ouvir (Whisper do meuPlano) → "🎙️ o que entendi" → segue como texto
  ▼
GS _atender: guarda os arquivos na CHEGADA (fotos: assistente_fotos.guardar; zip/rar/pdf/outro: wiki.guardar)
  ▼
IA do GS → ferramenta `ensinar_bot` {titulo, estrutura, nomes da classificação, links}
  ▼  código: fidelidade (decisão 5) · segredo (`_parece_segredo` do lado do meuPlano) · `wiki.editar`
meuPlano POST /wiki/ensinar → RASCUNHO (versão 1) + classificação resolvida ou `pergunta`
  ▼
GS sobe cada anexo: POST /wiki/general/{id}/anexos (token da pessoa); > 16 MB ou recusado → lista de falhas
  ▼                                                     └─ oferece o LINK DE ENVIO (uso único, 24 h)
ambíguo? → UMA pergunta (lista interativa, até 10) → PATCH classificação → versão 2
  ▼
PROVA (relida do meuPlano): título · resumo 3–5 linhas · classificação + porquê · anexos recebidos/falhos · link
botões: [✅ Está certo] [✏️ Corrigir] [🗑️ Descartar]  ── Corrigir → lista: Título | Classificação | Texto
  ▼
"Está certo" → POST /wiki/general/{id}/validar → situacao=validado, indexa → "Validado. Já respondo com ele."
  ▼
pergunta futura (bot via `manutencao`, ou site) → buscar_conteudo_documentos → trecho + link da página
```

### 3.1 Detalhes que decidem comportamento

- **Quando a IA chama `ensinar_bot`.** Pedido explícito: "ensina o bot", "aprenda", "salva no wiki", "registra o
  procedimento". A nota curta de usina ("as chaves ficam com o vigia") continua no `anotar_wiki_usina` do meuPlano via
  `manutencao` (P8). Regra no `_sistema` (`assistente.py:1054`) e casos no banco de perguntas.
- **Mensagens seguidas são UM pedido** (o texto espera 4 s, a foto sem legenda 15 s: regra já existente no `_atender`).
  O texto chega antes do ZIP ou depois: os arquivos guardados nos últimos 30 min entram no mesmo ensino; o que chegar
  com o ensino aberto (estado `prova` ou `corrigindo_*`, até 12 h) é anexado direto ao rascunho, sem nova pergunta,
  e a prova é reenviada com a lista atualizada.
- **Arquivo que hoje é recusado** (`assistente.py:2216-2224`): passa a ser guardado (`assistente_wiki.guardar`) e a IA lê
  «[📎 arquivo «nome.zip» recebido, ainda não anexado]». Sem pedido de ensino em 30 min, a resposta de hoje continua.
- **Link** (http/https na mensagem, fora os do Google Maps que `local.do_link` já trata): vira anexo do tipo `link`,
  guardado como texto. **O servidor não busca o link** (sem SSRF, sem baixar o que o link aponta).
- **Corrigir.** Título: a próxima mensagem É o título (curto, só limpeza de espaço). Classificação: a lista de opções do
  meuPlano. Texto: a próxima mensagem é a instrução de correção; a IA refaz a estrutura sobre o ORIGINAL + a correção,
  com a mesma conferência de fidelidade (a correção entra no "original" desta versão). Cada correção = nova versão e
  nova prova. "Descartar" = situação `descartado` (não apaga: fica no histórico).
- **Edição posterior pelo site** de uma página validada: nova versão, continua validada e reindexada (a autoria da
  versão diz quem mudou). P7 decide se volta a rascunho.

### 3.2 Falhas, com a frase

| Falha | O que a pessoa lê | O que fica salvo |
|---|---|---|
| sem token do meuPlano | "Para ensinar o bot, a sua conta precisa do token do meuPlano (o gerente cola em oem-gs → Bot do WhatsApp)." | nada no MP; o texto fica no `gs_wiki_ensinos` com estado `sem_conexao` |
| sem `wiki.editar` (403) | "Ensinar o bot é da equipe da O&M; o seu papel no meuPlano não edita o wiki." | idem |
| meuPlano fora do ar | "Não consegui falar com o meuPlano agora. Guardei o seu texto: mande «tentar de novo» quando quiser." | texto no GS (cifrado, ver §4.2) |
| texto com senha | a frase de `tools_wiki_usina.py:106-110` (senha vai para os acessos) | nada |
| arquivo > 16 MB | "O WhatsApp me entrega no máximo 16 MB por arquivo. Mande «link de envio» e eu te passo um link para subir direto no meuPlano (vale 24 h, uma vez)." | rascunho salvo sem ele |
| tipo recusado | "«setup.exe» não foi anexado: programa executável não é aceito no wiki." | rascunho salvo sem ele |
| extensão mente | "«foto.jpg» não foi anexado: o conteúdo é um ZIP, não uma imagem. Renomeie e mande de novo." | idem |
| erro no meio | "⚠️ Anexei 2 de 3: • zip: o meuPlano não respondeu a tempo (pode ter entrado: confira)" | o que entrou |

---

## 4. Onde mora cada peça, modelo de dados e rotas

### 4.1 meuPlano (migração nova, a partir do head do dia)

`general_wiki` ganha (todas nulas ou com padrão, nada muda para as linhas de hoje):
`family_id` (FK `model_families`, SET NULL) · `model_id` (FK `equipment_models`, SET NULL) · `modelo_a_confirmar`
bool padrão false · `situacao` texto `validado` padrão (as linhas existentes são validadas) com CHECK
`rascunho|validado|descartado` · `autor_user_id` (FK `app_users`, SET NULL) · `canal` (`site|app|assistente|whatsapp`) ·
`origem_ref` (ex.: `gs:wa:<id da mensagem no gateway>`) · `texto_original` Text · `validado_em`, `validado_por_id`.

Tabelas novas:

- `general_wiki_versoes`: `wiki_id`, `versao` (única por wiki), `titulo`, `conteudo`, `classificacao` JSON (tipo,
  família, modelo, a_confirmar, usina, equipamento), `situacao`, `anexos` JSON (ids vivos naquele momento), `autor_user_id`,
  `autor_nome`, `canal`, `origem_ref`, `motivo` (`criado|corrigido_titulo|corrigido_classificacao|corrigido_texto|
  validado|editado_no_site|anexo`), `criado_em`. Imutável: sem rota de editar ou apagar. Gravada por `before_flush`
  (`services/meuacesso/wiki_versoes.py`), registrado como o de `services/auditoria.py`.
- `general_wiki_anexos`: `wiki_id`, `tipo` (`foto|video|zip|rar|pdf|documento|link`), `filename`, `storage_path`
  (nulo no link), `url` (só no link), `mime_declarado`, `mime_detectado`, `size_bytes`, `sha256`, `legenda`, `canal`,
  `enviado_por_id`, `enviado_por_nome`, `verificacao` (`sem_antivirus` hoje), `criado_em`, `removido_em` (soft delete).
- `general_wiki_envios` (o link de envio): `wiki_id`, `token_hash` (sha256; o token só existe na resposta), `criado_por_id`,
  `expira_em`, `max_bytes`, `usado_em`, `ip_uso`, `anexo_id`.
- `business_settings` chave `wiki_ensino` (semeada pela migração, editável): `tipos_aceitos` (por tipo: assinaturas
  permitidas, extensões, teto em MB), `max_mb_link` (proposta 500, P4), `validade_link_h` (24), `max_anexos_por_pagina`
  (30), `categorias` (`procedimento`, `aprendizado`, `aviso`; vira `tags` da página). O código só sabe RECONHECER os
  formatos (tabela de assinaturas em `services/meuacesso/wiki_anexos.py`, como `canivete.py:31-52`); QUAIS são aceitos e
  quanto, vem do dado. Executável (`MZ`, `\x7fELF`, `#!`), HTML e SVG são recusados sempre (não são regra de negócio).

Rotas (sob `/api/v1/meuacesso`, permissões em `route_permissions.py` junto de `:831-836`):

| Rota | Permissão | O que faz |
|---|---|---|
| `GET /wiki/ensino/regras` | `wiki.ler` | os limites e tipos do dado, para o bot falar |
| `POST /wiki/ensinar` | `wiki.editar` | cria o RASCUNHO: título, conteúdo, `texto_original`, nomes da classificação, `canal`, `origem_ref`, tags; confere segredo (`_parece_segredo`), resolve a classificação no recorte da empresa ativa (`empresa_ativa_scope`, como `general_wiki.py:176-181`); devolve a página + `classificacao` {achado, porque, opcoes?} |
| `GET /wiki/general/{id}` | `wiki.ler` | uma entrada inteira (hoje só há a lista), com anexos, versão atual e link |
| `PATCH /wiki/general/{id}` (existe, `general_wiki.py:193`) | `wiki.editar` | aceita os campos novos; versão pelo listener |
| `POST /wiki/general/{id}/validar` · `/descartar` | `wiki.editar` | muda a situação; validar indexa, descartar desindexa |
| `POST /wiki/general/{id}/anexos` (multipart ou `{url}`) | `wiki.editar` | confere bytes, tipo, teto, conta; grava no storage (`store_bytes`) com `Content-Disposition: attachment` para zip/rar |
| `DELETE /wiki/general/anexos/{aid}` | `wiki.editar` | soft delete + versão |
| `GET /wiki/general/anexos/{aid}/download` | `wiki.ler` | redireciona para URL fresca (como `service_orders.py:3400-3405`) |
| `GET /wiki/general/{id}/versoes` | `wiki.ler` | o histórico |
| `POST /wiki/general/{id}/envios` | `wiki.editar` | cria o link de envio (token mostrado uma vez) |
| público `GET/POST /api/public/wiki-envio/{token}` | token | página e recepção: uso único, prazo, teto do dado, leitura em blocos com corte no teto, mesma checagem por bytes, cota por IP como `termografia_pdf.py:42-64` |

A guarda por id do central (`general_wiki.py:48-49`, `eg.registrar`) cobre `/wiki/general/(\d+)`; as rotas de anexo por
`aid` ganham o seu registro (dono = dono da entrada). Rascunho: `index_async` só para `validado`; `list_general` e
`/wiki/all` mostram a situação. `general_wiki_text` (`document_index.py:325`) passa a incluir família, modelo
("modelo a confirmar"), categoria e os nomes dos anexos; `resolve_ref` (`:534-544`) passa o link da página como
`download_url`, que `buscar_conteudo_documentos` já devolve (`tools_documentos.py:146`). Opcional (commit separado):
`GET /equipment/{eid}/wiki-effective` também empilha as entradas validadas do central com a família ou o modelo do
equipamento (a página aparece na aba Wiki do equipamento).

Front: página `/wiki/geral/:id` (`WikiPaginaView.tsx`): selo da situação, classificação, texto em markdown
(`react-markdown`), "Como foi enviado", fotos em `<img>`, vídeos em `<video controls>`, zip/rar como download com o
selo "não verificado por antivírus", links, autor, canal e versões. Lista do `/wiki` com o selo e o link. Página
pública `/publico/wiki-envio/:token` (um botão de arquivo e o teto). O link mandado no WhatsApp é
`https://app.meuplano.solar/wiki/geral/<id>` (domínio do app conforme a seção do Word no `CLAUDE.md` do GS) **[a
conferir: a variável de URL do front que o backend usa para montar links]**.

### 4.2 Gestão Solar

- Migração `gs_wiki_ensinos`: `user_id`, `empresa_id`, `telefone`, `mp_wiki_id`, `estado`
  (`sem_conexao|pergunta_classificacao|prova|corrigindo_titulo|corrigindo_classificacao|corrigindo_texto|validado|
  descartado`), `tok` (muda a cada pergunta, como `pc:` em `assistente_paradas.py:54`), `texto_original` cifrado (a
  mesma cifra de `gs_bot_memorias`, porque pode ter conteúdo sensível e só serve para "tentar de novo"), `anexos_falhos`
  JSON, `criado_em`, `atualizado_em`. Um aberto por pessoa; 12 h sem passo = fecha (o rascunho segue no meuPlano).
- `bff/app/services/assistente_wiki.py`: `guardar`/`recebidos` (arquivos não foto/vídeo, mesmo padrão em memória de
  `assistente_fotos.py:75-86`), `FERRAMENTA` `ensinar_bot`, `fiel()` (decisão 5), `subir_anexos` (o laço de
  `assistente_fotos.py:320-349`), `prova()`, `tratar_botao()` (prefixo `wk:<tok>:<ação>`, tratado antes do "botão de
  resumo antigo" como o `pc:`), `link_de_envio` (no `ctx.rodape` e em `ctx.segredos`: fora do Log do bot e do gateway).
- `bff/app/clients/meuplano.py`: `wiki_regras`, `wiki_ensinar`, `wiki_pagina`, `wiki_alterar`, `wiki_validar`,
  `wiki_descartar`, `wiki_anexar`, `wiki_link_de_envio`; cada um com `Rota` em `services/sonda.py` (leitura com
  `sonda=True`; escrita `sonda=False` com o motivo, como `:667-674`).
- `assistente.py`: ferramenta em `FERRAMENTAS` (`:453-472`), parte `bot_meuplano`, regra no `_sistema` (`:1054`),
  `FONTE_DO_MODULO` com `assistente_wiki → meuPlano` (`:1245`), o ramo de arquivo de `:2216` passa por
  `assistente_wiki.guardar` antes de recusar, e o ramo do botão `wk:`. Log do turno: pergunta e resposta com o
  título e o id, sem o corpo (o corpo vai ao meuPlano; regra de `RESPOSTA_OMITIDA`, `:908`).
- Nenhuma mudança no gateway (`whatsapp/`): o teto de 16 MB fica, o tipo `document` já chega com id e nome.

---

## 5. Segurança dos anexos

1. **Tipo pelo conteúdo.** Assinaturas: JPEG `FF D8 FF`, PNG `89 50 4E 47`, WebP `RIFF….WEBP`, MP4/MOV `ftyp` no
   offset 4, PDF `%PDF`, ZIP `PK\x03\x04` (também docx/xlsx: o tipo é `zip` salvo a extensão `.docx/.xlsx`, guardado
   como documento), RAR `Rar!\x1a\x07`. O `mime` declarado pela Meta ou pelo navegador vai para `mime_declarado` e só
   serve para recusar a discordância (ex.: `.jpg` com bytes de ZIP).
2. **Nunca abrir.** Nenhum `zipfile`, `rarfile`, `unrar`, `7z`; nada de miniatura de vídeo no servidor neste pedido. O
   ZIP-bomba não é risco porque ninguém descompacta. O download sai com `Content-Disposition: attachment` e o
   `mime_detectado` (nunca `text/html`).
3. **Recusa fixa** (não é negócio): executável, script com `#!`, HTML, SVG.
4. **Teto** antes de gravar: o do dado por tipo, o do provedor (`storage_core.py:432-465`), e a contagem por página.
5. **Antivírus: não existe** (§1.1). Os zip/rar ficam com `verificacao = sem_antivirus` e a página diz isso. Ligar um
   ClamAV é P5 (o campo já existe para receber `limpo|infectado`).
6. **Integridade:** `sha256` gravado; o mesmo hash duas vezes na mesma página não duplica.
7. **Link de envio:** token aleatório de 32 bytes, só o hash no banco, uso único, prazo do dado, ligado a UMA página e
   a quem pediu; a página pública não mostra o conteúdo do wiki, só o título. ⚠ Se o bucket R2 tiver
   `R2_PUBLIC_BASE_URL` (`storage_core.py:16-18`, `:209-210`), o objeto é público por quem tiver a chave; a chave leva
   um UUID. Risco R4.
8. **Segredo no texto:** `_parece_segredo` (`tools_wiki_usina.py:80`) passa a valer também em `POST /wiki/ensinar` e no
   PATCH vindo do ensino. No GS, as máscaras de sempre do log.

## 6. Limites (o que o código garante hoje e o que vira dado)

| Limite | Valor | Fonte |
|---|---|---|
| arquivo que o bot recebe pelo WhatsApp | 16 MB | `graph.py:99` (código do gateway; mudar exige deploy do gateway) |
| limite da Meta por tipo | **[a conferir na documentação da Meta]** | não está no código |
| fotos/vídeos guardados antes do pedido | 30 min, 20 itens | `assistente_fotos.py:36,39` |
| texto de uma mensagem do bot | 4.096 caracteres | `interno.py:280` (a prova cabe; corpo longo fica só no link) |
| botões / lista | 3 / 10 | `interno.py:287`; lista das paradas |
| objeto no armazenamento | 5 GB (R2) / 50 MB (Supabase) | `storage_core.py:444` |
| link de envio, validade, anexos por página, tipos e tetos por tipo | dado `wiki_ensino` | §4.1 |
| título | 200 caracteres | `meuacesso.py:1019` |

## 7. Áudio

O áudio é transcrito como hoje (`_ouvir`, `assistente.py:1926-1947`) e o bot mostra "🎙️ o que entendi". O
`texto_original` da página é a TRANSCRIÇÃO, com `canal = whatsapp` e a marca "(enviado por áudio, transcrito)". A
conferência de fidelidade compara com a transcrição. Número dito errado pelo Whisper aparece na prova, e o autor
corrige pelo "Corrigir texto". Guardar o áudio como anexo é P9 (proposta: não, por padrão).

---

## 8. Testes automatizados

meuPlano (`backend/tests/`, banco de teste):
1. `test_wiki_ensino_rascunho.py`: `POST /wiki/ensinar` cria rascunho, versão 1, `autor_user_id` = token, `canal`;
   rascunho NÃO chama `index_async`; validar chama; descartar desindexa; linha antiga continua `validado`.
2. `test_wiki_versoes.py`: PATCH pelo site, pelo `anotar_wiki_usina` e pelo ensino geram versão (listener); a versão
   não tem rota de escrita.
3. `test_wiki_classificacao.py`: família clara sem modelo → `modelo_a_confirmar`; dois candidatos → `opcoes` (≤ 10);
   tipo de fora do recorte da empresa → não aparece; mover para um modelo mantém texto e anexos.
4. `test_wiki_anexos.py`: JPEG/PNG/MP4/PDF/ZIP/RAR aceitos pelos bytes; `.jpg` com bytes ZIP recusado; `MZ`, `\x7fELF`,
   `#!`, `<html`, `<svg` recusados; teto do DADO (mudar o dado muda a resposta sem mudar código); nenhum módulo de
   descompactação importado (o teste confere que `zipfile`/`rarfile` não estão em `wiki_anexos.py`); `sha256` repetido.
5. `test_wiki_envio_publico.py`: token de uso único, vencido, de outra página, acima do teto; cota por IP.
6. `test_wiki_permissoes.py`: `leitura`, `cliente` e proprietária recebem 403 nas escritas; cliente não lê rascunho
   nem validado do central; empresa A não vê a página da B (régua de `_cond_empresa`).
7. `test_wiki_segredo.py`: "a senha do SKC é Solar123" recusado; "passo 3: 24 V" aceito.
8. `test_document_index_general_wiki.py`: texto indexado traz família/modelo/categoria e `download_url` é a página.

Gestão Solar (`bff/tests/`, IA de mentira, gateway falso):
9. `test_assistente_wiki.py`: texto + 2 fotos + zip + link → um `wiki_ensinar`, 3 `wiki_anexar`, um link; prova com
   título, 3–5 linhas, classificação + porquê, anexos, link; botões `wk:<tok>:ok|corrigir|descartar`.
10. Fidelidade: estrutura com "24 V" quando o original diz "12 V" → recusada; segunda recusa → grava só o original.
11. Falhas: 403 → frase da equipe; meuPlano fora → texto guardado cifrado e "tentar de novo" recupera; zip > 16 MB
    (gateway responde 502) → oferta do link; link em `ctx.segredos` (não aparece no Log nem no `guardar`).
12. Botão antigo (`tok` velho) não mexe no ensino de agora; o toque `wk:` não cai no "resumo antigo" do helper.
13. Áudio: a transcrição é o `texto_original`.
14. Regressão: a foto com pedido de tarefa continua em `anexar_fotos`; PDF com "assina" continua em `assinar_pdf`;
    arquivo sem ensino em 30 min recebe a frase de hoje (`assistente.py:2218-2220`).
15. Sonda: o teste que compara catálogo × cliente (`services/sonda.py`) passa com as rotas novas.
16. Banco de perguntas (`testes-ia/banco.json`): "Ensina o bot: procedimento de programação das SKCs dos trackers…"
    → `ensinar_bot`; "anota em Tietê que a chave fica com o vigia" → `manutencao`; "como programo a SKC?" → `manutencao`
    (leitura). Rodar `testes-ia/testar.sh --banco` (ou a bancada, CLAUDE.md do GS) antes da main, como manda a regra.

## 9. Roteiro de verificação REAL do revisor (local, sem produção)

⚠ O meuPlano tem banco ÚNICO: rodar migração com o `.env` dele grava na produção (CLAUDE.md da raiz, "Ambiente único").
Por isso tudo abaixo usa bancos LOCAIS.

1. Postgres com pgvector em contêiner (`pgvector/pgvector:pg17`) com dois bancos `mp_ensaio` e `gs_ensaio`.
2. meuPlano: `DATABASE_URL=…/mp_ensaio`, sem variáveis de R2/Supabase e `STORAGE_PERMITIR_DISCO_LOCAL=1`
   (`storage_core.py:425`), `alembic upgrade head`, semente mínima por script (empresa, usina "Ensaio", tipo tracker,
   família "SKC Ensaio" sem modelo, um técnico de campo com token pessoal, um "somente leitura"), `uvicorn` na 8000.
   Índice: com a chave de embeddings do cofre (não é dado de produção) confere `document_chunks`; sem ela, confere que
   o rascunho não chamou o índice e a validação chamou **[a conferir: o modo sem chave de `embeddings.is_configured`]**.
3. GS: `DATABASE_URL=…/gs_ensaio`, `alembic upgrade head`, `MEUPLANO_API_URL=http://localhost:8000`, gateway FALSO
   (script `bff/scripts/ensaio_ensinar.py`, novo) que serve como mídia arquivos de uma pasta local: `foto.jpg`,
   `video.mp4`, `pacote.zip` (com um `.exe` dentro, que não pode ser aberto), `falso.jpg` (bytes de ZIP), `grande.bin`
   (17 MB). O script injeta os eventos em `assistente._atender` como o gateway faria e imprime cada saída.
4. Sequência: texto "Ensina o bot: procedimento de programação das SKCs dos trackers: 1) desligar… 2) …" + foto + vídeo
   + zip + "https://exemplo.invalid/manual" → conferir a PROVA no terminal; depois `GET /wiki/general/{id}` no meuPlano:
   situação `rascunho`, texto estruturado sem nada fora do original, "Como foi enviado" igual ao texto mandado, família
   "SKC Ensaio" e "modelo a confirmar", 4 anexos com `mime_detectado` certo, link sem download, zip guardado e nunca
   aberto (o `.exe` de dentro não existe em disco), versão 1 com autor = o técnico e canal `whatsapp`.
5. `falso.jpg` recusado com a frase; `grande.bin` → oferta do link; abrir o link no navegador, subir o arquivo,
   repetir o link (tem de recusar: uso único).
6. Toque "Corrigir → Título", mandar o título novo → versão 2; "Está certo" → `validado`, versão 3, índice.
7. Pergunta "como programa a SKC?" pela ferramenta `manutencao` contra o meuPlano local → a resposta cita a página
   com o link. Mesma pergunta no site local (assistente do meuPlano).
8. Com o token do "somente leitura": a frase de recusa; nada criado.
9. Abrir `/wiki/geral/{id}` no front local: foto e vídeo aparecem, zip com selo, versões listadas.

## 10. Ordem de commits

meuPlano (antes do GS: o BFF chama rotas que precisam existir):
1. `feat(wiki): rascunho, versões e anexos no wiki central` — migração, modelos, listener de versão, dado `wiki_ensino`, testes 1–2.
2. `feat(wiki): anexos conferidos pelo conteúdo` — `wiki_anexos.py`, rotas de anexo e download, testes 4, 7.
3. `feat(wiki): ensinar e validar` — `POST /wiki/ensinar`, classificação, validar/descartar, índice com link, testes 3, 6, 8.
4. `feat(wiki): link de envio de uso único` — rotas e página pública, teste 5.
5. `feat(wiki): página da entrada no site` — `WikiPaginaView`, selo, versões (`tsc --noEmit`, lint).
6. (opcional) `feat(wiki): o equipamento herda a página da família` — `wiki-effective`.
7. `docs(claude): wiki ensinado pelo bot`.

Gestão Solar:
1. `feat(bot): gs_wiki_ensinos` — migração e modelo.
2. `feat(meuplano): rotas do wiki no cliente e na sonda`.
3. `feat(bot): ensinar o bot` — `assistente_wiki.py` + ganchos no `assistente.py`, testes 9–15.
4. `test(testes-ia): casos de ensinar` — banco de perguntas, banco inteiro no branch.
5. `docs(claude): ensinar o bot` (CLAUDE.md §5/§8 e `docs/CONTRATO_API.md` se couber).

## 11. Onde este plano encosta no trabalho em curso

- **OS sem gerente** (worktrees `fix/os-gerente`; plano `docs/planos/2026-12-10-os-sem-gerente.md`): no meuPlano ele
  muda `assistant/tools_om.py` e `assistant/tools_relato_campo.py` (diff do worktree); este plano **não** toca neles.
  No GS ele mexe no caminho da ação com Sim (`assistente.py:385-454`, `assistente_helper.py:951`); este plano toca o
  mesmo `assistente.py` em outros pontos (`FERRAMENTAS :453-472`, `_sistema :1054`, `FONTE_DO_MODULO :1245`, ramo de
  arquivo `:2216`, ramo do botão perto de `:2107`) e não usa `propor`. Conflito provável só de texto no `assistente.py`:
  fazer o rebase depois do merge do gerente.
- **Central de notificações** (`docs/planos/2026-12-10-central-de-notificacoes.md`): mexe em
  `whatsapp/gateway/api/interno.py` (`ConteudoIn :274`), `bff/app/clients/whatsapp.py:168,176`, `automacoes.py`,
  `main.py`. Este plano não muda o gateway nem esses pontos do cliente; usa `enviar_conteudo` como está. Sem conflito
  esperado, salvo se a central mudar a assinatura de `enviar_conteudo`.
- **Migrações:** as duas cadeias de Alembic (MP e GS) podem ganhar heads paralelos com os outros branches; conferir
  `alembic heads` antes do merge.

## 12. Perguntas ao Renan

- P1. A prova é só para quem mandou conferir (não é quiz)? Outra pessoa deve validar (o gerente)?
- P2. Dono de usina pode ensinar? Hoje o papel dele não edita o wiki e nem lê o central (`general_wiki.py:79-87`). Proposta: não.
- P3. "Família" é a família de modelo (ex.: Siemens 7SR51) ou o tipo de equipamento (tracker, relé)? Proposta: a de modelo quando houver, senão o tipo.
- P4. Teto do link de envio (proposta 500 MB) e validade (24 h)?
- P5. Sem antivírus no servidor: aceitar ZIP/RAR com o selo "não verificado" ou instalar ClamAV antes?
- P6. Rascunho aparece para a equipe no `/wiki` (com selo) ou só para o autor?
- P7. Mudar no site uma página validada volta a rascunho?
- P8. A nota curta de usina segue separada (`anotar_wiki_usina`) ou tudo vira "ensinar"?
- P9. Guardar o áudio original como anexo?
- P10. Conhecimento ensinado é da EMPRESA (padrão hoje, `general_wiki.py:179-181`) ou global para todas as O&M?

## 13. Riscos

- R1. A IA estruturar além do dito: mitigado pela conferência de fidelidade (números, siglas, nomes) e pelo original
  gravado ao lado; a conferência não pega troca de ORDEM de passos nem um verbo trocado — a prova é a última barreira.
- R2. Rascunho lixo por chamada errada da ferramenta: não indexado, descartável, listado com selo.
- R3. Arquivos de fora do WhatsApp em memória somem num deploy antes do pedido (igual às fotos hoje).
- R4. Bucket público (`R2_PUBLIC_BASE_URL`): anexos acessíveis por quem tiver a chave do objeto.
- R5. ZIP/RAR sem antivírus servidos à equipe: selo e download forçado reduzem, não eliminam.
- R6. Conflito de texto no `assistente.py` com o branch do gerente; heads paralelos de migração.
- R7. Custo de embeddings só na validação (uma página por vez): baixo.

## 14. Critérios do revisor (cada um de 0 a 10; aprovar com todos ≥ 8)

- (a) **Não inventa conteúdo e mostra a prova fiel do que gravou:** fidelidade conferida por código; original gravado;
  prova relida do meuPlano; resumo montado pelo código; teste 10 e passo 4 do roteiro.
- (b) **Auditável, versionado, nada fixo em código e permissões:** versão por listener em todo caminho; autor por id,
  canal e origem; limites, tipos e categorias no dado (teste 4 muda o dado e a resposta); `wiki.editar` com o token
  da pessoa; recorte por empresa; cliente fora.
- (c) Anexos seguros: tipo pelos bytes, zip/rar nunca abertos, recusa fixa de executável/HTML/SVG, tetos, link de uso único.
- (d) Falha clara e sem perda: cada linha da tabela §3.2 tem teste; o texto nunca se perde.
- (e) Classificação: família/modelo/equipamento resolvidos pelo catálogo; "modelo a confirmar" movível; UMA pergunta curta no ambíguo.
- (f) Prova e validação: botões com `tok`, corrigir título/classificação/texto, validar indexa, descartar desindexa.
- (g) Resposta citando: bot (via `manutencao`) e site acham a página validada e mandam o link; rascunho nunca aparece.
- (h) Testes e verificação real: suítes verdes nos dois repositórios, roteiro §9 executado sem tocar produção.
- (i) Simples para operador leigo: no máximo 3 mensagens do bot até a prova; frases sem jargão; limites ditos em números.
- (j) Não quebra o que existe: anexar foto em tarefa, assinar PDF, nota de usina, banco de perguntas inteiro no branch.

## 15. Estado da entrega (10/12/2026)

Regra nova do dono para esta entrega: sem revisor e sem rodadas. Os critérios do §14 não foram pontuados. Valeram os
testes automatizados, uma conferência real LOCAL e o push. Por isso as perguntas do §12 receberam a resposta mais
conservadora, valendo até o Renan responder.

**Decisão confirmada pelo Renan (10/12/2026): "O CONHECIMENTO É DA EMPRESA"** (P10). A página ensinada pertence à
EMPRESA (a empresa ativa de quem ensina, como `general_wiki.py:179-181`), não ao autor nem a todas as O&M; o autor
fica só como autoria da versão.

**Decisões provisórias** (ainda sem resposta do Renan; o código segue cada uma; P1 e P2 continuam assim até ele dizer
o contrário):

- **P1.** A prova vai só a quem mandou. Não há quiz nem segundo validador: o «Está certo» do autor valida.
- **P2.** Dono de usina não ensina. A ferramenta `ensinar_bot` só existe para `gestor_empresa` e `tecnico`
  (`assistente_wiki.PERFIS`).
- **P3.** A classificação tenta, nesta ordem: família de modelo do catálogo, modelo dentro dela, tipo, usina e
  equipamento. Quando só a família ou o tipo é certo, a página fica com "MODELO 1 (genérico), a confirmar".
- **P5.** Não há antivírus. ZIP e RAR são guardados sem abrir e levam o selo `sem_antivirus`. O tipo é decidido pelos
  bytes; executável, script, HTML e SVG são recusados.
- **P6.** O rascunho é visto pelo autor e pela equipe (o wiki central da empresa, com o selo «Rascunho») e fica fora
  do índice da IA (`document_index.resolve_ref`).
- **P7.** Mudar no site uma página validada não a devolve a rascunho. A mudança vira uma versão nova
  (`editado_no_site`).
- **P8.** A nota curta de usina continua na `manutencao` (`anotar_wiki_usina`). O prompt separa os dois casos.
- **P9.** O áudio original não é guardado. Fica a transcrição, marcada "(enviado por áudio, transcrito)".
- **P10.** O conhecimento é da EMPRESA de quem ensina (`owner_do_create`).

**Entregue:**

- **meuPlano** (migração `zz121wik0ensino0`):
  - colunas novas no `general_wiki`;
  - `general_wiki_versoes`, preenchida por um listener que grava toda criação e toda mudança;
  - `general_wiki_anexos`;
  - os tetos por tipo em `business_settings.wiki_ensino`;
  - as rotas `/wiki/ensinar`, `/wiki/general/{id}` (com `versoes`, `classificar`, `validar`, `descartar`, `anexos` e
    `links`) e `/wiki/ensino/regras`;
  - a tela `/wiki/geral/:id`.
- **GS:**
  - `assistente_wiki.py`, com a ferramenta, a conferência de fidelidade e a prova com os botões
    `wk:<tok>:…` (corrigir título, classificação ou texto; descartar);
  - `gs_wiki_ensinos`, com o estado cifrado e validade de 12 h;
  - o arquivo que não é foto nem PDF passou a ser guardado na chegada;
  - as rotas novas do cliente entraram na sonda.
- **Conferência real local:**
  - o router do wiki do meuPlano rodou contra um Postgres 17 local, com a migração desfeita e refeita sobre uma página
    antiga, que ficou `validado`;
  - o turno do bot do GS rodou com o `MeuPlanoClient` de verdade, usando uma foto, um ZIP, um ZIP disfarçado de
    `.jpg` (recusado, com a frase) e um arquivo grande (falha do gateway, dita na prova);
  - o caminho foi rascunho → corrigir título → Está certo → validado, com 6 versões gravadas.
  - Produção e os `.env` não foram tocados.

**Pendente:**

- o link de envio para arquivo maior que 16 MB (`general_wiki_envios` e a página pública de upload, P4);
- o ClamAV;
- o "wiki efetivo" do equipamento, que somaria família, modelo e equipamento na resposta;
- anexar um arquivo novo a um ensino já aberto (hoje só vai o que chegou antes do pedido);
- o banco de perguntas (`testes-ia/testar.sh --banco` ou a bancada) no branch, com os casos de "ensina o bot".

### 15.1 O teste do Renan pelo WhatsApp (10/12/2026, 13:00) e o conserto

O Renan ensinou a programação das SKCs dos trackers de Ibitinga e recebeu: três recusas de "senha ou código" num
procedimento sem senha; "eu ainda não abro esse tipo de arquivo" para «Drives RS-232.zip» e
«SKC_Service_Console.exe»; o vídeo "sem lugar"; e o 502 do meuPlano em deploy. O que mudou:

1. **Falso positivo de segredo:** o detector do meuPlano foi trocado pela sessão do meuPlano (`5932583c`,
   `segredos_texto.py`): mascara só a credencial ("•••• (guardado em Acessos da usina)") e recusa só o texto que é
   SÓ credencial. Do lado do GS: a recusa não volta mais à IA (que tentava três vezes); toda saída do ensino é do
   sistema, a prova repete o `aviso_mascarado` e o 400 de "só credencial" guarda os arquivos para o próximo pedido. A
   máscara do bot (`_sem_credencial`/`_sem_numeros`) só toca o Log e a cópia do gateway: conferido que não barra.
2. **Arquivos:** EXE e MSI viraram o tipo `executavel` no meuPlano (`zz124wik0exec00`, pelos bytes: MZ, ELF, Mach-O,
   OLE+`.msi`), aceitos pelo DADO `wiki_ensino` com a marca de risco (`risco`: `executavel`, `compactado` no ZIP/RAR),
   nunca executados nem abertos. A frase "não abro esse tipo" saía do `sem_pedido` do GS, que respondia ao arquivo sem
   legenda: agora ele entra no fluxo do ensino (`chegou_arquivo`). Acima de 16 MB (o teto do gateway; o gateway passou
   a responder 413), a prova pede o LINK do arquivo.
3. **Arquivo solto:** guardado no BANCO com "Quer guardar no wiki de quê?"; a resposta, sem frase mágica, vira o
   ensino com os arquivos. O que chega em até 30 min do último passo entra no mesmo aprendizado (arquivo, link).
4. **Vídeo:** seletor curto (No wiki · OS do dia · Outra OS/tarefa); o wiki salva já.
5. **502:** `aguardando_meuplano` no banco e a volta de um minuto (1, 2, 4, 8, 15 min), que salva e manda a prova.

**Prova local de ponta a ponta (10/12/2026):** BFF (uvicorn) + gateway `whatsapp/` (uvicorn, SQLite) com uma Meta de
mentira que entrega a mídia e recebe as respostas + o router do wiki do meuPlano (uvicorn) sobre Postgres 17 local com
as migrações `zz122` e `zz124` aplicadas por cima. Só a IA era de mentira (sem chave aqui), chamando `ensinar_bot` com
uma estrutura fiel. O caso exato: «Drives RS-232.zip» (ZIP de verdade) → "Quer guardar no wiki de quê?";
«SKC_Service_Console.exe» (cabeçalho MZ) → "guardei junto"; o procedimento com caminhos, COM3/9600, IP:porta,
`skc.exe --port …`, v2.3.1, E-102 e "A senha do SKC: 4821" → página 2 com os 3 anexos (ZIP e programa com a marca),
só o 4821 mascarado; o vídeo → seletor → «No wiki» → anexado; o link sozinho → anexado; «Está certo» → validado.
Depois, com o meuPlano MORTO (processo encerrado): ZIP + «Ensina o bot…» + EXE → "⏳ guardei"; meuPlano de volta →
em ~5 s a volta salvou a página 3 com os três anexos e mandou a prova sozinha. Os bytes guardados são iguais aos
enviados (cmp). Sem prova: o WhatsApp real (a Meta de verdade, os botões no celular) e a IA real escolhendo
`ensinar_bot` para a resposta sem frase mágica — fica para o Renan depois do deploy, e para o banco de perguntas.

