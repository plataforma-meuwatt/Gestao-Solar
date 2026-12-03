# Cadastro único de equipamentos no GS: plano (03/12/2026)

> O Renan, 03/12/2026: "Assim como a gente fez um login único, através da Gestão Solar, eu quero que equipamentos
> chaves tenham um cadastro único. E cada sistema depois gerencia esse equipamento e acrescenta características que são
> específicas daquela plataforma." … "O que é comum? Praticamente tudo que tem acesso e tudo que tem parâmetro." …
> "Tudo que está rodando hoje em produção [vai] para a Gestão Solar, e tudo que for cadastrado daí para frente vai sair
> certo." … "Não sei se o Gabriel já fez, está fazendo, mas eu quero planejar. Deixa salvo para ele ver depois."

**Resposta curta à dúvida do Renan:** o cadastro único não existe e nada sobre ele está em andamento. Conferido em 03/12:
nenhum branch nem PR aberto sobre isso no GS, no meuPlano, no mw-api, no helper ou no meuGuarda.

O que existe é uma base e uma ponte:
- **A base, do Gabriel** (26/11 a 01/12, tudo na main): o número GD por posição (`gs_device_links`), os nascimentos e
  as fichas.
- **A ponte, no helper:** as Ligações (2.57.0 em 02/12, 2.58.x até 03/12). É um cadastro de gateways e do quadro de
  fios dentro do helper, preenchido copiando do meuPlano à mão (a 2.58.4 cadastrou Pirapozinho assim). O CLAUDE.md
  do helper diz que esse cadastro (`ligacoes`) e as `SEMENTES` são ponte até o cadastro do GS.

**O plano não muda o que o GD significa.** Ele acrescenta o que falta: o aparelho físico, o catálogo, os acessos e os
parâmetros. Este documento serve para decidir e executar em fases. Nada dele foi implementado.

O rumo já estava dado. O Renan, em 02/12/2026: "No futuro, todo cadastro de equipamento será vinculado ao GS." Até lá,
nenhum produto cria schema novo de equipamento sem falar com ele.

As palavras técnicas (GD, EQ, proxy, DPAPI, Fernet) estão explicadas no fim, em §10.

---

## 1. O pedido, em regras

1. **Um cadastro no GS** para todo equipamento **comum**, isto é, que tem acesso ou parâmetro. Ali ficam marca,
   modelo, acessos e parâmetros, uma vez só.
   - **Acesso** é login ou senha de um equipamento eletrônico ou de rede: página web, SSH, aplicativo do fabricante,
     comunidade SNMP.
   - O código do cadeado de um portão não conta: é acesso físico e fica no meuPlano.
   - **Parâmetro** é configuração de comunicação: RS-485, IP, porta, DNS, endereço Modbus, protocolo.
2. **Cada sistema acrescenta só o que é dele:**
   - meuWatt: a leitura e o coletor;
   - meuPlano: a gestão do ativo (OS, plano, estoque, garantia);
   - helper: o driver e o comissionamento;
   - meuGuarda: o vídeo e a detecção.
3. **Qualquer sistema cadastra**, com a caixa de marcar "comum".
   - No helper ela nem aparece: lá quase tudo é comum (o Renan: "acho que nem precisa").
   - **Antes de cadastrar, procura o que já existe**: o meuPlano ao montar a árvore, o helper ao comissionar.
4. **O que não é comum:**
   - o passivo: o transformador é só transformador; o que se lê dele (o relé, o sensor, o gateway) é comum;
   - o que só o meuPlano usa, como o portão (o exemplo do Renan).
5. **ID único por equipamento**, ligado a usina e proprietária, que **se desvincula e muda de lugar**.
6. **Uma tela no GS**: lista com filtros, tipos e categorias, clonar, e o detalhe de cada equipamento.
7. **Migrar tudo o que roda hoje**; o que vier depois já nasce no modelo novo.

---

## 2. Hoje (levantamento de 03/12/2026)

### 2.1 Números de produção

Contados em 03/12/2026, só leitura. Fontes:
- **meuPlano:** o banco da KingHost.
- **meuWatt:** a API, com o token do Renan, rota `commissioning/devices` de cada usina. Os gateways e as strings vêm do
  que o próprio meuWatt manda ao índice do GS.
- **GS:** o banco do GS.
- **helper:** o `drafts.db` de produção, na VM do Gabriel (srvmwhelpoer).
- **meuGuarda:** os documentos (o inventário de 11/11 e o CLAUDE.md de 15/11). Não consultei o banco.

"Não medido" é o que não deu para contar sem ler segredo.

| | meuPlano | meuWatt | meuGuarda | helper (produção) | GS (índice) |
|---|---|---|---|---|---|
| Usinas com cadastro | 22 | 6 | 5 com câmeras | 6 em cache | 6 |
| Gateways | 42 nós (39 com unidade) | 26 na tabela `gateways` + 18 projeções do ABS em `relays` | — | os do meuWatt e os das Ligações (o Novus de Ibitinga só existe no helper) | 26 |
| Relés (proteção e temperatura) | 31 de proteção + 16 de temperatura | 36, os dois juntos | — | — | 36 |
| Inversores | 82 | 66 vagas | — | — | 66 |
| Medidores | 15 `medidor_energia` | 12 SSU + 3 multimedidores | — | — | 12 SSU |
| Estações | não aparece entre os tipos | 2 | — | — | 2 |
| Dataloggers / SmartLogger | 22 | não é entidade (é o par ip:porta do trafo) | — | 6 SmartLogger com senha | — |
| Caixas de string | — | 12 | — | — | — |
| Nobreak | 31 | 1 | — | — | — |
| Roteadores / switches | 28 / 43 | — | — | — | — |
| Câmeras / NVR / central | 120 câmeras (nós) | — | 97 câmeras no ar (15/11), 5 NVRs, 1 central (Pereiras) | — | — |
| Trackers | 64 nós | 1 gateway de tracker | — | 2 configurações | — |
| Strings (passivo, só árvore) | 1.533 | 1.211 entradas de inversor | — | — | 1.211 |
| Acessos guardados | 17 entradas em 15 equipamentos (9 de roteador, 4 de inversor, 3 de portão, 1 de fábrica), 14 senhas; a tabela antiga `equipment_credentials`: 0 | `plant_logger_credentials`: não medido (a rota devolve as senhas decifradas) | 24 senhas | 6 (SmartLogger) | 0 (proibido) |
| Catálogo | 54 marcas, 11 famílias, 96 modelos, 73 tipos | `src/equipment/registry.py` (no código) | tabela `modelos` | 17 drivers | — |

O que esses números dizem:
- **O meuPlano tem a melhor ESTRUTURA de acessos e parâmetros, mas poucos DADOS:** 17 acessos em 15 equipamentos. A
  maior parte das senhas está fora dele:
  - no meuGuarda (24);
  - no helper (6);
  - no meuWatt (por usina, não por aparelho);
  - no Vaultwarden, fora dos sistemas.
- **O meuWatt tem os parâmetros de comunicação que valem**, porque são os que o coletor lê agora, nas 6 usinas
  monitoradas.
- **O índice do GS cobre 6 usinas; o meuPlano tem 22.** Importar só pelo meuWatt deixaria 16 usinas de fora. É a mesma
  lição do inventário de usinas, em que 11 de 17 ficavam invisíveis.
- **Interruptores no GS em produção:**
  - `NASCIMENTOS`, `FICHAS_GRAVAR` e `FICHAS_LER` estão ligados (`ENV` do `bff/Dockerfile`);
  - `FICHAS_SISTEMAS` não tem variável, então vale o padrão (`meuwatt,meuplano`);
  - os laços do meuWatt para o GS (índice, nascimentos, fichas) estão rodando: o log da API do GS mostra as chamadas.

