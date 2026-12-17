# 0003. Colocar a parte estável do prompt primeiro e a data e hora depois dela

- Status: aceita
- Data: 2026-12-16
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)
- Itens da suíte que comprovam: `inc04-prefixo-no-cache-do-provider`; `inc06-captura-de-conteudo-por-ambiente` (em development, a data e a hora continuam nas mensagens)

## Contexto

O cache de prompt do provider é por match de prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, os tokens do prefixo (em blocos de 128) custam 10% (US$ 0,25/1M em vez de 2,50/1M) e não somam os 0,4 ms/token de latência. O manual do system prompt tem cerca de 1.400 tokens e é igual em toda chamada. Em 12/08 ([app/CHANGELOG.md](../../app/CHANGELOG.md)) a data e a hora passaram a ser a primeira linha das instruções; com microssegundos, a entrada de cada chamada diverge da anterior por volta do 30º caractere e o aproveitamento cai a zero. Medido na aplicação recebida: duas chamadas `answer` seguidas com 1.643 e 1.645 tokens e `cached_tokens = 0`, US$ 0,0045 cada. A data do salto no relato (12/08: de US$ 1,59 para US$ 5,43 por dia) é a do CHANGELOG.

Restrição: a feature de 12/08 continua; o modelo recebe a data e a hora em toda chamada.

## Opções consideradas

1. Tirar a data e a hora do prompt. Viola a restrição.
2. Arredondar a data (por dia ou hora) no início. Ainda quebra o prefixo a cada virada e muda o que o produto pediu (hora atual).
3. Manual estável primeiro, data e hora no fim do system prompt; a mensagem do usuário (pergunta e contexto, que variam) vem depois.
4. Data e hora numa terceira mensagem depois do contexto.

## Decisão

Opção 3, em [app/assistant/prompt.py](../../app/assistant/prompt.py): `system_prompt()` devolve `f"{MANUAL}\nData e hora atual: {now}"`. A entrada serializada começa com `<|system|>` + manual, idêntica em toda chamada, e o que varia (data e hora, pergunta, empresa, trechos) vem depois. A opção 4 teria o mesmo efeito no cache, mas muda o formato das mensagens que o provider espera (`TASK: answer` precisa ser a primeira linha da última mensagem do usuário); a 3 é a menor mudança.

Conta: prefixo comum de ~1.410 tokens → 1.408 tokens cacheados (11 blocos de 128). Custo de entrada de uma chamada de ~1.645 tokens cai de 1.645 × 2,50 = US$ 0,0041 para 237 × 2,50 + 1.408 × 0,25 = US$ 0,00094 (mais a saída, igual nos dois casos).

## Consequências

- Melhor: a partir da segunda chamada em 5 minutos, ~85% da entrada vem do cache do provider; custo por chamada `answer` medido cai de US$ 0,0045 para US$ 0,0013 e a latência cai.
- Regra para quem mexer no prompt: nada que varie por chamada entra antes do manual. Isso está no docstring de `system_prompt()` e o item `inc04-prefixo-no-cache-do-provider` reprova o gate se alguém quebrar.
- O manual precisa continuar acima de 1.024 tokens para haver cache; se ele encolher, o item reprova e a decisão precisa ser revista.

## Evidência

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

Roteiro de 16/12/2026 (main): `answer in 1645 cached 0 cost 0.0044625` (primeira) e `answer in 1642 cached 1408 cost 0.001347` (segunda). Em development, o atributo `gen_ai.input.messages` do span `chat gpt-fake-large` mostra `Data e hora atual: 2026-12-16T22:28:50.212857-03:00` no fim do system prompt.
