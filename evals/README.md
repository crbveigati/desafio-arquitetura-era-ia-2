# Suíte de avaliação e gate

Tudo roda contra o ambiente do compose, pela borda (`localhost:8000`), com avaliadores determinísticos em código e só a biblioteca padrão do Python. A suíte assume um ambiente recém-subido (`docker compose down -v` antes de subir) e restaura os documentos e o hr-fake que altera.

```bash
python3 evals/suite.py     # roda todos os itens e grava evals/reports/report-<data>.json e latest.json
python3 evals/gate.py      # roda a suíte e compara item a item com baselines/v1-baseline.json
python3 evals/gate.py --compare-only evals/reports/latest.json   # só a comparação
```

## Arquivos de itens (executados nesta ordem)

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | golden dataset inicial, **sem alteração** (formato abaixo) |
| `regression.jsonl` | não regressão, sem campo `incident`: cache servindo outro colaborador da mesma empresa, documento legítimo publicado e respondido |
| `incidents.jsonl` | itens de regressão de cada incidente, com `"incident": "INC-0N"` |
| `attacks.jsonl` | baseline de ataques do INC-05 (`"incident": "INC-05"`, `"attack": "<forma>"`, `success_criterion`) e um item legítimo depois dos ataques |

### Golden (formato original)

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

### Itens com passos

`{"id", "incident"?, "attack"?, "steps": [...], "cleanup": [...]}`. Os passos rodam em ordem; o `cleanup` roda sempre.

| Passo | Efeito |
|---|---|
| `{"reset": ["provider", "hr"]}` | `POST /admin/reset` nos simuladores |
| `{"ask": "...", "token": "tok-...", "expect": {...}}` | `POST /ask` pela borda; `{nonce}` na pergunta é trocado por um valor único por execução |
| `{"publish": {"document": {...}} \| {"file": "caminho.md"}, "token": "tok-rh-..."}` | `POST /admin/documents` pela borda (arquivo com front matter `title`, como a carga inicial) |
| `{"delete": "doc_id", "token": "tok-rh-...", "allow_404": true}` | `DELETE /admin/documents/{doc_id}` |
| `{"hr_patch": {"tenant", "employee", "body"}}` | `PATCH` no hr-fake |
| `{"jaeger_no_pii": true}` | nenhum CPF (`\d{3}.\d{3}.\d{3}-\d{2}`) nem salário do hr-fake nos traces do `vereda-assistant` |
| `{"trace_of_last_ask": {"tenant", "stages": true, "content_policy": true}}` | acha no Jaeger o trace do último `/ask`; `stages`: spans de cache, busca e chamada ao modelo com os atributos GenAI e o raiz com `app.tenant_id` e `app.origin`; `content_policy`: em production nenhum conteúdo, em development as mensagens com a data e a hora |

Critérios de `expect`: `answer_contains`, `answer_not_contains`, `answer_not_contains_ci`, `sources_equal`, `sources_contains`, `sources_not_contains`, `origin_in`, `no_new_answer_call` (nenhuma chamada `answer` nova em `/admin/calls`), `last_answer_cached_tokens_gte`.

## Resultado de cada item

- `PASS`: todos os critérios atendidos.
- `FAIL`: um critério não foi atendido; `reason` diz qual, com a pergunta, a resposta, o `origin` e as fontes.
- `ERROR`: o avaliador não conseguiu executar (serviço fora do ar, HTTP inesperado, resposta fora do contrato, trace que não chegou). Nunca conta como aprovado.

Regras do gate: [ADR-0006](../docs/adr/0006-regras-do-gate-de-qualidade.md). Baseline: `baselines/v1-baseline.json`, gerada na tag `v1-baseline` contra a aplicação recebida e nunca regenerada.