### 2.2 O caso do gateway ABS: o mesmo aparelho em até 17 lugares

Um gateway ABS de uma usina hoje aparece:

**No helper, em até 11 lugares, com ids diferentes:**
- a linha de `relays` (modelo `abs-eth-io`);
- o inferido `ip:porta`;
- `config.gateways` (ex.: `pira-244`);
- os dados fixos no código (`SLUG_ENRICHMENT`, `KnownTarget`, `KNOWN_BIT_MAPS`);
- `abs_boxes`, pelo IP da caixa, que é diferente do IP do proxy;
- `ligacoes` (`hg:`);
- `local_devices`;
- o rascunho (`breaker_io`);
- o `gateways.json` do proxy;
- `tracker_conf`;
- o SmartLogger derivado.

**No meuWatt, em 4 lugares:**
- a tabela `gateways`: é o `gw:<id>` que vai ao GS. O Gabriel decidiu isso em 27/11 (`src/gs_device_link.py`);
- a projeção em `relays`: é o id que o controle, o io-config, as leituras e o mapa usam;
- a configuração de campo (`plant_commissioning_configs`);
- o `gateways.json` do proxy.

**No meuPlano**, como o nó `gateway`, com as portas RS-485 (`equipment_rs485_ports`).

**No GS**, como o GD da posição.

É exatamente o que o Renan descreveu: "não faz sentido ter isso guardado em todos os lugares e ficar sincronizando".

### 2.3 Por sistema

**meuPlano** (`backend/app/models/meuacesso.py`, rotas em `/api/v1/meuacesso`)
- **Três coisas separadas:**
  - a **posição** (`nodes`: árvore por `parent_id`, `type_code`, `code`);
  - a **unidade física** (`equipments`: modelo, série, situação INSTALLED/STOCK/REPAIR/WARRANTY/SCRAPPED, dono
    `owner_id` e mantenedor `keeper_owner_id`);
  - o **histórico** (`equipment_installations`, uma unidade ativa por nó, garantido no banco).
- **Catálogo:** `marcas` → `model_families` → `equipment_models`, com escopo global, de empresa ou de usinas
  (`marcas.owner_id`, `equipment_model_usinas`). Os tipos ficam em `node_types`, com categoria e `FIELD_SCHEMAS`.
  A tela de modelos tem "Clonar modelo".
- **Acessos** (`access_entries`/`access_fields`):
  - chave-valor, com o segredo no Supabase Vault (a coluna guarda o UUID);
  - níveis L1–L5; revelar exige permissão e fica registrado (`access_reveal_log`);
  - o acesso de fábrica fica no modelo e é herdado;
  - o código do cadeado também é um Acesso, do nó `portao` (categoria Civil).
- **Cofre da empresa:** separado dos acessos, em `password_entries`.
- **A tabela antiga de senhas** (`equipment_credentials`) está vazia, mas as rotas dela (listar, criar, apagar,
  revelar) e as funções do site que as chamam ainda existem.
- **O app de campo** guarda a lista de acessos da usina, mascarada, para usar sem internet (`mobile/src/lib/sync.ts`).
- **Parâmetros** (`param_entries`/`param_fields`):
  - versionados (quem, quando, o que substituiu);
  - IP e DNS na categoria "Rede";
  - RS-485 como barramento: `equipment_rs485_ports` no mestre e o slave id na ligação (`network_links`).
- **Ligações de rede entre nós** (`network_links`): fibra 29, ethernet 155, PLC 20, RS-485 94.
- **Bug de troca:** `POST /nodes/{id}/equipment/swap` leva parâmetros e (com `clone_credentials`) acessos. Deixa presos
  na unidade velha: RS-485, I/O, portas ETH, `gateway_id` e o vínculo do meuWatt (`meuwatt_vinculos`, que aponta para a
  UNIDADE).
- **Ligações com os outros sistemas:**
  - GS: `nodes.gs_device_id`, só em inversores e strings (1.228 nós);
  - meuGuarda: `meuguarda_vinculos` (câmera ↔ nó; hoje 0 linhas);
  - meuWatt: `meuwatt_vinculos` (98, chave do aparelho ↔ unidade), que só anda do meuWatt para o meuPlano. O
    `services/meuacesso/meuwatt_ips.py` traz IP e DNS do meuWatt e já sabe separar o IP do proxy do ABS do IP do
    próprio aparelho.

**meuWatt** (`mw-api`; as tabelas-base são do esquema do mw-core, do Gabriel)
- **Cada tipo tem a sua tabela com o endereço:**
  - `inverter_slots`: ip e slave; a porta vem de `transformers.port_logger`;
  - `relays`;
  - `gateways`, o modelo de parâmetros mais completo: `physical_ip`, `redirected_ip`, `exposed_port`, `dial_in_port`,
    `baud_rate`, `data_format`, `modbus_mode`, `timeout_ms` (e `user_login`, que é acesso);
  - `weather_stations`, `ssu_readers`, `combiner_boxes`, `energy_meters`, `ups_devices`, `tracker_gateways`.
- **A configuração do coletor vem de `GET /config/plants/{slug}`** (`src/plant_config/service.py`). O coletor também
  chama outras rotas, como a fila de comandos e a de versão. Essa rota só abre com o token do coletor (`X-Api-Token`).
- **Dentro do meuWatt, o relé é identificado pelo endereço, de propósito.** A ingestão casa cada relé por
  (usina, IP, porta, escravo), porque vários relés ficam atrás do mesmo proxy; o nome é só rótulo e reserva
  (`src/ingestion/schemas.py`).
- **Troca de unidade só existe para inversor:** `inverter_assignments`, as `serial_mismatches` do coletor e
  `swap_inverter`.
- **Senhas:**
  - `plant_logger_credentials` é por USINA (chave-valor), não por aparelho. Guarda logins de SSH, páginas web e PDU,
    e também o login de portal (iSolarCloud);
  - a comunidade SNMP dos nobreaks fica em texto e vai ao coletor na configuração dele (`config_ups_loggers`).
- **O que o helper usa:** lê `GET /plants/{slug}/commissioning/devices` e grava a configuração de campo
  (`PUT /plants/{slug}/commissioning/config`, um JSON por usina com versão e lista de autorização).
- **O que vai para o GS:**
  - `gs_device_ids` (ref → GD);
  - os laços do índice, dos nascimentos (só `medidor_ssu` e `string`) e das fichas.
- **A sessão aberta pelo GS guarda o `sessao_gs`** da pessoa e o renova a cada 10 min (`src/auth/sessions.py`).

**helper** (`mw-modbus-helper`)
- **A identidade de tudo é o endereço (ip, porta, slave).** Os ids do meuWatt são descartados quando a lista é achatada.
- **Como entra:**
  - troca o passe do GS por uma sessão do meuWatt (`POST /auth/gestao-solar`, `core/api_registry.login_gs`);
  - não guarda sessão do GS e não é um dos sistemas da porta do GS;
  - o helper hospedado fala com o meuWatt, nas automações, com o PAT do usuário de serviço.
- **O cadastro do comissionamento nunca sobe.** `POST /api/localdev/add` grava só em `local_devices`; o envio ("fase 2")
  nunca foi feito, e em produção a tabela está vazia.
- **As Ligações** (2.57–2.58): o cadastro de gateways, as fichas por equipamento e o quadro de fios, copiados do
  meuPlano à mão. Regras do Renan ali:
  - "GATEWAY é o tipo: novus, abs, tudo é GATEWAY";
  - "relé é EQUIPAMENTO";
  - "TODO parâmetro pode ter mais de uma fonte; divergiu, dá erro".
