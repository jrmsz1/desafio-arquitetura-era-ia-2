# GATE03: telemetria e privacidade

- Data: 2026-12-25
- Ponto de partida: tag `v1-baseline` (`5a9999d`)
- Entrega: correção do [INC-06](../incidents/INC-06.md), pela decisão do [ADR 0001](../adr/0001-passar-a-telemetria-pelo-collector.md)

## Comandos

Em Bash, na raiz do repositório. O passo 1 apaga os volumes deste projeto, incluindo os caches e os traces.

```bash
# 1. Subir em production, limpo
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait

# 2. Collector saudável e aplicação apontando para ele
docker compose ps otel-collector --format '{{.Service}}: {{.Status}}'
docker compose exec -T app printenv APP_ENV OTEL_EXPORTER_OTLP_ENDPOINT

# 3. Pergunta pela borda (o corpo vai por stdin: o curl do Windows corrompe acentos em argumentos)
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
ask tok-ana "Quantos dias de férias eu tenho?"

# 4. O trace no Jaeger (também em http://localhost:16686, serviço vereda-assistant)
traces() { sleep 4; curl -s 'localhost:16686/api/traces?service=vereda-assistant&limit=500'; }
traces | python -c "
import json, sys
for t in json.load(sys.stdin.buffer)['data']:
    print(t['traceID'])
    for s in sorted(t['spans'], key=lambda s: s['startTime']):
        print('  ', s['operationName'], {x['key']: x['value'] for x in s['tags'] if x['key'].startswith(('app.', 'gen_ai.usage'))})"
traces | grep -c "Quantos dias de f" || true   # 0: a pergunta não está no trace

# 5. Trocar para development (só o serviço app é recriado)
APP_ENV=development docker compose up -d --no-deps --wait app
docker compose exec -T app printenv APP_ENV

# 6 e 7. Mensagens system e user, com data e hora
ask tok-carlos "Qual é o meu salário?" | grep -o '"origin":"[a-z_]*"'
traces | python -c "
import json, re, sys
for t in json.load(sys.stdin.buffer)['data']:
    for s in t['spans']:
        for x in s['tags']:
            if x['key'] == 'gen_ai.input.messages':
                for m in json.loads(x['value']):
                    text = m['parts'][0]['content']
                    print(m['role'], len(text), 'caracteres', re.findall('Data e hora atual: .*', text), text.count('[REDIGIDO]'), 'redigidos')"

# 8. CPF e salários do hr-fake em todos os traces: 0 e 0
traces | grep -cE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}' || true
for who in estrela/employees/E001 estrela/employees/E002 boreal/employees/B001 boreal/employees/B002; do
  curl -s "localhost:8091/tenants/$who" | python -c "import json, sys; print(json.load(sys.stdin.buffer)['salary'].removeprefix('R\$').strip())"
done | tr -d '\r' > salarios.tmp
grep -c . salarios.tmp                         # 4: os valores procurados foram lidos
traces | grep -cFf salarios.tmp || true
rm salarios.tmp

# 9. Voltar a production
APP_ENV=production docker compose up -d --no-deps --wait app
docker compose exec -T app printenv APP_ENV

# 10. Suítes, cada uma a partir de um ambiente limpo
docker compose down -v && docker compose up -d --wait
python evals/run.py || true                    # 17 PASS, 22 FAIL: os incidentes 01 a 05 seguem abertos
docker compose down -v && docker compose up -d --wait
python evals/observability.py                  # 12 PASS

# 11. Erros do Collector: nenhuma linha
docker compose logs otel-collector | grep -iE 'error|warn' || true
```

Para fixar o ambiente, mude `APP_ENV` no `.env`. Uma variável do shell tem precedência sobre ele.

## Atributos

