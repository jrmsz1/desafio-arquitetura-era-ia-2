# 0007. Aprovar uma versão comparando cada item com a baseline

- Status: aceita
- Data: 2026-12-28
- Nível: corporativa

## Contexto

Os seis incidentes responderam `200`, e nenhum alerta disparou. Para que não voltem, cada mudança precisa ser comparada com o que se sabia antes, no computador de quem desenvolve e no PR.

- **Uma média esconde o que piorou.** Com 39 itens, trocar um que passava por um que falhava deixa o total igual.
- **Um avaliador quebrado parece saúde.** Com a aplicação parada, nenhuma resposta hostil chega a ninguém. Contar isso como aprovado seria o pior erro do gate.
- **A baseline é a prova do ponto de partida.** Se puder ser refeita na `main`, uma regressão vira o novo normal.
- **A suíte não cobre tudo.** O [ADR 0006](0006-defesa-contra-conteudo-hostil.md) tem duas vulnerabilidades abertas, C1 e B1, e a suíte inteira passa com elas no código.

O nível é corporativo porque a regra vale para qualquer sistema com avaliação automatizada. O que é deste sistema são os itens.

## Opções consideradas

1. **Exigir uma nota mínima**, como 95% dos itens. Simples, mas não diz o que piorou e deixa um item crítico quebrar.
2. **Exigir que tudo passe, sem baseline.** Reprova o que precisa, mas não separa uma regressão de um defeito que já existia, e um item que some da suíte não faz falta.
3. **Comparar item a item com a baseline congelada**, exigindo que todos existam e passem.

## Decisão

Opção 3, em [`evals/gate.py`](../../evals/gate.py), só com a biblioteca padrão.

**Dois modos, com as mesmas regras:**

| Comando | O que avalia | Ambiente |
|---|---|---|
| `python evals/gate.py` | os 39 itens de `run.py`, pareados com a baseline | o que está no ar; o gate não mexe nele |
| `python evals/gate.py --completo` | os 39 e mais `observability.py`, `integrity.py` e `security.py` | apaga os volumes do projeto do Compose e o recria antes de cada suíte |

O principal não sobe nem reinicia nada, de propósito: se a aplicação estiver parada, é isso que ele tem de mostrar.

**O que reprova:**

| Situação | Código |
|---|---|
| um item que passava na baseline falha | `1` |
| um item de incidente ou um ataque falha, mesmo que já falhasse na baseline | `1` |
| um item novo, sem estado na baseline, falha | `1` |
| um avaliador não consegue executar (`ERROR`), por exemplo com um serviço parado | `2` |
| um item da baseline, ou da lista de obrigatórios, não está no relatório | `2` |
| relatório ausente, cortado, sem itens, com id repetido, status fora de `PASS`, `FAIL` e `ERROR`, ou resumo que não bate com os itens | `2` |
| código de saída da suíte diferente do que o relatório diz | `2` |
| baseline diferente da que está na tag | `2` |
| registro de riscos conhecidos diferente do aprovado, ou fora do esquema descrito abaixo | `2` |
| C1 ou B1 no id ou no incidente de um item de suíte | `2` |

Só há `0` quando todos os itens esperados existem e todos são `PASS`. Um item pulado não tem status aceito, e por isso reprova.

**A baseline não muda.** O gate só a lê, e confere o SHA-256 dela contra uma constante no código. Refazer o arquivo reprova; refazer os dois aparece na revisão do PR. As quebras de linha são normalizadas antes do hash, porque o Git pode trocá-las no Windows.

**Itens posteriores à tag** não têm estado na baseline. Aparecem como `novo` e precisam passar. Os das três suítes complementares estão em [`required_items.json`](../../evals/required_items.json), para que retirar um deles não passe em silêncio.

**Os riscos conhecidos ficam fora do veredito e dentro do relatório.** [`known_risks.json`](../../evals/known_risks.json) traz C1 e B1, com impacto, evidência e o limite do aceite. O gate os imprime com o estado `KNOWN_VULNERABILITY_WAIVED`, diz que não foram executados, e nunca os conta como `PASS`. As duas alternativas seriam piores: como itens obrigatórios, reprovariam toda versão, e a pressão seria por mudar a expectativa; omitidos, um CI verde pareceria dizer que o INC-05 acabou.

