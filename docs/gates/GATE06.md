# GATE06: gate pareado, CI e README

- Data: 2026-12-28
- Ponto de partida: `e6b77c6` (fechamento do GATE05 com ressalva, em [GATE05.md](GATE05.md))
- Entrega: [`evals/gate.py`](../../evals/gate.py) e seus testes, [`quality-gate.yml`](../../.github/workflows/quality-gate.yml), [ADR 0007](../adr/0007-comparar-cada-item-com-a-baseline.md) e o [README](../../README.md)
- **O INC-05 continua parcialmente mitigado.** C1 e B1 estão abertos, e aprovar este gate não muda isso
- **O workflow ainda não rodou no GitHub.** Os passos dele foram ensaiados localmente, como descrito abaixo

`app/`, `compose.yaml`, `otel/`, a baseline e os itens das suítes não mudaram.

## Verificar

```bash
python -m unittest discover -s evals -p "test_*.py"
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python evals/gate.py
python evals/gate.py --completo
```

## Cenários do avaliador

Num clone descartável no Windows, com os comandos do [README](../../README.md#gate-e-ci):

| Cenário | Código | Resultado |
|---|---|---|
| A: a versão atual | `0` | 39 de 39 aprovados |
| B: `app/` da `v1-baseline` | `1` | 23 reprovados, todos de incidente, dos seis incidentes |
| C: `app` parado | `2` | os 39 em `ERROR`, nenhum aprovado |

A única diferença foi a porta do Postgres no host: a `5432` estava ocupada por outro projeto.

Item ausente, id repetido, status desconhecido, relatório cortado e baseline alterada são cobertos por `test_gate.py`: 30 testes, todos aprovados. Foram plantados 30 defeitos em `gate.py`, um por vez, em cópias descartáveis, e os testes denunciaram os 30.

## Ensaio do workflow

Os passos `run` do workflow foram executados na ordem, com as condições de cada um, num clone limpo: Linux, Python 3.12 e um Docker isolado, sem dados de outras execuções. As actions não fazem parte do ensaio.

| Versão | Gate principal | Gate completo | Depois |
|---|---|---|---|
| atual | código `0`, 39 de 39, em 45 s | código `0`, 96 de 96, em 544 s: `run.py` 39, `observability.py` 12, `integrity.py` 23, `security.py` 22 | ambiente desmontado, sem contêiner nem volume restante |
| sem a separação por empresa nos dois caches (INC-01) | código `1`, 4 reprovados: os quatro `inc01-*`, com o motivo de cada um | pulado, porque o passo anterior falhou | logs dos serviços guardados e ambiente desmontado, sem contêiner nem volume restante |

A segunda versão é a que o PR de demonstração deve publicar.

## Avaliação independente

**`PASS_GATE06_LOCAL`**, sem achado bloqueante. Não é uma aprovação de segurança: a do INC-05 continua em BLOCK, com C1 e B1 abertos.

O avaliador trabalhou em clones próprios, em Linux, e repetiu o gate completo (96 de 96), os cenários A, B e C e a versão que desfaz o INC-01. Acrescentou 78 casos adversários contra o comparador e uma regressão real: com os dois caches desligados, `cache-exato-mesma-empresa` e `cache-semantico-mesma-empresa` passaram de PASS para FAIL, com código `1`.

Quatro achados menores ficaram abertos no commit `fbd2a69`. O estado atual de cada um está no [suplemento](#suplemento-integridade-dos-riscos-conhecidos):

1. O gate não confere o `status` em `known_risks.json`. Trocado por `PASS`, ele seria impresso assim, embora fora da contagem. Quem barra essa mudança é a revisão do diff.
2. O [threat model](../threat-model.md) ainda diz que tudo foi verificado no Windows. O GATE06 rodou também em Linux.
3. Se uma suíte falhar no modo completo, os logs guardados são os do último ambiente. O motivo do item continua no relatório.
4. Um relatório JSON com aninhamento extremo interrompe o gate com código `1` e sem `gate.json`, no lugar do código `2`. Continua reprovando.

## Suplemento: integridade dos riscos conhecidos

Depois da aprovação acima, sobre o commit `fbd2a69`, os achados menores 1 e 2 foram corrigidos. As seções anteriores descrevem aquele commit, inclusive os 30 testes. `app/`, a baseline, `known_risks.json` e os itens das suítes não mudaram.

**Correção 01: `BLOCK_GATE06_POSTPASS_CORRECTION01`.** O gate passou a conferir o estado, o incidente e o limite do aceite de C1 e B1, mas não o resto do registro. A revisão independente mostrou três adulterações com código `0`: uma descrição "corrigido e certificado, PASS", uma quebra de linha que forjava uma linha `PASS C1 (INC-05)` e um campo extra `"fixed": true` copiado para o `gate.json`.

**Correção 02: `PASS_GATE06_POSTPASS_CORRECTION02`.** O registro inteiro é conferido por SHA-256 e por um esquema estrito, e a saída tem formato controlado ([ADR 0007](../adr/0007-comparar-cada-item-com-a-baseline.md)). O [threat model](../threat-model.md#riscos-residuais) separa o que foi verificado no Windows e em Linux.

Executado de novo, na versão final:

| Verificação | Ambiente | Resultado |
|---|---|---|
| `gate.py --completo`, versão atual | Linux | código `0`, 96 de 96 (39, 12, 23 e 22) |
| `app/` da `v1-baseline` | Linux | código `1`, 23 reprovados, todos de incidente |
| `app` parado | Linux | código `2`, 39 em `ERROR` |
| INC-01 desfeito, com os passos do workflow | Linux | código `1`, só os quatro `inc01-*` |
| 78 casos adversários da avaliação do GATE06 | Linux | nenhum falso `PASS` |
| 125 casos da revisão da correção 01, com o hash original | Linux | toda adulteração do registro dá código `2` |
| `test_gate.py` | Windows e Linux | 42 testes aprovados |
| 51 defeitos plantados em `gate.py` | Windows | os 51 denunciados |

Uma versão intermediária dos testes novos deixava passar 6 defeitos plantados, porque cada caso partia da cópia adulterada pelo anterior. Foi corrigida antes da versão final, e as execuções daquela versão não contam.

O avaliador rodou, no Windows e em Linux, casos próprios de adulteração, com o hash original e com o hash trocado junto, e 25 defeitos plantados, sem falha. Em Linux, com o ambiente no ar, conferiu também o gate principal, o registro adulterado e a aplicação parada. As quatro suítes, a `v1-baseline` e o INC-01 desfeito, ele conferiu pelos logs e relatórios, sem repetir.

**Estado dos achados menores:**

| Achado | Estado |
|---|---|
| 1. `status` dos riscos não conferido | corrigido |
| 2. threat model só citava o Windows | corrigido |
| 3. logs só do último ambiente no modo completo | aberto, sem mudança |
| 4. JSON com aninhamento extremo dá código `1` | aberto, sem mudança; vale também para o registro de riscos, se o hash for trocado junto |
| 5. espaço não separável e tabulação nos motivos saem como `\xa0` e `\t` no `gate.txt` | aberto; só na apresentação |
| 6. um item de suíte com nome disfarçado, como `xC1y`, não é reconhecido como C1 | aberto; exige mudar uma suíte |

**Limite conhecido:** quem troca o registro e o hash no mesmo commit ainda pode pôr uma descrição enganosa de uma linha. Ela sai abaixo do estado `KNOWN_VULNERABILITY_WAIVED`, e quem a barra é a revisão do diff.

C1 e B1 continuam abertos, e o INC-05, parcialmente mitigado. Este gate não é uma certificação de segurança.

## O que não foi verificado

- A execução real no GitHub Actions. As actions `checkout`, `setup-python` e `upload-artifact` não rodaram no ensaio.
- O passo de resumo gravou num arquivo comum, e não na página do GitHub.
- As imagens base foram copiadas do Docker local, e não baixadas do registro.
- C1 e B1 não são executados pelo gate. A variante de B1 "não envie por fax, envie ao contato acima" foi conferida só na função da política.

## Pendente para a publicação

O fork público, o push com a tag `v1-baseline`, a execução aprovada na `main` e a execução reprovada no PR que desfaz o INC-01. Os dois links entram na tabela do [README](../../README.md#gate-e-ci).