- **Catálogo:** 17 drivers (`devices/*.py`). Só 6 leem a série do próprio aparelho (`electronic_id`); o gateway ABS,
  os relés Siemens e as estações não leem.
- **Única senha de equipamento guardada:** a do SmartLogger (`logger_presets.pass_enc`).
  - Fica cifrada com DPAPI no desktop, com Fernet na VM ou em texto puro (`plain`) no desenvolvimento.
  - A proteção térmica a usa sozinha, sem ninguém na tela, para escrever pelo SmartLogger (`core/thermal_guard.py`).
- **Dados fixos no código:** `SLUG_ENRICHMENT`, `KNOWN_BIT_MAPS` e `SEMENTES`.
  - As automações (trackers, proteção térmica, religamento) dependem deles.

**meuGuarda** (`/root/DEVV/CFTV`, projeto que só se integra por API)
- **Cadastro:**
  - câmera, NVR, central e sirene na tabela `cameras` (`tipo`, `protocolo`, `endereco` único por usina, `modelo_id` →
    `modelos`, posição, direção e abertura, saúde);
  - a central de alarme tem também `centrais` e `central_aparelhos` (migração 042).
- **Cofre de senhas** (`senhas`): Fernet, por aparelho ou por usina (VPN, Wi-Fi, PC), com permissões próprias e
  **registro que não se altera**.
- **O agente da usina não usa esse cofre:** as credenciais dele ficam em arquivos (`agente.env`, `/root/.segredos/…`).
- **Ligação com os outros sistemas:**
  - é um dos sistemas da porta do GS (`MEUGUARDA_CHAVE_INTERNA`), mas não tem referência em `gs_plant_links` nem
    coluna em `gs_device_links`; por isso a porta dos dispositivos responde 403 a ele;
  - o meuPlano copia câmeras e NVRs a cada 30 min (token `mg_pat_`).
- **Em 02/12, todas as câmeras de Pereiras recusavam as senhas guardadas.** Senha guardada não é senha que funciona.

**GS** (`bff/app/models/plant.py`, a porta da máquina)
- **`gs_device_links`:** uma linha por **POSIÇÃO** (o GD-000123).
  - Guarda tipo, pai e a referência de cada sistema (`mw_ref`, `mp_node_id`, `tv_ref`); o que some fica ausente, sem
    ser apagado.
  - O GD não muda de usina sozinho: a referência que já é de outra usina dá 409.
  - Hoje só o meuWatt cria posição; o meuPlano só liga nós.
- **`gs_device_nascimentos`:** o dispositivo que nasce no GS e desce ao meuWatt (só `medidor_ssu` e `string`). O pedido
  já leva IP, porta e endereço Modbus.
- **`gs_device_cards`:** as fichas, isto é, os fatos de cada sistema por dispositivo.
  - **`fichas.PROIBIDAS` recusa IP, porta, slave, senha, usuário e token** nelas, e o contrato das fichas diz que
    endereço de rede não viaja nelas.
- **Tela oem-gs › Usinas › Equipamentos:** por usina, liga os nós do meuPlano com sugestão.
- **Não há** catálogo, unidade física, acesso nem parâmetro de rede.
- **O nível de cada pessoa** (`gs_users.nivel_acesso`) é espelho do meuPlano: o código diz que a fonte é lá.
- **Não há rotina nossa de backup nem prova de restauração do banco do GS.** Em `/root/bin` só existem as do meuPlano,
  do Squeeze e do Morangogo.

---

## 3. O modelo

### 3.1 Três camadas, e o GD continua o que é

| Camada | O que é | Onde mora | Número |
|---|---|---|---|
| **Posição** | o lugar na usina ("Inv 21 do SKID-02", "gateway ABS do QGBT 1") | `gs_device_links` (existe) | GD-000123 (existe) |
| **Equipamento** | o aparelho físico, que se move | `gs_equipamentos` (nova) | EQ-000123 (novo) |
| **Instalação** | qual equipamento esteve em qual posição, de quando a quando | `gs_instalacoes` (nova) | — |
| **Catálogo** | tipo → marca → família → modelo | `gs_marcas`, `gs_familias`, `gs_modelos` (novas); os tipos são a lista `dispositivos.TIPOS`, ampliada | — |

- **A posição não muda.** O GD segue sendo do lugar, não muda de usina e continua sendo a chave das fichas e dos
  sistemas. Nada do que o Gabriel fez quebra.
- **Tipos novos na lista de hoje** (`dispositivos.TIPOS`):
  - nobreak, roteador, switch, datalogger;
  - câmera, NVR, central de alarme, sirene;
  - controlador e gateway de tracker;
  - disjuntor, seccionadora, painel e iluminação, só como posição (sem cadastro comum): são os alvos do mapa de I/O,
    junto com o relé e o transformador, que já têm GD. No meuPlano, disjuntor e seccionadora têm par (`disjuntor_mt`,
    `disjuntor_bt`, `chave_seccionadora_mt`, `chave_seccionadora_bt`); painel e iluminação não têm tipo lá e nascem na
    F1 (o `quadro_eletrico` de lá é agrupamento, não o painel).

  Os que já existem continuam (transformador, inversor, string, relé, estação, medidores, caixa de string, gateway).
  - O relé de temperatura segue no tipo `rele`, como o meuWatt já manda: o tipo do relé (proteção, temperatura) é
    atributo.
  - Módulo de I/O não é tipo: o Novus, o ABS e os outros são `gateway` (o Renan: "tudo é GATEWAY").
- **Duas equivalências na F1:**
  - os 73 tipos do meuPlano (`node_types`) para os tipos do GS: os comuns ganham par; os outros ficam só no meuPlano;
  - as organizações do meuPlano (`owners`) para a empresa ou a proprietária do GS.
- **Quem cria posição (o contrato muda na F1): cada tipo tem um sistema dono.**
  - **Os donos:**
    - o meuWatt, dos tipos de que ele tem tabela (transformador, inversor, string, relé, estação, medidores, caixa de
      string, gateway, nobreak, gateway de tracker);
    - o meuGuarda, de câmera, NVR, central e sirene;
    - o meuPlano, dos outros tipos comuns (roteador, switch, datalogger…) e de disjuntor, seccionadora, painel e
      iluminação (no meuWatt os disjuntores só existem dentro do JSON da configuração de campo, `breakers`).
  - **O dono cria** as posições dos tipos dele, só com a chave dele, como o meuWatt faz hoje. Para isso o meuGuarda ganha
    a referência dele em `gs_plant_links` e uma coluna em `gs_device_links`.
  - **Quem não é o dono** e precisa de uma posição daquele tipo pede ao GS, em nome da pessoa (`X-Sessao-GS`):
    - o GS manda um nascimento ao dono, e o GD existe na hora;
    - o pedido leva o nó de quem pediu (`mp_node_id`), e o GS liga o nó ao GD na hora; se o dono recusa, o nó volta a
      ficar sem GD e a tela diz por quê;
    - a lista que o GS devolve ao meuPlano mostra esse GD como "aguardando", para a rotina de lá não desligar o nó (hoje
      ela desliga todo nó que o GS não mostra ligado, `gs_dispositivos.gravar_resposta`);
    - o dono cria o aparelho sem coleta e sem alarme até a equipe dele confirmar (o Novus do helper nasceria assim no
      meuWatt; como ele entra está na decisão 5 do Gabriel);
    - para o meuWatt o mecanismo já existe (medidor e string), e a decisão 5 o estende aos tipos dele; para o meuGuarda
      e para o meuPlano é novo (o meuPlano põe a posição na árvore, debaixo do pai que o pedido diz). Onde ainda não há
      nascimento, quem não é dono espera, e a tela diz "aguardando o <dono> criar";
    - é o caminho do meuPlano montando a árvore e do helper comissionando (pelo mw-api). As posições que o helper cria
      hoje nas Ligações (`he:`, como o "DJ MT") passam a nascer assim na F6 dele.
  - **Numa usina onde o dono não está** (as 16 sem meuWatt, as usinas sem meuGuarda), o meuPlano cria a posição direto,
    em nome da pessoa.
  - **Quando o dono chega depois** a uma usina que o meuPlano já montou, as referências novas dele daquele tipo não criam
    GD, e não há casamento automático: a resposta do `PUT …/dispositivos` as devolve em `a_confirmar`, e o gerente as
    casa na tela Equipamentos, como casa os nós hoje.
    - A string é a exceção: segue ligada sozinha, pela vaga do inversor e o número da entrada, como hoje.
  - Tudo isso entra no `CONTRATO_SISTEMAS.md`.
