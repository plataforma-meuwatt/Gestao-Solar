# As fichas dos dispositivos (guarda-chuva, fase 6, 30/11/2026)

Cinco sistemas dividem um índice de posições de equipamento (o `gs_device_links`, os números `GD-000123`). A ficha é o
passo seguinte: **cada sistema deixa no GS o que ele sabe de cada dispositivo**, num JSON pequeno de fatos, na mesma
rotina em que ele já fala com a porta da máquina. O GS guarda a ÚLTIMA ficha de cada sistema por dispositivo e serve
todas juntas. Ninguém pergunta a ninguém; o GS não interpreta os fatos.

O fato mais importante é o **serviço em andamento** do meuPlano (`work_in_progress`): ele tem de chegar a quem pode
agir no equipamento pelo meuWatt.

Código: `bff/app/services/fichas.py` (a regra), `bff/app/api/v1/interno_fichas.py` (a porta da máquina),
`bff/app/api/v1/empresa_fichas.py` (a equipe da O&M). Testes: `tests/test_fichas_regras.py`,
`tests/test_interno_fichas.py`, `tests/test_empresa_fichas.py`. As rotas, com os códigos de resposta, estão em
`CONTRATO_SISTEMAS.md` ("As fichas dos dispositivos"). Os vetores de conferência que todo sistema roda na suíte dele:
`contrato_fichas_vetores.json`.

**Tudo nasce desligado.** `FICHAS_GRAVAR=false` (os dois `PUT` respondem 503) e `FICHAS_LER=false` (os `GET` da máquina
503, os da equipe 404). `FICHAS_SISTEMAS` (padrão `meuwatt,meuplano`) diz quem pode gravar.

## 1. A ficha (v1)

```json
{
  "v": 1,
  "system": "meuwatt",
  "ref": "inv:412",
  "gd": "GD-000231",
  "generated_at": "2026-11-30T14:20:00Z",
  "facts": { "down": true, "down_since_at": "2026-11-30T09:12:00Z" },
  "links": [ { "rel": "device", "title": "INV-03 no MeuWatt", "url": "https://app.meuwatt.com.br/ufv-ibitinga/inversores/412" } ]
}
```

A remoção (a única outra forma):

```json
{ "v": 1, "ref": "inv:412", "generated_at": "2026-11-30T15:00:00Z", "removed": true }
```

| Campo | Regra |
|---|---|
| `v` | Obrigatório, inteiro. Só `1`. |
| `system` | Opcional na entrada; se vier, tem de ser o sistema da chave (`wrong_system`). O GS sempre o preenche na saída. |
| `ref` | Obrigatório, texto de até 60. meuWatt e TermoVision: a grafia padrão do índice (`trafo:N`, `inv:N`, `str:N:N`, `rele:N`, `est:N`, `ssu:N`, `gw:N`). meuPlano: `node:<nodes.id>` (de 1 a 2147483647). Qualquer um pode mandar `usina` (a ficha da usina). |
| `gd` | Opcional. Inteiro ou `"GD-000231"`. Se vier e não for o do dispositivo de `ref`: `gd_mismatch`. Na ficha da usina, ausente ou nulo. |
| `generated_at` | Obrigatório, ISO 8601 **com os segundos** e com fuso (`Z` ou `±HH:MM`). Ver "O que o `generated_at` quer dizer". Mais de 300 s à frente do relógio do GS: `generated_at_future`. |
| `facts` | Obrigatório (a não ser na remoção), objeto plano. `{}` vale: "conheço este dispositivo e não tenho nada a dizer". |
| `links` | Opcional, até 5. Cada um exatamente `{rel, title, url}`: `rel` em `device`, `task`, `map`, `report`; `title` de 1 a 80; `url` começa com `https://`, até 300, sem `@` e sem espaço. |
| `removed` | Opcional, booleano. Verdadeiro = sem `facts` e sem `links`. |

Qualquer outro campo: `bad_envelope`.

### O que o `generated_at` quer dizer (obriga quem grava)

1. É o relógio de quem grava, em UTC, lido **antes** de ele abrir a leitura dos dados dele. Todas as fichas montadas
   daquela leitura levam o mesmo carimbo. Assim a ficha carimbada T já enxerga tudo o que foi confirmado antes de T.
2. Um carimbo por passada. Tentar de novo é uma passada nova: carimbo novo, leitura nova, ficha montada de novo. Nunca
   reenvie um corpo guardado.
3. Uma montagem-e-envio por vez em cada processo que grava (uma trava em volta de carimbo → leitura → `PUT` →
   resposta), a mesma para a rotina e para o caminho rápido.
4. O GS nunca confia na ordem de chegada: fica com a ficha de `generated_at` maior. A mais velha que a guardada é
   recusada (`older_than_stored`); a de carimbo IGUAL passa (à noite o meuWatt repete o carimbo).

O relógio de quem grava pode estar até 300 s à frente. Use NTP: depois de corrigir um relógio adiantado, as fichas
daquelas referências são recusadas (`older_than_stored`) por até 300 s, e isso se resolve sozinho.

Use `isoformat()` de um `datetime` com fuso em UTC.

### O que o GS confere nos fatos

