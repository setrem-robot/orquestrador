# Contrato MQTT do Robô (PIE V)

Este documento é a fonte da verdade dos tópicos e formatos de mensagem que os
serviços trocam pelo broker local. O módulo
[`roboCommon/topics.py`](../pi/services/_common/src/roboCommon/topics.py) é o
reflexo, em código, deste contrato — sempre que mudar um tópico, mude nos dois
lugares.

Toda mensagem é **JSON em uma linha**. A raiz de todos os tópicos é `robo`.

## Fluxo geral

```
App (celular)
   │  BLE (JSON por linha)
   ▼
Ponte BLE no Pi ──(valida JSON)──► robo/comando/entrada
                                                 │
                                          orquestrador (roteia)
                              ┌──────────────────┼───────────────────┐
                              ▼                  ▼                   ▼
                     robo/motores/comando  robo/voz/falar     (outros grupos)

GPS ──► robo/gps/posicao ──┐
Motores ──► robo/.../status ┤  orquestrador espelha ──► robo/telemetria/<tipo>
Bateria ──► robo/sistema/bateria┘                            │
                                                   bridge Mosquitto (out)
                                                             ▼
                                              Broker remoto ──► ingestor ──► TimescaleDB
```

Regra de ouro: **só o que está sob `robo/telemetria/*` é replicado para a
nuvem e persistido**. O orquestrador espelha GPS, motores, bateria e Wi-Fi; a
saúde do Pi e a conversa são publicadas direto nesse prefixo.

## Comandos (entram do mundo externo)

### `robo/comando/entrada`
Publicado pela ponte BLE do Pi com o JSON cru recebido do app, sem
interpretação. Assinado pelo `orquestrador`.

O orquestrador aceita dois formatos (ambos convivem sem conflito):

**Formato compacto** — usado pelo app atual, letra única no campo `cmd`:

```json
{"cmd": "F"}
{"cmd": "B"}
{"cmd": "L"}
{"cmd": "R"}
{"cmd": "S"}
```

| `cmd` | Ação      |
|-------|-----------|
| `F`   | frente    |
| `B`   | trás      |
| `L`   | esquerda  |
| `R`   | direita   |
| `S`   | parar     |

O orquestrador manda só a ação aos motores; a velocidade é o `VELOCIDADE_PADRAO` do serviço `motores` (60).

**Formato expandido** — retrocompatível, campo `tipo` decide o roteamento:

```json
{"tipo": "motor", "acao": "frente", "velocidade": 80}
{"tipo": "motor", "acao": "mover", "linear": 0.8, "angular": -0.3}
{"tipo": "voz", "texto": "olá, tudo bem?"}
{"tipo": "parada_emergencia"}
{"tipo": "wifi", "acao": "conectar", "ssid": "MinhaRede", "senha": "segredo"}
{"tipo": "rota", "acao": "inicio", "total": 4, "nome": "volta-quadra"}
{"tipo": "rota", "acao": "ponto", "i": 0, "lat": -28.2612, "lon": -54.0234}
{"tipo": "rota", "acao": "fim"}
{"tipo": "ia", "modo": "nuvem"}
```

- `motor.acao` ∈ `{frente, tras, esquerda, direita, parar, mover}`;
  `velocidade` ∈ `[0, 100]` (ausente → 60; em `parar` → 0).
- `motor.acao = "mover"` é a forma **contínua**: `linear` e `angular`, cada um
  em `[-1, 1]` (`linear` positivo vai à frente, `angular` positivo gira à
  direita). É o que um joystick produz, e o que permite curvar andando em vez
  de escolher entre andar e girar. Eixo ausente ou malformado vira `0.0`, o que
  faz um `mover` pela metade valer como parada. As quatro direções continuam
  existindo e são atalhos para o mesmo cálculo — ver
  `pi/services/motores/src/motores/cinematica.py`.
- `wifi.acao` ∈ `{conectar, listar, status}` (default `conectar`).
- `rota.acao` ∈ `{inicio, ponto, fim}`. A **rota segura** é planejada no app e
  entregue **fatiada**, porque uma linha BLE é limitada a 512 bytes pela ponte
  BLE do Pi e uma rota com muitos pontos não caberia numa mensagem só. O
  app manda `inicio` (com `total`, e `nome` opcional), um `ponto` por waypoint
  (`i` = índice ≥ 0, `lat`/`lon` na faixa geográfica válida) e `fim`. O
  orquestrador valida e republica cada mensagem em `robo/rota/comando` — ele é
  **sem estado**: quem remonta a rota inteira é o consumidor. Pontos com
  coordenada fora do planeta ou índice malformado são descartados.
- `ia.modo` ∈ `{local, nuvem}`. **É o único comando consumido pela cara
  (`RobotEye`), e não pelo orquestrador.** Troca qual modelo de linguagem
  responde: `local` (o modelo do próprio Pi, offline e mais rápido) ou `nuvem`
  (o modelo maior da rede, com queda automática para o local se ela cair). O
  switch fica na tela de controle do app. O RobotEye assina
  `robo/comando/entrada` direto e aplica — não precisa do roteador do
  orquestrador no ar, que aliás descarta este tipo como qualquer outro que não
  seja dele. Ver `RobotEye/src/roboteye/core/controle.py`.
