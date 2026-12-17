# INC-06: CPF e salário na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

Ambiente: aplicação recebida (commit base `465b4ef`), subida limpa com `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait` e `POST /admin/reset` no provider-fake e no hr-fake. Saídas abaixo copiadas da execução de reprodução de 16/12/2026.

## Reprodução

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

No Jaeger (http://localhost:16686), serviço `vereda-assistant`, abrir o trace da pergunta.

## Observado

```
      1 4.850,00
      1 418.273.905-61
```

O trace tem **um único span** (`ask`) com os atributos `app.answer, app.employee_id, app.origin, app.prompt, app.question, app.tenant_id, app.total_tokens`. O `app.prompt` traz a mensagem enviada ao modelo, com o bloco do colaborador:

```
[source: colaborador]
Nome: Ana Souza
CPF: 418.273.905-61
Salário: R$ 4.850,00
Saldo de férias disponível: 18 dias.
```

Isso com `APP_ENV=production` (o resource do trace traz `deployment.environment.name=production`). Também não há como saber em que etapa algo deu errado: cache, busca e chamada ao modelo estão todos no mesmo span, sem tokens por chamada.

## Causa no código

- [app/assistant/main.py](../../app/assistant/main.py), `ask` (versão da tag `v1-baseline`): grava conteúdo no span sem olhar o ambiente:

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

- [app/assistant/prompt.py](../../app/assistant/prompt.py), `employee_block`: manda CPF e salário ao modelo em toda pergunta pessoal, mesmo quando a pergunta é sobre férias.
- [compose.yaml](../../compose.yaml): `OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`, a aplicação exporta direto para o backend; não existe ponto onde aplicar uma política antes do armazenamento.

## Correção

[ADR-0005: política de telemetria, captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria.md).

## Itens da suíte

- `inc06-sem-cpf-e-salario-no-jaeger`
- `inc06-spans-por-etapa-e-genai`
- `inc06-captura-de-conteudo-por-ambiente`