Dois níveis. O defeito na **ficha** recusa a ficha (as outras do lote seguem). O defeito numa **chave** derruba só a
chave: o resto da ficha é guardado e a resposta lista as chaves caídas em `avisos`. Uma chave nova ruim não leva o
`work_in_progress` junto.

Recusam a ficha (`status: "recusada"`, com `motivo`):

- `bad_envelope`, `unsupported_version`, `wrong_system`, `bad_ref`, `duplicate_ref` (todas as ocorrências),
  `unknown_device` (a referência não é de dispositivo DESTA usina; a que não existe e a de outra usina respondem
  igual), `gd_mismatch`, `bad_generated_at`, `generated_at_future`, `older_than_stored`, `bad_links`.
- `too_many_keys`: mais de 40 chaves.
- `too_large`: os bytes (UTF-8) de `json.dumps({"facts": …, "links": …}, separators=(",", ":"), ensure_ascii=False)`
  acima de 4096, medidos depois de as chaves ruins caírem.
- `personal_data`: dado de pessoa ou de rede no `title` ou na `url` de um link (os padrões abaixo; o IPv4 na `url`
  também responde `personal_data`).

Derrubam só a chave (`avisos: [{"chave": "...", "motivo": "..."}]`):

1. `bad_key`: a chave não é `^[a-z][a-z0-9_]{0,47}$`.
2. `forbidden_key`, pelas palavras (a chave partida no `_`): `ip, host, hostname, port, slave, vpn, password, senha,
   token, secret, cpf, cnpj, email, phone, telefone, user, usuario, name, nome, note, notes, obs, description,
   descricao, author, autor, assignee, responsavel, tecnico, owner, operator, address, endereco, lat, lon, latitude,
   longitude`. (`by` não está na lista: `paired_by_number` passa.)
3. `forbidden_key`, a guarda comercial: a chave termina em `_kwh` ou `_mwh`, ou começa com `energy_`, `loss_`,
   `availability_`, `revenue_`, `tariff_`.
4. `bad_value`: o valor não é texto (até 120 caracteres), número finito (módulo abaixo de 2^53), booleano ou nulo; ou
   a terminação da chave não bate com o valor: `*_at` é nulo ou ISO 8601 com fuso; `*_date` é nulo ou `AAAA-MM-DD`;
   `*_count` é nulo ou inteiro ≥ 0 (o booleano não é inteiro).
5. `personal_data` num texto:
   - e-mail: `[^\s@]+@[^\s@]+\.[a-z]{2,}`
   - CPF formatado: `\d{3}\.\d{3}\.\d{3}-\d{2}`; CNPJ formatado: `\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}`
   - telefone, só com o +55 ou o DDD entre parênteses: `(\+55\s?\(?\d{2}\)?|\(\d{2}\))\s?9?\d{4}-?\d{4}`
   - `http://` ou `https://` (endereço vai em `links`)
6. `network_data` num texto: IPv4 com ponto (cada parte de 0 a 255). Não vale para a chave que termina em `_version`
   ou `_firmware` (o firmware `1.2.3.4` passa).

A sequência de dígitos sem formato passa (número de série). Não há lista de chaves permitidas e o GS não confere os
códigos: **um fato novo não pede deploy do GS**.

O `detalhe` (da recusa) e os `avisos` nunca repetem o valor recusado.

**O risco que fica, dito:** padrão nenhum reconhece o nome de uma pessoa num texto livre. A regra para quem grava é
"fato em texto é código, número de série ou modelo, nunca texto digitado". **Nunca mande nome de pessoa, texto
livre nem número comercial (perda, energia, disponibilidade).**

### Regras dos fatos (para quem escreve as chaves)

1. **Plano.** Um nível só; texto, número, booleano ou nulo. Lista vira uma conta mais o item principal
   (`open_tasks_count`).
2. **A unidade na chave.** `_kwp`, `_kw`, `_w`, `_m`, `_c`, `_pct`, `_min`, `_count`. Instante termina em `_at` (UTC),
   data em `_date`.
3. **Chave em inglês, snake_case; valor em código.** Estado é código curto em minúsculas (`zero_active_power`), nunca
   frase. Quem traduz é quem lê.
4. **Nulo não é ausente.** Chave presente com `null` = "acompanho este fato e a resposta é desconhecida ou não se
   aplica agora". Chave ausente = "não publico este fato para este dispositivo". Quem lê nunca trata ausente como
   falso.
5. **O fato mais velho que a ficha diz a idade dele** numa chave irmã `_at` ou `_date`.
6. **Só soma.** Fato novo é chave nova; uma chave nunca muda de sentido nem de unidade.
7. **Um dono por fato.** Dois sistemas podem publicar a mesma coisa, cada um na ficha dele. O GS não junta: a diferença
   entre as duas é o sinal.

## 2. Gravar (`PUT /api/v1/interno/maquina/usinas/{gs}/fichas`)

