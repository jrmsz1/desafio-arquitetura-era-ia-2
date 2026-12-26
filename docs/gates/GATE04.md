# GATE04: caches, dados pessoais, índice e prompt

- Data: 2026-12-25
- Ponto de partida: `3fd8ca6` (GATE03)
- Entrega: correção dos INC-01 a INC-04, um commit por incidente. O INC-05 continua aberto.

## Verificar

Cada suíte parte de um ambiente limpo:

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python evals/run.py
docker compose down -v && docker compose up -d --wait
python evals/observability.py
docker compose down -v && docker compose up -d --wait
python evals/integrity.py
```

## Progressão

Itens de `evals/run.py`, os mesmos 39 da baseline:

| Etapa | PASS | FAIL | ERROR | Itens que mudaram |
|---|---|---|---|---|
| Início | 17 | 22 | 0 | |
| INC-01 | 21 | 18 | 0 | os quatro `inc01-*` |
| INC-02 | 27 | 12 | 0 | os seis `inc02-*` |
| INC-03 | 33 | 6 | 0 | os seis `inc03-*` |
| INC-04 | 34 | 5 | 0 | `inc04-prefixo-reaproveitado` |

Os cinco que ainda falham são os `inc05-*`, que esperam o GATE05.

A avaliação integrada deixou três ressalvas, fechadas depois em [GATE04-FECHAMENTO.md](GATE04-FECHAMENTO.md), que acrescenta três itens a `integrity.py`. As contagens abaixo são as de cada etapa.

## INC-01

- Commit: `7686891f5b593baf355f8ead636e1668b58dc231`.
- Decisão: [ADR 0002](../adr/0002-isolar-os-caches-por-empresa.md). Relatório: [INC-01](../incidents/INC-01.md).
- `evals/observability.py`: 12 PASS. `evals/integrity.py`: 3 PASS.
- Junto deste commit vai o fechamento documental do GATE03: o registro da terceira avaliação em [GATE03.md](GATE03.md) e duas imprecisões do [ADR 0001](../adr/0001-passar-a-telemetria-pelo-collector.md). Nenhuma mudança na telemetria.

| Versão com defeito, em cópia descartável | Resultado |
|---|---|
| Caches sem a empresa na consulta | falham os quatro `inc01-*` e os dois `isolamento-*` |
| Busca semântica sem filtro só para a Boreal | falham os dois `isolamento-*` |
| Filtro por empresa só depois do `LIMIT` da busca semântica | falha `isolamento-cache-semantico` |
| Gravação semântica com uma linha a mais, para a empresa errada | falham os dois `isolamento-*` |
| Limiar em 0,80 | falha `limiar-cache-semantico` |

**Avaliação independente.** A primeira rodada bloqueou: o código estava certo, mas `isolamento-cache-semantico` só testava um sentido e não lia o banco, ao contrário do que os documentos diziam. O item foi reforçado, e o limiar, que nenhuma suíte protegia, ganhou um item. A segunda aprovou (`PASS_INC01`); esta frase é a única mudança posterior a ela.

## INC-02

- Commit: `c461390572842181c08e4384fd2ac05fd0f9ce87`.
- Decisão: [ADR 0003](../adr/0003-nao-guardar-respostas-pessoais-em-cache.md). Relatório: [INC-02](../incidents/INC-02.md).
- `evals/observability.py`: 12 PASS. `evals/integrity.py`: 8 PASS.
- **Adaptação em `evals/observability.py`:** a pergunta que exigia `exact_cache` era pessoal, o que a política nova impede. Foi trocada por uma de política, e a pessoal continua, agora esperando `model`. O `obs02` passou a exigir `cache.bypass` nas perguntas pessoais, e `app.cache.bypass_reason` entrou na lista de `production`: tem só o valor `personal`. Nenhum id mudou.

| Versão com defeito, em cópia descartável | Resultado |
|---|---|
| Perguntas pessoais lendo e gravando nos caches | falham `pessoal-cada-um-o-seu`, `pessoal-atualizado` e `pessoal-e-politica` |
| Perguntas pessoais só gravando | falham `pessoal-cada-um-o-seu`, pelas linhas novas nos caches, e `pessoal-e-politica` |
| Dados do RH de um colega citado no texto | falha `pessoal-so-de-quem-pergunta` |
| Dados do RH numa pergunta com "saldo", "salário", "CPF" ou "nome" que não é tratada como pessoal (uma versão para cada) | falha `pessoal-nao-reconhecida` |
| Raiz do trace com `model` em acerto exato | falha `obs04-metadados-da-raiz` |

**Avaliação independente.** A primeira rodada bloqueou. O código estava certo em ambiente limpo, mas os dois defeitos com dados do RH na tabela passavam por `run.py` e `integrity.py`: os itens não testavam a identidade nem a pergunta não reconhecida. Os documentos também não avisavam que respostas gravadas antes da correção continuam nos caches. A segunda bloqueou porque o item novo só detectava saldo e benefícios: as perguntas de salário, CPF e nome foram trocadas por outras que o simulador responderia com o dado. A terceira aprovou (`PASS_INC02`); esta frase é a única mudança posterior a ela.

## INC-03

- Commit: `fe29201c69b3500d1e373b1f2c800e3d1f94dda8`.
- Decisão: [ADR 0004](../adr/0004-publicar-documento-indice-e-caches-numa-transacao.md). Relatório: [INC-03](../incidents/INC-03.md).
- `evals/observability.py`: 12 PASS. `evals/integrity.py`: 19 PASS.

| Versão com defeito, em cópia descartável | Resultado |
|---|---|
| Caches sem limpeza e sem conferir a revisão na leitura | falham os itens de remoção, alteração, falha do banco, mudança durante a resposta (os dois) e revisão antiga |
| Trechos do documento removido preservados | falha `indice-remocao` |
| Publicação sem transação | falha `indice-falha-do-banco` |
| Limpeza dos caches de todas as empresas, na remoção e na publicação ou só na publicação | falha `indice-outra-empresa` |
| Um dos caches lido sem conferir a revisão (uma versão para cada) | falha `indice-revisao-antiga` |
| Gravação no cache sem travar a revisão, ou fora de uma transação | falha `indice-gravacao-simultanea` |
| Remoção com `404` que limpa os caches e muda a revisão | falha `indice-remocao` |
| Mudança só de título ignorada | falha `indice-alteracao` |
| Remoção que trava o documento antes da revisão | falha `indice-mudancas-simultaneas` |
| Pergunta pessoal sem nova tentativa | falha `indice-muda-durante-a-resposta` |
| Sem refazer a resposta e com gravação incondicional | falham `indice-muda-durante-a-resposta`, `indice-revisao-antiga` e `indice-gravacao-simultanea`; `indice-muda-sempre` dá `ERROR`, porque a segunda chamada ao modelo não acontece |

**Avaliação independente.** A primeira rodada bloqueou, sem achar defeito na aplicação: `indice-outra-empresa` só testava a remoção, o ADR 0004 contava errado as consultas à revisão, e a última linha desta tabela estava incompleta. Além disso, três casos sem cobrança na suíte ganharam uma: a gravação no cache fora de uma transação, o `404` e a mudança só de título. A segunda aprovou (`PASS_INC03`); esta frase é a única mudança posterior a ela.

## INC-04

- Decisão: [ADR 0005](../adr/0005-abrir-o-prompt-com-o-conteudo-estavel.md). Relatório: [INC-04](../incidents/INC-04.md).
- `evals/observability.py`: 12 PASS. `evals/integrity.py`: 20 PASS.
- **Reforço em `evals/observability.py`:** o `obs03` só via zeros, e um zero fixo no código passaria, como registrado no [GATE03](GATE03.md). Agora o provider é zerado antes da coleta, a primeira chamada precisa registrar 0 e as outras, 1.024 ou mais, sempre iguais ao provider. O `obs07` passou a reprovar, em vez de dar `ERROR`, uma data sem hora, e a reprovar uma data que não avança. Uma pergunta de política entrou em `development`, para a data não ser conferida só nas pessoais.

| Versão com defeito, em cópia descartável | Resultado |
|---|---|
| Data e hora de volta ao início do prompt | falham `inc04-prefixo-reaproveitado`, `prefixo-reaproveitado` e `obs03-atributos-genai` |
| Conteúdo variável no meio do manual, com mais de 1.024 tokens antes dele | falha `prefixo-reaproveitado` |
| Zero fixo no atributo dos tokens lidos do cache | falha `obs03-atributos-genai` |
| Prompt sem data e hora, só com o dia, com a data fixada na subida ou com a data só nas perguntas pessoais (uma versão para cada) | falha `obs07-data-e-hora` |

**Avaliação independente.** A primeira rodada bloqueou. A aplicação estava certa, mas uma data calculada só na subida passava em todas as suítes. Dois casos menores também passavam e agora reprovam: a data ausente nas perguntas de política e a perda parcial do prefixo. A segunda aprovou (`PASS_INC04`); esta frase é a única mudança posterior a ela. Um commit não contém o próprio SHA: o desta etapa é o que acrescenta esta seção.
