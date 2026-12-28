"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

Cada empresa só vê as próprias entradas, e só as calculadas na revisão atual da base dela. Uma entrada que a política
de conteúdo recusa é apagada em vez de servida: pode ter sido gravada antes de a política existir.
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db, guard


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def get_exact(tenant_id: str, revision: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE tenant_id = %s AND revision = %s AND cache_key = %s",
                           (tenant_id, revision, exact_key(question))).fetchone()
        if row and guard.response_violation(row[0], tenant_id):
            conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND cache_key = %s", (tenant_id, exact_key(question)))
            return None
    return row[0] if row else None


def get_semantic(tenant_id: str, revision: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND revision = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, tenant_id, revision, vector),
        ).fetchone()
        if not row or row[2] < config.SEMANTIC_CACHE_THRESHOLD:
            return None
        if guard.response_violation(row[1], tenant_id):
            conn.execute("DELETE FROM semantic_cache WHERE id = %s", (row[0],))
            return None
    return row[1], float(row[2])


def put(tenant_id: str, revision: int, question: str, embedding: list[float], response: dict) -> bool:
    """Grava nos dois caches, se a base da empresa ainda está na revisão em que a resposta foi calculada.

    O FOR SHARE faz a gravação e uma publicação esperarem uma pela outra: ou a publicação vem depois e apaga
    estas entradas, ou vem antes e a revisão já não confere.
    """
    with db.connect() as conn, conn.transaction():
        if not conn.execute("SELECT 1 FROM knowledge_revisions WHERE tenant_id = %s AND revision = %s FOR SHARE",
                            (tenant_id, revision)).fetchone():
            return False
        conn.execute(
            "INSERT INTO answer_cache (tenant_id, cache_key, revision, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, cache_key) DO UPDATE SET revision = EXCLUDED.revision, "
            "response = EXCLUDED.response, created_at = NOW()",
            (tenant_id, exact_key(question), revision, question, Jsonb(response)),
        )
        conn.execute("INSERT INTO semantic_cache (tenant_id, revision, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (tenant_id, revision, question, db.vector_literal(embedding), Jsonb(response)))
    return True
