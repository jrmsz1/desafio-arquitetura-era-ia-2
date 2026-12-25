import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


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

    with telemetry.span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.set_content(span, "app.question", question)

        # A resposta pessoal só vale para quem perguntou e só até o RH mudar: não lê nem grava nos caches.
        personal = hr.is_personal(question)
        if personal:
            with telemetry.span("cache.bypass", **{"app.cache.bypass_reason": "personal", "app.tenant_id": tenant_id}):
                pass
        else:
            revision = knowledge.revision(tenant_id)
            with telemetry.span("cache.exact", **{"app.cache.type": "exact", "app.tenant_id": tenant_id}) as step:
                cached = cache.get_exact(tenant_id, revision, question)
                step.set_attribute("app.cache.hit", cached is not None)
                if cached is not None:
                    step.set_attribute("app.origin", "exact_cache")
            if cached is not None:
                span.set_attribute("app.origin", "exact_cache")
                telemetry.set_content(span, "app.answer", cached["answer"])
                return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        if not personal:
            with telemetry.span("cache.semantic", **{"app.cache.type": "semantic", "app.tenant_id": tenant_id}) as step:
                semantic = cache.get_semantic(tenant_id, revision, embedding)
                step.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    step.set_attribute("app.origin", "semantic_cache")
                    step.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                response, _ = semantic
                span.set_attribute("app.origin", "semantic_cache")
                telemetry.set_content(span, "app.answer", response["answer"])
                return {**response, "origin": "semantic_cache"}

        employee = None
        if x_employee_id and personal:
            employee = hr.get_employee(tenant_id, x_employee_id)
        # Se a base mudar durante a geração, a resposta já nasce velha: é refeita, com limite.
        for _ in range(config.MAX_GENERATIONS):
            revision = knowledge.revision(tenant_id)
            with telemetry.span("retrieval", **{"app.tenant_id": tenant_id}) as step:
                chunks = retrieval.search(tenant_id, embedding)
                step.set_attribute("app.retrieval.chunks", len(chunks))
                step.set_attribute("app.retrieval.document_ids", [c["doc_id"] for c in chunks])
            messages = build_messages(tenant_id, question, chunks, employee)
            text, _ = llm.chat(messages)
            answer, cited = parse_model_output(text)

            titles = {c["doc_id"]: c["title"] for c in chunks}
            sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                       if doc_id in titles]
            response = {"answer": answer, "sources": sources}
            if knowledge.revision(tenant_id) == revision:
                break

        if not personal:
            cache.put(tenant_id, revision, question, embedding, response)

        span.set_attribute("app.origin", "model")
        telemetry.set_content(span, "app.answer", answer)
        return {**response, "origin": "model"}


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
    return {"doc_id": body.doc_id, "reindex": knowledge.publish_document(tenant_id, body.doc_id, body.title, body.content)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    summary = knowledge.delete_document(tenant_id, doc_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": summary}
