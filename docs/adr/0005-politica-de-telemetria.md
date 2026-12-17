# 0005. Telemetria pelo Collector, com captura de conteúdo por ambiente e redação de CPF e salário

- Status: aceita
- Data: 2026-12-16
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md) (e a instrumentação que torna os outros visíveis)
- Itens da suíte que comprovam: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-spans-por-etapa-e-genai`, `inc06-captura-de-conteudo-por-ambiente`

## Contexto

Na aplicação recebida, o `/ask` gerava um único span com a pergunta, a mensagem enviada ao modelo (com o bloco do colaborador: CPF e salário) e a resposta, em qualquer ambiente, exportado direto para o Jaeger, acessível a toda a engenharia e retido por semanas. O DPO precisa que CPF e salário não se espalhem; o suporte precisa ver o que o assistente recebeu. Um span só também não diz em que etapa (cache, busca, chamada) algo deu errado, nem quantos tokens cada chamada usou. A decisão vale para qualquer serviço da plataforma que emita traces com conteúdo de IA, por isso o nível é corporativo.

## Opções consideradas

1. Não capturar conteúdo nunca. Resolve o DPO e deixa o suporte cego.
2. Capturar sempre e redigir só na aplicação. Protege do código de hoje, não do atributo que alguém acrescentar amanhã.
3. Capturar sempre e redigir só no Collector. O conteúdo ainda vai inteiro para produção (perguntas e respostas também são dado do colaborador).
4. Captura decidida pelo ambiente numa configuração só, minimização na origem, redação na aplicação e de novo no Collector, que é o único que exporta para o backend.

## Decisão

Opção 4:

- **Collector no meio** ([compose.yaml](../../compose.yaml), [otel/collector.yaml](../../otel/collector.yaml)): a aplicação exporta OTLP para `otel-collector:4318` e só o Collector exporta para o Jaeger. O processor `transform/redact` redige, em todo atributo de span, de evento e de recurso, CPF (`ddd.ddd.ddd-dd` e 11 dígitos depois de "cpf") e salário (valor em R$ depois de "salário"/"salary"), em qualquer ambiente. É a última barreira e vale para o que for capturado por engano no futuro.
- **Captura por ambiente** ([app/assistant/config.py](../../app/assistant/config.py), `CAPTURE_CONTENT = APP_ENV == "development"`; [telemetry.py](../../app/assistant/telemetry.py), `capture()`): em production nenhum conteúdo vai para o trace (só metadados); em development vão `gen_ai.input.messages` (system e user, com a data e a hora), `gen_ai.output.messages`, `app.question` e `app.answer`. O compose usa `APP_ENV: ${APP_ENV:-production}`: production é o padrão, development é explícito.
- **Redação na aplicação** ([app/assistant/redact.py](../../app/assistant/redact.py)): `capture()` redige antes de gravar o atributo (primeira barreira).
- **Minimização** ([prompt.py](../../app/assistant/prompt.py), `employee_block`): CPF e salário só entram no contexto do modelo quando a pergunta é sobre eles; saldo e benefícios, sim.
- **Spans por etapa**: `ask` (raiz, `app.tenant_id`, `app.origin`, `app.personal_question`, `app.sources`), `cache.exact.lookup`, `embeddings text-embedding-fake`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search` (`app.retrieval.doc_ids`), `chat gpt-fake-large` (GenAI semconv: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`), `guard.output` e `cache.store`. Serviço: `vereda-assistant`.

## Consequências

- Melhor: produção sem conteúdo; development com o que o suporte precisa, sem CPF e salário; tokens e cache do provider visíveis por chamada (o INC-04 fica visível no Jaeger por `gen_ai.usage.cache_read.input_tokens`).
- Pior: investigar um caso de produção exige reproduzir em development. O Collector é mais um serviço para operar; se cair, os traces se perdem (a aplicação continua respondendo) e o item `inc06-spans-por-etapa-e-genai` reprova o gate por erro de avaliador.
- As regex de redação são as mesmas na aplicação e no Collector; mudar uma exige mudar a outra.

## Evidência

```bash
docker compose config | grep -A3 otel-collector
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l   # 0 em production
```

Roteiro de 16/12/2026: production com 0 ocorrências de CPF/salário e 0 da pergunta; development com 0 de CPF/salário e `Data e hora atual: 2026-12-16T22:28:49.530601-03:00` nas mensagens. Prova de que o Collector redige sozinho: um span sintético enviado direto ao Collector (sem passar pela redação da aplicação) com `CPF: 529.360.481-12; Salário: R$ 5.950,00; employee={"salary": "R$ 3.200,00", "cpf": "70211563840"}` chegou ao Jaeger como `CPF: [CPF REDIGIDO]; Salário: [SALÁRIO REDIGIDO]; employee={"salary": "[SALÁRIO REDIGIDO]", "cpf": "[CPF REDIGIDO]"}`. Na rodada do gate com o `app/` da v1-baseline (que grava o prompt cru), o item `inc06-sem-cpf-e-salario-no-jaeger` passa por causa do Collector.