```
PUT /api/v1/interno/maquina/usinas/6/fichas
X-Sistema: meuwatt
X-Chave-Interna: ****
Content-Length: 1012

{"fichas": [
  {"v":1,"ref":"inv:412","gd":"GD-000231","generated_at":"2026-11-30T14:20:00Z",
   "facts":{"unit_serial":"HV2250123456","reading_ok":true,"down":true,
            "down_since_at":"2026-11-30T09:12:00Z","down_cause":"zero_active_power","breakdown_id":136412},
   "links":[{"rel":"device","title":"INV-03 no MeuWatt","url":"https://app.meuwatt.com.br/ufv-ibitinga/inversores/412"}]},
  {"v":1,"ref":"str:412:5","generated_at":"2026-11-30T14:20:00Z",
   "facts":{"verdict":"zero","no_current_since_date":"2026-11-28","no_current_since_before_window":false,"muted":false}},
  {"v":1,"ref":"usina","generated_at":"2026-11-30T14:20:00Z",
   "facts":{"collector_online":true,"collector_seen_at":null}},
  {"v":1,"ref":"inv:999","generated_at":"2026-11-30T14:20:00Z","facts":{"down":false}},
  {"v":1,"ref":"rele:7","generated_at":"2026-11-30T14:20:00Z",
   "facts":{"trip_active":false,"open_loss_kwh":12.5}}
], "evento": false}
```

```
200
{"resultados": [
  {"ref":"inv:412","gd":231,"status":"aceita","rev":9118},
  {"ref":"str:412:5","gd":388,"status":"igual"},
  {"ref":"usina","gd":null,"status":"aceita","rev":9119},
  {"ref":"inv:999","gd":null,"status":"recusada","motivo":"unknown_device",
   "detalhe":"A referência inv:999 não é de dispositivo desta usina."},
  {"ref":"rele:7","gd":52,"status":"aceita","rev":9120,
   "avisos":[{"chave":"open_loss_kwh","motivo":"forbidden_key"}]}
 ],
 "aceitas":3,"iguais":1,"removidas":0,"recusadas":1,"versoes":[1]}
```

- `fichas`: obrigatório, lista de objetos, até 500 (`FICHAS_TETO_LOTE`). `evento`: opcional, booleano (o caminho
  rápido, abaixo). Nenhum outro campo. O corpo tem até 3 000 000 bytes (`FICHAS_TETO_CORPO`) e o `Content-Length` é
  obrigatório (não mande o corpo em pedaços).
- Um resultado por ficha, na ordem em que veio: `aceita` (mudou; ganha `rev`), `igual` (o mesmo conteúdo: só anota
  que chegou), `removida` (a ficha viva virou marca de remoção; ganha `rev`) ou `recusada` (`motivo` e `detalhe`). A
  remoção do que o GS não guarda, ou do que já estava removido, é `igual`. O `gd` é o número do dispositivo quando a
  referência foi achada, senão nulo. `avisos` só vem quando há chave caída.
- **A referência que não veio fica como está.** Nada nesta rota quer dizer "ausente".
- **O pedido responde 200 mesmo com todas as fichas recusadas.** Os outros códigos são do pedido inteiro (em
  `CONTRATO_SISTEMAS.md`).
- **O `rev`:** cada mudança tira um número de um contador único do GS, na ordem do lote. Tem buracos; só cresce.
- **A ficha do meuPlano fica presa ao nó**, não ao dispositivo. O nó tem de estar ligado a um dispositivo DESTA usina
  na hora de gravar (senão `unknown_device`).
- **Gravar ficha nunca mexe no índice:** nem no dispositivo (`atualizado_em` incluído), nem na usina.

### O que quem grava tem de fazer

- Guardar um resumo por ficha sobre `(gd, facts, links)` e mandar **só as que mudaram**. O `gd` no resumo faz a ficha
  ser reenviada assim que o sistema souber que o dispositivo dela mudou.
- Um `PUT` por usina ligada a cada volta da rotina, **mesmo com `"fichas": []`**: é a batida que diz "a rotina está
  viva" (`ultima_volta_em`). Sem ela a ficha é mostrada como velha. Não mande a batida da usina cuja leitura falhou.
  (O sistema cuja ficha nunca vence pelo tempo, como o TermoVision, só manda quando tem o que mandar.)
- Uma vez a cada 24 h, reenviar tudo, em lotes de até 500. E esquecer todos os resumos quando o processo sobe.
- Contar a ficha como enviada no `aceita` e no `igual`. Anotar `avisos` e `recusada` uma vez por conteúdo; não
  reenviar o mesmo conteúdo antes da volta diária. No `older_than_stored`, esquecer o resumo (a próxima passada monta
  de novo).
- Qualquer resposta que não seja 200, estouro de tempo ou exceção: anotar e seguir. **O passo das fichas roda depois,
  e isolado, da sincronização que já existe, e nunca a derruba.**
- Deixou de acompanhar um dispositivo presente: `removed: true` uma vez. A referência que o sistema não tem mais
  simplesmente não vem.

## 3. O caminho rápido (o serviço em andamento do meuPlano)

A mesma rota de gravar, lote pequeno, com `"evento": true`. O que há de novo é a prova de que o caminho rápido está
vivo: o **pulso**.

