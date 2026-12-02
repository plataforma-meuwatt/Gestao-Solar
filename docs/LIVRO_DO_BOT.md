# Livro de aprendizado do bot

O que o dono ensinou ao bot do Gestão Solar, com o caso que ensinou. A lição vale acima do palpite do bot: o
diagnóstico (`bff/app/services/diagnostico.py`) a aplica e cita o número no aviso, e um teste reprova o código que a
esquecer.

Lição nova: as palavras do dono como ele disse, o caso, o que o bot faz agora, a regra e o teste. Número novo no fim;
lição que muda ganha a data da mudança, não um número novo.

## Lição 1 · Dois DJ BT não desligam juntos de manhã (24/11/2026)

> "Dois DJ BT diferentes desligados juntos logo de manhã. Isso é praticamente impossível. Se não ver trip, mas também
> não tiver comunicação, é bem provável que seja trip." (Renan)

**O caso.** Pereiras, 24/11 07:07: dois avisos "inversores não ligaram … sem trip no relé do skid: falta de tensão no
AC do inversor (disjuntor de BT aberto)", um do TR-01 e outro do TR-02. Os relés do TR-01 (UFV 01 e Geral) estavam sem
comunicação desde 23/11 14:42, então o "sem trip" era só não ver. E não foi trip nem DJ BT: o relé do TR-02 mediu a
média tensão normal a noite toda (8,1 kV, 60 Hz), e 8 dos 12 inversores ligaram entre 05:20 e 05:25. O INV16 ligou às
05:45 e caiu das 06:05 às 06:45; o INV11, o INV15 e o INV21 só ligaram entre 06:35 e 06:50. A matriz do meuWatt deu R6
("para avaliar") e R1/R3 (falha de leitura), nenhuma parada.

**O que o bot faz.**
- Relé do skid sem comunicação, com a comunicação não conferida, com o histórico de trips que não veio, ou skid sem
  relé no meuWatt: nunca diz "sem trip". Diz qual relé está mudo, desde quando, e que o trip não aparece.
- O skid inteiro parado e sem como ver trip: o provável é trip.
- Dois ou mais skids inteiros que começaram a parar juntos (até 15 min): uma causa comum, num aviso só. Com algum relé
  mudo, o provável é trip; com os relés lendo sem trip, a rede ou a proteção geral. Nunca o DJ BT de cada skid.
- Os outros inversores do mesmo skid gerando: havia tensão no skid, então não é trip nem DJ BT. É o inversor
  (isolação baixa de manhã, falha).
- DJ BT aberto só quando o skid inteiro parou e o relé dele está lendo, sem trip.

**Regra:** `diagnostico.py`, regra 2 (`_sem_trip`; a frota de cada skid vem do detector, `fleet_by_transformer`).
**Teste:** `bff/tests/test_diagnostico.py::test_livro_1_dois_dj_bt_nao_desligam_juntos`.

## Lição 2 · O trip de antes não é o estado de agora: hora do acontecimento, da leitura e a fonte (02/12/2026)

> "Olha a mensagem do bot falando de Skid 2 de Porto e aí olhe se desligou? Quase desloquei uma equipe." "Quero
> comprovação que o bot NUNCA irá enviar informações antigas como aconteceu hoje em Porto Ferreira. Então, sempre quero,
> além do horário da leitura e fonte, que fale o horário do acontecimento; se foi trip, igual hoje que foi falso em
> Porto, quero o horário do trip. Isso vai evitar falso positivo." (Renan)

**O caso.** Porto Ferreira, 02/12 11:23: "SKID-02: skid desarmado, inversores sem gerar", com a causa no 51-2 das 09:54
(a bandeira que nunca "limpou" na lista) e uma parada do detector às 11:17. Os inversores tinham religado às 09:55 (o
próprio aviso trazia "Helper agora: … Grid-On (running), partiu às 09:55") e o relé do Skid 2 media 816 kW (o total
veio nulo; 272 kW em cada fase). E o evento da rede das 09:17 saiu em dez mensagens, de 09:20 a 09:44, uma a cada
causa nova que os trips seguintes montavam (o de 01/12 19:12 ainda gerava aviso às 21:44).

**O que o bot faz.**
- Todo aviso diz a hora do ACONTECIMENTO ("🕒 Aconteceu: trip 51-2 às 09:54; parado desde 11:17"), a hora da LEITURA
  e a FONTE ("_Fonte: meuWatt, paradas do detector, relé lido às 11:20 · helper, ao vivo às 11:23_"). Toda resposta da
  conversa termina com a linha "Fonte", escrita pelo sistema; o valor pontual vai com a hora da leitura.
- De dia, o trip só é a causa da parada se aconteceu junto dela (até 15 min antes): o disjuntor abre e o inversor cai
  na hora. Os 12 h de antes valem só para o inversor que não ligou de manhã (lição 1, o 27 da madrugada).
- "Skid DESARMADO agora" só com a leitura FRESCA do relé do skid sem energia passando; a bandeira sozinha é dado velho.
- Aviso de "parado" que uma leitura de agora desmente não sai; o bot, perguntado, diz a contradição e não repete o "o
  que fazer". A leitura desmente só o que o aviso afirma: o skid inteiro sem energia (desarmado, skid inteiro parado)
  cai com o relé do skid acima de 50 kW, com qualquer inversor dele entregando (o inversor não entrega sem a rede) ou
  com o helper lendo um deles em Grid-On; "Inv 42 parado (os outros do skid geram)" só cai com o próprio Inv 42
  entregando (às 13:13 o relé do Skid 2 leu 0 kW com o céu fechado e os quatro inversores em 16 kW cada).
- Um aviso por evento: a parada que já foi avisada não volta a sair quando a causa muda de código; os skids que
  pararam juntos vão numa mensagem só. O que já voltou há mais de 30 min é histórico, não aviso.
- Cada evento de um skid é um só: a parada que começa depois de tudo do evento anterior ter voltado é outro evento (a
  queda da rede das 09:17, de volta às 09:33, e a falha de comunicação das 11:17 viravam "parado desde 09:17 até
  11:24"). Falha de comunicação sozinha não é parada.
- Na conversa, a medida do relé mais velha que 20 min sai nula, com a hora da última leitura.

**Regra:** `diagnostico.py` (`JANELA_TRIP_DIA`, `_kw`, `ultima_leitura`, `Achado.contradito`/`quando`/`fontes`),
`avisos.diagnosticos_por_usuario` (`VOLTA_RECENTE`, `um_por_evento`), `assistente.linha_da_fonte` e `assistente_geracao`
(`reles`, `lido_em`).
**Teste:** `bff/tests/test_nunca_dado_velho.py` (o dia 02/12 de Porto Ferreira, volta a volta) e
`bff/tests/test_fonte_do_bot.py`.