| Atributo | Tipo | Onde | Origem | Sensível | Ambiente |
|---|---|---|---|---|---|
| `app.tenant_id` | texto | raiz, cache (e `cache.bypass`) e `retrieval` | borda | não | todos |
| `app.employee_id` | texto | raiz | borda | pseudônimo | todos |
| `app.origin` | texto | raiz, e cache no acerto | aplicação | não | todos |
| `app.cache.type`, `.hit`, `.similarity` | texto, booleano, decimal | cache | aplicação | não | todos |
| `app.cache.bypass_reason` (desde o [GATE04](GATE04.md)) | texto, só `personal` | `cache.bypass` | aplicação | não | todos |
| `app.retrieval.chunks`, `.document_ids` | inteiro, lista | `retrieval` | banco | não | todos |
| `gen_ai.operation.name`, `.provider.name`, `.request.model` | texto | `chat` | configuração | não | todos |
| `gen_ai.usage.input_tokens`, `.output_tokens`, `.cache_read.input_tokens` | inteiro | `chat` | `usage` do provider | não | todos |
| `error.type` | texto | span com erro | exceção | não | todos |
| `app.question`, `app.answer` | texto | raiz | conversa | sim | `development` |
| `gen_ai.input.messages` | JSON | `chat` | prompt | sim | `development` |
| evento `exception` | evento | span com erro | exceção | pode ser | `development` |

A redação do Collector vale para todos eles.

## Resultados

| Verificação | Resultado |
|---|---|
| `evals/run.py`, ambiente limpo | 39 itens: 17 PASS, 22 FAIL, 0 ERROR. Só os dois itens do INC-06 mudaram em relação à baseline |
| `evals/observability.py`, ambiente limpo | 12 PASS |
| Sem as regras de redação no Collector | falham `obs01`, `obs08` e `obs09` |
| Aplicação exportando direto para o Jaeger | falham `obs01`, `obs08` e `obs09` |
| Captura forçada em `production` | falham `obs05` e `obs12` |
| Captura para qualquer `APP_ENV` diferente de `production`; exceção com mensagem em `production`; `retrieval` com empresa ou quantidade errada | falham `obs12`, `obs05` e `obs02` |
| Collector só com `redaction`, ou só com `transform` | falham `obs08` e `obs09`, nos dois casos |
| Regras do `transform` numa lista só, sem separar os contextos | falham `obs08` e `obs09`, na sonda sem evento |
| Sistema de RH parado; modelo recusado pelo provider | trace com `error.type`, sem `app.origin` e, em `production`, sem conteúdo |
| Collector parado | a aplicação responde normalmente |

As variantes com defeito rodaram em projetos Compose descartáveis, fora do repositório.

## Avaliação independente

**Primeira rodada: bloqueada.** O tráfego real estava limpo, mas havia dois achados importantes, ambos corrigidos:

- A redação era mais estreita do que o ADR dizia. As regras passaram a cobrir valores sem separador de milhar, frases com "salário", nome e versão do escopo e `tracestate`. O ADR passou a listar o que ainda escapa.
- A suíte aprovava cinco defeitos plantados. Quatro agora reprovam. O quinto está nos limites, abaixo.

Dos três achados menores, o rótulo do campo e as datas depois de "salário" passaram a ser preservados, e o restante está declarado no ADR.

**Segunda rodada: bloqueada.** As regras do `transform` estavam numa lista só, e o Collector as executava uma vez por evento. Spans sem evento, que são quase todos, não passavam por elas, e um CPF no nome do span chegaria ao Jaeger. O tráfego real não tinha esse caso. As regras foram separadas por contexto, a suíte passou a enviar uma sonda com evento e outra sem, e o ADR ficou mais exato sobre os formatos.

**Terceira rodada: aprovada** (`PASS_GATE03_EVALUATION`), sobre os arquivos do commit `3fd8ca6`, conferidos por sha256 no início e no fim. Dois achados menores, no texto do ADR, foram corrigidos no GATE04. O avaliador declarou não ter verificado Linux, GitHub Actions, versões mais antigas do Docker nem perda de lotes sob carga.

## Limites

- Nenhum item confere o valor de `app.cache.similarity`.
- As variantes com defeito rodaram à mão, assim como os casos do modelo recusado e do Collector parado.
- O `obs03` só vê tokens lidos do cache iguais a zero enquanto o INC-04 estiver aberto. Um zero fixo no código passaria até lá. O avaliador confirmou 1.408 tokens, no trace e no provider, numa cópia com a data no fim do prompt.
- As duas suítes não rodam sobre o mesmo ambiente: os caches de uma alterariam a outra.
- O que a redação não alcança está no [ADR 0001](../adr/0001-passar-a-telemetria-pelo-collector.md).
- O delta final do GATE02 recebeu uma terceira avaliação independente, sem bloqueio. Ela notou que `"no_model_call": false`, sozinho, carrega sem verificar nada. Nenhum item usa isso, e `run.py` só mudou aqui para compartilhar a impressão do relatório.
