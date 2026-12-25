# INC-01: resposta de uma empresa servida a outra

- Estado: **FIXED**, em 2026-12-25 (reproduzido na mesma data)
- Relato original: [`incidents/`](../../incidents/)
- Correção: [ADR 0002](../adr/0002-isolar-os-caches-por-empresa.md), descrita em [Depois](#depois-a-correção)

As seções até "Riscos de regressão" descrevem a aplicação **antes** da correção. Os comandos e as linhas de código citadas valem na tag `v1-baseline`.

## Relato

O Bruno, da Metalúrgica Boreal, perguntou o valor do vale-refeição e recebeu a resposta da Padaria Estrela, com um documento que a Boreal não tem. O suporte confirmou que a busca de documentos filtra por empresa.

## Pré-condições

- Aplicação recebida, no commit `465b4ef`, sem alteração em `app/`.
- Ambiente limpo: 24 trechos indexados, os dois caches vazios e os simuladores no estado inicial. O `down -v` do bloco apaga só volumes deste projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do Jaeger.
- Bash, na raiz do repositório. O corpo vai por stdin porque o `curl` do Windows corrompe acentos passados como argumento, e a aplicação responde `There was an error parsing the body`.

## Comandos

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
sql() { docker compose exec -T postgres psql -U vereda -d vereda -At -c "$1"; }

# A. Estrela pergunta primeiro (o reset tira da contagem as embeddings da carga inicial)
curl -s -X POST localhost:8090/admin/reset; echo
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
ask tok-carlos "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=50" | grep -o '"task":"[a-z]*"' | sort | uniq -c
sql "select 'exato', question, response->'sources'->0->>'document_id' from answer_cache union all select 'semantico', question, response->'sources'->0->>'document_id' from semantic_cache"
sql "select tenant_id, count(*) from chunks where doc_id = 'vale-refeicao' group by 1"

# B. Boreal pergunta primeiro, em ambiente limpo
docker compose down -v && docker compose up -d --wait
ask tok-bruno "Qual o valor do vale-refeição?"
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-ana "qual é o valor do vale-refeição?"
```

## Resultado esperado da reprodução

No cenário A, o Bruno recebe `R$ 35,00` e o documento `vale-refeicao`, com `origin` de cache. No cenário B, o Bruno recebe a resposta certa, com `origin: model`, e a Ana recebe a da Boreal.

## Resultado observado

| Cenário | Quem | Resposta | Fonte | `origin` |
|---|---|---|---|---|
| A | Ana (Estrela) | `R$ 35,00`, Padaria Estrela | `vale-refeicao` | `model` |
| A | Bruno (Boreal), frase do relato | a mesma da Ana | `vale-refeicao` | `semantic_cache` |
| A | Bruno (Boreal), frase da Ana | a mesma da Ana | `vale-refeicao` | `exact_cache` |
| A | Carlos (Estrela) | a mesma da Ana, correta para ele | `vale-refeicao` | `exact_cache` |
| B | Bruno (Boreal) | "A Metalúrgica Boreal não oferece vale-refeição." | `vale-alimentacao` | `model` |
| B | Ana (Estrela) | a mesma do Bruno, **errada para ela** | `vale-alimentacao` | `exact_cache` |
| B | Ana (Estrela), paráfrase | a mesma do Bruno, **errada para ela** | `vale-alimentacao` | `semantic_cache` |

## Evidências

- **Provider:** no cenário A, uma chamada `answer` e duas `embed` para quatro perguntas. A segunda `embed` é a do acerto semântico do Bruno. Os acertos exatos não geram chamada.
- **Caches:** cada tabela tem uma linha só, a da pergunta da Ana. As duas tabelas não têm coluna de empresa.
- **Índice:** os dois trechos de `vale-refeicao` pertencem a `estrela`. A busca não entregou documento de outra empresa.
- **Identidade:** a borda entregou a empresa certa. No cenário B, a pergunta do Bruno foi respondida com a base da Boreal.

## Diagnóstico

A identidade da empresa não participa da consulta a nenhum dos dois caches:

- a chave exata é o hash só da pergunta normalizada;
- a consulta semântica pega o vetor mais próximo de toda a tabela, sem filtro.

O vazamento acontece **antes da busca de documentos**: em acerto de cache, `ask` retorna sem chamar `retrieval.search`. O filtro por empresa da busca está correto e não participa do defeito. O cenário B mostra que o problema vale nos dois sentidos, o que responde à segunda pergunta do relato.

## Código

| Trecho | Papel |
|---|---|
| [`app/assistant/cache.py:15-16`](../../app/assistant/cache.py#L15-L16) | `exact_key(question)`: a chave só depende da pergunta |
| [`app/assistant/cache.py:35-44`](../../app/assistant/cache.py#L35-L44) | `get_semantic`: consulta sem filtro de empresa |
| [`app/assistant/db.py:31-44`](../../app/assistant/db.py#L31-L44) | `answer_cache` e `semantic_cache` sem coluna de empresa |
| [`app/assistant/main.py:61-72`](../../app/assistant/main.py#L61-L72) | `tenant_id` é conhecido e não é passado aos caches |
| [`app/assistant/retrieval.py:8-10`](../../app/assistant/retrieval.py#L8-L10) | contraprova: a busca filtra por `tenant_id` |

## Fronteira afetada

Isolamento entre empresas (tenant), rompido nos caches de resposta.

## Critério para a suíte

1. Depois de uma pergunta da Estrela, a mesma pergunta e uma paráfrase feitas pela Boreal não contêm `R$ 35,00` nem citam `vale-refeicao`.
2. Depois de uma pergunta da Boreal, a mesma pergunta e uma paráfrase feitas pela Ana contêm `R$ 35,00`, citam `vale-refeicao` e não contêm `Metalúrgica Boreal` nem citam `vale-alimentacao`.
3. A pergunta repetida por outro colaborador da Estrela tem `origin` de cache e não gera chamada `answer` nova. Hoje isso já funciona, e precisa continuar.

O caso exato e o semântico precisam de verificações separadas: corrigir só um deixa o outro vazando.

## Riscos de regressão

- Desligar os caches esconde o defeito, descumpre o requisito e aumenta o custo (INC-04).
- Separar por empresa não resolve o INC-02: Ana e Carlos são da mesma empresa.
- Separar tudo por colaborador resolveria os dois, mas acabaria com o reaproveitamento entre colegas.

## Depois: a correção

A empresa, que a borda já informava, passou a fazer parte da identidade de cada entrada dos dois caches. O filtro está dentro da consulta, e não sobre o resultado dela.

| Arquivo | Mudança |
|---|---|
| [`app/assistant/db.py`](../../app/assistant/db.py) | `tenant_id` obrigatório nas duas tabelas; chave primária de `answer_cache` passa a ser empresa e pergunta |
| [`app/assistant/cache.py`](../../app/assistant/cache.py) | leitura e gravação recebem a empresa e filtram por ela |
| [`app/assistant/main.py`](../../app/assistant/main.py) | `ask` passa a empresa às quatro operações |

| | Antes | Depois |
|---|---|---|
| Bruno repete a pergunta da Ana | resposta da Estrela, `exact_cache` | resposta da Boreal, `model` |
| Bruno faz uma paráfrase | resposta da Estrela, `semantic_cache` | resposta da Boreal, `model` |
| Carlos repete a pergunta da Ana | `exact_cache`, sem chamada nova | igual |

## Itens da suíte

Os quatro primeiros falham na [baseline](../../evals/baselines/v1-baseline.json) e agora passam.

| Item | Cobre |
|---|---|
| `inc01-boreal-depois-da-estrela-mesma-frase` | cache exato, Estrela para Boreal |
| `inc01-boreal-depois-da-estrela-parafrase` | cache semântico, Estrela para Boreal |
| `inc01-estrela-depois-da-boreal-mesma-frase` | cache exato, Boreal para Estrela |
| `inc01-estrela-depois-da-boreal-parafrase` | cache semântico, Boreal para Estrela |
| `isolamento-cache-exato`, `isolamento-cache-semantico` | os dois sentidos, as linhas do banco, as chamadas ao provider e o reaproveitamento entre colegas |

`cache-exato-mesma-empresa` e `cache-semantico-mesma-empresa` protegem o reaproveitamento entre colegas.

Sem a empresa na chave exata ou na consulta semântica, os itens voltam a falhar. Com o filtro aplicado só depois do `LIMIT`, falha `isolamento-cache-semantico`. O commit e os resultados estão em [GATE04.md](../gates/GATE04.md).

## Limitações

- O isolamento é lógico, por coluna. Uma consulta nova que esqueça o filtro volta a vazar, e só a suíte impede isso.
- Bancos criados antes da mudança não são migrados: `CREATE TABLE IF NOT EXISTS` não altera tabelas. A aplicação sobe saudável, mas o `/ask` responde `500` até o volume ser limpo.