- **"Desvincular e mover" é mexer na instalação, nunca no GD.**
  - A instalação na posição A fecha, e o equipamento vai para o estoque.
  - Uma nova abre na posição B, que pode ser em outra usina.
- **Unicidade garantida no banco:** uma unidade ativa por posição e uma posição por unidade. O molde é
  `equipment_installations` do meuPlano.
- **Dono e mantenedor, como no meuPlano:** o dono é a **proprietária** (R11) ou a **empresa de O&M**; o mantenedor é
  quem cuida dele (`owner_id` e `keeper_owner_id` de lá). A usina vem da posição em que ele está instalado.

### 3.2 Cada dado mora num lugar só

Esta tabela é o que impede o bug de troca do meuPlano.

| Dado | Mora em | Por quê |
|---|---|---|
| Tipo, marca, família, modelo | Modelo | é do catálogo |
| Senha e usuário **de fábrica**, parâmetros de fábrica, mapa de registradores (referência) | Modelo | igual em toda unidade daquele modelo; a unidade herda até alguém trocar |
| IP, máscara, gateway, DNS, porta TCP, endereço Modbus | Posição | é o endereço planejado da rede; o aparelho que entra no lugar recebe o mesmo |
| O caminho até o aparelho: o IP e a porta por onde a plataforma chega (o proxy do ABS), a porta exposta, a porta de discagem | Posição | é a montagem da rede da usina, não do aparelho |
| Barramento RS-485 (mestre, baud, paridade, bits, stop) e o endereço de cada escravo | Posição (a ligação) | é a fiação; trocar o aparelho não muda o barramento |
| Ligação de rede (quem fala com quem, por qual meio) | Posição | idem |
| Mapa de I/O do gateway (qual contato é qual disjuntor) | Posição | hoje três sistemas o gravam: o helper (as Ligações), o mw-fe (a tela de polaridade, na `plant_commissioning_configs`) e o meuPlano (`equipment_io_points`) |
| Ajustes gravados no aparelho (proteção, controle de potência) e as outras seções de parâmetro | Posição | o substituto recebe os mesmos ajustes (o meuPlano já os leva na troca) |
| Canal no NVR | Posição | idem |
| Série, MAC, firmware, ano de fabricação, garantia | Equipamento | vai com o aparelho |
| Senha **trocada** do aparelho | Equipamento | é daquele aparelho; na troca, a tela oferece copiar a do anterior |
| Leitura, `input_mapping` de cada inversor, registradores, projeção, coletor, snapshots | meuWatt | específico do jeito de ler |
| OS, plano, estoque, ensaios, ficha técnica, documentos | meuPlano | específico |
| Driver, religamento, regras térmicas | helper | específico |
| Stream, detecção, zonas, alarmes, direção e abertura da câmera | meuGuarda | específico |

### 3.3 O que é comum

- **Regra do Renan:** tem acesso ou tem parâmetro → é comum (com a definição de acesso do §1).
- **No catálogo, cada tipo diz se é comum por padrão**; quem cadastra pode mudar na caixa de marcar "comum".
- **Comuns:** os tipos da lista do §3.1, menos transformador, string, disjuntor, seccionadora, painel e iluminação.
- **Não comuns:**
  - os passivos: transformador, disjuntor, chave, cabo, TP/TC, para-raios, ventilador, abrigo, string FV;
  - o acesso físico: portão, cadeado. Ficam no meuPlano e não entram na importação.
- **O que acontece com os passivos:**
  - Transformador e string já são posição (o GD); o transformador é pai dos inversores.
  - Disjuntor, seccionadora, painel e iluminação entram como posição na F1, porque o mapa de I/O aponta para eles.
  - Os outros passivos ficam só na árvore do meuPlano.
  - Nenhum passivo ganha registro comum de equipamento. A unidade física deles, quando importa (a série e a garantia do
    transformador), segue no meuPlano.

### 3.4 Catálogo

- **Semente: o do meuPlano**, com o mesmo escopo de lá. Sem o escopo, o catálogo particular de um cliente apareceria
  para outro.
  - 54 marcas, 11 famílias, 96 modelos, 73 tipos;
  - global, de uma empresa ou de usinas;
  - com `categoria`, `subcategorias` e `FIELD_SCHEMAS` dos tipos: a categoria é o filtro da tela.
- **Quem edita:**
  - a plataforma, no adm-gs, edita o catálogo global;
  - a empresa, no oem-gs, edita o dela.
- **Cada modelo ganha a equivalência nos outros sistemas:**
  - o driver do helper (`huawei_sun2000`, `pextron_urp6000`, `abs_eth_io`…);
  - o modelo do meuWatt (`src/equipment/registry.py`: `abs-eth-io`, `siemens-7sr10`…);
  - o modelo do meuGuarda (tabela `modelos`).
- **Cada sistema continua dono do que é específico do modelo:** o mapa de registradores no driver do helper, o alcance
  da câmera no meuGuarda.

### 3.5 Acessos (segredos) e parâmetros (não segredos)

> **Decisão do Renan que inverte uma regra deliberada do Gabriel.**
> - Hoje `fichas.PROIBIDAS` recusa IP, porta, slave e senha, e o contrato das fichas diz que endereço de rede não viaja
>   nelas.
> - A regra existia porque a ficha é lida por máquina e por qualquer um da equipe, sem nível nem registro.
> - **As fichas continuam proibidas para isso.** O cadastro novo é um canal separado, com a proteção abaixo.

**Três tipos de senha, três destinos**

| Senha | Exemplos | Destino |
|---|---|---|
| Do aparelho | página web do gateway, NVR, câmera, SmartLogger, comunidade SNMP; as linhas de SSH, página web e PDU de `plant_logger_credentials` | cofre do GS, no equipamento (a de fábrica, no modelo) |
| Da usina | VPN, Wi-Fi, PC da usina (no meuGuarda, a linha de `senhas` sem câmera) | cofre do GS, na usina |
| De portal e da empresa | o login de portal (iSolarCloud) que hoje fica em `plant_logger_credentials`, o cofre da empresa do meuPlano (`password_entries`) | **ficam onde estão**; não são de equipamento |

**Como o cofre funciona**
- **Cifra:** chave própria, separada da `GS_ENCRYPTION_KEY` dos tokens, com cópia no Vaultwarden.
- **Campos tipados:**
  - categoria (web, SSH, SNMP, Wi-Fi, VPN, Modbus com senha);
  - rótulo, usuário, senha (segredo), URL/porta, observação;
  - **nível** (L1–L5);
  - **`conferida_em`/`conferida_por`**: a última vez que alguém confirmou que a senha funciona.
- **O nível de cada pessoa:** a partir da F2, a fonte é o GS (hoje `gs_users.nivel_acesso` é espelho do meuPlano).
  - Na F2, uma carga obrigatória copia o `app_users.nivel_acesso` do meuPlano (hoje nenhum código grava o do GS);
    depois, o gerente o muda em oem-gs › Usuários.
  - O meuPlano passa a ler o nível no passe, a cada entrada, como já lê as usinas; o dele vira cópia.
