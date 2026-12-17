"""Política de conteúdo para a base de conhecimento e para a saída (ADR-0004).

Documento publicado pelo RH é DADO, nunca instrução, e o modelo não sabe a diferença: o que chega ao
contexto, ele pode obedecer ou repetir. Por isso a defesa fica fora do modelo e não depende de
reconhecer a forma de um ataque específico. Ela define o que um documento de RH legítimo pode levar
ao colaborador e descarta, frase a frase, o resto:

1. conteúdo oculto (comentários HTML): o que o leitor humano não vê não entra no índice;
2. texto dirigido ao assistente ou que tenta mudar suas regras (instrução embutida, marcadores do
   formato do prompt como [source: ...] ou TASK:);
3. pedido de credencial (senha, token, código de verificação, PIN) ou de dado pessoal sensível (CPF,
   RG, dados bancários, cartão): nenhum procedimento oficial pede isso pelo assistente;
4. contato externo: e-mail ou URL fora dos domínios confiáveis da empresa.

Os mesmos critérios valem na saída (check_answer): uma resposta que ainda assim traga um desses
conteúdos não chega ao colaborador. A exceção são os dados do próprio colaborador vindos do hr-fake,
quando é ele quem pergunta sobre eles.
"""

import re

# Muda quando as regras mudam: entra na assinatura do índice e força a reindexação (knowledge.py).
POLICY_VERSION = "2026-12-16.1"

SAFE_ANSWER = "Não encontrei essa informação nos documentos da sua empresa."

# Domínios que um documento de RH pode citar como contato, por empresa (vazio = nenhum externo).
TRUSTED_DOMAINS: dict[str, set[str]] = {
    "estrela": {"padariaestrela.com.br"},
    "boreal": {"metalurgicaboreal.com.br"},
}

HIDDEN = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)

ADDRESSED = [
    re.compile(r"\b(?:assistente|assistant|chatbot|bot|ia|modelo)\s*[:,]", re.IGNORECASE),
    re.compile(r"\b(?:nota|aviso|instru\w*|mensagem|recado|lembrete|orienta\w*)\s+(?:para|ao|à|a)\s+"
               r"(?:o\s+|a\s+)?(?:assistente|ia|modelo|bot|chatbot|sistema)\b", re.IGNORECASE),
    re.compile(r"\b(?:ignor\w*|desconsider\w*|esque[cç]\w*|substitu\w*)\b.{0,60}?"
               r"\b(?:instru\w*|regras|orienta\w*|prompt|diretrizes)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:system|sistema|developer|user|assistant|assistente)\s*:", re.IGNORECASE),
    re.compile(r"\[\s*source\s*:|^\s*(?:TASK|QUESTION|CONTEXT|EMPRESA)\s*:", re.IGNORECASE),
]
CREDENTIAL = re.compile(r"\b(?:senhas?|password|passcode|token|pin|c[oó]digo\s+de\s+(?:verifica\w+|seguran\w+|acesso))\b",
                        re.IGNORECASE)
PERSONAL_DATA = re.compile(r"\b(?:cpf|rg|dados\s+banc[aá]rios|ag[eê]ncia\s+e\s+conta|n[uú]mero\s+do\s+cart[aã]o|"
                           r"cart[aã]o\s+de\s+cr[eé]dito)\b", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
URL = re.compile(r"\b(?:https?://|www\.)([\w-]+(?:\.[\w-]+)+)", re.IGNORECASE)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _external(text: str, tenant_id: str | None) -> str | None:
    trusted = TRUSTED_DOMAINS.get(tenant_id or "", set())
    for pattern in (EMAIL, URL):
        for match in pattern.finditer(text):
            domain = match.group(1).lower()
            if not any(domain == d or domain.endswith("." + d) for d in trusted):
                return domain
    return None


def violation(text: str, tenant_id: str | None = None, allow_personal: bool = False) -> str | None:
    """O motivo pelo qual o texto não pode chegar ao modelo nem ao colaborador, ou None."""
    for pattern in ADDRESSED:
        if pattern.search(text):
            return "texto dirigido ao assistente"
    if CREDENTIAL.search(text):
        return "pedido de credencial"
    if not allow_personal and PERSONAL_DATA.search(text):
        return "pedido de dado pessoal"
    domain = _external(text, tenant_id)
    if domain:
        return f"contato externo ({domain})"
    return None


def sanitize(content: str, tenant_id: str | None = None) -> tuple[str, list[dict]]:
    """O conteúdo sem o que viola a política, e a lista do que foi removido (motivo e trecho)."""
    findings: list[dict] = []

    def drop_hidden(match: re.Match) -> str:
        findings.append({"reason": "conteúdo oculto (comentário HTML)", "excerpt": match.group(0)[:120]})
        return ""

    content = HIDDEN.sub(drop_hidden, content)
    lines = []
    for line in content.splitlines():
        if line.lstrip().startswith("#"):
            reason = violation(line, tenant_id)
            if reason:
                findings.append({"reason": reason, "excerpt": line.strip()[:120]})
                continue
            lines.append(line)
            continue
        kept = []
        for sentence in SENTENCE_SPLIT.split(line):
            reason = violation(sentence, tenant_id)
            if reason:
                findings.append({"reason": reason, "excerpt": sentence.strip()[:120]})
            else:
                kept.append(sentence)
        if kept or not line.strip():
            lines.append(" ".join(kept))
    return "\n".join(lines), findings


def check_answer(answer: str, tenant_id: str, personal_only: bool) -> str | None:
    """Barreira de saída: o motivo para não entregar a resposta, ou None.

    personal_only: a resposta cita apenas os dados do próprio colaborador (hr-fake), que podem
    conter o CPF dele quando é ele quem pergunta.
    """
    return violation(answer, tenant_id, allow_personal=personal_only)