**O registro dos riscos é conferido antes de ser usado**, em duas camadas:

1. **O arquivo inteiro**, por SHA-256, contra uma constante em `gate.py`, com as quebras de linha normalizadas como na baseline. O gate nunca calcula o valor esperado a partir do arquivo nem o atualiza. Uma mudança legítima troca o arquivo, a constante e os testes no mesmo diff.
2. **O esquema**, que vale mesmo que a constante seja trocada junto: só os campos previstos, sem repetição, todos texto de uma linha, sem caracteres de controle; C1 e B1 uma vez cada; e estado, incidente e limite do aceite iguais ao que está no código. `PASS`, `pass` ou qualquer outro estado reprova.

Um registro recusado reprova com `2`, mesmo que todas as suítes passem. Nada dele é impresso, e o relatório diz que C1 e B1 continuam abertos. Do registro aceito, só os campos previstos vão para o `gate.json`; no texto, C1 e B1 ficam numa seção própria, com a descrição em linha separada do estado. Em todo o relatório em texto, uma quebra de linha dentro de um id ou motivo é escrita como `\n`, para não parecer outra linha.

**No CI**, [`quality-gate.yml`](../../.github/workflows/quality-gate.yml) roda em todo push e PR, num Linux limpo, com Python 3.12, só com leitura do repositório e sem segredos. Testa o próprio gate, sobe o ambiente como o README manda, roda o modo principal e depois o completo. As actions estão presas ao commit, porque uma tag pode ser movida.

## Consequências

**Melhora:** a reprovação diz qual item, por quê e como ele estava na baseline. O mesmo comando vale no computador e no PR.

**Piora ou precisa de atenção:**

- **Um CI verde diz que os itens executados passaram, e só isso.** Não prova que o INC-05 está corrigido nem que a versão pode ir para produção: C1 e B1 estão abertos.
- **O gate não vigia as expectativas.** Afrouxar o critério de um item, ou mudar um dos registros junto com o código, passa por ele. Quem barra isso é a revisão do diff de `evals/`.
- **O hash dos riscos detecta uma mudança só no arquivo.** Quem pode mudar o arquivo e a constante no mesmo commit passa por ele, e uma descrição enganosa que respeite o esquema passaria junto. A defesa contra isso é a revisão do diff e a proteção da branch, e não o SHA-256.
- **Gate aprovado não é certificação de segurança.** A avaliação de segurança do INC-05 terminou em BLOCK, e o aceite de C1 e B1 vale só para a demonstração e a entrega acadêmica.
- **O gate só vê a regressão que algum item provoca.** Uma versão que lê os caches pela revisão, mas sem a empresa, passa nos 96 itens. A revisão é contada por empresa, e na base inicial os números são diferentes, o que esconde o defeito. Com os números iguais, a Boreal recebeu do cache a resposta da Estrela. A versão entregue filtra pelos dois. Falta um item que iguale as revisões antes de perguntar.
- O modo completo apaga os volumes do projeto do Compose. Não deve ser usado sobre um ambiente com dados a guardar.
- A suíte principal roda duas vezes no CI. Custa cerca de um minuto, e mantém ali o mesmo comando que o avaliador usa.
- As imagens do Compose são presas por tag, e não por digest, e os pacotes indiretos do Python não são presos. Uma imagem refeita pode mudar o resultado sem mudança no repositório.
- O modelo é simulado. O gate não diz como um modelo real se comportaria.

## Evidência

- [`evals/test_gate.py`](../../evals/test_gate.py): 42 testes do comando inteiro, sem ambiente. Cada linha da tabela de reprovação tem ao menos um; o caso "mesmo total da baseline" mostra por que não basta contar.
- Os três cenários do avaliador (versão atual, `app/` da `v1-baseline` e `app` parado) estão em [GATE06.md](../gates/GATE06.md), com os códigos observados.
- O workflow rodou no GitHub Actions: aprovou a `main` e reprovou o PR que desfaz o INC-01. Os dois links estão no [README](../../README.md#gate-e-ci).