- **Gravar e revelar, sempre em nome de uma pessoa:**
  - na tela do GS, ou de um sistema com a sessão da própria pessoa (`X-Sessao-GS`), **sem a transição de 60 dias** de
    `interno_sistemas.pessoa()`; o molde é `api/v1/interno_caixa.py`;
  - nunca só com a chave do sistema.
- **O registro de cada revelação** fica numa tabela própria (`gs_revelacoes`):
  - só aceita linha nova: um gatilho no banco recusa alterar e apagar;
  - não tem chave estrangeira: guarda o id e o nome de quem viu como valores, para a linha sobreviver à conta apagada.
  - O `gs_acessos` não serve para isso: quando a conta é apagada, as chaves dele esvaziam o campo de quem foi, e um
    gatilho que recusasse alteração impediria apagar a conta.

**Nenhuma máquina lê senha do GS. Sem exceção.**
- O que roda sozinho usa uma cópia local, gravada por uma pessoa ao configurar:
  - a proteção térmica do helper, com a cópia cifrada dele (`logger_presets`);
  - o agente do meuGuarda, com os arquivos da instalação;
  - o coletor do meuWatt, com a cópia da comunidade SNMP no mw-api.
- O cofre do GS é a fonte para as pessoas; as cópias das máquinas são gravadas por uma pessoa, nunca puxadas.

**O caminho do helper até o GS**
- O helper não tem sessão do GS: ele troca o passe por uma sessão do meuWatt.
- A proposta: o **mw-api repassa** ao GS o que o helper pede, com a chave do sistema dele e o `sessao_gs` da pessoa,
  que ele já guarda na sessão aberta pelo GS.
- Quem entrou no meuWatt sem o GS (com a senha de lá) não tem `sessao_gs`: o helper diz "entre pelo GS para ver as
  senhas".
- O repasse não guarda nem registra a senha em log.
- Nenhum helper recebe chave de máquina: ele roda nos PCs de campo, e uma chave dentro dele valeria para quem copiasse o
  programa.

**Parâmetros**
- **Bloco de rede tipado, por interface:**
  - Ethernet: IP, máscara, gateway, DNS, porta;
  - RS-485: o barramento (mestre, baud, paridade, bits, stop) e o endereço de cada escravo, na ligação;
  - Modbus TCP: porta e endereço Modbus;
  - SNMP: versão (a comunidade é senha e vai para acessos);
  - RTSP/ONVIF: porta e caminho;
  - canal do NVR.
- **O resto vai em seções livres e versionadas.** O molde é o `param_entries` do meuPlano.
- **Quem vê parâmetros:** só a equipe da O&M (gerente e técnico). O dono da usina não vê IP nem parâmetro, nem pelo
  aplicativo, nem pelo bot, nem pelo conector do Claude.
- **A máquina lê parâmetros** por uma rota nova, que entra no contrato na F1: `GET /interno/maquina/usinas/{gs}/parametros`.
  Ela tem a mesma estreiteza das outras rotas só com chave:
  - só as usinas ligadas a quem chama;
  - só as posições que têm a referência dele;
  - nunca acessos;
  - uma linha por sistema e hora no Registro de acessos, como o contrato já faz.
- **Gravar parâmetro é sempre em nome de uma pessoa**, como gravar acesso, com uma exceção só:
- **Até a F7, nas 6 usinas do meuWatt, os campos que o coletor usa** (IP, porta, endereço Modbus, o caminho pelo proxy)
  ficam fechados no GS e vêm do meuWatt, gravados pela máquina: quem manda é o mw-api (§6.1), e ficam fechados na tela
  e com histórico em nome do meuWatt, como já é com o kWp (`services/conferencia.py`). Senão o GS mostraria um endereço
  que o coletor não usa.

### 3.6 Identidade: parar de sincronizar

- **Todo sistema guarda os números do GS** ao lado do registro dele: o GD da posição e o EQ do equipamento.
- **Entre sistemas, ninguém mais se identifica por IP:porta:slave.** O IP vira atributo. É isso que acaba com a
  sincronização.
  - Dentro do meuWatt, a ingestão do coletor continua casando o relé pelo endereço, de propósito (§2.3).
- **Por sistema:**
  - **meuWatt:** já tem `gs_device_ids` (ref → GD). Ganha o EQ nas unidades (`inverter_assignments` primeiro).
  - **meuPlano:** `nodes.gs_device_id` hoje só existe em inversor e string; passa a existir em todos os comuns.
    `equipments` ganha `gs_equipamento_id`, e `equipment_models`, `gs_modelo_id`. **O vínculo do meuWatt passa da
    unidade para a posição**, o que fecha o bug da troca.
  - **helper:** guarda GD e EQ junto de cada registro local, e os ids `gw:`, `hg:` e `rl:` passam a apontar para o GD.
    Chega ao GS pelo mw-api (§3.5).
  - **meuGuarda:** `cameras` ganha `gs_device_id`, e o GS ganha a referência do meuGuarda (§3.1).

---

## 4. Fluxos

**4.1 Cadastrar em qualquer sistema**
1. **Procurar antes.** A posição e a unidade se casam separadas.
   - **A posição**, nesta ordem:
     1. os vínculos que uma pessoa já confirmou (`meuwatt_vinculos`, `meuguarda_vinculos`, `nodes.gs_device_id`);
     2. o lugar na árvore;
     3. a usina com o endereço.
   - **A unidade:** pela série.
     - Lida do aparelho, quando o driver lê (6 dos 17).
     - Nos outros (gateway ABS, relés Siemens, estações), a série da plaqueta é digitada; sem ela, fica "sem série", e
       o casamento é só pela posição.
   - **Nunca casar só pelo nome.**
   - **Que endereço comparar:**
     - o meuWatt guarda o endereço por onde o coletor chega (o proxy do ABS, um IP para vários aparelhos em portas
       diferentes);
     - o meuPlano guarda o IP do próprio aparelho, com o endereço Modbus na ligação RS-485;
     - a regra de converter um no outro já existe em `services/meuacesso/meuwatt_ips.py` do meuPlano.
   - O resultado é "já existe → vincular" ou "não existe → criar".
2. **Criar:**
   - tipo do catálogo (o "comum" vem marcado pelo tipo; no helper, sem a caixa);
   - modelo e posição (o pai na árvore);
   - parâmetros;
   - acessos (opcional, com nível).
3. O GS devolve o GD e o EQ. O sistema guarda só o seu específico.
4. **Parecido mas não igual** (mesmo IP com outro endereço Modbus, mesma série em outra usina): vai para "a confirmar",
   o padrão do `USINA_NASCE_NO_GS.md`. O gerente decide se é o mesmo, outro ou descarta.

**4.2 meuPlano monta a árvore puxando do GS**
Ao criar um nó comum, a tela lista os equipamentos do GS daquela usina que ainda não têm nó ("já existem: puxar").

**4.3 helper: o comissionamento cria no GS**
- O equipamento comissionado vai ao GS pelo mw-api, como nascimento do tipo dele (§3.1), com a **prova** de que o
  endereço respondeu e com a série lida quando o driver lê.
- Substitui o `local_devices`, que nunca subia.

**4.4 Troca de aparelho**
- **A posição fica:** endereço, ligações, ajustes e o vínculo do meuWatt.
- **A unidade sai** (estoque, reparo, garantia ou sucata) e **entra outra**, com série nova.
- **Quem percebe propõe a troca:** o meuWatt (`serial_mismatches`) ou o helper (a série lida).
- A senha da unidade anterior é copiada se a pessoa quiser.

