# 0002. Reindexar por reconciliação e invalidar as respostas da empresa quando a base muda

- Status: aceita
- Data: 2026-12-16
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)
- Itens da suíte que comprovam: `inc03-academia-revogada-pergunta-repetida`, `inc03-academia-revogada-pergunta-nova`, `inc03-versao-alterada-substitui`

## Contexto

O índice (`chunks`) e os dois caches de resposta são estado derivado dos documentos. Na aplicação recebida, `reindex` percorria só os documentos existentes: o `auxilio-academia` removido ficava com 2 trechos órfãos em `chunks` (consulta registrada no INC-03), então uma pergunta nova chegava ao modelo e recebia o trecho revogado (`origin: model`, R$ 80,00). E as respostas já cacheadas continuavam sendo servidas (`origin: exact_cache`), inclusive depois de o RH publicar uma versão nova do home office (R$ 150,00 em vez de R$ 200,00). Remover os trechos resolve metade; a outra metade é tudo o que foi derivado deles.

## Opções consideradas

1. Apagar só os trechos do documento removido, no `DELETE`.
2. Reindexação por reconciliação (o índice passa a ser função da tabela `documents`), mais invalidação das respostas cacheadas da empresa a cada mudança na base.
3. Versão da base na chave do cache (a chave muda e as entradas velhas ficam inalcançáveis).
4. Invalidação seletiva: só as respostas que citam o documento alterado.
5. TTL nos caches.

## Decisão

Opção 2, em [app/assistant/knowledge.py](../../app/assistant/knowledge.py) (`reindex`) e [app/assistant/main.py](../../app/assistant/main.py) (`refresh_derived`):

- `reindex` compara o que está indexado com o que existe: documento novo ou alterado tem os trechos antigos apagados e os novos inseridos; documento sem mudança é pulado; trechos de `doc_id` que não existe mais são apagados (`removed` no resumo). Rodar duas vezes dá o mesmo índice (idempotente). A assinatura do índice inclui a versão da política de conteúdo (ADR-0004), então mudar a política também reindexa.
- `refresh_derived(tenant_id)` é chamado por `POST` e `DELETE /admin/documents`: primeiro reindexa, depois `cache.invalidate_tenant` apaga as respostas daquela empresa em `answer_cache` e `semantic_cache` (a resposta traz `cache_invalidated`). Invalidar depois de reindexar evita que uma pergunta no meio do caminho grave de novo uma resposta do índice antigo.

A invalidação seletiva (4) foi descartada porque a mudança na base também altera respostas que não citam o documento: um "Não encontrei" gravado antes de o RH publicar o refeitório continuaria sendo servido, e uma pergunta respondida por outro documento poderia passar a ter o novo como melhor trecho. A opção 3 deixaria lixo crescendo no banco sem ganho de corretude; TTL (5) mantém a resposta errada pela duração do TTL.

## Consequências

- Melhor: nenhuma resposta cita ou repete documento removido; versão nova vale na hora, inclusive para pergunta já feita.
- Pior: cada publicação esvazia o cache da empresa inteira; as próximas perguntas de política voltam ao modelo uma vez. Publicações são raras (o RH publica por painel) perto do volume de perguntas, então o custo é pequeno; o custo de servir política revogada é o INC-03.
- A reindexação continua síncrona dentro da requisição do RH (adequado ao tamanho da base).

## Evidência

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"     # R$ 80,00
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{...,"removed":["auxilio-academia"],...},"cache_invalidated":4}
ask tok-carlos "Qual o valor do auxílio academia?"  # "Não encontrei essa informação nos documentos da sua empresa.", origin model
ask tok-ana "Como funciona o auxílio academia da empresa?"   # idem
docker compose exec -T postgres psql -U vereda -d vereda -c "select count(*) from chunks where doc_id='auxilio-academia'"   # 0
```

No roteiro de 16/12/2026 (main), a Daniela recebeu "R$ 200,00" (`origin: model`) logo depois da nova versão do `home-office`, para a mesma pergunta que o Bruno tinha feito com R$ 150,00.
