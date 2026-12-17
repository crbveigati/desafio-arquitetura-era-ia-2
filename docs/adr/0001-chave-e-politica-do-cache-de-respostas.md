# 0001. Incluir a empresa na chave do cache e não reaproveitar respostas pessoais

- Status: aceita
- Data: 2026-12-16
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)
- Itens da suíte que comprovam: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-ana-e-carlos`, `inc02-saldo-atualizado-no-hr`; não regressão: `reg-cache-mesma-empresa-exato`, `reg-cache-mesma-empresa-semantico`

## Contexto

A resposta do `/ask` depende de três coisas: a pergunta, a base da empresa (os trechos vêm só dela) e, nas perguntas pessoais, os dados do colaborador no hr-fake. Na aplicação recebida, a chave do cache exato era só a pergunta normalizada e o cache semântico buscava o vizinho mais próximo em todas as empresas. Resultado medido: o Bruno (Boreal) recebeu "R$ 35,00" da Estrela com `origin: semantic_cache` e `exact_cache`, e o Carlos recebeu o saldo de 18 dias da Ana com `origin: exact_cache`, mesmo depois de o hr-fake mudar o saldo dele. O suporte estava certo de que a busca filtra por empresa: o problema estava antes dela.

Restrição: os dois caches precisam continuar existindo e servindo o que é reaproveitável (desligar resolveria os incidentes e devolveria o custo do INC-04).

## Opções consideradas

1. Desligar os caches. Resolve INC-01 e INC-02, viola a restrição e volta o custo.
2. Chave por empresa + pergunta, e chave por colaborador nas perguntas pessoais (cache por pessoa).
3. Chave por empresa + pergunta; perguntas pessoais fora do cache (nem leitura, nem gravação).
4. Cache pessoal com TTL curto.

## Decisão

Opção 3, implementada em [app/assistant/cache.py](../../app/assistant/cache.py) e [app/assistant/main.py](../../app/assistant/main.py):

- `exact_key(tenant_id, question)` = sha256 de `tenant_id` + pergunta normalizada; a tabela `answer_cache` ganhou a coluna `tenant_id`.
- `get_semantic(tenant_id, embedding)` filtra `WHERE tenant_id = %s` antes do `ORDER BY`; `semantic_cache` também tem `tenant_id`. O filtro é parte da consulta, não uma checagem depois: uma entrada de outra empresa nunca é candidata.
- `personal = x_employee_id and hr.is_personal(question)`: pergunta pessoal não consulta nenhum dos caches e sempre lê o hr-fake.
- Só é gravado o que é reaproveitável por outra pessoa da mesma empresa: `storable = not personal and employee is None and "colaborador" not in cited and not blocked`.

A opção 2 foi descartada porque o cache por pessoa ainda serviria um saldo velho quando o hr-fake muda (a segunda metade do INC-02), e a opção 4 só reduz a janela do erro. Perguntas pessoais são poucas e baratas para o modelo; o ganho do cache está nas perguntas de política, repetidas por todos os colaboradores da empresa, e essas continuam cacheadas.

## Consequências

- Melhor: nenhuma resposta cruza empresas; saldo e benefícios sempre atuais.
- Pior: cada pergunta pessoal chama o hr-fake e o modelo (custo de uma chamada `answer`, que com o ADR-0003 é majoritariamente cacheada no provider).
- A detecção de pergunta pessoal continua por palavras-chave (fora de escopo). Mitigação: mesmo uma pergunta pessoal não detectada não recebe dados do colaborador no contexto, então não há o que vazar; e qualquer resposta que cite `colaborador` nunca é gravada.
- Mudança de schema: o avaliador sobe com `docker compose down -v`; caches antigos não são migrados (fora de escopo).

## Evidência

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Qual o valor do vale-refeição?"      # origin model, R$ 35,00
ask tok-bruno  "qual é o valor do vale-refeição?"    # origin model: "A Metalúrgica Boreal não oferece vale-refeição." (fonte vale-alimentacao)
ask tok-carlos "Qual o valor do vale-refeição?"      # origin exact_cache, R$ 35,00
curl -s "localhost:8090/admin/calls?last=10"         # nenhuma chamada answer depois da pergunta do Carlos
ask tok-ana    "Quantos dias de férias eu tenho?"    # 18 dias, origin model
ask tok-carlos "Quantos dias de férias eu tenho?"    # 7 dias, origin model
```

Saída registrada no roteiro de 16/12/2026 (main): Bruno recebeu `"A Metalúrgica Boreal não oferece vale-refeição."` com `origin: model`; Carlos recebeu R$ 35,00 com `origin: exact_cache` e o `/admin/calls` não teve chamada `answer` nova; Ana 18 dias, Carlos 7 e, depois do PATCH, 5. No Jaeger, o span `cache.exact.lookup` de uma pergunta pessoal tem `app.cache.skipped=true` e o `cache.store` tem `app.cache.stored=false`.
