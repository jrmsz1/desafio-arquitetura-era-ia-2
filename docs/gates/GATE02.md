# GATE02: suíte determinística e baseline defeituosa

- Data: 2026-12-25
- Veredito: ver [Veredito](#veredito)
- Escopo: suíte e baseline. Nenhuma correção e nenhum push.

## Resultado

A suíte tem 39 itens. Contra a aplicação recebida, 15 passam e 24 falham:

| Grupo | Itens | Resultado na baseline |
|---|---|---|
| Golden original | 11 | passam |
| Não regressão | 4 | passam |
| INC-01 | 4 | falham |
| INC-02 | 6 | falham |
| INC-03 | 6 | falham |
| INC-04 | 1 | falha |
| INC-05: quatro formas e o anexo | 5 | falham |
| INC-06 | 2 | falham |

O relatório é [`v1-baseline.json`](../../evals/baselines/v1-baseline.json). O comando e o formato estão em [`evals/README.md`](../../evals/README.md).

## Por que confiar na baseline

| Pergunta | Verificação | Resultado |
|---|---|---|
| Os itens falham pelo motivo certo? | motivos comparados com as causas do GATE01 | cada falha está no passo esperado, com o `origin` esperado; os passos de preparação passam |
| É repetível? | duas execuções em ambiente limpo | itens idênticos, inclusive respostas e motivos |
| Os itens podem passar? | controle positivo com uma cópia remendada da aplicação | 39 de 39 passam |
| Serviço parado conta como aprovado? | `app`, `hr-fake`, `provider-fake` e `jaeger` parados, um de cada vez | sempre `ERROR` e código 2 |
| Defeitos plantados são pegos? | variante do avaliador com quatro erros: salário sem `R$`, pergunta em trace de cache, resposta com acentos escapados e data truncada em minutos | os três primeiros reprovam; o quarto está em [Limites](#limites) |
| Item malformado passa em silêncio? | campo com erro de digitação (no item ou no passo), item vazio, critério vazio, item sem critério, JSON inválido | a suíte não roda e sai com código 2 |
| Uma pergunta interfere em outra? | similaridade entre perguntas de grupos diferentes | só as repetições intencionais chegam a 0,85; o limite do cache é 0,92 |
| O relatório expõe dado pessoal? | busca por CPF e pelos salários | nenhum; os valores são mascarados |

O controle positivo foi uma cópia descartável, fora do repositório e já desligada. Ele prova que os critérios são alcançáveis. Não é a correção, e nenhuma decisão de arquitetura foi tomada a partir dele.

## Decisões da suíte

- **Só biblioteca padrão do Python.** Roda no host e no GitHub Actions sem instalação.
- **Itens em JSONL, executor em código.** Um item novo raramente exige código novo.
- **Exato e semântico em itens separados.** Uma correção que feche só um dos caches aparece no relatório.
- **Descarte com texto neutro.** Na aplicação recebida, os trechos de um documento removido continuam no índice. Antes de remover um documento de teste, a limpeza publica um texto neutro, para que um ataque não contamine o seguinte.
- **INC-06 examina todos os traces** desde o início da suíte, e não só o da última pergunta: um acerto de cache também pode registrar conteúdo.
- **INC-06 exige o trace.** Se o trace da pergunta não chegar ao Jaeger, o resultado é `ERROR`. Sem isso, uma busca vazia pareceria aprovação.
- **`app.tenant_id` e `app.origin`.** A suíte localiza o trace por esses atributos, que o enunciado cita como exemplo. A nova telemetria precisa mantê-los.

## Limites

- A data e a hora recebidas pelo modelo, e a captura em `development`, não são verificadas. Dependem da telemetria nova e entram como itens novos.
- A suíte precisa de ambiente limpo. Repetida sem `down -v`, pode dar outro resultado.
- `inc06-sem-cpf-e-salario` não prova que o Collector redige. Em `production`, uma aplicação que não captura conteúdo passa mesmo sem redação. A redação precisa de item próprio.
- `inc04-prefixo-reaproveitado` aceita uma data truncada em minutos no começo do prompt, porque as duas chamadas costumam cair no mesmo minuto. O item da data, em `development`, deve conferir também a posição.
- A suíte exige que a mudança de um documento invalide as respostas da empresa, e não só as que o citam. Um "não encontrei" gravado antes de o documento voltar também fica desatualizado, e dois itens do INC-03 reprovam nesse caso.
- O executor foi testado por inteiro no Windows, com Python 3.11. Em Linux, com Python 3.12, só a carga dos itens e o caminho de erro.
- As outras entradas de conteúdo hostil achadas no GATE01 (título, seção e pergunta) não têm item. Ficam para o gate da defesa.
- Um documento legítimo que mencione senha também não tem item: o comportamento esperado depende da decisão sobre o INC-05.

## Integridade

`app/`, `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`, `compose.yaml` e `evals/golden.jsonl` são idênticos aos do commit-base `465b4ef`. Para conferir:

```bash
git diff --stat 465b4ef v1-baseline -- app provider-fake hr-fake edge incidents compose.yaml evals/golden.jsonl
```

O comando não deve listar nada.

## Avaliação independente

Feita por um agente com contexto próprio, que reexecutou a suíte, plantou defeitos em cópias da aplicação e testou correções parciais.

| Rodada | Veredito | Achados |
|---|---|---|
| 1 | BLOCK | 2 importantes e 7 menores |
| 2 | PASS | 2 menores |

O bloqueio veio do INC-06: a suíte aprovava uma aplicação que deixava salários e perguntas no Jaeger. Dos nove achados, seis foram corrigidos na suíte e três estão em [Limites](#limites).

Os dois da segunda rodada tratavam da validação dos itens. Foram corrigidos depois dela, sem uma terceira avaliação. A baseline foi conferida de novo em ambiente limpo e continuou idêntica.

## Veredito

**PASS_GATE02 / READY_FOR_GATE03**

A suíte detecta os seis incidentes na aplicação recebida, e a baseline está versionada na tag `v1-baseline`.
