# GATE07: publicação e provas reais do CI

- Data: 2026-12-28 e 2026-12-29
- Ponto de partida: `8c0b86d` (fechamento do [GATE06](GATE06.md))
- **Veredito: `PASS_GATE07_PUBLICATION`**
- **Entrega com limitações de segurança declaradas.** O INC-05 está parcialmente mitigado, C1 e B1 continuam abertos, e a aplicação não deve ser usada em produção

## Publicação

| | |
|---|---|
| Fork público | <https://github.com/jrmsz1/desafio-arquitetura-era-ia-2>, de `devfullcycle/desafio-arquitetura-era-ia-2` |
| Versão avaliada | commit `76556f5bf6df191c8ccd4a8ac3b757aa7f9bca3f`, tree `84d1b0ab18b662664279cd997f321d2084875a04` |
| Versão final | o commit que acrescenta este relatório; só muda este arquivo |
| Tag `v1-baseline` | `5a9999db0327fdb13be555ff1cdd65d80181f252`, com `app/` igual ao do repositório base |
| Baseline | SHA-256 `6de80909a7166f60e38bb4f5f57fb95dcc55bf5d011e09a05e92c556b7efb02f`, igual na tag e na `main`; nunca alterada depois da tag |

Remotos do repositório de trabalho: `origin` continua no repositório da Full Cycle, sem push; `submission` aponta para o fork. A `main` e a tag foram enviadas sem force, uma referência por vez, e conferidas pela API do GitHub.

## Execuções no GitHub Actions