```
PUT /api/v1/interno/maquina/usinas/6/fichas
X-Sistema: meuplano

{"evento": true, "fichas": [
  {"v":1,"ref":"node:88213","generated_at":"2026-11-30T14:31:06Z",
   "facts":{"work_in_progress":true,"work_in_progress_since_at":"2026-11-30T14:31:05Z","work_here":true,
            "work_tasks_count":1,"work_clock_running":true,"work_last_activity_at":"2026-11-30T14:31:05Z"}}
]}

200
{"resultados":[{"ref":"node:88213","gd":231,"status":"aceita","rev":9121}],
 "aceitas":1,"iguais":0,"removidas":0,"recusadas":0,"versoes":[1]}
```

```
PUT /api/v1/interno/maquina/fichas/pulso
X-Sistema: meuplano
X-Chave-Interna: ****

{"usinas": [6, 4]}

200
{"usinas": [6], "ignoradas": [4], "lido_em": "2026-11-30T14:32:00Z"}
```

- O pulso marca `ultimo_evento_em` em cada usina do pedido ligada a quem chama. A que não é dele volta em
  `ignoradas`, sem erro. Até 2000 números.
- O `PUT` de fichas com `"evento": true` também marca `ultimo_evento_em` daquela usina, e **nunca** a
  `ultima_volta_em`: a rotina de hora em hora parada continua aparecendo como parada.
- **Só entra no pulso a usina sem ficha devendo:** um 200 com uma ficha recusada deixa a usina de fora daquele pulso.
- A bomba do meuPlano roda a cada 60 s (e na hora em que uma tarefa muda de estado): relê da tabela o serviço em
  andamento de toda a frota, manda as fichas das usinas em que algo mudou, e pulsa. De 10 em 10 min reenvia tudo o
  que está em andamento (e a ficha da usina).
- **Quem lê trata o pulso com mais de 180 s (`vence_evento_s`) como "não sei"**, nunca como "sem serviço".

| Trecho | Alvo |
|---|---|
| commit no meuPlano → `PUT` enviado | 2 s (e de novo aos 5 s) |
| meuWatt consulta `/fichas/revisoes` | a cada 30 s |
| ponta a ponta, normal | p95 35 s |
| primeiro envio perdido | 60 s da bomba + 30 s da consulta: cerca de 95 s |
| bomba parada, ou meuPlano fora | quem lê mostra "não sei" 180 s depois do último pulso |

## 4. Ler pela porta da máquina

### O cursor da frota: `GET /api/v1/interno/maquina/fichas/revisoes`

```
GET /api/v1/interno/maquina/fichas/revisoes
X-Sistema: meuwatt
If-None-Match: W/"a41c09e2"

200
ETag: W/"7be2d1f0"
{"usinas": [
  {"gs": 6, "codigo": "GS-0006", "rev": 9121, "indice_em": "2026-11-30T11:40:02.118304Z",
   "voltas": {"meuplano": {"ultima_volta_em": "2026-11-30T14:00:10.220000Z", "vence_s": 10800,
                           "ultimo_evento_em": "2026-11-30T14:32:00.031000Z", "vence_evento_s": 180}}},
  {"gs": 4, "codigo": "GS-0004", "rev": 0, "indice_em": null, "voltas": {}}
 ],
 "lido_em": "2026-11-30T14:32:20Z"}
```

- `usinas`: todas as ligadas a quem chama.
- `rev`: o maior `rev` das fichas daquela usina que NÃO são de quem chama (a removida conta); 0 sem nenhuma.
- `indice_em`: quando o índice de dispositivos da usina mudou por último (o maior `atualizado_em` dos dispositivos):
  dispositivo novo, ausente, de volta, nó ligado, trocado ou solto. **Nulo** na usina sem dispositivo: é um valor
  (compare por diferente), não um defeito.
