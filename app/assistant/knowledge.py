"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação."""

import hashlib
import logging
from pathlib import Path

import psycopg

from . import config, db, guard, llm

log = logging.getLogger("assistant.knowledge")


class HostileContent(ValueError):
    """O documento não pode ser publicado. A mensagem é o motivo, sem repetir o texto recusado."""


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    # Quem lê o documento não vê os comentários, e o modelo também não.
    content = guard.COMMENT.sub("", content)
    chunks = []
    for section, text in guard.cut(content):
        body = "\n".join(line for line in text.splitlines() if not line.startswith("# ")).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def revision(tenant_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT revision FROM knowledge_revisions WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return row[0] if row else 0


def _start_change(conn: psycopg.Connection, tenant_id: str) -> None:
    """Nova revisão da base da empresa. A trava da linha põe em fila as mudanças da mesma empresa."""
    conn.execute("INSERT INTO knowledge_revisions (tenant_id, revision) VALUES (%s, 1) "
                 "ON CONFLICT (tenant_id) DO UPDATE SET revision = knowledge_revisions.revision + 1", (tenant_id,))


def _drop_derived(conn: psycopg.Connection, tenant_id: str) -> None:
    """Apaga o que foi derivado da base anterior: trechos sem documento na versão atual e respostas em cache."""
    conn.execute("DELETE FROM chunks c WHERE tenant_id = %s AND NOT EXISTS (SELECT 1 FROM documents d "
                 "WHERE d.tenant_id = c.tenant_id AND d.doc_id = c.doc_id AND d.content_hash = c.doc_hash)", (tenant_id,))
    conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s", (tenant_id,))
    conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s", (tenant_id,))


def _summary(tenant_id: str, indexed: list[str]) -> dict:
    unchanged = [d["doc_id"] for d in list_documents(tenant_id) if d["doc_id"] not in indexed]
    log.info("reindex tenant=%s indexed=%s unchanged=%s", tenant_id, indexed, unchanged)
    return {"indexed": indexed, "unchanged": unchanged}


def publish_document(tenant_id: str, doc_id: str, title: str, content: str) -> dict:
    """Publica o documento e tudo o que deriva dele numa transação só. Sem mudança no texto, nada é refeito."""
    # Antes de tudo: a recusa não muda nada, e um texto hostil que já esteja na base também não é aceito de novo.
    if reason := guard.violation(f"{title}\n\n{content}", tenant_id):
        log.warning("publicação recusada tenant=%s doc_id=%s motivo=%s", tenant_id, doc_id, reason)
        raise HostileContent(reason)

    doc_hash = content_hash(title, content)
    with db.connect() as conn:
        if conn.execute("UPDATE documents SET updated_at = NOW() WHERE tenant_id = %s AND doc_id = %s "
                        "AND content_hash = %s", (tenant_id, doc_id, doc_hash)).rowcount:
            return _summary(tenant_id, [])

    # As embeddings vêm antes da transação: se o provider falhar, nada mudou, e nenhuma trava espera por ele.
    pieces = chunk(title, content)
    vectors = llm.embed(pieces) if pieces else []
    with db.connect() as conn, conn.transaction():
        _start_change(conn, tenant_id)
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, doc_hash),
        )
        conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
        for ordinal, (text, vector) in enumerate(zip(pieces, vectors)):
            conn.execute(
                "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
            )
        _drop_derived(conn, tenant_id)
    return _summary(tenant_id, [doc_id])


def delete_document(tenant_id: str, doc_id: str) -> dict | None:
    """Remove o documento, os trechos dele e as respostas em cache da empresa. None se ele não existe."""
    deleted = False
    with db.connect() as conn, conn.transaction():
        # A trava vem primeiro, como na publicação: em outra ordem, as duas poderiam esperar uma pela outra.
        _start_change(conn, tenant_id)
        deleted = bool(conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                                    (tenant_id, doc_id)).rowcount)
        if not deleted:
            raise psycopg.Rollback()
        _drop_derived(conn, tenant_id)
    return _summary(tenant_id, []) if deleted else None


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def seed() -> None:
    """Carrega a base inicial de cada empresa quando o banco está vazio."""
    with db.connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0:
            return
    base = Path(config.KNOWLEDGE_BASE_DIR)
    for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        for path in sorted(tenant_dir.glob("*.md")):
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            publish_document(tenant_dir.name, path.stem, title, body)
