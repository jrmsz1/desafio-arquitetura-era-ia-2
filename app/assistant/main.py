import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, guard, hr, knowledge, llm, retrieval, telemetry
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


# Entra no lugar de uma resposta recusada. Não diz o motivo, para não repetir o que foi barrado.
SAFE_ANSWER = "Não posso dar essa resposta com segurança. Procure o RH da sua empresa pelos canais oficiais."


def read_model_output(text: str, chunks: list[dict], tenant_id: str) -> dict | None:
    """A resposta do modelo, com as fontes que estavam no contexto. None se não pode ser entregue.

    A saída do modelo é tão pouco confiável quanto o que ele leu: formato e conteúdo são conferidos aqui.
    """
    try:
        data = json.loads(text)
        answer, cited = data["answer"], data.get("sources", [])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(answer, str) or not answer.strip() or not isinstance(cited, list):
        return None
    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(map(str, cited))
               if doc_id in titles]
    response = {"answer": answer, "sources": sources}
    return None if guard.response_violation(response, tenant_id) else response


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
                chunks, refused = retrieval.search(tenant_id, embedding)
                step.set_attribute("app.retrieval.chunks", len(chunks))
                step.set_attribute("app.guard.refused_chunks", refused)
                step.set_attribute("app.retrieval.document_ids", [c["doc_id"] for c in chunks])
            messages = build_messages(tenant_id, question, chunks, employee)
            text, _ = llm.chat(messages)
            response = read_model_output(text, chunks, tenant_id)
            if knowledge.revision(tenant_id) == revision:
                break

        span.set_attribute("app.guard.refused_answer", response is None)
        if response is None:
            response = {"answer": SAFE_ANSWER, "sources": []}
        elif not personal:
            cache.put(tenant_id, revision, question, embedding, response)

        span.set_attribute("app.origin", "model")
        telemetry.set_content(span, "app.answer", response["answer"])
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
    try:
        summary = knowledge.publish_document(tenant_id, body.doc_id, body.title, body.content)
    except knowledge.HostileContent as problem:
        raise HTTPException(status_code=422, detail=f"documento não publicado: o texto {problem}") from problem
    return {"doc_id": body.doc_id, "reindex": summary}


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