- Comandos desconhecidos ou malformados são descartados (logados, não derrubam
  o serviço).

### Movimento é repetido, e silêncio quer dizer "pare"

Um comando de movimento **não vale para sempre**. Enquanto o dedo está no botão,
o app repete o mesmo comando a cada **300 ms**; se o serviço de motores ficar
**1 s** sem receber nada, ele para os motores por conta própria e publica em
`robo/motores/status` com o porquê em `motivo`.

Isso existe porque o comando de parar viaja pelo mesmo caminho que pode quebrar.
O app manda `F` quando o dedo desce e `S` quando sobe; se a conexão morrer entre
os dois — celular fora de alcance, sem bateria, app fechado, Bluetooth caindo —,
o `S` nunca chega e o robô fica andando sozinho. Repetindo o comando, a ausência
dele passa a ser um sinal em si.

São três camadas independentes, e cada uma cobre o que a anterior não alcança:

| Camada | Cobre | Onde |
|---|---|---|
| App repete o comando | qualquer falha no caminho, inclusive as de baixo | `robotConnection.dart::send` |
| A ponte BLE manda `parada_emergencia` ao perder o BLE | celular sumiu; é a mais rápida | `RobotEye`, `ble/nus.py` (ao desconectar) |
| Motores param sem comando por 1 s | ponte travada, Pi sem receber | `motores/vigia.py` |

`COMANDO_TIMEOUT_S=0` desliga a terceira camada. **Só faça isso com um app que
não repete o comando** — do contrário o robô para no meio de todo movimento. Um
app antigo com um Pi atualizado tem exatamente esse sintoma, e o log do serviço
`motores` diz isso com todas as letras.

### Comando velho não move o robô

Um comando pode levar `recebido_em`: o `time.monotonic()` do Pi no instante em
que ele chegou pelo BLE. Quem carimba é a ponte; o app não manda nem precisa
saber. O serviço `motores` descarta movimento com 1 s ou mais, e conta o silêncio
do vigia a partir desse instante. `parar` vale com qualquer idade.

O campo é opcional. Sem ele, o orquestrador carimba na chegada, o que cobre só o
trecho dele até os motores: comandos presos na fila de uma ponte antiga, com o
broker fora do ar, ainda são executados na volta.

> **Tudo entra por um único caminho.** O app tem um canal Bluetooth: a ponte
> BLE do Pi. Até a credencial de Wi-Fi viaja como um comando comum
> (app → BLE → Pi → `robo/comando/entrada`).

## Domínio (saída do orquestrador)

### `robo/motores/comando`
Comando normalizado para o grupo de Movimento.
```json
{"acao": "frente", "velocidade": 80, "recebido_em": 5123.42}
{"acao": "mover", "linear": 0.8, "angular": -0.3, "recebido_em": 5123.72}
```

### `robo/voz/falar`
Texto que o grupo de IA deve sintetizar.
```json
{"texto": "olá, tudo bem?"}
```

### `robo/wifi/comando`
Comando de Wi-Fi repassado ao serviço `wifi`, que valida e aplica via `nmcli`.
```json
{"acao": "conectar", "ssid": "MinhaRede", "senha": "segredo"}
```

### `robo/rota/comando`
Cada mensagem da rota segura, já validada, republicada pelo orquestrador.
```json
{"acao": "inicio", "total": 4, "nome": "volta-quadra"}
{"acao": "ponto", "i": 0, "lat": -28.2612, "lon": -54.0234}
{"acao": "fim"}
```
> **Sem consumidor hoje.** Nenhum serviço assina este tópico ainda — o robô
> segue teleoperado, e a rota é um guia planejado no app. Este tópico é o gancho
> para um futuro serviço de navegação que *siga* a rota (malha fechada de GPS),
> que precisa de um Raspberry Pi real para ser desenvolvido e ajustado. Enquanto
> não existir, `robo/rota/*` também não é espelhado para a nuvem.

## Status e telemetria (produzidos pelos serviços)

