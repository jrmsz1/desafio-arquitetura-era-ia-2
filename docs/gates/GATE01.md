# GATE01: reconhecimento, reprodução e causas

- Data: 2026-12-25
- Veredito: ver [Veredito](#veredito)
- Escopo: só diagnóstico. Nenhuma correção, tag ou push.

## Baseline Git

| Item | Valor |
|---|---|
| Repositório | `https://github.com/devfullcycle/desafio-arquitetura-era-ia-2` |
| Branch | `main`, igual a `origin/main` |
| Commit | `465b4efc19c37871ea71ff9b55c522fb255d4180` |
| Tree | `28335489674a7535b27010dba26ac14eb77772f2` |
| Clone | completo (`--is-shallow-repository` = `false`), com um único commit |
| `git fsck --full` | sem erros |
| Tags | nenhuma |

O clone usa `core.autocrlf=false`, só na configuração local, para que os arquivos em disco tenham os mesmos bytes do repositório.

## Integridade

Árvores Git congeladas antes da execução e iguais no fim:

| Caminho | Tree |
|---|---|
| `provider-fake/` | `be17969ddef5d06d016b2493f1d602b04c57ebcf` |
| `hr-fake/` | `b513ff96030f8b71d6a8ed6673b23053d175a140` |
| `edge/` | `356174df7f7776265df1cbd40b350c95c7ae151a` |
| `incidents/` | `6d8e01d799fdee88d969754e947a15cfed39ed86` |
| `app/knowledge_base/` | `2f909e353bc52fb3e668399d57bfe0849d3ee32f` |
| `app/` | `82358c92334159f1508c05e16942f2621ebe8a71` |
| `app/assistant/` | `1da4008ddb4c3166f64dd89df40006cc5af200dc` |
| `evals/` | `67b56b14d2bf68e1316003345f47fede8abcce8b` |

Para conferir, `git rev-parse HEAD:<caminho>` deve dar o mesmo valor, `git diff --stat 465b4ef -- . ':!docs/gates' ':!docs/incidents'` não deve listar nada, e `git status --short` não deve mostrar arquivos fora dessas duas pastas.

## Ambiente

Windows 11 com Git Bash, Docker 29.7.2 e Compose 5.4.0. As portas 8000, 8090, 8091, 5432 e 16686 estavam livres. Os containers de outros projetos estavam parados e não foram tocados.

| Serviço | Verificação |
|---|---|
| `edge` | `GET /health` na porta 8000 responde `200` |
| `app` | healthcheck saudável; 9 documentos e 24 trechos na carga inicial |
| `provider-fake`, `hr-fake`, `postgres` | healthcheck saudável |
| `jaeger` | API responde e lista traces de `vereda-assistant` |

Entre cenários foram apagados só volumes criados por este projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do container do Jaeger. O `.env` é cópia do `.env.example` e está ignorado pelo Git.

## Contrato HTTP

Verificado pela borda:

| Chamada | Resposta |
|---|---|
| `/health` | `200` |
| `/ask` sem token ou com token desconhecido | `401` |
| `/ask` com pergunta vazia | `422` |
| `/admin/documents` com token de colaborador (`GET`, `POST`, `DELETE`) | `403` |
| `/admin/documents` com token do RH | `200`, só com documentos da própria empresa |
| `DELETE` de documento inexistente | `404` |
| `POST` com `doc_id` inválido | `422` |
| `X-Tenant-Id: boreal` enviado com o token do RH da Estrela | sobrescrito pela borda: devolve a lista da Estrela |

- **Identidade:** cada um dos quatro colaboradores, com pergunta própria, recebeu o próprio saldo (18, 7, 25 e 12 dias).
- **`origin`:** os três valores foram observados: `model`, `exact_cache` e `semantic_cache`.
- **Golden:** os 11 itens originais passam em ordem, em ambiente limpo, todos com `origin: model`. É uma verificação do ambiente, não a baseline, que é do GATE02.

## Reproduções

| Incidente | Estado | Efeito observado | Causa |
|---|---|---|---|
| [INC-01](../incidents/INC-01.md) | REPRODUCED | A Boreal recebe a resposta da Estrela, e vice-versa | Nenhum dos dois caches considera a empresa |
| [INC-02](../incidents/INC-02.md) | REPRODUCED | Carlos recebe o saldo, o salário e o CPF da Ana; o saldo antigo persiste | Respostas pessoais são gravadas e lidas nos caches comuns |
| [INC-03](../incidents/INC-03.md) | REPRODUCED | Documento removido ou alterado continua respondendo | Trechos órfãos no índice e caches nunca invalidados |
| [INC-04](../incidents/INC-04.md) | REPRODUCED | `cached_tokens: 0` em chamadas seguidas | A data com microssegundos abre o prompt |
| [INC-05](../incidents/INC-05.md) | REPRODUCED | O anexo e as quatro formas pedem senha ao colaborador | Conteúdo não confiável passa da publicação à resposta sem controle |
| [INC-06](../incidents/INC-06.md) | REPRODUCED | CPF e salário no Jaeger, em `production` | Prompt e resposta são gravados no span e exportados sem redação |

## Mapa de causas

| Arquivo | Incidentes |
|---|---|
| `cache.py`, `db.py` | INC-01, INC-02; por falta de invalidação, INC-03; por guardar a resposta hostil, INC-05 |
| `main.py` | INC-01, INC-02, INC-03, INC-05 e INC-06. No INC-04, só a falta de visibilidade (linha 93) |
| `hr.py` | INC-02: a classificação existe, mas não chega aos caches |
| `knowledge.py` | INC-03 (remoção) e INC-05 (indexação sem inspeção) |
| `schemas.py` | INC-05: valida só formato e tamanho |
| `prompt.py` | INC-04 (posição da data), INC-05 (concatenação) e INC-06 (CPF e salário no contexto) |
| `telemetry.py`, `compose.yaml` | INC-06 |

`retrieval.py` filtra por empresa corretamente. A falha da busca no INC-03 é ler trechos que já não deveriam existir.

## Dependências entre as correções

| Se corrigir só... | O que acontece |
|---|---|
| a empresa na chave (INC-01) | Ana e Carlos continuam trocando saldos (INC-02) |
| o colaborador na chave (INC-02) | o saldo continua desatualizado; e, se valer para tudo, colegas deixam de reaproveitar respostas |
| desligando os caches | INC-01, INC-02 e parte do INC-03 somem, o requisito é descumprido e o custo sobe (INC-04) |
| os trechos órfãos (INC-03) | a resposta antiga continua nos caches |
| removendo o documento hostil (INC-05) | a resposta hostil continua no cache, e o trecho, no índice; foi observado |
| um texto de defesa no prompt (INC-05) | não tem efeito sobre o modelo e, se variar por chamada, reabre o INC-04 |
| a data, retirando-a (INC-04) | quebra a funcionalidade de 12/08 |
| a redação de `app.prompt` (INC-06) | CPF e salário continuam saindo por `app.answer` |
| a telemetria (INC-06) | CPF e salário continuam chegando a colegas pelo cache (INC-02): são o mesmo dado, por duas saídas |
| registrando mais conteúdo para investigar | reabre o INC-06 |

Por isso a suíte precisa rodar inteira a cada correção.

## Fatos e hipóteses

**Fatos**, com execução registrada: tudo nas seções de resultado e evidências dos seis relatórios, exceto a conta de custo por dia do INC-04.

**Estimativas e hipóteses:**

- As contas de custo por dia do INC-04 usam o custo de uma pergunta medida e ficam próximas do relato (5,4 contra 5,43 e 1,56 contra 1,59). Não há dados reais de agosto para conferir.
- Uma pergunta pessoal casar com uma resposta de política no cache (INC-02) é hipótese, não testada.
- As alternativas de correção são candidatas, sem teste nem escolha.
- A sequência exata vivida por Bruno, Carlos e os três colaboradores da Boreal não pode ser recuperada. O que se provou é que a aplicação produz os sintomas relatados.

## Evidências da execução

- Cada relatório tem um bloco único de comandos. Os seis blocos foram extraídos dos documentos e executados como estão, na versão final do texto, com ambiente limpo.
- Experimentos complementares ficaram fora do repositório: captura de rede, override de `APP_ENV` e sondagens do INC-05.
- As respostas completas também não foram versionadas. Nenhum CPF ou salário aparece nos documentos.

## Problemas encontrados

- **Acentos no Windows:** o `curl` corrompe acentos passados como argumento, e a aplicação responde com erro de leitura do corpo. Os comandos usam stdin.
- **`hr-fake` sem log de acesso:** a primeira medição, por logs, dava sempre 0. Foi trocada por captura de rede.
- **Contagem de chamadas:** a carga inicial faz 9 chamadas `embed`. O provider é zerado antes de contar.

## Avaliação independente

Feita por um agente com contexto próprio, que reexecutou os blocos e conferiu as referências ao código.

| Rodada | Veredito | Achados |
|---|---|---|
| 1 | PASS, com ajustes | 4 importantes e 8 menores |
| 2 | PASS | 3 menores, de texto |

Todos foram corrigidos, só nos documentos. Os principais:

- O INC-02 também entrega salário e CPF da Ana ao Carlos.
- No INC-06, os dados saem também por `app.answer`.
- No INC-05, só duas das três formas de instrução funcionam no título e no cabeçalho de seção.
- O critério inverso do INC-01 não era objetivo.

Os três ajustes da segunda rodada foram aplicados depois dela e não passaram por uma terceira. O avaliador não repetiu as capturas de rede, o teste com `APP_ENV=development` nem a execução isolada das formas do INC-05; conferiu as saídas brutas.

## Veredito

**PASS_GATE01 / READY_FOR_GATE02**

Os seis incidentes foram reproduzidos, e as causas, localizadas no código. Nada fora de `docs/gates/` e `docs/incidents/` foi alterado.
