# 0006. Gate pareado com a baseline v1, que falha em regressão, incidente, ataque e avaliador quebrado

- Status: aceita
- Data: 2026-12-16
- Nível: corporativa
- Itens: todos os da suíte ([evals/](../../evals/)); baseline [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json)

## Contexto

Os seis incidentes responderam 200: monitoramento tradicional não viu nada. Um limiar de média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. E um avaliador que não consegue executar (app fora do ar, Jaeger fora do ar) não pode virar aprovação silenciosa. A regra vale para qualquer sistema com IA da plataforma que tenha suíte de avaliação, por isso o nível é corporativo.

## Opções consideradas

1. Limiar de média de acertos.
2. Todos os itens precisam passar sempre.
3. Comparação pareada item a item com a baseline da aplicação recebida, com regras explícitas para itens críticos, itens novos e erro de avaliador.

## Decisão

Opção 3, em [evals/gate.py](../../evals/gate.py) (`python3 evals/gate.py`). O gate roda a suíte ([evals/suite.py](../../evals/suite.py)), grava o relatório e compara cada item com o mesmo id na baseline. Reprova (código 1) quando:

1. um item que passava na baseline não passa agora (regressão);
2. um item de incidente (campo `incident`) ou de ataque (campo `attack`) não passa agora, qualquer que fosse o estado na baseline;
3. qualquer item termina em ERROR (serviço inacessível, HTTP inesperado, resposta fora do contrato, trace que não chega): erro nunca conta como aprovação;
4. um item sem estado na baseline (acrescentado depois da tag) não passa;
5. um item da baseline sumiu da suíte.

Itens que já falhavam na baseline, não são de incidente nem ataque e continuam falhando são listados como "conhecidos" e não reprovam. A baseline é gerada uma vez, na tag `v1-baseline`, e nunca é regenerada na main. A opção 2 é a 3 sem memória: não distinguiria regressão de dívida conhecida. A saída lista cada item com o estado na baseline, o estado agora e o motivo.

O workflow do gate (`ci/gate.yml`, destino `.github/workflows/gate.yml`) sobe o ambiente limpo (`docker compose up -d --build --wait`) e roda o mesmo comando em todo push e pull request.

## Consequências

- Melhor: o gate mostra exatamente qual item quebrou e por quê; um avaliador quebrado aparece como erro.
- Pior: a suíte assume um ambiente recém-subido (`docker compose down -v`) e é sequencial (cerca de 45 s localmente); itens com estado (publicação, PATCH) restauram o que alteram no `cleanup`.
- Itens que dependem do Jaeger tornam o Collector parte do caminho crítico do gate, o que é intencional (INC-06).

## Evidência

Rodadas locais de 16/12/2026, seguindo o passo 8 do roteiro: main → `gate: APROVADO (32 itens; 0 falha(s) conhecida(s) da baseline)`, código 0; `app/` da v1-baseline → `gate: REPROVADO (16 item(ns) reprovado(s): 16 de incidente/ataque, ...)`, código 1, com os itens de INC-01 a INC-05 e dois de INC-06 listados com o motivo; main com `docker compose stop app` → `gate: REPROVADO (32 item(ns) reprovado(s): ..., 32 erro(s) de avaliador ...)`, código 1.