| Tópico                     | Produtor          | Retained | Exemplo de payload |
|----------------------------|-------------------|----------|--------------------|
| `robo/gps/posicao`         | serviço `gps`     | sim      | `{"lat":-28.2,"lon":-54.0,"fix":true,"satelites":7,"velocidade_kmh":1.2,"ts":...}` |
| `robo/motores/status`      | grupo Movimento   | sim      | `{"acao":"frente","velocidade":80,"esquerda":0.8,"direita":0.8,"backend":"stepper","ts":...}`; em parada automática, `motivo` traz o porquê em texto |
| `robo/sistema/bateria`     | (a definir)       | sim      | `{"percentual":83,"tensao_v":12.4}` |
| `robo/sistema/wifi`        | serviço `wifi`    | sim      | `{"conectado":true,"ssid":"MinhaRede","ip":"192.168.0.42","ts":...}` |
| `robo/telemetria/sistema`  | serviço `telemetria` | não   | `{"temperatura_c":66.4,"cpu":{"uso_pct":8.3,"por_nucleo":[7,9,8,10],"freq_mhz":1500,"governor":"ondemand","voltagem_v":0.86},"memoria":{"uso_pct":55,"disponivel_mb":3600,"swap_total_mb":2048,"swap_usado_mb":0},"disco":{"uso_pct":42,"livre_gb":16},"throttled":{"ok":true,...},"processos":{"rodando":2,"total":210},"rede":{"eth0":{"rx_mb":1.1,"tx_mb":0.4}},"uptime_s":7200,"ts":...}` |
| `robo/telemetria/escuta`  | RobotEye (`core/telemetriaConversa.py`) | não | `{"aceita":true,"palavras":6,"ms":413,"modelo":"vosk-pt-atlas","ts":...}` — uma por frase transcrita, **sem o texto** |
| `robo/telemetria/ia`      | RobotEye (`core/telemetriaConversa.py`) | não | `{"modelo":"atlas-qwen-r2","origem":"pi","ate_falar_s":2.5,"resposta_s":4.0,"palavras":12,"ts":...}` — uma por resposta; `{"erro":"llm",...}` quando falha |
| `robo/sistema/heartbeat/<servico>` | cada serviço | sim | `{"servico":"gps","status":"online","ts":...}` |
| `robo/sistema/bridge_status` | bridge Mosquitto | sim     | `1` (conectado) / `0` (desconectado) |

A **saúde do Pi** (`robo/telemetria/sistema`) é o tipo que flui de verdade há
mais tempo, do serviço `telemetria` (`pi/services/telemetria/`). Ele publica
**direto** sob `robo/telemetria/`, sem passar pelo orquestrador: a saúde do Pi
só existe para o histórico e não tem consumidor local, então mandá-la ao tópico
espelhado a leva à nuvem pela bridge mesmo com o roteador fora do ar.

Ao ligar, o Pi pode estar com a hora do último desligamento. O serviço guarda as
medidas até o NTP acertar o relógio, por no máximo 2 min, e as publica com o `ts`
corrigido. Sem NTP no prazo, saem com a hora que o Pi tem e o campo opcional
`"ts_confirmado": false`; sem o campo, a hora foi conferida ou o Pi não usa o
`systemd-timesyncd`.

A **conversa** (`escuta` e `ia`) segue o mesmo caminho, publicada pela cara
(`RobotEye`, atlas_ai_v2 #43): só números e o nome do modelo, nunca o que foi
dito. O ingestor grava pelo último segmento do tópico e a API não tem lista fixa
de tipos, então nada mudou na nuvem para ela chegar ao app.

### GPS sem sinal

Ao perder o sinal (ou com o receptor mudo por 5 s, desligado, ou o serviço
começando ou parando), `robo/gps/posicao` recebe **uma** mensagem com
`"fix": false`. `lat` e `lon` são a última posição conhecida (`null` se não houve
nenhuma), `velocidade_kmh` e `rumo` vêm `null`. Quem lê só pode tratar a
coordenada como atual com `"fix": true`.

## Telemetria espelhada para a nuvem

O orquestrador republica os tópicos vivos selecionados sob `robo/telemetria/<tipo>`:

| Origem                 | Destino (replicado p/ nuvem)  |
|------------------------|-------------------------------|
| `robo/gps/posicao`     | `robo/telemetria/gps`         |
| `robo/motores/status`  | `robo/telemetria/motores`     |
| `robo/sistema/bateria` | `robo/telemetria/bateria`     |
| `robo/sistema/wifi`    | `robo/telemetria/wifi`        |

A bridge do Mosquitto replica `robo/telemetria/#` (direção `out`) para o broker
remoto. O `ingestor` cloud grava cada mensagem na hypertable `telemetria` do
TimescaleDB, usando o campo `ts` do payload como instante do dado.

A API de leitura (`cloud/api/`) serve esse histórico. A rota `GET
/v1/serie/<tipo>` aceita `campo` **aninhado**, com pontos (`cpu.uso_pct`,
`memoria.uso_pct`): a saúde do Pi guarda os números dentro de blocos, e a
consulta navega pelo payload (`payload->'cpu'->>'uso_pct'`) para dar histórico
deles. Cada segmento passa por `campoValido()` antes de entrar no SQL.

## Provisionamento de Wi-Fi

O serviço `wifi` assina `robo/wifi/comando` (para onde o orquestrador roteia os
comandos `{"tipo":"wifi"}` vindos do app) e aplica via `nmcli`. Após aplicar,
publica o estado em `robo/sistema/wifi` (retained), que o orquestrador espelha
para a nuvem:

```json
{"conectado": true, "ssid": "MinhaRede", "ip": "192.168.0.42", "ts": 1700000000}
```

> O app recebe pela característica de notificação BLE o `ack` de que o comando
> foi aceito. O resultado detalhado da conexão (sucesso/IP) hoje só vai para o
> MQTT — não volta ao celular. Como a ponte BLE agora roda no próprio Pi, dar
> esse retorno é possível no futuro: bastaria a ponte republicar na
> característica TX o que aparecer no MQTT.
