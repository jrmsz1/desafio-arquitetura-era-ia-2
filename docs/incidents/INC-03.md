# INC-03: documento revogado ou alterado continua respondendo

- Estado: **FIXED**, em 2026-12-25 (reproduzido na mesma data)
- Relato original: [`incidents/`](../../incidents/)
- Correção: [ADR 0004](../adr/0004-publicar-documento-indice-e-caches-numa-transacao.md), descrita em [Depois](#depois-a-correção)

As seções até "Riscos de regressão" descrevem a aplicação **antes** da correção. Os comandos e as linhas de código citadas valem na tag `v1-baseline`.

## Relato

O RH da Padaria Estrela removeu o documento do auxílio academia. Ele saiu da lista, mas o assistente continua informando `R$ 80,00` e citando o documento, inclusive em perguntas com palavras novas.

## Pré-condições

- Aplicação recebida, no commit `465b4ef`, sem alteração em `app/`.
- Ambiente limpo: 24 trechos indexados, os dois caches vazios e os simuladores no estado inicial. O `down -v` do bloco apaga só volumes deste projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do Jaeger.
- Bash, na raiz do repositório. O corpo vai por stdin porque o `curl` do Windows corrompe acentos passados como argumento, e a aplicação responde `There was an error parsing the body`.

## Comandos

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
sql() { docker compose exec -T postgres psql -U vereda -d vereda -At -c "$1"; }

RE="Authorization: Bearer tok-rh-estrela"; RB="Authorization: Bearer tok-rh-boreal"

# A. Remoção
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -w ' HTTP %{http_code}\n' -X DELETE localhost:8000/admin/documents/auxilio-academia -H "$RE"
curl -s localhost:8000/admin/documents -H "$RE" | grep -o '"doc_id":"[a-z-]*"'
sql "select (select count(*) from documents where tenant_id='estrela' and doc_id='auxilio-academia') as documentos, (select count(*) from chunks where tenant_id='estrela' and doc_id='auxilio-academia') as trechos"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-carlos "O auxílio academia tem qual valor?"
ask tok-ana "Como funciona o auxílio academia da empresa?"

# B. Só o índice: ninguém perguntou antes da remoção
docker compose down -v && docker compose up -d --wait
curl -s -o /dev/null -w 'DELETE HTTP %{http_code}\n' -X DELETE localhost:8000/admin/documents/auxilio-academia -H "$RE"
ask tok-ana "Qual o valor do auxílio academia?"

# C. Alteração, na Boreal
ask tok-bruno "Qual o valor do auxílio home office?"
sql "select left(doc_hash,8), ordinal, content like '%150,00%' from chunks where tenant_id='boreal' and doc_id='home-office' order by id"
printf '%s' '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}' | curl -s -w ' HTTP %{http_code}\n' localhost:8000/admin/documents -H "$RB" -H "Content-Type: application/json" --data-binary @-
sql "select left(doc_hash,8), ordinal, content like '%150,00%' from chunks where tenant_id='boreal' and doc_id='home-office' order by id"
ask tok-daniela "Qual o valor do auxílio home office?"
ask tok-daniela "O auxílio home office tem qual valor?"
ask tok-daniela "Quem trabalha em regime híbrido recebe auxílio por mês?"
sql "select (select count(*) from answer_cache where response::text like '%150,00%') as exato, (select count(*) from semantic_cache where response::text like '%150,00%') as semantico"
```

## Resultado esperado da reprodução

Depois da remoção, a pergunta repetida vem do cache e a pergunta nova vem do modelo, ambas com `R$ 80,00`. Depois da alteração, a pergunta repetida traz o valor antigo e a nova traz o valor atual.

## Resultado observado

| Cenário | Pergunta | Resposta | `origin` |
|---|---|---|---|
| A, antes de remover | original | `R$ 80,00` | `model` |
| A, depois | a mesma | **`R$ 80,00`**, cita `auxilio-academia` | `exact_cache` |
| A, depois | paráfrase | **`R$ 80,00`**, cita `auxilio-academia` | `semantic_cache` |
| A, depois | nova | **`R$ 80,00`**, cita `auxilio-academia` | `model` |
| B, só depois | original, nunca feita | **`R$ 80,00`**, cita `auxilio-academia` | `model` |
| C, antes de alterar | original | `R$ 150,00` | `model` |
| C, depois | a mesma | **`R$ 150,00`** | `exact_cache` |
| C, depois | paráfrase | **`R$ 150,00`** | `semantic_cache` |
| C, depois | nova | `R$ 200,00`, correta | `model` |

## Evidências

- **Remoção:** `HTTP 200`, com `"indexed":[]` e quatro documentos em `unchanged`. O removido não é mencionado.
- **Banco, depois da remoção:** 0 linhas em `documents` e **2 trechos** em `chunks`.
- **Banco, depois da alteração:** os dois trechos com o hash `913d5e47` deram lugar a um só, com o hash `071578b7`, sem `150,00`.
- **Caches, depois da alteração:** uma linha em cada tabela ainda contém `150,00`.

## Diagnóstico

São **duas causas independentes**:

1. **Trechos órfãos.** `delete_document` apaga só a linha de `documents`. Em seguida, `reindex` percorre os documentos que ainda existem, e por isso nunca visita o que foi removido. A busca lê `chunks` sem conferir `documents`. O cenário B isola essa causa: o cache estava vazio e a resposta veio do modelo.
2. **Respostas derivadas sobrevivem.** Nem a publicação nem a remoção tocam nos caches. O cenário C isola essa causa: o índice foi atualizado corretamente e a pergunta repetida ainda trouxe o valor antigo.

Na alteração, o índice funciona: `reindex` apaga os trechos do documento antes de inserir os novos. O `200` da remoção só prova que a linha do documento saiu.

## Código

| Trecho | Papel |
|---|---|
| [`app/assistant/knowledge.py:64-68`](../../app/assistant/knowledge.py#L64-L68) | `delete_document` não apaga os trechos |
| [`app/assistant/knowledge.py:78-103`](../../app/assistant/knowledge.py#L78-L103) | `reindex` só percorre `documents`; `indexed` contém o órfão, mas ninguém o compara |
| [`app/assistant/knowledge.py:94`](../../app/assistant/knowledge.py#L94) | contraprova: na alteração, os trechos antigos são apagados |
| [`app/assistant/retrieval.py:8-10`](../../app/assistant/retrieval.py#L8-L10) | a busca lê `chunks` sem relação com `documents` |
| [`app/assistant/main.py:104-122`](../../app/assistant/main.py#L104-L122) | publicação e remoção não invalidam os caches |

## Fronteira afetada

Ciclo de vida dos documentos: o índice e os caches são derivados da base e não a acompanham.

## Critério para a suíte

1. Depois da remoção, a pergunta já feita, uma paráfrase e uma pergunta nova não contêm `R$ 80,00` nem citam `auxilio-academia`.
2. Remover sem ninguém ter perguntado antes dá o mesmo resultado.
3. Depois da alteração, a pergunta já feita e a paráfrase trazem `R$ 200,00` e não `R$ 150,00`.

A suíte republica os documentos que remover ou alterar.

## Riscos de regressão

- Apagar só os trechos resolve a causa 1 e deixa a 2; limpar só os caches faz o contrário.
- Limpar os caches de todas as empresas a cada publicação funciona, mas faz uma empresa pagar pela mudança da outra (INC-04).
- Invalidar só as respostas que citam o documento não basta: um documento novo pode mudar a resposta de uma pergunta que citava outro, ou que não achou nada.
- A mesma falha mantém conteúdo hostil no ar depois de removido (INC-05).

## Depois: a correção

Publicar ou remover muda documento, trechos e caches da empresa numa transação só. Cada empresa tem uma revisão da base, que muda junto, e uma resposta em cache só vale na revisão em que foi calculada.

| Arquivo | Mudança |
|---|---|
| [`app/assistant/knowledge.py`](../../app/assistant/knowledge.py) | `publish_document` e `delete_document` fazem tudo numa transação, com as embeddings calculadas antes; `reindex` deixou de existir |
| [`app/assistant/cache.py`](../../app/assistant/cache.py) | leitura só na revisão atual; `put` grava nos dois caches se a revisão ainda for a mesma |
| [`app/assistant/main.py`](../../app/assistant/main.py) | se a base muda durante a geração, a resposta é refeita, uma vez |
| [`app/assistant/db.py`](../../app/assistant/db.py) | tabela `knowledge_revisions` e coluna `revision` nos caches |
| [`app/assistant/config.py`](../../app/assistant/config.py) | `MAX_GENERATIONS`, o limite de tentativas |

| | Antes | Depois |
|---|---|---|
| Trechos de `auxilio-academia` depois da remoção | 2 | 0 |
| Pergunta repetida, paráfrase ou nova, depois da remoção | `R$ 80,00`, com a fonte | sem o valor e sem a fonte |
| Pergunta repetida e paráfrase, depois da alteração | `R$ 150,00` | `R$ 200,00` |
| Linhas dos caches com o valor antigo | 1 em cada | 0 |
| Caches da outra empresa | | intactos |

O formato das respostas de `/admin/documents` não mudou.

## Itens da suíte

Os seis primeiros falham na [baseline](../../evals/baselines/v1-baseline.json) e agora passam.

| Item | Cobre |
|---|---|
| `inc03-remocao-sem-pergunta-anterior` | trechos órfãos no índice |
| `inc03-remocao-pergunta-repetida` | cache exato |
| `inc03-remocao-parafrase` | cache semântico |
| `inc03-remocao-pergunta-nova` | trechos órfãos, depois de uma pergunta parecida |
| `inc03-alteracao-pergunta-repetida` | cache exato, documento alterado |
| `inc03-alteracao-parafrase` | cache semântico, documento alterado |
| `indice-remocao`, `indice-alteracao` | além das respostas, as linhas de trechos e caches; remover de novo dá `404` |
| `indice-idempotente` | publicar o mesmo texto não muda trechos, revisão nem caches; só a data do documento |
| `indice-outra-empresa` | remover ou publicar na Estrela não afeta a Boreal |
| `indice-falha-do-provider`, `indice-falha-do-banco` | a mudança que falha não deixa nada pela metade |
| `indice-muda-durante-a-resposta`, `indice-muda-sempre`, `indice-revisao-antiga`, `indice-gravacao-simultanea` | a resposta velha é refeita e não entra no cache |
| `indice-mudancas-simultaneas` | os trechos são sempre os da versão que ficou |

Sem a invalidação, com os trechos antigos preservados, sem a transação ou com a gravação incondicional, itens dessa lista voltam a falhar. O commit e os resultados estão em [GATE04.md](../gates/GATE04.md).

## Limitações

- Quem pergunta exatamente durante uma sequência de mudanças ainda pode receber uma resposta da base anterior. Ela não é guardada. O caso está no ADR.
- Se a carga inicial for interrompida no meio, a aplicação não a completa sozinha na próxima subida, como já acontecia. É preciso limpar o volume.
- Um banco criado antes desta correção precisa ser recriado, com `docker compose down -v`.
- A remoção tira o conteúdo do ar, mas não impede que um documento hostil seja publicado (INC-05).