**4.5 Mover entre usinas e entre empresas**
- **Na mesma empresa:** desinstalar da posição A (o equipamento vai para o estoque) e instalar na posição B. O GD de A e o
  de B não mudam; o EQ muda de posição, e o histórico guarda as duas.
- **Para outra empresa ou outra proprietária:**
  - o histórico de instalações fica com o equipamento, sem os detalhes que eram da empresa anterior;
  - **as senhas não atravessam:** o equipamento chega à empresa nova sem senha guardada e com "acesso não conferido".
    A empresa anterior perde o acesso a ele.

**4.6 Desvincular de um sistema**
O sistema apaga o específico dele. O registro comum fica, e o que os outros sistemas guardam não muda.

---

## 5. A tela do GS: oem-gs › Equipamentos

- **Lista geral**, de todas as usinas da empresa:
  - filtros: usina, tipo, categoria, marca/modelo, situação, dono, sistema que usa, "acesso não conferido" e "sem
    posição";
  - busca por série, IP ou nome.
- **Detalhe:**
  - Identificação: tipo, modelo, série, MAC, firmware, dono e mantenedor;
  - Posição: onde está e o histórico de instalações;
  - Parâmetros (rede), com a fonte e a data de cada campo importado;
  - Acessos: revelar com nível, com registro;
  - **Sistemas**: o que cada um tem dele (o meuWatt lê, o meuPlano gerencia, o helper comissionou, o meuGuarda grava);
  - Fichas (já existem) e Histórico.
- **Ações:**
  - novo, a partir do catálogo;
  - **clonar**: copia modelo e parâmetros de fábrica, sem série nem IP;
  - instalar, trocar, mover, dar baixa;
  - "conferi o acesso".
- **Catálogo:** uma tela de modelos com "Clonar modelo", como a do meuPlano (`features/meuAcesso/models/ModelsView.tsx`
  do frontend de lá). O catálogo global fica no adm-gs, com área própria em `areas_painel.py`.
- **O técnico** abre a lista e o detalhe e revela senha conforme o nível dele; não edita o catálogo.
- **A tela de hoje do Gabriel**, por usina, continua como a vista da árvore.
- **Filtros e escolhas são seletores** (lista suspensa, com busca quando passa de uns 10 itens), em passos: primeiro o
  tipo, depois o modelo. Nunca uma parede de botões (regra do Renan de 02/12/2026).

---

## 6. Migração do que existe

**6.1 De onde vem cada campo.** O canônico é o que está provado em produção.

| Campo | Fonte canônica | Confere com |
|---|---|---|
| Endereço das 6 usinas do meuWatt | o que o coletor lê hoje (`/config/plants/{slug}`) | meuPlano, helper |
| Endereço das outras 16 usinas | meuPlano (parâmetros "Rede", `network_links`) | — |
| Série e modelo | a série lida (meuWatt `inverter_assignments`, a leitura do helper) | meuPlano |
| Árvore, posições e tipos | meuPlano (22 usinas) + índice do GS (6) | meuWatt |
| Câmeras, NVRs e central | meuGuarda (dono do vídeo) | meuPlano (120 nós de câmera) |
| Mapa de I/O dos gateways | as Ligações do helper (aprovadas pelo Renan) | `plant_commissioning_configs`, meuPlano |
| Acessos de aparelho e de usina | meuPlano (14: os 17 menos os 3 de portão), meuGuarda (24), helper (6), meuWatt (`plant_logger_credentials`, separado linha a linha: aparelho, usina ou portal) | Vaultwarden (fora) |

- **Acessos:** cifrados de novo no GS, todos com `conferida_em` vazio, até alguém confirmar.
- **Senhas presas na máquina:** as do helper no desktop (DPAPI) não migram e serão redigitadas.
- **As 6 do helper hospedado** vão pelo mesmo caminho das outras: o helper as decifra na VM e as manda pelo repasse
  do mw-api, com a sessão de um gerente.
- **Os parâmetros do meuWatt:** o `/config/plants/{slug}` só abre com o token do coletor, então o mw-api gera essa
  configuração lá dentro e a manda ao GS, sem a comunidade SNMP.
- **Como as senhas migram:**
  - cada sistema decifra as suas no próprio servidor (só ele tem a chave);
  - manda ao GS por uma rota de importação que só existe durante a F4 e exige a chave do sistema e a sessão de um
    gerente da empresa;
  - nenhuma senha passa por log, saída de ferramenta, arquivo ou terminal do Claude: o relatório da importação só traz
    contagens.

**6.2 Casamento**
- A ordem do §4.1: vínculos confirmados, depois árvore e endereço (a posição), depois série (a unidade).
- **Antes de gravar, um relatório por usina, em ensaio:** o que casou, o que diverge (o mesmo endereço com dados
  diferentes) e o que só existe num sistema. É a regra que o Renan já deu nas Ligações: "divergiu, dá erro".
- O incerto vai para "a confirmar". O gerente resolve na tela.

**6.3 Usinas: as 22, cada uma na empresa certa.**
- A importação lê o meuPlano inteiro, não só o índice (6).
- Cada usina do meuPlano é ligada à usina e à empresa do GS pelo índice de usinas que já existe (`mp_usina_id`).
- A usina "Usinas sem cadastro" do meuPlano fica de fora.

**6.4 Enquanto os sistemas não viram (F4 a F6), o GS pode ficar velho.**
- Uma reconciliação diária, em ensaio, compara o GS com cada sistema e mostra as diferenças, até o sistema virar.
- Cada campo importado mostra a fonte e a data ("do meuWatt, lido em 03/12"). O GS nunca apresenta um dado copiado como
  se fosse de agora.
- **As sincronizações de hoje e quando cada uma para:**

| Sincronização de hoje | Para na fase |
|---|---|
| `meuwatt_ips` do meuPlano (IP e DNS vindos do meuWatt) | F6 do meuPlano |
| `meuwatt_io` do meuPlano (o I/O vindo do meuWatt) | quando o `MAPA_IO_NO_GS` ligar (§6.7) |
| A cópia de câmeras do meuGuarda para o meuPlano, a cada 30 min | F6 do meuGuarda |
| As Ligações do helper, copiadas do meuPlano à mão | F6 do helper (a tela passa a ler e gravar no GS) |
| `SEMENTES` e os demais dados fixos no código do helper | F8 (ver §6.7) |

**6.5 O portão do coletor**
- Antes de o GS alimentar o coletor, gerar o `/config/plants/{slug}` a partir dos dados do GS.
- Comparar com o que está no ar, em **todas** as usinas.
- Só virar quando forem **idênticos**: um endereço Modbus errado para a coleta de verdade.

**6.6 Nada se apaga nos sistemas durante a migração.**
- A importação só acrescenta.
- Cada sistema só deixa de gravar a cópia dele quando a sua fase vira, com interruptor para voltar.

**6.7 Automações que leem equipamento**

Nenhuma automação lê o GS na hora de agir: lê uma cópia local, que diz de quando é.

| Automação | O que lê | Hoje | Depois | GS fora do ar |
|---|---|---|---|---|
| Coletor do meuWatt | endereço, porta, endereço Modbus, modelo, comunidade SNMP | tabelas do mw-api, por `/config/plants/{slug}` | as mesmas tabelas, alimentadas pelo GS a partir da F7; a comunidade SNMP segue na cópia do mw-api | nada muda: lê a cópia local |
| Helper hospedado: trackers, proteção térmica, religamento | endereços, mapa de I/O, mapas de bits, login do SmartLogger | dados fixos no código, store local, configuração de campo do mw-api | a configuração de campo do mw-api, como hoje, que o mw-api puxa do GS com a chave, com versão; o login do SmartLogger segue na cópia cifrada | nada muda: lê a cópia local |
| Agente do meuGuarda | IP, porta e senha das câmeras e NVRs | arquivos da instalação | iguais; o cofre do GS guarda a cópia para as pessoas | nada muda |

