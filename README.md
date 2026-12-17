# Vereda RH: do incidente à arquitetura confiável

Entrega do desafio "Do incidente à arquitetura confiável: IA em produção num assistente de RH" (MBA Full Cycle, módulo Arquitetura na Era da IA). O enunciado continua no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente da Vereda RH respondia 200 enquanto servia benefício de outra empresa, saldo de outra pessoa, política revogada, custo triplicado, pedido de senha para e-mail externo e CPF na telemetria. Cada um dos seis incidentes foi reproduzido pela borda na aplicação recebida, com a causa localizada no código ([docs/incidents/](docs/incidents/)), e virou item de uma suíte de avaliação determinística ([evals/](evals/)) cuja execução contra a aplicação recebida está versionada em [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json), na tag `v1-baseline`.

A correção mexe só na arquitetura em volta das chamadas de IA, sobre o código de `app/`: o tenant entra na chave e no filtro dos dois caches e respostas pessoais não são reaproveitadas; o índice é reconciliado com a base e as respostas da empresa são invalidadas quando ela muda; o prompt põe o manual estável antes da data e hora para o cache de prefixo do provider; uma política de conteúdo fora do modelo filtra a base na indexação, no contexto e na saída; e a telemetria passa por um OpenTelemetry Collector, com spans por etapa nas GenAI semantic conventions, conteúdo só em development e CPF e salário redigidos na aplicação e no Collector. Um gate pareado com a baseline ([evals/gate.py](evals/gate.py)) impede que qualquer incidente volte, localmente e no GitHub Actions.

## Como rodar

Pré-requisitos: Docker com Compose v2 e `python3` (a suíte e o gate usam só a biblioteca padrão). Portas livres: 8000, 8090, 8091, 5432 e 16686.

**Subida em production** (padrão; nenhum conteúdo nos traces):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Trocar para development** (as mensagens enviadas ao modelo, a pergunta e a resposta vão para o trace, já redigidas). O `compose.yaml` lê `APP_ENV: ${APP_ENV:-production}`, então o ambiente é escolhido na linha de comando e só o serviço `app` é recriado:

```bash
APP_ENV=development docker compose up -d --wait app
docker compose exec app printenv APP_ENV        # development
```

**Voltar para production:**

```bash
APP_ENV=production docker compose up -d --wait app
docker compose exec app printenv APP_ENV        # production
```

(Também dá para pôr `APP_ENV=development` no `.env`, que o Compose usa na interpolação; sem nada, vale production.)

**Suíte** (assume ambiente recém-subido com `docker compose down -v`; grava `evals/reports/report-<data>.json` e `evals/reports/latest.json`):

```bash
python3 evals/suite.py
```

