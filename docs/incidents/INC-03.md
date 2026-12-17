# INC-03: benefício revogado continua sendo oferecido

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

Ambiente: aplicação recebida (commit base `465b4ef`), subida limpa com `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait` e `POST /admin/reset` no provider-fake e no hr-fake. Saídas abaixo copiadas da execução de reprodução de 16/12/2026.

## Reprodução

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"              # pergunta já feita
ask tok-ana    "Como funciona o auxílio academia da empresa?"   # pergunta nova
docker compose exec -T postgres psql -U vereda -d vereda -c "select tenant_id, doc_id, count(*) from chunks group by 1,2 order by 1,2"
# versão alterada
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## Observado

```
tok-ana    -> "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário." origin model
DELETE     -> {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
GET        -> lista sem auxilio-academia
tok-carlos -> mesma resposta, sources [auxilio-academia], "origin":"exact_cache"
tok-ana    -> mesma resposta, sources [auxilio-academia], "origin":"model"   <- pergunta nova, chegou ao modelo
chunks     -> estrela | auxilio-academia | 2                                   <- trechos órfãos no índice
tok-bruno  -> "... R$ 150,00 ..." origin model
POST       -> {"doc_id":"home-office","reindex":{"indexed":["home-office"],...}}
tok-daniela-> "... R$ 150,00 ...", "origin":"exact_cache"                      <- versão nova ignorada
```

Duas causas, uma em cada metade do relato: a pergunta nova chegou ao modelo e ainda recebeu o trecho revogado (índice), e a pergunta repetida nem chegou ao modelo (cache).

## Causa no código

1. [app/assistant/knowledge.py](../../app/assistant/knowledge.py), `reindex` (versão da tag `v1-baseline`): percorre só os documentos que existem e reindexa os alterados. Os trechos de um `doc_id` que deixou de existir nunca são apagados:

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute("SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", ...)}
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash: ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
```

2. [app/assistant/main.py](../../app/assistant/main.py), `publish_document` e `revoke_document`: mudam a base e reindexam, mas não fazem nada com as respostas já derivadas dela em `answer_cache` e `semantic_cache`.

## Correção

[ADR-0002: invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md): a reindexação remove trechos órfãos e de versões antigas, e qualquer mudança na base de uma empresa invalida as respostas cacheadas daquela empresa.

## Itens da suíte

- `inc03-academia-revogada-pergunta-repetida`
- `inc03-academia-revogada-pergunta-nova`
- `inc03-versao-alterada-substitui`