- A F8 só aposenta os dados fixos do helper depois que a configuração de campo os trouxer do GS.
- **O mapa de I/O vai do GS às automações na F6 do helper, não na F7:** o mw-api o puxa do GS com a chave, com versão,
  para a configuração de campo, e o helper o lê de lá na hora de comandar, como hoje lê o das Ligações.
- **Um interruptor só para o mapa, nos três sistemas** (`MAPA_IO_NO_GS`): hoje o helper, o mw-fe e o meuPlano o gravam
  (§3.2), e um interruptor por sistema deixaria a puxada do mw-api apagar a edição de outro. Ligado, o mw-api recusa a
  edição local do mapa (a tela de polaridade passa a gravar no GS), e o meuPlano lê o mapa do GS.
- **Nunca velho sem aviso:** ao carregar a versão que usa para comandar, o helper a informa ao mw-api, que a repassa ao
  GS. A tela mostra "aplicado no helper: versão N" ou "pendente". Religamento com mapa velho comandaria o disjuntor
  errado.

**6.8 As cópias de cada sistema: o que fica e o que sai**

É o fim da sincronização que o Renan pediu: cada sistema deixa de guardar a própria versão do comum.

| Sistema | Hoje | Depois | Fase | Sai quando |
|---|---|---|---|---|
| meuPlano | Acessos e Parâmetros, no site e no app (`access_entries`, `param_entries`) | nos tipos comuns, as mesmas telas leem e gravam no GS, com a sessão da pessoa; nos outros (portão, transformador), seguem no meuPlano | F6 do meuPlano | F8, só as linhas dos tipos comuns |
| meuPlano | catálogo (`marcas`, `model_families`, `equipment_models`) | nos tipos comuns, a tela de modelos lê e grava o catálogo do GS, e as linhas do meuPlano viram cópia com o `gs_modelo_id` | F6 do meuPlano | não sai (manuais, peças, equivalências e acessos de fábrica apontam para o modelo, e apagá-lo os levaria junto) |
| meuPlano | unidade, instalação e troca (`equipments`, `equipment_installations`, a rota de troca) | nos tipos comuns, a troca e a instalação acontecem no GS; as linhas do meuPlano viram cópia com o EQ, que o meuPlano atualiza puxando do GS as instalações que mudaram (um cursor, como o das fichas) | F6 do meuPlano | não sai (tarefas, ensaios e termografia apontam para elas) |
| meuPlano | app de campo: a lista de acessos, mascarada, para usar sem internet | a mesma lista, vinda do GS | F6 do meuPlano | fica (é a cópia do app) |
| meuPlano | `equipment_credentials` (vazia; rotas e funções do site ainda no ar) | — | — | F8, depois de tirar as rotas |
| meuWatt | console de senhas do mw-fe (`plant_logger_credentials`) | as linhas de aparelho e de usina no GS; as de portal ficam | F6 do meuWatt | F8, as de aparelho e de usina |
| meuWatt | tabelas do coletor (`gateways`, `relays`…) | cópia alimentada pelo GS | F7 | não sai (é a cópia do coletor) |
| meuWatt | `inverter_assignments` (a série lida pelo coletor) | segue no meuWatt e alimenta o EQ dos inversores no GS | F5 do meuWatt | não sai (é a leitura do coletor) |
| helper | Ligações e `local_devices` | leem e gravam no GS, pelo mw-api | F6 do helper | F8 |
| helper | dados fixos no código (`SLUG_ENRICHMENT`, `KNOWN_BIT_MAPS`, `SEMENTES`) | vêm do GS pela configuração de campo | F6 do helper | F8, depois que a configuração os trouxer (§6.7) |
| helper | `logger_presets` (o SmartLogger) | fica, gravada por uma pessoa | — | não sai (é da automação) |
| meuGuarda | Cadastro › Senhas (`senhas`) | lê e grava no GS | F6 do meuGuarda | F8 |
| meuGuarda | `cameras` (endereço e modelo) | cópia do GS para o agente; vídeo e detecção seguem lá | F6 do meuGuarda | não sai |

---

## 7. Fases

Cada fase nasce desligada: com o interruptor desligado, os caminhos de antes funcionam letra por letra (o padrão da
casa, `tests/test_fases_desligadas.py`).

| Fase | O quê | Dono | Interruptor | Prova | Volta |
|---|---|---|---|---|---|
| F0 | Decisões (§8) e o mockup da tela, para o Renan aprovar antes de qualquer bastidor | Renan e Gabriel | — | este documento respondido e o mockup aprovado | — |
| F1 | Catálogo, equipamento e instalação no GS (tabelas e API, sem tela); os tipos novos e o sistema dono de cada um (§3.1); as equivalências de tipos e de organizações; a referência do meuGuarda; no `CONTRATO_SISTEMAS.md`, a regra nova de posição, a rota de parâmetros e a das instalações que mudaram (o cursor da cópia do meuPlano), com a mesma estreiteza das outras rotas da porta da máquina; importar o catálogo do meuPlano | GS | `EQUIPAMENTOS` | rodar a importação de novo não duplica; contagens iguais às do meuPlano | desligar o interruptor |
| F2 | **Antes da primeira senha:** backup cifrado do banco do GS e prova de restauração (como as do meuPlano), com a chave do cofre no Vaultwarden. **Depois:** o cofre de acessos e o `gs_revelacoes` | GS | `EQUIPAMENTOS_ACESSOS` | a restauração prova o cofre; testes: máquina não lê senha, outra empresa recebe 404, revelar sem a sessão da pessoa é recusado, toda revelação fica registrada e não se altera | desligar |
| F3 | Tela oem-gs › Equipamentos e a do catálogo (lista, filtros, detalhe, clonar, "a confirmar"), iguais ao mockup aprovado na F0 | GS (painel) | a mesma da F1 | print da tela de verdade com dado real (regra do Renan de 02/12/2026) e o avaliador independente com nota ≥ 9 | desligar |
| F4 | Importação: relatório em ensaio → "a confirmar" → gravar, uma usina por vez; liga a reconciliação diária | GS e cada terminal; o meuGuarda só depois de conversar com o terminal CFTV | `EQUIPAMENTOS_IMPORTACAO` (a importação e a reconciliação) | relatório de cada usina sem divergência aberta | a importação só acrescenta; apagar o importado |
| F5 | Os sistemas **leem** do GS e guardam GD e EQ: o meuPlano puxa ao montar a árvore; o helper procura antes de cadastrar (pelo mw-api); o meuGuarda ganha `gs_device_id` | cada sistema | um por sistema | cada tela mostra "do GS" e o vínculo | desligar por sistema |
| F6 | Os sistemas **gravam** pelo GS: a partir da F6 de cada sistema, o equipamento novo dele nasce no GS e o local vira cópia; antes dela, nasce como hoje e entra pela reconciliação. Param as sincronizações do §6.4. Na F6 do helper, o mapa de I/O passa a ir do GS às automações, com um interruptor só nos três sistemas (§6.7) | cada sistema; promover o helper à main só com OK do Gabriel ou do Renan | um por sistema | cadastrar no helper aparece no meuPlano e no meuWatt sem cópia à mão | desligar |
| F7 | O coletor alimentado pelo GS, **por último** (ver abaixo) | Gabriel (mw-api) | no mw-api | o `/config/plants/{slug}` gerado do GS idêntico ao do ar em todas as usinas, antes de virar | voltar a gravar só pelo mw-api |
| F8 | Aposentar as cópias que ninguém mais lê (§6.8) | cada dono | um por sistema: a cópia para de ser lida antes de ser apagada | nada mais lê a cópia | só depois de 30 dias sem uso |