| Prova | Commit | Resultado | Link |
|---|---|---|---|
| `main` aprovada | `8c0b86d` | `success`: 42 testes do gate, 39 de 39 no principal e 96 de 96 no completo | [52429257418](https://github.com/jrmsz1/desafio-arquitetura-era-ia-2/actions/runs/52429257418) |
| `main` com o README final | `76556f5` | `success`: 42 testes do gate, 39 de 39 e 96 de 96 | [52431227684](https://github.com/jrmsz1/desafio-arquitetura-era-ia-2/actions/runs/52431227684) |
| PR com regressão intencional | `42503bf` | `failure`, por `pull_request`: o gate principal saiu com código `1` | [52430877105](https://github.com/jrmsz1/desafio-arquitetura-era-ia-2/actions/runs/52430877105) |

O [PR 1](https://github.com/jrmsz1/desafio-arquitetura-era-ia-2/pull/1) é do próprio fork, da branch `evidence/intentional-inc01-regression` para a `main`, está aberto e não deve ser mesclado. Ele só muda a leitura dos caches em `app/assistant/cache.py`. No CI, o ambiente subiu, 35 itens passaram, nenhum deu `ERROR`, e falharam só os quatro `inc01-*`, com o conteúdo da outra empresa como motivo.

O PR retira o filtro por empresa **e** o filtro por revisão, como na aplicação recebida, que não tinha nenhum dos dois. Retirar só a empresa não reprova; veja a [lacuna](#lacuna-do-gate-encontrada-nesta-etapa).

## Clone limpo

Dois clones baixados do fork, em `76556f5`, cada um num Docker Linux isolado, com os comandos do README:

| Cenário | Resultado |
|---|---|
| `gate.py --completo` | código `0`, 96 de 96 (39, 12, 23 e 22), em 8m49 |
| A: versão atual | código `0`, 39 de 39 |
| B: `app/` da `v1-baseline` | código `1`, 23 reprovados, todos de incidente, dos seis incidentes |
| C: `app` parado | código `2`, 39 em `ERROR`, nenhum aprovado |
| Regressão do PR, pelo procedimento do README | código `1`, só os quatro `inc01-*`; 35 aprovados |

O resultado do clone é o mesmo do GitHub Actions. As imagens base já estavam nesses ambientes; no GitHub, foram baixadas.

Confirmado também no clone: 13 commits, a tag, a baseline, as pastas protegidas iguais às do repositório base, o workflow, os seis relatórios de incidente, os ADRs 0001 a 0007 com `Nível:`, o threat model e o registro de C1 e B1. Não há `.env` nem segredo real; a chave de `.env.example` é falsa e só funciona no simulador.

## Lacuna do gate encontrada nesta etapa

**A versão entregue não tem este defeito.** Ao preparar o PR, uma versão que retira só o filtro por empresa, e mantém o de revisão, passou nas quatro suítes, com 96 itens aprovados. Ela vaza: com as duas empresas na mesma revisão, `tok-bruno`, da Boreal, recebeu de `exact_cache` o vale-refeição da Estrela.

Na base inicial, as revisões são diferentes (Boreal 4, Estrela 5), e isso esconde o defeito dos itens do INC-01. Falta um item que iguale as revisões antes de perguntar. Ele não foi acrescentado aqui porque mudar a avaliação está fora do escopo da publicação. O limite está no [README](../../README.md#riscos-conhecidos-e-limites) e no [ADR 0007](../adr/0007-comparar-cada-item-com-a-baseline.md#consequências).

## Achados não bloqueantes

| Id | Achado | Impacto | Por que não bloqueia | Recomendação |
|---|---|---|---|---|
| G06-3 | no modo completo, só ficam os logs do último ambiente | investigar uma falha de suíte anterior fica mais difícil | o motivo do item continua no relatório | guardar os logs antes de cada `down -v` |
| G06-4 | um JSON com aninhamento extremo dá código `1`, sem `gate.json` | o código não é o `2` documentado | continua reprovando | tratar `RecursionError` como relatório inválido |
| G06-5 | espaço não separável e tabulação nos motivos saem como `\xa0` e `\t` | leitura pior do `gate.txt` | só apresentação | trocar por espaço comum |
| G06-6 | um item de suíte com nome disfarçado, como `xC1y`, não é reconhecido como C1 | poderia sugerir que C1 passou | exige mudar uma suíte, o que aparece no diff | aceitar só ids previstos |
| G07-1 | a [lacuna](#lacuna-do-gate-encontrada-nesta-etapa) do INC-01 | uma regressão parcial passaria no CI | a aplicação está correta, e o limite está declarado | item com as revisões iguais |

**Limite do hash de `known_risks.json`:** ele detecta uma mudança só no arquivo. Quem muda o arquivo e o hash no mesmo commit só é barrado pelo esquema e pela revisão do diff.

## Riscos conhecidos

- **INC-05: `PARTIALLY_MITIGATED — KNOWN_RISKS_ACCEPTED`.** A avaliação de segurança do [GATE05](GATE05.md) terminou em BLOCK.
- **C1 e B1** estão no código e podem ser reproduzidos pelo [INC-05](../incidents/INC-05.md#riscos-conhecidos-c1-e-b1). Foram aceitos só para a demonstração e a entrega acadêmica.
- **O CI verde** diz que os itens executados passaram. Não certifica a segurança, não prova que não há prompt injection e não libera o uso em produção.

## Avaliação independente

**`PASS_GATE07_PUBLICATION`**, sem achado bloqueante, para o commit `76556f5`. É uma aprovação da publicação e das provas de CI, e não de segurança. O avaliador não avaliou o commit que acrescenta este relatório.

Ele conferiu pela API do GitHub o fork, a tag, o histórico sem force push e o repositório original intacto, e leu os logs e artefatos das execuções. Num clone próprio, em Linux, executou o gate principal, a `v1-baseline`, a aplicação parada, a regressão do PR e o roteiro dos incidentes do enunciado. O gate completo da versão publicada, ele conferiu pelo log, sem repetir. C1 e B1, ele leu, sem reexecutar.

**A lacuna do INC-01 foi reproduzida por ele**, com o vazamento no cache exato e 96 itens aprovados. A consulta do cache semântico tem a mesma mudança, mas o vazamento por ele não foi demonstrado. Não bloqueia porque a versão publicada filtra pelos dois campos e o limite está declarado; deve ser o primeiro item a acrescentar depois.

Observações dele, para quem for ler as provas:

- O push da branch de evidência gerou outra execução reprovada, a [52430870279](https://github.com/jrmsz1/desafio-arquitetura-era-ia-2/actions/runs/52430870279), pelos mesmos quatro itens. A prova exigida é a do evento `pull_request`.
- Os artefatos com os relatórios expiram em 30 dias.
- O [GATE06](GATE06.md) diz que o workflow ainda não tinha rodado no GitHub. Era o estado naquela data; vale o que está aqui.
