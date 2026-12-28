from . import config, db, guard


def search(tenant_id: str, embedding: list[float], k: int = config.RETRIEVAL_TOP_K) -> tuple[list[dict], int]:
    """Os k trechos da empresa mais próximos da pergunta entre os que podem ir ao modelo, e quantos foram recusados.

    A publicação já confere o documento. Aqui, a conferência alcança o que entrou na base antes dela. O trecho responde
    pela seção de onde veio: o índice pode ter posto o CPF num trecho e o e-mail em outro.
    """
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT doc_id, title, content, 1 - (embedding <=> %s::vector) AS similarity, "
            # A primeira linha do trecho é o cabeçalho, "# título | seção"; o resto é o texto.
            "split_part(content, E'\\n', 1) || E'\\n\\n' || (SELECT string_agg(substr(s.content, strpos(s.content, E'\\n') + 1), "
            "E'\\n\\n' ORDER BY s.ordinal) FROM chunks s WHERE s.tenant_id = c.tenant_id AND s.doc_id = c.doc_id "
            "AND split_part(s.content, E'\\n', 1) = split_part(c.content, E'\\n', 1)) AS section FROM chunks c "
            "WHERE tenant_id = %s ORDER BY embedding <=> %s::vector LIMIT %s",
            (vector, tenant_id, vector, config.RETRIEVAL_CANDIDATES),
        ).fetchall()
    chunks, refused, reasons = [], 0, {}
    for doc_id, title, content, similarity, section in rows:
        if len(chunks) == k:
            break
        if section not in reasons:
            reasons[section] = guard.violation(section, tenant_id)
        if reasons[section]:
            refused += 1
        else:
            chunks.append({"doc_id": doc_id, "title": title, "content": content, "similarity": float(similarity)})
    return chunks, refused