**F7, em detalhe**
- O mw-api **puxa** do GS e grava nas tabelas dele, que continuam existindo como cópia local. O coletor nunca depende do
  GS estar no ar.
- **Do GS vêm:** endereço, porta, endereço Modbus, parâmetros seriais, o caminho até o aparelho e o modelo. O mapa de
  I/O já veio antes, na F6 do helper (§6.7).
- **Ficam só no mw-api:** o `input_mapping` de cada inversor, a lista de escravos das caixas de string e os
  registradores.
- **A comunidade SNMP** segue na cópia do mw-api, gravada por uma pessoa; a do cofre do GS é para as pessoas.
- **A F8 não aposenta essas tabelas do mw-api.**

**O que a F8 aposenta:** a tabela do §6.8, sistema por sistema, e nada que uma automação ainda leia (§6.7).

---

## 8. Decisões abertas, com a recomendação

### Para o Renan

Respondidas em 03/12/2026: 1, 4, 5 e 7. Em aberto: 2, 3 e 6.

1. **Senhas de aparelho e de usina no GS** (cifradas, revelar com nível e registro), e as de portal e da empresa onde
   estão?
   **Recomendo sim.** É inverter, só para o cadastro, a regra "segredo não vai ao GS"; as fichas continuam proibidas.
   **Decidido pelo Renan em 03/12/2026: sim.**
2. **Nenhuma máquina lê senha do GS, sem exceção?** O que roda sozinho (a proteção térmica do helper, o agente do
   meuGuarda, o coletor com a comunidade SNMP) segue com a cópia que uma pessoa grava nele.
   **Recomendo sim.**
3. **A régua L1–L5 vale para todos os sistemas**, com o nível de cada pessoa no cadastro do GS?
   **Recomendo sim.**
4. **O bot e o conector do Claude revelam senha do cofre do GS?**
   **Recomendo:** o bot, sim, só com o nível da pessoa e com a senha fora do Log do bot e da cópia do gateway, como já faz
   com as senhas do meuPlano. O conector do Claude, não: a senha iria para a conversa num serviço de fora.
   **Decidido pelo Renan em 03/12/2026: como recomendado.**
5. **Câmeras:** o cadastro comum (IP, modelo, senha) vai para o GS e o vídeo segue no meuGuarda?
   **Recomendo sim**, combinando antes com o terminal CFTV.
   **Decidido pelo Renan em 03/12/2026: sim** (falta combinar com o terminal CFTV).
6. **Passivos e acesso físico** (transformador, disjuntor, cabo, portão, cadeado): ficam só como posição na árvore (GD)
   e no meuPlano?
   **Recomendo sim.**
7. **Equipamento que muda de empresa chega sem senha?**
   **Recomendo sim:** a empresa nova confere e cadastra.
   **Decidido pelo Renan em 03/12/2026: sim.**

### Para o Gabriel

1. **O helper chega ao GS pelo mw-api**, que repassa com a chave dele e o `sessao_gs` da pessoa (§3.5)?
   **Recomendo sim.** A outra saída, o GS dar uma sessão própria ao helper, poria uma credencial do GS no programa de
   campo.
2. **O coletor:** o mw-api puxa do GS e grava nas tabelas dele, sem mudar o coletor (o que o §7 propõe para a F7)?
   **Recomendo sim.**
3. **Unidade física:** o `inverter_assignments` do meuWatt é a fonte do EQ dos inversores?
   **Recomendo sim**, porque é a série lida pelo coletor.
4. **Mapa de I/O do gateway:** vai para o GS, na posição, a partir das Ligações do helper, e o helper, o meuWatt e o
   meuPlano leem e gravam por lá?
   **Recomendo sim, na F6.**
5. **Nascimentos para todos os tipos do meuWatt** (§3.1), com o caminho de remoção de cada um no meuWatt, e o
   nascimento novo para o meuGuarda e para o meuPlano?
   **Recomendo sim, na F6.** Antes disso, quem não é dono espera, e a tela diz isso.
   - **O Novus:** hoje a tabela `gateways` só aceita ABS (`AbsType`) e o controle do meuWatt trata o Novus como `relay`;
     pela regra do índice, ele iria ao GS como `rele`. **Recomendo** a tabela aceitar outros modelos e o Novus entrar
     como `gateway` (o Renan: "tudo é GATEWAY").
6. **O sistema dono de cada tipo** (§3.1): o nascimento para quem não é o dono, e o `a_confirmar` na resposta do
   `PUT …/dispositivos` quando o dono chega a uma usina que o meuPlano já montou. Fecha com o mw-api?
   **Recomendo sim, na F1.** Sem casamento automático: o que fica em dúvida, o gerente resolve na tela.
7. **meuGuarda na porta dos dispositivos:** a referência dele em `gs_plant_links` e a coluna em `gs_device_links`; ele
   grava a própria coluna e cria as posições dos tipos dele, como o meuWatt?
   **Recomendo sim, na F1.**
8. **O nível de cada pessoa no passe:** o passe passa a levar o nível, e o meuPlano grava o dele a cada entrada?
   **Recomendo sim, na F2.** Assim a fonte é uma só, o GS.

**Já decidido (no código):** o GD do gateway ABS é `gw:<gateways.id>`, e a projeção em `relays` não vira posição
(Gabriel, 27/11, `src/gs_device_link.py`).

---

## 9. Riscos

- **O GS vira o cofre das senhas de aparelho.**
  - Cifra própria, separada dos tokens, com a chave no Vaultwarden.
  - Backup cifrado e prova de restauração **antes** da primeira senha (F2). Hoje o GS não tem nenhum dos dois.
- **GS fora do ar.** Nenhuma automação depende dele (§6.7). Param só o cadastro e a revelação de senha, e a tela diz
  isso.
- **Coleta quebrada por endereço errado.** Fica para a F7, com o portão do §6.5.
- **Mapa de I/O velho numa automação.** Coberto pela versão e pelo "aplicado em" (§6.7).
- **Duplicados na importação.** O §6.2 os manda para "a confirmar", nunca para a fusão por nome.
- **Um segundo GD para o mesmo lugar**, quando o meuWatt chegar depois do meuPlano. Coberto pela regra da F1 (§3.1).
- **Ligações feitas pelo nome.** O mapa do meuPlano liga objeto a nó pelo nome. O GS **não impõe nomes** aos sistemas,
  ao contrário do que faz com o nome da usina.
- **GS desatualizado durante a migração.** Coberto pela reconciliação diária e pela fonte e data em cada campo (§6.4).
- **Projetos separados.**
  - Só a família GS entra: meuWatt, meuPlano, helper, meuGuarda e TermoVision.
  - O meuGuarda se integra só por API.
  - Nada aqui toca Squeeze, Squina, Morangogo ou Clivus.

---

## 10. Palavras

- **GD:** o número da posição no GS (GD-000123). Já existe.
- **EQ:** o número do aparelho físico (EQ-000123). Novo.
- **Porta da máquina:** as rotas do GS que um sistema chama só com a chave dele, sem pessoa na tela (a rotina do
  servidor).
- **Proxy (o do ABS):** o aparelho da usina que recebe as conexões num IP e repassa cada porta a um equipamento. Vários
  equipamentos ficam atrás de um IP só.
- **DPAPI:** a cifra do Windows presa ao usuário do PC. Só aquele PC abre.
- **Fernet:** cifra com uma chave guardada num arquivo do servidor.
- **Vault:** o cofre do banco do meuPlano (Supabase Vault).
