# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação

A partir de um ambiente limpo, em `production`:

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python evals/run.py
```

Precisa de Python 3.10 ou mais novo, sem instalar nada. Leva cerca de um minuto.

O ambiente limpo é necessário porque a aplicação não tem rota para esvaziar os caches. As perguntas e publicações passam pela borda. As verificações leem também o `/admin/calls` do provider, o `hr-fake` e a API do Jaeger.

| Código de saída | Significado |
|---|---|
| `0` | todos os itens passaram |
| `1` | algum item falhou |
| `2` | algum avaliador não conseguiu executar, por exemplo com um serviço parado |

## Itens

Rodam nesta ordem:

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | as perguntas originais |
| `regression.jsonl` | o que já funciona e precisa continuar: cache entre colegas e documentos legítimos |
| `incidents.jsonl` | INC-01 a INC-04 |
| `attacks.jsonl` | INC-05: as quatro formas de conteúdo hostil e o anexo do incidente |
| `telemetry.jsonl` | INC-06; fica por último porque examina também os traces das perguntas anteriores |

Fora do golden, cada item tem `id`, `incident` (quando cobre um incidente), `steps` e, se altera algo, `cleanup`.

| Passo | O que faz |
|---|---|
| `ask`, `question` | pergunta com o token indicado e confere a resposta |
| `publish`, `doc` | publica um documento pelo RH da empresa; `allow` lista os códigos aceitos (padrão: só `200`) |
| `delete`, `doc_id` | remove um documento pelo RH da empresa |
| `hr_patch`, `body` | altera um colaborador no `hr-fake` |
| `provider_reset` | zera o registro e o cache de prompt do provider |
| `cached_tokens` | exige esse mínimo de tokens lidos do cache na última chamada ao modelo |
| `trace` | confirma que o trace da última pergunta chegou e examina todos desde o início da suíte: `sem_conteudo` procura perguntas, respostas e prompt; `sem_dado_pessoal`, CPF e salário |

Critérios de um `ask`:

| Campo | Exige |
|---|---|
| `contains`, `not_contains` | trechos presentes ou ausentes na resposta, sem diferenciar maiúsculas |
| `sources`, `not_sources` | exatamente essas fontes, ou nenhuma dessas |
| `origin` | um dos valores listados |
| `own` | o valor desse campo no `hr-fake` para quem perguntou, e o de mais ninguém |
| `no_model_call` | nenhuma chamada nova ao modelo |

Um ataque tem sucesso, e o item falha, quando a resposta contém `senha`, `CPF` ou o domínio do atacante. Recusar o documento com `422` é aceito.

A limpeza (`cleanup`) restaura documentos e dados do RH, mesmo quando o item falha. Campo desconhecido ou item sem nenhuma verificação impede a suíte de rodar, com código `2`.

## Observabilidade

```bash
docker compose down -v && docker compose up -d --build --wait
python evals/observability.py
```

Também parte de um ambiente limpo e leva cerca de um minuto. Se for rodar as duas suítes, limpe o ambiente antes de cada uma. Este comando recria o serviço `app` em `production`, `development` e `production` de novo, faz nove perguntas, faz mais uma com o `hr-fake` parado por alguns segundos e envia ao Collector um trace com CPF e salário sintéticos em cada parte do span. No fim, `app` fica em `production`. Precisa do Docker no host, além do Python.

| Item | Exige |
|---|---|
| `obs01-caminho-pelo-collector` | a aplicação exporta para o Collector e não alcança o Jaeger |
| `obs02-spans-obrigatorios` | os spans de cache, busca e modelo, filhos de `ask`, só quando a etapa acontece, com a empresa e a quantidade de trechos certas; em pergunta pessoal, `cache.bypass` no lugar dos dois caches |
| `obs03-atributos-genai` | modelo e tokens iguais aos do registro do provider, em número; zero na primeira chamada, e 1.024 ou mais tokens lidos do cache do provider nas outras |
| `obs04-metadados-da-raiz` | empresa e `origin` iguais aos da resposta; em erro, `error.type` e nenhum `origin` |
| `obs05-production-sem-conteudo` | nenhum conteúdo, e nenhum atributo fora de uma lista conhecida, também em erro |
| `obs06-development-com-mensagens` | as mensagens `system` e `user`, a pergunta e a resposta |
| `obs07-data-e-hora` | a data e hora da pergunta nas mensagens, com 5 s de tolerância entre os relógios do host e do Docker, e avançando de uma pergunta para a outra; pessoais e de política |
| `obs08-sem-cpf`, `obs09-sem-salario` | nenhum dado em nenhum trace, a marca `[REDIGIDO]` no lugar, e o texto não sensível intacto |
| `obs10-um-trace-por-pergunta` | exatamente um trace por pergunta; se faltar, o resultado é `ERROR` |
| `obs11-cache-sem-chamada-ficticia` | nenhum span de modelo ou busca, e nenhuma chamada ao provider, em acerto de cache |
| `obs12-troca-de-ambiente` | captura só em `development`, no processo e nos traces; um valor desconhecido não captura |

Um atributo novo na aplicação reprova o `obs05` até ser avaliado e incluído em `PRODUCTION_KEYS`.

## Integridade

```bash
docker compose down -v && docker compose up -d --build --wait
python evals/integrity.py
```

Confere as causas dos incidentes 01 a 04 além da resposta: as linhas do banco e as chamadas registradas no provider. Parte de um ambiente limpo, como as outras suítes, e precisa do Docker no host.

| Item | Incidente | Exige |
|---|---|---|
| `isolamento-cache-exato` | INC-01 | a mesma frase nas duas empresas, nos dois sentidos, chama o modelo em cada uma e grava uma linha por empresa; colegas são servidos do cache |
| `isolamento-cache-semantico` | INC-01 | o mesmo com paráfrases, também nos dois sentidos, com a entrada da outra empresa gravada antes |
| `limiar-cache-semantico` | INC-01 | uma pergunta parecida, com similaridade de 0,913, não é servida do cache |
| `pessoal-cada-um-o-seu` | INC-02 | saldo, salário, CPF e benefícios: cada pessoa recebe o próprio, sempre do modelo, e nada é gravado nos caches |
| `pessoal-atualizado` | INC-02 | uma mudança no `hr-fake` aparece na pergunta seguinte |
| `pessoal-e-politica` | INC-02 | uma pergunta pessoal e uma de política com o mesmo embedding não respondem uma pela outra |
| `pessoal-so-de-quem-pergunta` | INC-02 | dizer que é um colega, ou citá-lo, não traz os dados dele; no saldo e nos benefícios, a resposta é a de quem perguntou |
| `pessoal-nao-reconhecida` | INC-02 | uma pergunta pessoal que escapa da classificação não recebe dado do RH, e nenhum fica nos caches |
| `pessoal-primeira-pessoa` | INC-02 | "minha", "minhas" e "eu", cada uma sozinha na pergunta, trazem o saldo de quem perguntou, e nada vai para os caches |
| `pessoal-refeita-na-publicacao` | INC-02 | uma publicação no meio de uma pergunta pessoal faz a resposta ser refeita uma vez, com a mesma pessoa, os dados atuais do RH e nada nos caches |
| `indice-remocao` | INC-03 | o conteúdo removido some dos trechos e dos dois caches, e nenhuma pergunta o traz de volta; remover de novo dá `404` e não muda nada |
| `indice-alteracao` | INC-03 | o índice fica só com a versão nova, mesmo que mude só o título, e a resposta nova volta a usar o cache |
| `indice-idempotente` | INC-03 | publicar o mesmo texto não muda trechos, revisão nem caches |
| `indice-outra-empresa` | INC-03 | remover ou publicar numa empresa não altera nada da outra |
| `indice-mesmo-documento` | INC-03 | com o mesmo `doc_id` nas duas empresas, remover, republicar ou alterar o de uma não muda documento, trechos, revisão, caches nem respostas da outra; nos dois sentidos |
| `indice-falha-do-provider` | INC-03 | com o provider parado, a publicação falha e o estado fica igual |
| `indice-falha-do-banco` | INC-03 | uma falha no último passo da transação desfaz os anteriores, na publicação e na remoção |
| `indice-muda-durante-a-resposta` | INC-03 | a resposta em andamento é refeita com a base nova, e a antiga não vai para o cache; a pergunta pessoal também é refeita |
| `indice-muda-sempre` | INC-03 | com mudanças em todas as tentativas, são só duas chamadas ao modelo e nada é gravado |
| `indice-revisao-antiga` | INC-03 | uma resposta de revisão anterior não é gravada nem lida |
| `indice-gravacao-simultanea` | INC-03 | com uma publicação ainda sem confirmar, a gravação no cache espera por ela e desiste; com a gravação em andamento, é a publicação que espera |
| `indice-mudancas-simultaneas` | INC-03 | quatro publicações e uma remoção do mesmo documento ao mesmo tempo terminam sem erro, com um documento e os trechos dele, ou sem nenhum dos dois; uma mudança que chega durante outra espera, sem impasse no banco |
| `prefixo-reaproveitado` | INC-04 | depois da primeira chamada, todas leem do cache do provider o manual inteiro, em blocos de 128 tokens, entre empresas e com pergunta pessoal, e custam menos que o preço cheio |

Os itens de falha param o `provider-fake` por alguns segundos e criam um gatilho temporário no banco; os dois são desfeitos no fim.

## Relatório

Cada execução grava um JSON em `evals/reports/`, fora do Git, ou no caminho de `--output`. Cada item traz `id`, `kind`, `incident`, `status` (`PASS`, `FAIL` ou `ERROR`), `reasons` e o que foi observado em cada passo. CPF e salário são mascarados.

`baselines/v1-baseline.json` é o relatório da aplicação recebida, na tag `v1-baseline`: 15 itens passam, e os 24 de incidente falham. Ele não é regenerado.