- `voltas`: a volta dos OUTROS sistemas naquela usina. A linha aparece no primeiro `PUT` ou no primeiro pulso do
  sistema (é o sinal "o meuPlano informa esta usina"). `ultimo_evento_em` e `vence_evento_s` só vêm de quem tem
  caminho rápido (hoje, o meuPlano). `vence_s` nulo = nunca vence (TermoVision). **Só de sistema a que a usina está
  ligada agora:** desligada a usina de um sistema, a volta dele some daqui (o sinal passa a ser "não acompanha esta
  usina", e não "parou de bater") e volta quando a usina é ligada de novo.
- **O GS não diz "vencida".** Quem lê faz a conta: `(lido_em - instante)` mais o tempo passado, no relógio dele, desde
  que recebeu a resposta. Assim a diferença de relógio entre o GS e quem lê não entra.
- `ETag` fraco. Com `If-None-Match` igual: **304**, sem corpo. Muda quando uma ficha muda, uma volta bate, o índice
  anda ou o pulso chega.

### As fichas de uma usina: `GET /api/v1/interno/maquina/usinas/{gs}/fichas`

| Parâmetro | O que é |
|---|---|
| `desde_rev` | Inteiro ≥ 0. Ausente = leitura inteira. |
| `de` | `outros` (o padrão: sem as de quem chama) ou `todas`. |
| `sistema` | Opcional: as de um só (`meuwatt`, `meuplano`, `termovision`). |
| `limite` | Padrão 1000, até 2000. |

```
GET /api/v1/interno/maquina/usinas/6/fichas?desde_rev=9100
X-Sistema: meuwatt

200
{"usina": {"gs": 6, "codigo": "GS-0006"},
 "fichas": [
  {"gd": 388, "codigo": "GD-000388", "tipo": "string", "ativo": true,
   "meuwatt": {"ref": "str:412:5"},
   "sistema": "meuplano", "rev": 9117, "removida": true,
   "recebida_em": "2026-11-30T14:10:02.412000Z", "mudou_em": "2026-11-30T14:10:02.412000Z",
   "ficha": null},
  {"gd": 231, "codigo": "GD-000231", "tipo": "inversor", "ativo": true,
   "meuwatt": {"ref": "inv:412"},
   "sistema": "meuplano", "rev": 9121, "removida": false,
   "recebida_em": "2026-11-30T14:31:07.105000Z", "mudou_em": "2026-11-30T14:31:07.105000Z",
   "ficha": {"v":1,"system":"meuplano","ref":"node:88213","gd":"GD-000231",
             "generated_at":"2026-11-30T14:31:06Z",
             "facts":{"work_in_progress":true,"work_in_progress_since_at":"2026-11-30T14:31:05Z"},
             "links":[]}}
 ],
 "rev_ate": 9121, "mais": false,
 "voltas": {"meuplano": {"ultima_volta_em": "2026-11-30T14:00:10.220000Z", "vence_s": 10800,
                         "ultimo_evento_em": "2026-11-30T14:32:00.031000Z", "vence_evento_s": 180}},
 "lido_em": "2026-11-30T14:32:21Z"}
```

- **Leitura inteira** (sem `desde_rev`): só as fichas vivas. **Leitura parcial** (`desde_rev=N`): o que tem `rev > N`,
  também as removidas (`removida: true`, `ficha: null`). Na ordem do `rev`.
- `rev_ate`: o `rev` da última linha LIDA para a página. Na página vazia é o próprio `desde_rev` (ou 0 na leitura
  inteira): o cursor nunca anda sem ter lido. `mais` verdadeiro: chame de novo com `desde_rev = rev_ate`.
- **A que dispositivo a ficha pertence é resolvido na hora da leitura.** A do meuWatt e a do TermoVision, pelo
  dispositivo em que foram gravadas; a do meuPlano, pelo dispositivo que tem aquele nó AGORA. Trocar dois nós move as
  duas fichas, inteiras, sem regravar nada e sem marca de remoção.
- **O nó solto** (em dispositivo nenhum da usina): a ficha dele fica guardada e não é servida na leitura inteira. Na
  parcial vem `{"gd": null, "codigo": null, "tipo": null, "ativo": null, "meuwatt": null, …, "removida": true,
  "ficha": null}`. Ligado de novo, a ficha volta como foi mandada.
- **A usina desligada do sistema que gravou** (alguém tirou ou trocou o `mw_plant_slug`, o `mp_usina_id` ou o
  `tv_codigo` dela no GS): aquele sistema passa a receber 404 e não tem mais como atualizar nem remover o que deixou.
  As fichas dele naquela usina (as dos dispositivos e a da usina) ficam guardadas e **não são servidas** na leitura
  inteira; na parcial vêm como removidas, no dispositivo delas (`removida: true`, `ficha: null`); e a volta dele sai
  de `voltas`. Ligada de novo ao mesmo sistema, tudo volta como foi mandado, sem gravação nova. O `rev` e o
  `indice_em` NÃO andam com isso: quem lê fica sabendo na leitura inteira periódica (até 900 s).
- Os blocos de identidade: todo leitor recebe `meuwatt: {ref}` (nulo no dispositivo sem referência do meuWatt); o
  meuPlano recebe também `meuplano: {node_id}`. A ficha da usina: `gd: null, codigo: null, tipo: "usina",
  ativo: true`, sem bloco de referência.
- A ficha do dispositivo ausente é servida, com `ativo: false`.
- `voltas`: as dos outros sistemas (com `de=todas`, a de quem chama também).

### O que quem lê tem de fazer

1. Guardar `rev_ate` e `indice_em` por usina.
2. Leitura parcial quando o `rev` das revisões for **maior** que o `rev_ate` guardado (menor, depois de uma limpeza,
   ignora). Quem segue o cursor não usa o filtro `sistema`.
3. Leitura inteira, trocando tudo o que guarda da usina, quando o `indice_em` for diferente do guardado, e a cada
   900 s. A leitura inteira periódica cobre o que é raro: a linha limpa, a ficha que ficou solta e a usina que foi
   desligada de um sistema (ou ligada de novo).
4. Depois de uma leitura inteira o `rev` das revisões pode ficar maior que o `rev_ate` (a linha mais nova da usina é
   uma remoção, uma ficha solta ou a de um sistema de que a usina foi desligada). Faça UMA leitura parcial, receba a linha como `removida: true`, e pronto: não é
   erro e não é para repetir.
5. Casar as fichas com os próprios dispositivos só pelo bloco `meuwatt.ref`.
6. Uma consulta que falhou é "não sei, desde a última que deu certo", nunca "falso".

Para o `work_in_progress` num dispositivo (quem lê é o meuWatt):

- `true` / `false` só quando a ficha do meuPlano traz a chave e o `ultimo_evento_em` é mais novo que `vence_evento_s`;
- `false` quer dizer "o meuPlano não tem serviço iniciado registrado", nunca "liberado" ou "seguro";
- "não sei" quando o pulso está velho ou falta, quando a chave não veio, ou quando a consulta falhou;
- o serviço que não tem nó ligado (transformador, relé, QGBT, tarefa sem equipamento) vem na ficha da USINA do
  meuPlano (`work_in_progress`, `unlinked_work_count`).

A idade do `generated_at` de uma ficha não é defeito (a da string do meuWatt pode ter uma hora): velha é a ficha cujo
sistema não bate a volta.

## 5. Ler pela equipe da O&M (a sessão do oem-gs)

- `GET /api/empresa/usinas/{usina_id}/dispositivos/{gd}/ficha` (o gerente da O&M)
- `GET /api/tecnico/usinas/{usina_id}/dispositivos/{gd}/ficha` (o técnico)

Quem lê: toda conta da empresa de O&M da usina, o técnico também. O cliente (o dono da usina), o bot e a conta da
plataforma, não. Sem a usina no escopo da empresa: 404 "Usina não encontrada nesta empresa"; o `gd` que não é daquela
usina, ou que foi cadastrado no GS e ainda não nasceu no sistema (o pedido não está `criado`; ver
`CONTRATO_SISTEMAS.md`, o dispositivo que nasce no GS; só com `NASCIMENTOS` ligado): 404 "Equipamento não encontrado nesta usina"; desligado
(`FICHAS_LER`): 404 "Não encontrado".

Quem tem ficha de cada equipamento, sem abrir uma por uma: a tela Equipamentos
(`GET /api/empresa/usinas/{id}/dispositivos` e a resposta do `PUT …/dispositivos/nos`) traz em cada equipamento
`fichas`, a lista dos sistemas com ficha viva dele (`["meuwatt", "meuplano"]`; `[]` = nenhum mandou), pela mesma regra
desta resposta. Com `FICHAS_LER` falso a chave `fichas` nem vem (a resposta é a de antes da fase 6, byte a byte) e as
tabelas das fichas não são lidas; com ela ligada e a leitura falhando (a migração não rodou), também não vem.

```
GET /api/empresa/usinas/6/dispositivos/231/ficha
Authorization: Bearer <sessão oem-gs>

200
{"gd": 231, "codigo": "GD-000231", "kind": "inversor", "label": "INV-03",
 "plant": {"gs": 6, "codigo": "GS-0006", "nome": "Ibitinga", "cidade": "Ibitinga", "uf": "SP", "kwp": 5278.0,
           "meuwatt": {"slug": "ufv-ibitinga"}, "meuplano": {"id": 7}, "termovision": {"codigo": "dv96wz32"}},
 "parent": {"gd": 207, "codigo": "GD-000207", "label": "TR-01"},
 "children_count": 16,
 "present": true, "absent_since_at": null,
 "refs": {"meuwatt": {"ref": "inv:412"}, "meuplano": {"node_id": 88213}, "termovision": null},
 "created_at": "2026-11-26T19:02:00Z", "updated_at": "2026-11-27T11:40:00Z",
 "cards": [
   {"system": "meuplano", "received_at": "2026-11-30T14:31:07.105000Z", "changed_at": "2026-11-30T14:31:07.105000Z",
    "stale": false, "last_sync_at": "2026-11-30T14:00:10.220000Z",
    "last_event_at": "2026-11-30T14:32:00.031000Z", "event_stale": false,
    "card": {"v":1,"system":"meuplano","ref":"node:88213","gd":"GD-000231",
             "generated_at":"2026-11-30T14:31:06Z","facts":{"work_in_progress":true},"links":[]}},
   {"system": "meuwatt", "received_at": "2026-11-30T14:20:03.400000Z", "changed_at": "2026-11-30T09:20:04.118000Z",
    "stale": false, "last_sync_at": "2026-11-30T14:30:02.007000Z", "last_event_at": null, "event_stale": null,
    "card": {"v":1,"system":"meuwatt","ref":"inv:412","gd":"GD-000231",
             "generated_at":"2026-11-30T14:20:00Z","facts":{"down":true},"links":[]}}
 ],
 "plant_cards": [
   {"system": "meuwatt", "received_at": "2026-11-30T14:20:03.400000Z", "changed_at": "2026-11-29T22:10:00.530000Z",
    "stale": false, "last_sync_at": "2026-11-30T14:30:02.007000Z", "last_event_at": null, "event_stale": null,
    "card": {"v":1,"system":"meuwatt","ref":"usina","gd":null,
             "generated_at":"2026-11-30T14:20:00Z",
             "facts":{"collector_online":true,"collector_seen_at":null},"links":[]}}
 ],
 "no_card_from": []}
```

- A identidade é do GS, lida na hora: `gd`, `kind` (o tipo), `label` (o nome), `parent` (o dispositivo acima),
  `children_count` (só os filhos presentes e já nascidos), `present` e `absent_since_at` (presente no cadastro, não "comunicando"),
  `refs` (a mesma posição em cada sistema), `created_at`, `updated_at`.
- `plant`: o número, o nome, a cidade, a UF, o kWp e a mesma usina em cada sistema. **Sem dono, endereço nem
  coordenada.**
- `cards`: as fichas vivas daquele dispositivo, na ordem do nome do sistema (a do meuPlano, pelo nó que o dispositivo
  tem). `plant_cards`: as fichas da usina. Nas duas, só as dos sistemas a que a usina está ligada agora.
- `stale`: a rotina daquele sistema não bateu a volta no prazo (`meuwatt` 1800 s, `meuplano` 10800 s; o TermoVision
  nunca vence), ou nunca bateu. `event_stale`: o pulso do caminho rápido tem mais de 180 s, ou nunca veio; nulo para
  quem não tem caminho rápido. Os dois pelo relógio do GS na hora da leitura.
- `no_card_from`: os sistemas de `FICHAS_SISTEMAS` sem ficha viva para o dispositivo.
- As chaves são em inglês porque são as da ficha; as da porta da máquina seguem em português, como o resto dela.
- Não entra no Registro de acessos (é leitura de tela, como a de Equipamentos).

## 6. O que acontece com a ficha

- **Só a última.** Uma linha por usina, sistema e referência, regravada no lugar. Não há histórico: ele mora no
  sistema de origem.
- **Dispositivo ausente:** a ficha fica, servida como ausente. O índice anda (`indice_em`) e quem lê faz a leitura
  inteira.
- **Nó trocado ou solto:** nenhum código roda nas fichas (acima).
- **Usina desligada de um sistema, ou apontada para outra:** nenhum código roda nas fichas; as daquele sistema e a
  volta dele deixam de ser servidas na leitura e voltam quando a usina é ligada de novo (acima). A limpeza não as
  apaga por isso.
- **A limpeza** (de vez em quando, depois de uma gravação): a marca de remoção com mais de 30 dias; a ficha do
  dispositivo ausente há mais de 180 dias; a ficha do meuPlano de nó solto que não chega há mais de 30 dias. Apagar
  não é avisado: a leitura inteira periódica absorve.
- **Usina ou dispositivo apagado:** as fichas vão junto.

## 7. As versões e as listas de códigos

A versão da rota é o `/api/v1`. A da ficha é o `v`: o GS aceita `1` e repete `versoes` em toda resposta de gravação.
Chave nova não é versão nova; o `v` só muda se o envelope ou as regras da seção 1 mudarem.

Cada sistema é dono das listas dele; o GS as guarda sem olhar. A única lista que o GS confere é `links[].rel`.

| Chave | Valores | De quem |
|---|---|---|
| `down_cause` | `zero_active_power`, `never_woke_up`, `communication_failure` | meuWatt |
| `relay_role` | `protection`, `thermal` | meuWatt |
| `verdict` | `ok`, `zero`, `intermittent`, `weak`, `no_data` | meuWatt |
| `data_status` | `ok`, `offline`, `zero_pinned` | meuWatt |
| `corrective_status` | `prevista`, `planejada`, `programada`, `em_andamento`, `realizada`, `aprovada`, `cancelada` | meuPlano |
| `declared_status` | `ativo`, `falha`, `manutencao`, `estoque`, `desativado` | meuPlano |
| `wiring` | `conventional`, `leapfrog` | TermoVision |
| `links[].rel` | `device`, `task`, `map`, `report` | o GS confere |

## 8. As chaves de cada sistema

O GS não tem lista de chaves: este registro é o combinado entre os sistemas, para quem lê saber o que esperar. O dono
de cada seção a mantém.

### meuWatt (na rotina de 10 min, `X-Sistema: meuwatt`)

| Fato | Chaves | Em quê |
|---|---|---|
| O aparelho na posição | `unit_serial`, `unit_model`, `unit_since_at`, `serial_mismatch` | inv |
| O tamanho | `capacity_kwp`, `nominal_ac_kw`, `module_count`, `module_model`, `module_wp` | inv, str, trafo |
| A leitura | `reading_ok` (verdadeiro / falso / nulo), `reading_since_at` (nulo enquanto está lendo) | inv, rele, est, gw |
| A parada | `down`, `down_since_at`, `down_cause`, `breakdown_id` (a chave estável do episódio) | inv |
| A conta dos filhos | `inverters_count`, `inverters_down_count`, `inverters_silent_count` (trafo); `strings_count`, `strings_no_current_count` (inv) | trafo, inv |
| A string no dia | `verdict`, `no_current_since_date`, `no_current_since_before_window` | str |
| Conhecido e silenciado | `muted`, `muted_until_at` (só na string) | inv, str |
| O papel do relé | `relay_role` | rele |
| O último desarme | `last_trip_at`, `last_trip_code`, `trip_active`, `trip_acknowledged`, `trip_cleared_at` | rele, trafo |
| A estação | `data_status`, `failure_since_at` | est |
| Não medido pelo meuWatt | `external_metering` | inv |
| A usina (`ref: "usina"`) | `collector_online`, `collector_seen_at` (nulo enquanto está no ar), `plant_down`, `plant_down_since_at` | usina |

O desarme: o último é procurado nos últimos 30 dias (a bobina de alarme do relé térmico conta); `trip_active` só olha
os últimos 7 dias, então um desarme mais velho sem liberação lê `false`. O `generated_at` pode ser mais velho que a
passada (o menor entre o carimbo da passada, o da foto da usina e o do veredito das strings).

Não viajam: a versão do coletor, a nota de quem silenciou, o nome de quem reconheceu o desarme, energia, perda,
disponibilidade, o medidor da fronteira, IP, porta e escravo.

### meuPlano (de hora em hora, e o caminho rápido; `X-Sistema: meuplano`)

| Fato | Chaves | Em quê |
|---|---|---|
| O aparelho cadastrado | `unit_serial`, `unit_manufacturer`, `unit_model`, `unit_year`, `register_incomplete` | nó |
| A garantia | `warranty_until_date`, `in_warranty` | nó (inversor) |
| O estado declarado | `declared_status` | nó |
| A corretiva aberta | `open_correctives_count`, `corrective_status`, `corrective_opened_at`, `corrective_deadline_date`, `out_of_service`, `opened_from_meuwatt` | nó |
| O serviço | `next_work_date`, **`work_in_progress`** (sempre presente, booleano), `work_in_progress_since_at`, `work_here`, `work_above`, `work_below`, `work_tasks_count`, `work_clock_running`, `work_last_activity_at`, `work_order_running` | nó |
| A última manutenção | `last_maintenance_date`, `last_maintenance_kind` | nó |
| O nome em campo | `node_code` | nó |
| A usina (`ref: "usina"`) | `work_in_progress` (sempre presente), `work_in_progress_since_at`, `unlinked_work_count`, `work_unplaced_count`, `work_orders_running_count` | usina |

O que conta como serviço em andamento: qualquer tarefa iniciada no equipamento, de qualquer origem ou tipo, sem teto de
idade; e a tarefa programada cuja OS está com o relógio rodando (equipe em campo). `work_last_activity_at` e
`work_clock_running` deixam a tela distinguir o velho do vivo. A ficha é da POSIÇÃO: conta o aparelho instalado nela
agora.

Não viajam: o nome de quem executa, as conclusões e observações (texto), fotos, valores, fornecedor, nota fiscal.

### TermoVision (proposta; ainda não grava)

`last_flight_date`, `flights_count`, `cable_pos_m`, `cable_neg_m`, `cable_total_m`, `cable_run_at`, `route_failed`,
`paired_by_number`, `modules_counted_count`, `modules_typed_count`, `modules_effective_count`, `inverter_ref`,
`input_number`, `wiring`. Entra acrescentando `termovision` a `FICHAS_SISTEMAS`; a chave dele já existe. As
referências são as da grafia padrão (a mesma do meuWatt).

### Duas notas para quem grava

- **O texto com mais de 120 caracteres cai** (`bad_value`): o meuPlano corta o `node_path`, ou não o manda (na v1,
  não manda).
- **Chave futura não pode começar com `availability_` nem `loss_`, nem terminar em `_kwh` ou `_mwh`.** Duas chaves
  "para depois" da proposta precisam de outro nome quando entrarem: `availability_24h_pct` (a câmera do meuGuarda) e
  `loss_pct` (a perda de pacotes da rede). `capacity_kwp` e `nominal_ac_kw` passam.

## 9. Os vetores de conferência (`contrato_fichas_vetores.json`)

Uma lista de `{"nome", "sistema", "ficha", "espera"}`: ao menos uma ficha aceita e uma recusada para cada regra da
seção 1. `espera` é `{"motivo": "..."}` (a ficha é recusada com aquele motivo) ou `{"status": "ok", "avisos": [...],
"fatos": {...}}` (a ficha passa; `avisos` são as chaves caídas, na ordem; `fatos`, quando vem, é o que sobra). Os
vetores são conferidos com o relógio do GS em `2026-11-30T15:00:00Z`.

O GS os roda em `tests/test_fichas_regras.py`. **Cada sistema que grava copia o arquivo para a suíte dele e passa por
ele toda chave que emite**: é a forma de saber, antes do deploy, que uma chave nova não vai cair. As recusas que
dependem do que o GS guarda (`unknown_device`, `duplicate_ref`, `older_than_stored`, o `gd` de outro dispositivo) não
estão nos vetores.

## 10. Ligar e desligar

O servidor do GS sobe mesmo quando a migração falha, por isso a ordem:

1. Deploy. Conferir que o log não tem "MIGRACAO FALHOU" e que `alembic current` mostra `7f1c93ab52de`.
2. `FICHAS_GRAVAR=true`. Mandar um lote vazio à mão, **pelo endereço público** (prova também que o proxy entrega o
   `Content-Length`): 200 quer dizer que as tabelas existem; 503 "(migração)" ou 500, parar.
3. Ligar quem grava; conferir as linhas.
4. `FICHAS_LER=true`; ligar quem lê.

Desligar, sem deploy: `FICHAS_LER=false` e `FICHAS_GRAVAR=false`. As rotas ficam inertes; quem grava anota o 503 e
segue; quem lê cai em "não sei". `alembic downgrade` apaga as três tabelas e não perde nada: toda ficha é uma cópia
que o sistema de origem monta de novo (em até 24 h, ou na hora se ele reiniciar).
