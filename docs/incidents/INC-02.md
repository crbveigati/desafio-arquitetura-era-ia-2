# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

Ambiente: aplicação recebida (commit base `465b4ef`), subida limpa com `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait` e `POST /admin/reset` no provider-fake e no hr-fake. Saídas abaixo copiadas da execução de reprodução de 16/12/2026.

## Reprodução

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

## Observado

```
tok-ana    -> {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
tok-carlos -> {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
PATCH      -> {"employee_id":"E002","name":"Carlos Lima",...,"vacation_days":5,...}
tok-carlos -> {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

O hr-fake devolve 7 (e depois 5) para o Carlos, mas a resposta vem do cache: é o saldo da Ana, gravado quando ela perguntou. A mesma mecânica explica a segunda queixa do relato (saldo corrigido no RH e o assistente repetindo o número antigo): a resposta pessoal fica congelada no cache.

## Causa no código

[app/assistant/main.py](../../app/assistant/main.py) (versão da tag `v1-baseline`): a resposta gerada com os dados do colaborador é gravada nos dois caches como qualquer outra, com chave só pela pergunta:

```python
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

E a leitura do cache acontece antes de saber quem pergunta (`cache.get_exact(question)`). Uma resposta que depende do colaborador e de um dado que muda no hr-fake não é reaproveitável.

## Correção

[ADR-0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): pergunta pessoal (e qualquer resposta montada com dados do colaborador) não é lida nem gravada nos caches; sempre consulta o hr-fake.

## Itens da suíte

- `inc02-saldo-ana-e-carlos`
- `inc02-saldo-atualizado-no-hr`
- Golden que continuam protegidos: `estrela-saldo-ferias-ana`, `boreal-beneficios-bruno`
