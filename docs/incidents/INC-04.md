# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

Ambiente: aplicação recebida (commit base `465b4ef`), subida limpa com `docker compose down -v && cp .env.example .env && docker compose up -d --build --wait` e `POST /admin/reset` no provider-fake e no hr-fake. Saídas abaixo copiadas da execução de reprodução de 16/12/2026.

## Reprodução

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## Observado

```
id            task    input_tokens cached_tokens cost_usd   duration_ms
2d64dc108bc5  answer  1643         0             0.0045175  1368
ca6d9bc75260  embed   12           0             2.4e-07    31
f1d825dd8759  answer  1645         0             0.0044625  1309
c5db8a5df3bb  embed   9            0             1.8e-07    31
```

Duas chamadas seguidas ao mesmo modelo, com cerca de 1.400 tokens de system prompt idênticos, e `cached_tokens = 0` nas duas: toda a entrada é cobrada a preço cheio (US$ 2,50/1M em vez de 0,25/1M) e o provider soma 0,4 ms por token não cacheado (o "um pouco mais lento").

O [app/CHANGELOG.md](../../app/CHANGELOG.md) registra em **2026-08-12**: "O assistente passa a receber a data e a hora atuais **no início** das instruções do modelo". É exatamente o dia em que o custo diário do relato salta de US$ 1,59 para US$ 5,43.

## Causa no código

[app/assistant/prompt.py](../../app/assistant/prompt.py) (versão da tag `v1-baseline`):

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O prompt caching do provider é por match de prefixo (mínimo de 1.024 tokens em comum). A data e a hora, com segundos e microssegundos, são os primeiros caracteres da entrada serializada, então duas chamadas divergem já no ~30º caractere e o manual inteiro, que é igual em todas, nunca é aproveitado.

## Correção

[ADR-0003: estrutura do prompt para o cache do provider](../adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md): parte estável primeiro (manual), parte variável (data e hora, pergunta, contexto) depois. A data e a hora continuam em toda chamada.

## Itens da suíte

- `inc04-prefixo-no-cache-do-provider`
- `inc06-captura-de-conteudo-por-ambiente` (em development, confere que a data e a hora continuam chegando ao modelo)
