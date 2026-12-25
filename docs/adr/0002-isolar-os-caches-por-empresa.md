# 0002. Isolar os caches de resposta por empresa

- Status: aceita
- Data: 2026-12-25
- Nível: solução

## Contexto

No [INC-01](../incidents/INC-01.md), um colaborador da Boreal recebeu a resposta e o documento da Estrela. A busca de documentos filtrava por empresa, mas os caches são consultados antes dela, e nenhum dos dois sabia de quem era a entrada: a chave exata era o hash da pergunta, e a consulta semântica percorria a tabela inteira. A mesma pergunta tem respostas diferentes em cada empresa, então a empresa faz parte do que a resposta depende.

O cache não pode ser desligado: ele evita chamadas ao modelo, e colegas da mesma empresa devem continuar aproveitando a resposta um do outro.

## Opções consideradas

1. **Pôr a empresa no texto do hash.** Resolve só o cache exato. O semântico compara vetores e continuaria aberto.
2. **Pôr a empresa e o colaborador na chave.** Resolveria também parte do INC-02, mas acabaria com o reaproveitamento entre colegas.
3. **Uma tabela por empresa.** Isola mais, mas exige criar tabelas a cada cliente novo, sem necessidade para o incidente.
4. **Uma coluna de empresa nas duas tabelas, na chave e na consulta.**

## Decisão

Opção 4. A empresa vem do header que a borda define a partir do token, nunca do texto da pergunta.

- `answer_cache`: a chave primária é `(tenant_id, cache_key)`.
- `semantic_cache`: `tenant_id` é obrigatório, e a busca é `WHERE tenant_id = ... ORDER BY distância LIMIT 1`. O filtro precisa vir antes do `LIMIT`: escolher o vizinho mais próximo de todos e só então conferir a empresa descartaria acertos legítimos.

O limiar de 0,92 não mudou, e `limiar-cache-semantico` passa a protegê-lo. Que respostas podem ir para o cache é assunto do ADR 0003; este trata só de quem pode lê-las.

## Consequências

**Melhora:** nenhuma empresa recebe resposta de outra pelos caches, e o reaproveitamento entre colegas continua.

**Piora ou precisa de atenção:**
- A mesma pergunta passa a custar uma chamada ao modelo por empresa.
- O isolamento é lógico. Uma consulta nova sem o filtro volta a vazar.
- A busca semântica percorre todas as entradas da empresa, porque não há índice vetorial. Se um índice aproximado for criado, o filtro precisa ser reavaliado: ele pode perder vizinhos da própria empresa.
- O esquema mudou. Com um banco antigo, a aplicação sobe saudável e o `/ask` responde `500`: é preciso subir com o volume limpo.

## Evidência

- Implementação: `app/assistant/db.py`, `cache.py` e `main.py`.
- `evals/run.py`: os quatro itens `inc01-*` passam, e `cache-exato-mesma-empresa` e `cache-semantico-mesma-empresa` continuam passando.
- `evals/integrity.py`: `isolamento-cache-exato` e `isolamento-cache-semantico` conferem, nos dois sentidos, as linhas gravadas e as chamadas ao provider.
- À mão: `docker compose exec -T postgres psql -U vereda -d vereda -c 'SELECT tenant_id, question FROM semantic_cache'`.
