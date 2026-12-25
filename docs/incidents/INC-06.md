# INC-06: CPF e salário nos traces

- Estado: **FIXED**, em 2026-12-25 (reproduzido na mesma data)
- Relato original: [`incidents/`](../../incidents/)
- Correção: [ADR 0001](../adr/0001-passar-a-telemetria-pelo-collector.md), descrita em [Depois](#depois-a-correção)

As seções até "Riscos de regressão" descrevem a aplicação **antes** da correção. Os comandos e as linhas de código citadas valem na tag `v1-baseline`.

## Relato

A auditoria do DPO encontrou CPF e salário de colaboradores nos traces do Jaeger de produção, a que toda a engenharia tem acesso. O suporte precisa continuar investigando reclamações.

## Pré-condições

- Aplicação recebida, no commit `465b4ef`, sem alteração em `app/`.
- Ambiente limpo: 24 trechos indexados, os dois caches vazios e os simuladores no estado inicial. O `down -v` do bloco apaga só volumes deste projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do Jaeger.
- Bash, na raiz do repositório. O corpo vai por stdin porque o `curl` do Windows corrompe acentos passados como argumento, e a aplicação responde `There was an error parsing the body`.

## Comandos

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
sql() { docker compose exec -T postgres psql -U vereda -d vereda -At -c "$1"; }

docker compose exec -T app printenv APP_ENV OTEL_EXPORTER_OTLP_ENDPOINT
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-ana "Qual é o meu salário?" | grep -o '"origin":"[a-z_]*"'
ask tok-ana "Qual é o meu CPF?" | grep -o '"origin":"[a-z_]*"'
sleep 3
# Mostra nomes, tamanhos e presença de dado pessoal, nunca os valores
docker compose exec -T app python - <<'PY'
import json, re, urllib.request
url = "http://jaeger:16686/api/traces?service=vereda-assistant&limit=500"
for t in json.load(urllib.request.urlopen(url))["data"]:
    for s in t["spans"]:
        env = {x["key"]: x["value"] for x in t["processes"][s["processID"]]["tags"]}["deployment.environment.name"]
        print("span", s["operationName"], "| ambiente", env, "| spans no trace", len(t["spans"]))
        for x in s["tags"]:
            v = str(x["value"])
            if x["key"].startswith("app."):
                print("  ", x["key"], len(v), "caracteres", "CPF" * bool(re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", v)), "SALARIO" * ("Salário: R$" in v))
PY
grep -rn "APP_ENV" app/assistant
```

## Resultado esperado da reprodução

Os traces das perguntas pessoais respondidas pelo modelo têm CPF e salário em `app.prompt`. Quando a pergunta é sobre salário ou CPF, o dado aparece também em `app.answer`. Os cinco traces têm a pergunta em texto aberto, mesmo com `APP_ENV=production`.

## Resultado observado

| Trace | Conteúdo capturado | CPF em | Salário em |
|---|---|---|---|
| Saldo de férias, `model` | `app.question`, `app.prompt` (1.022 caracteres), `app.answer` | `app.prompt` | `app.prompt` |
| Mesma pergunta, `exact_cache` | `app.question` | nenhum | nenhum |
| Vale-refeição, `model` | `app.question`, `app.prompt` (750 caracteres), `app.answer` | nenhum | nenhum |
| `Qual é o meu salário?`, `model` | os três | `app.prompt` | `app.prompt` e **`app.answer`** |
| `Qual é o meu CPF?`, `model` | os três | `app.prompt` e **`app.answer`** | `app.prompt` |

## Evidências

- **Serviço:** `vereda-assistant`, um único span por requisição, chamado `ask`. Não há span de cache, de busca nem de chamada ao modelo.
- **Outros atributos:** `app.tenant_id`, `app.employee_id`, `app.origin`, `app.total_tokens` e, no acerto semântico, `app.semantic_similarity`.
- **Caminho:** `OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318`, da aplicação direto para o Jaeger. O compose não tem Collector.
- **Ambiente:** com `APP_ENV=development`, por um arquivo de override temporário, o trace do saldo de férias foi igual: CPF e salário em `app.prompt`, com os mesmos atributos. `APP_ENV` só é lido para virar atributo do recurso.
- **`.env`:** definir `APP_ENV=development` nele não muda o serviço `app`. `docker compose config` continua mostrando `production` nele, porque `environment:` tem precedência.

Nenhum valor pessoal foi copiado para este relatório.

## Diagnóstico

Para responder uma pergunta pessoal, `employee_block` põe no contexto o CPF e o salário, mesmo quando se pergunta só sobre férias. Depois da chamada, `ask` grava a mensagem do usuário inteira em `app.prompt` e a resposta em `app.answer`, sem olhar o ambiente. O exportador envia tudo direto ao Jaeger, sem ponto intermediário que possa filtrar.

São três falhas somadas:

1. captura de conteúdo sem depender do ambiente;
2. nenhuma redação antes do backend;
3. dado além do necessário no contexto. O salário e o CPF também chegam ao provider.

O trace também não atende bem ao suporte: registra só a mensagem do usuário, sem a de sistema, e não separa as etapas.

## Código

| Trecho | Papel |
|---|---|
| [`app/assistant/main.py:91`](../../app/assistant/main.py#L91) | grava a mensagem do usuário em `app.prompt`: principal saída de CPF e salário |
| [`app/assistant/main.py:59`](../../app/assistant/main.py#L59) e [`:92`](../../app/assistant/main.py#L92) | pergunta e resposta gravadas em qualquer ambiente; a resposta é a segunda saída de CPF e salário |
| [`app/assistant/prompt.py:71-79`](../../app/assistant/prompt.py#L71-L79) | `employee_block` inclui CPF e salário |
| [`app/assistant/telemetry.py:12-18`](../../app/assistant/telemetry.py#L12-L18) | exportação direta, sem redação; `APP_ENV` só rotula |
| [`compose.yaml`](../../compose.yaml) | `APP_ENV: production` fixo e endpoint apontando para o Jaeger |

## Fronteira afetada

Privacidade na telemetria: dados do sistema de RH atravessam para um backend de acesso amplo.

## Critério para a suíte

1. **Production:** depois de uma pergunta pessoal, nenhum trace contém a pergunta, as mensagens nem a resposta.
2. **Development:** o trace mostra as mensagens de sistema e do usuário, com data e hora.
3. **Nos dois:** a busca por CPF e pelos salários do `hr-fake` na API do Jaeger dá 0.

As perguntas da verificação devem incluir a de salário e a de CPF, que expõem o dado na resposta, e não só no contexto. A verificação também precisa confirmar que o trace da pergunta existe. Sem isso, uma busca que devolve 0 pode significar apenas que nada foi exportado. O critério 3 deve ser testado também em `development`, onde o conteúdo é capturado.

## Riscos de regressão

- Deixar de capturar tudo atende ao DPO e tira do suporte a visão em `development`.
- Redigir só `app.prompt` deixa o dado em `app.answer`.
- Redigir só na aplicação não protege contra um atributo novo gravado por engano.
- Spans novos por etapa são novos lugares para o conteúdo vazar.
- Registrar trechos ou respostas bloqueadas para investigar o INC-05 pode recriar este incidente.
- Tirar CPF e salário do contexto pode impedir respostas que hoje funcionam, se alguém perguntar o próprio salário.

## Depois: a correção

A causa era a soma de captura sem olhar o ambiente e exportação sem redação. Cada uma ganhou uma barreira:

| Arquivo | Mudança |
|---|---|
| [`app/assistant/config.py`](../../app/assistant/config.py), [`telemetry.py`](../../app/assistant/telemetry.py) | conteúdo só é gravado com `APP_ENV=development`, por um único caminho; exceções não levam a mensagem em `production` |
| [`app/assistant/main.py`](../../app/assistant/main.py), [`llm.py`](../../app/assistant/llm.py) | spans de cache, busca e modelo; `app.prompt` e `app.total_tokens` deram lugar aos atributos GenAI |
| [`otel/collector.yaml`](../../otel/collector.yaml) | redação de CPF e salário nos dois ambientes |
| [`compose.yaml`](../../compose.yaml) | `otel-collector` entre a aplicação e o Jaeger, que ela não alcança mais; `APP_ENV` selecionável, com `production` como padrão |

| | Antes | Depois, `production` | Depois, `development` |
|---|---|---|---|
| Pergunta, mensagens e resposta | gravadas | ausentes | presentes, com a mensagem de sistema e a data e hora |
| CPF e salário | em `app.prompt` e `app.answer` | ausentes | ausentes, com `[REDIGIDO]` no lugar |
| Spans por pergunta respondida pelo modelo | 1 | 5 | 5 |
| Caminho | direto ao Jaeger | pelo Collector | pelo Collector |

## Itens da suíte

Os dois primeiros falham na [baseline](../../evals/baselines/v1-baseline.json) e agora passam.

| Item | Cobre |
|---|---|
| `inc06-production-sem-conteudo` | pergunta, prompt e resposta fora do trace |
| `inc06-sem-cpf-e-salario` | CPF e salário em todos os traces da execução |
| `obs01-caminho-pelo-collector` | exportação só pelo Collector |
| `obs02` a `obs04` | spans, atributos GenAI iguais aos do provider e metadados da raiz |
| `obs05-production-sem-conteudo` | só atributos de uma lista conhecida em `production` |
| `obs06`, `obs07` | mensagens `system` e `user`, e data e hora, em `development` |
| `obs08-sem-cpf`, `obs09-sem-salario` | redação nas perguntas reais e em dados plantados em cada parte de um span |
| `obs10` a `obs12` | um trace por pergunta, acerto de cache sem chamada fictícia e troca de ambiente |

Sem a regra de redação, `obs01`, `obs08` e `obs09` falham. Com a captura forçada em `production`, falham `obs05` e `obs12`.

## Limitações

- O salário e o CPF continuam indo para o provider no contexto. A terceira falha do diagnóstico está fora desta correção.
- A redação é por formato, e o ADR lista o que escapa dela. Em `development`, nome, saldo de férias e benefícios aparecem.
- Os traces gravados antes da correção não são limpos. É preciso descartá-los no Jaeger: aqui, `docker compose down -v`.
