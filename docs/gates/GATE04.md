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
