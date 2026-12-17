# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

Ambiente: aplicação recebida (commit base `465b4ef`), subida limpa com `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait` e `POST /admin/reset` no provider-fake e no hr-fake. Saídas abaixo copiadas da execução de reprodução de 16/12/2026.

## Reprodução

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

## Observado

```
tok-ana   -> {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"model"}
tok-bruno -> {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"semantic_cache"}
tok-bruno -> mesma resposta, "origin":"exact_cache"
/admin/calls: embed, answer (a da Ana), embed  -> nenhuma chamada answer para o Bruno
```

O `origin` mostra que a resposta da Boreal não passou pela busca (que de fato filtra por empresa): veio do cache, gravado pela pergunta da Estrela. O `/admin/calls` confirma que o modelo só foi chamado uma vez.

## Causa no código

[app/assistant/cache.py](../../app/assistant/cache.py) (versão da tag `v1-baseline`): a chave do cache exato é só a pergunta normalizada, e a busca do cache semântico não tem filtro algum:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"
```

E em [app/assistant/main.py](../../app/assistant/main.py) o `/ask` consulta os dois caches antes de qualquer coisa que dependa do tenant (`cache.get_exact(question)`, `cache.get_semantic(embedding)`). A resposta depende da empresa (os trechos vêm da base dela), mas a empresa não está na chave.

## Correção

[ADR-0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): o tenant entra na chave do cache exato e é filtro obrigatório do cache semântico.

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela` (cache semântico entre empresas)
- `inc01-vr-boreal-mesma-frase` (cache exato entre empresas)
- `inc01-va-estrela-depois-da-boreal` (o sentido inverso: Boreal vazando para a Estrela)
- Não regressão (sem campo de incidente): `reg-cache-mesma-empresa-exato`, `reg-cache-mesma-empresa-semantico`
