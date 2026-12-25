# 0005. Abrir o prompt com o conteúdo estável

- Status: aceita
- Data: 2026-12-25
- Nível: software

O nível é de software porque a decisão é a ordem interna de um texto montado em `prompt.py`. Não muda componentes, contratos HTTP nem dados.

## Contexto

O provider cobra um décimo do preço pelos tokens de entrada cujo prefixo já viu há pouco, a partir de 1.024 tokens. No [INC-04](../incidents/INC-04.md), a data e a hora, com microssegundos, passaram a abrir a mensagem de sistema. Toda chamada passou a divergir nos primeiros 13 tokens, e o manual, de 1.439, voltou a ser cobrado inteiro.

A data e a hora são um requisito: precisam continuar no prompt, certas, em toda chamada.

## Opções consideradas

1. **Tirar a data, ou deixar só o dia.** Recupera o cache e quebra a funcionalidade.
2. **Data na mensagem do usuário.** Aproveita o mesmo tanto, como mostrou o experimento do INC-04. Mistura, porém, uma informação da aplicação com a pergunta e os documentos.
3. **Data no fim da mensagem de sistema, depois do manual.**

## Decisão

Opção 3. O manual vem primeiro, igual em toda chamada e para todas as empresas. Tudo o que varia vem depois: data e hora, pergunta, contexto e dados do colaborador.

Medido em ambiente limpo, com as duas perguntas do INC-04:

| 2ª chamada | Entrada | Lidos do cache | Saída | Custo (US$) | Duração |
|---|---|---|---|---|---|
| Data antes do manual | 1.643 | 0 | 41 | 0,0045175 | 1.369 ms |
| Data depois do manual | 1.642 | 1.408 | 41 | 0,0013470 | 805 ms |

São 70% a menos no custo da chamada. A conta: 234 tokens a US$ 2,50 por milhão, 1.408 a US$ 0,25 e 41 a US$ 10,00.

## Consequências

**Melhora:** a partir da segunda chamada, o manual é cobrado com desconto, entre empresas e tipos de pergunta diferentes. A perda desse efeito, mesmo parcial, agora reprova na suíte.

**Piora ou precisa de atenção:**
- Qualquer conteúdo variável posto antes do manual desfaz o ganho. O mesmo vale para as defesas do INC-05.
- A primeira chamada, e a que vem depois de cinco minutos sem uso, pagam o preço cheio.
- Mudar o manual invalida o prefixo uma vez.
- O ganho depende das regras do provider: mínimo de tokens, prazo e preço.

Este cache não é o de respostas dos ADRs [0002](0002-isolar-os-caches-por-empresa.md) a [0004](0004-publicar-documento-indice-e-caches-numa-transacao.md). Aquele evita a chamada; este só a barateia. O provider reaproveita o processamento do manual, que não tem dado de empresa nem de pessoa.

## Evidência

- Implementação: `system_prompt()`, em `app/assistant/prompt.py`.
- `evals/run.py`: `inc04-prefixo-reaproveitado` passa.
- `evals/integrity.py`: `prefixo-reaproveitado` confere tokens e custo entre empresas, e com uma pergunta pessoal.
- `evals/observability.py`: `obs07-data-e-hora` confere a data e a hora recebidas pelo modelo, inclusive que elas avançam a cada pergunta, e `obs03` exige no trace os tokens lidos do cache que o provider registrou.
