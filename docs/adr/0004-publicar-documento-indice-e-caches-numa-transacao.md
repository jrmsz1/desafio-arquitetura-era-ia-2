# 0004. Publicar documento, índice e caches numa transação, com revisão por empresa

- Status: aceita
- Data: 2026-12-25
- Nível: solução

## Contexto

No [INC-03](../incidents/INC-03.md), um documento removido pelo RH continuou respondendo. O índice guardava os trechos dele, e os dois caches guardavam respostas feitas a partir dele. Documentos, trechos e respostas são gravados em momentos diferentes, e nada ligava uns aos outros.

Há um terceiro caminho, que o relato não mostra. A geração leva cerca de um segundo. Se o documento mudar nesse intervalo, a resposta feita com a base antiga seria gravada depois da limpeza e voltaria a circular.

## Opções consideradas

1. **Prazo de validade nas entradas.** Não toca no índice, e o conteúdo revogado continua sendo servido até o prazo acabar.
2. **Apagar só as respostas que citam o documento.** Não basta: um documento novo muda a resposta de perguntas que citavam outro, ou que não achavam nada.
3. **Apagar trechos e caches na publicação, sem revisão.** Resolve o relato, mas não a resposta em andamento.
4. **Só a revisão, sem apagar.** As entradas antigas deixam de ser servidas, mas o conteúdo revogado continua gravado.
5. **Apagar na mesma transação e registrar uma revisão por empresa.**

## Decisão

Opção 5. Documentos, trechos e caches já estão no mesmo Postgres, e uma transação basta para mudá-los juntos.

**Publicar ou remover** (`knowledge.py`):

1. As embeddings são calculadas antes. Se o provider falhar, nada mudou, e nenhuma trava espera pela rede.
2. A transação aumenta a revisão da empresa em `knowledge_revisions`, muda o documento, troca os trechos e apaga os dois caches **daquela empresa**. Ou tudo vale, ou nada.
3. Publicar o mesmo texto de novo não muda a revisão, os trechos nem os caches.

A linha da revisão é travada primeiro: mudanças simultâneas da mesma empresa ficam em fila, e as de outras empresas não esperam.

**Responder** (`main.py` e `cache.py`):

1. Cada entrada de cache tem a revisão em que foi calculada, e só é lida na mesma revisão.
2. Se a revisão mudou durante a geração, a resposta é refeita com a base nova, uma vez (`MAX_GENERATIONS = 2`).
3. A gravação só acontece se a revisão ainda for a do cálculo. Ela e a publicação travam a mesma linha: ou a publicação vem depois e apaga a entrada, ou vem antes e a gravação é descartada.

## Consequências

**Melhora:** depois que a remoção responde `200`, nenhuma pergunta nova usa o conteúdo removido, e ele não fica nos trechos nem nos caches. Uma falha no meio não deixa a base pela metade.

**Piora ou precisa de atenção:**
- Qualquer mudança de texto esvazia os caches da empresa inteira, mesmo de assuntos sem relação. O custo volta aos poucos, à medida que as perguntas se repetem. As outras empresas não são afetadas.
- Cada pergunta consulta a revisão no banco: uma vez em acerto de cache, quatro nas de política que chegam ao modelo e duas nas pessoais. Se a base mudar durante a geração, são mais duas.
- Uma pergunta em andamento durante uma mudança pode custar duas chamadas ao modelo.
- **Não há garantia absoluta para a pergunta em andamento.** Se a base mudar também na segunda tentativa, ou entre a última conferência e a entrega, quem perguntou recebe uma resposta da base anterior. Ela não vai para o cache.
- O provider recebe o texto novo antes de ele ser publicado, para calcular as embeddings.
- O esquema mudou. Bancos antigos precisam de volume limpo, como no [ADR 0002](0002-isolar-os-caches-por-empresa.md).

O isolamento do ADR 0002 é o que permite invalidar uma empresa só. O [ADR 0003](0003-nao-guardar-respostas-pessoais-em-cache.md) continua valendo: perguntas pessoais são refeitas do mesmo jeito, mas nunca gravadas.

## Evidência

- Implementação: `app/assistant/knowledge.py`, `cache.py`, `main.py`, `db.py` e `config.py`.
- `evals/run.py`: os seis itens `inc03-*` passam.
- `evals/integrity.py`: os onze itens `indice-*` cobrem remoção, alteração, repetição, outra empresa, falha do provider, falha do banco, mudança durante a resposta e mudanças simultâneas.
