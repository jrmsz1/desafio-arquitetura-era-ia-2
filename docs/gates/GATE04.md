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

## INC-01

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