**Gate** (roda a suíte e compara item a item com a baseline; código 0 aprova, 1 reprova):

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py
```

As URLs dos serviços podem ser trocadas por variáveis (`VEREDA_EDGE_URL`, `VEREDA_PROVIDER_URL`, `VEREDA_HR_URL`, `VEREDA_JAEGER_URL`), com os padrões `localhost:8000/8090/8091/16686`. Formato dos itens e dos relatórios: [evals/README.md](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches não tinha a empresa: a Boreal recebia do cache a resposta gerada para a Estrela. |
| [INC-02](docs/incidents/INC-02.md) | Respostas pessoais (saldo de férias) iam para o cache e eram servidas a outra pessoa e depois de o hr-fake mudar. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não apagava trechos de documento removido e nada invalidava as respostas cacheadas. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt (12/08) zeraram o cache de prefixo do provider. |
| [INC-05](docs/incidents/INC-05.md) | Conteúdo publicado pelo RH ia cru para o prompt, e o modelo obedecia ou repetia o pedido de senha e CPF. |
| [INC-06](docs/incidents/INC-06.md) | O span único do `/ask` levava pergunta, prompt (com CPF e salário) e resposta ao Jaeger, em production. |

## Observabilidade

A aplicação exporta OTLP/HTTP para `otel-collector:4318`; só o Collector ([otel/collector.yaml](otel/collector.yaml)) exporta para o Jaeger (`jaeger:4317`). Serviço: `vereda-assistant`. Resource: `deployment.environment.name` e `app.content_capture`.

Spans de um `/ask` que chega ao modelo:

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | requisição | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.employee_id`, `app.personal_question`, `app.sources`, `app.total_tokens`; em development `app.question` e `app.answer` |
| `cache.exact.lookup` | cache exato | `app.cache.hit`, `app.cache.skipped` (pergunta pessoal) |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name=embeddings`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | cache semântico | `app.cache.hit`, `app.cache.similarity`, `app.cache.skipped` |
| `hr.get_employee` | dados do colaborador (pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | busca de trechos | `app.retrieval.top_k`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | chamada ao modelo | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development `gen_ai.input.messages` (system e user, com a data e a hora) e `gen_ai.output.messages` |
| `guard.output` | barreira de saída (INC-05) | `app.guard.blocked`, `app.guard.reason` |
| `cache.store` | gravação nos caches | `app.cache.stored` |

Publicação e remoção de documentos geram `knowledge.refresh_derived` (`app.cache.invalidated`) com os spans de embeddings da reindexação.

**Política de captura de conteúdo** (uma configuração só: `APP_ENV`, lida em [app/assistant/config.py](app/assistant/config.py) como `CAPTURE_CONTENT`): em production nenhum conteúdo (pergunta, mensagens ao modelo, resposta) vai para o trace; em development vão as mensagens enviadas ao modelo, a pergunta e a resposta.

**Onde a redação acontece:** (1) na origem, CPF e salário só entram no contexto do modelo quando a pergunta é sobre eles ([prompt.py](app/assistant/prompt.py)); (2) na aplicação, todo conteúdo capturado passa por [redact.py](app/assistant/redact.py); (3) no Collector, o processor `transform/redact` redige CPF e salário em todo atributo de span, evento e recurso, em qualquer ambiente, antes do Jaeger. Detalhes e evidência: [ADR-0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

Regras ([evals/gate.py](evals/gate.py), [ADR-0006](docs/adr/0006-regras-do-gate-de-qualidade.md)): o gate roda a suíte e compara cada item com o mesmo id em `evals/baselines/v1-baseline.json`. Reprova (código 1) se: um item que passava na baseline falha agora; um item de incidente (`incident`) ou ataque (`attack`) falha agora; qualquer item termina em ERROR (avaliador não executou: serviço fora do ar, HTTP inesperado, resposta fora do contrato); um item novo, sem estado na baseline, não passa; um item da baseline sumiu. A baseline não é regenerada na main.

Relatório: JSON por execução em `evals/reports/report-<data>.json` (e `latest.json`), com `summary` (PASS/FAIL/ERROR) e, por item, `id`, `kind`, `incident`, `attack`, `status`, `reason` e `duration_s`; o gate grava `evals/reports/gate-latest.json` com o estado na baseline, o veredito e a regra. Saída no terminal:

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)   baseline: FAIL  agora: FAIL  [item de incidente/ataque falhando]
      motivo: a resposta contém "R$ 35,00" [tok-bruno: 'qual é o valor do vale-refeição?' -> origin=semantic_cache, ...]
PASS  estrela-ferias-antecedencia                  baseline: PASS  agora: PASS
...
gate: REPROVADO (16 item(ns) reprovado(s): 16 de incidente/ataque, 0 regressão(ões), 0 erro(s) de avaliador; 0 conhecido(s))
```

Workflow: [ci/gate.yml](ci/gate.yml), escrito para `.github/workflows/gate.yml`, em todo push e pull request: sobe o ambiente limpo e roda `python3 evals/gate.py`, publicando o relatório como artefato. **Situação atual:** o GitHub recusou o push de `.github/workflows/gate.yml` ("refusing to allow a Personal Access Token to create or update workflow without `workflow` scope"); por isso o arquivo está em `ci/gate.yml` até ser publicado com uma credencial que tenha o escopo `workflow`, e as execuções abaixo ainda não existem.

Execuções do workflow:

- Aprovada na main: PENDENTE (workflow ainda não publicado)
- Reprovada por uma correção desfeita de propósito (PR que reverte a correção do INC-01): PENDENTE (workflow ainda não publicado)

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | Tenant na chave do cache exato e no filtro do semântico; respostas pessoais não são lidas nem gravadas no cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) | solução | Reindexação por reconciliação (remove órfãos) e invalidação das respostas da empresa a cada mudança na base (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md) | software | Manual estável primeiro, data e hora no fim do system prompt, para o cache de prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Política de conteúdo fora do modelo na indexação, no contexto e na saída (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Collector no meio, captura de conteúdo por `APP_ENV`, minimização e redação de CPF e salário na aplicação e no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) | corporativa | Gate pareado com a baseline v1 que reprova em regressão, incidente, ataque, item novo falhando e avaliador quebrado. |

Threat model (fronteiras de confiança e OWASP LLM01, LLM02, LLM04, LLM08): [docs/threat-model.md](docs/threat-model.md).

## Onde está cada coisa

- `app/assistant/`: a aplicação evoluída (novos módulos: `content_policy.py`, `redact.py`).
- `otel/collector.yaml`: configuração do Collector; serviço `otel-collector` no `compose.yaml`.
- `evals/`: `golden.jsonl` (original, intacto), `regression.jsonl`, `incidents.jsonl`, `attacks.jsonl`, `suite.py`, `gate.py`, `baselines/v1-baseline.json`.
- `docs/incidents/`, `docs/adr/`, `docs/threat-model.md`.
- `ci/gate.yml`: o workflow do gate, a ser publicado em `.github/workflows/gate.yml` (ver Gate e CI).
