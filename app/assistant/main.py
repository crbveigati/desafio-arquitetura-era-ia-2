import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

tracer = telemetry.tracer


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        # Política do cache (ADR-0001): pergunta sobre a situação do próprio colaborador não é
        # reaproveitável (depende de quem pergunta e de um dado que muda no hr-fake).
        personal = bool(x_employee_id) and hr.is_personal(question)
        span.set_attribute("app.personal_question", personal)

        def done(response: dict, origin: str) -> dict:
            span.set_attribute("app.origin", origin)
            span.set_attribute("app.sources", [s["document_id"] for s in response.get("sources", [])])
            telemetry.capture(span, "app.answer", response.get("answer", ""))
            return {**response, "origin": origin}

        with tracer.start_as_current_span("cache.exact.lookup") as s:
            s.set_attribute("app.cache.skipped", personal)
            cached = None if personal else cache.get_exact(tenant_id, question)
            s.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            return done(cached, "exact_cache")

        embedding = llm.embed([question])[0]
        with tracer.start_as_current_span("cache.semantic.lookup") as s:
            s.set_attribute("app.cache.skipped", personal)
            semantic = None if personal else cache.get_semantic(tenant_id, embedding)
            s.set_attribute("app.cache.hit", semantic is not None)
            if semantic is not None:
                s.set_attribute("app.cache.similarity", semantic[1])
        if semantic is not None:
            return done(semantic[0], "semantic_cache")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as s:
                employee = hr.get_employee(tenant_id, x_employee_id)
                s.set_attribute("app.hr.found", employee is not None)
        with tracer.start_as_current_span("retrieval.search") as s:
            chunks = retrieval.search(tenant_id, embedding)
            s.set_attribute("app.retrieval.top_k", len(chunks))
            s.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Terceira barreira (ADR-0004): a saída do modelo não é confiável; o que viola a política
        # não chega ao colaborador nem ao cache.
        with tracer.start_as_current_span("guard.output") as s:
            personal_only = employee is not None and set(cited) == {"colaborador"}
            blocked = content_policy.check_answer(answer, tenant_id, personal_only)
            s.set_attribute("app.guard.blocked", blocked is not None)
            if blocked:
                s.set_attribute("app.guard.reason", blocked)
                response = {"answer": content_policy.SAFE_ANSWER, "sources": []}

        # Só é gravado o que pode ser reaproveitado por outra pessoa da mesma empresa.
        storable = not personal and employee is None and "colaborador" not in cited and not blocked
        with tracer.start_as_current_span("cache.store") as s:
            s.set_attribute("app.cache.stored", storable)
            if storable:
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.total_tokens", usage.get("total_tokens", 0))
        return done(response, "model")


def refresh_derived(tenant_id: str) -> dict:
    """A base da empresa mudou: atualiza tudo o que foi derivado dela (ADR-0002).

    Primeiro o índice (sem trecho velho nem órfão), depois as respostas cacheadas da empresa, que
    podem ter sido montadas com o conteúdo antigo (inclusive respostas "não encontrei" que um
    documento novo passa a responder). Invalidar depois de reindexar evita que uma pergunta no
    meio do caminho grave de novo uma resposta com o índice antigo.
    """
    with tracer.start_as_current_span("knowledge.refresh_derived") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        summary = knowledge.reindex(tenant_id)
        invalidated = cache.invalidate_tenant(tenant_id)
        span.set_attribute("app.cache.invalidated", invalidated)
    return {"reindex": summary, "cache_invalidated": invalidated}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, **refresh_derived(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, **refresh_derived(tenant_id)}
