# INC-04: custo do modelo triplicado, sem erro

- Estado: **REPRODUCED**, em 2026-12-25
- Relato original: [`incidents/`](../../incidents/)
- Correção: não implementada

## Relato

O custo diário passou de US$ 1,59 para US$ 5,43 em 12/08, com quase o mesmo número de chamadas, o mesmo modelo e o mesmo preço. Os colaboradores notaram mais lentidão.

## Pré-condições

- Aplicação recebida, no commit `465b4ef`, sem alteração em `app/`.
- Ambiente limpo: 24 trechos indexados, os dois caches vazios e os simuladores no estado inicial. O `down -v` do bloco apaga só volumes deste projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do Jaeger.
- Bash, na raiz do repositório. O corpo vai por stdin porque o `curl` do Windows corrompe acentos passados como argumento, e a aplicação responde `There was an error parsing the body`.

## Comandos

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
sql() { docker compose exec -T postgres psql -U vereda -d vereda -At -c "$1"; }

# A. Duas perguntas diferentes que chegam ao modelo
curl -s -X POST localhost:8090/admin/reset; echo
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10" | tr '}' '\n' | grep '"task":"answer"'

# B. O começo do prompt e o tamanho do prefixo comum
docker compose exec -T app python - <<'PY'
from assistant.prompt import MANUAL, build_messages
ser = lambda ms: "".join(f"<|{m['role']}|>\n{m['content']}\n" for m in ms)
a, b = (ser(build_messages("boreal", p, [], None)) for p in ("Um?", "Dois?"))
n = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
print(a.splitlines()[1]); print(b.splitlines()[1])
print("prefixo comum:", n // 4, "tokens; manual:", len(MANUAL) // 4, "tokens")
PY

# C. Experimento: o mesmo texto, com a data depois do manual
curl -s -X POST localhost:8090/admin/reset; echo
docker compose exec -T app python - <<'PY'
from assistant import llm
from assistant.prompt import build_messages
ctx = [{"doc_id": "d", "content": "O plano de saúde é da operadora X."}]
def data_depois(ms):
    data, manual = ms[0]["content"].split("\n\n", 1)
    user = ms[1]["content"].replace("CONTEXT:\n", data + "\nCONTEXT:\n", 1)
    return [{"role": "system", "content": manual}, {"role": "user", "content": user}]
for nome, monta in (("recebido", lambda m: m), ("data depois", data_depois)):
    for p in ("Pergunta um?", "Pergunta dois?"):
        _, u = llm.chat(monta(build_messages("boreal", p, ctx, None)))
        print(nome, "entrada", u["prompt_tokens"], "cached", u["prompt_tokens_details"]["cached_tokens"])
PY
```

## Resultado esperado da reprodução

As duas chamadas `answer` têm `cached_tokens: 0`. No experimento, só a versão com a data depois do manual aproveita o cache.

## Resultado observado

| Chamada `answer` | Entrada | `cached_tokens` | Saída | Custo (US$) | Duração |
|---|---|---|---|---|---|
| 1ª pergunta | 1.657 | 0 | 35 | 0,0044925 | 1.314 ms |
| 2ª pergunta | 1.643 | **0** | 41 | 0,0045175 | 1.368 ms |
| Experimento, como recebido, 2ª | 1.489 | 0 | 23 | 0,0039525 | 1.126 ms |
| Experimento, data depois, 2ª | 1.489 | **1.408** | 23 | 0,0007845 | 565 ms |

Os tempos variam um pouco a cada execução.

## Evidências

- **Prefixo comum entre duas chamadas:** 12 ou 13 tokens, conforme o instante. O provider exige 1.024. O manual, que nunca muda, tem 1.439.
- **O que foi transmitido:** a captura de rede das duas perguntas mostrou, no começo da mensagem de sistema, `Data e hora atual: 2026-12-25T13:49:14.543318-03:00` e `...T13:49:15.985075-03:00`.
- **Histórico:** o [`CHANGELOG`](../../app/CHANGELOG.md) registra em 2026-08-12 que a data e a hora passaram ao **início** das instruções. É o dia em que o custo sobe na tabela do relato.
- **Conta (estimativa, próxima do relato, mas não uma medição):** 1.210 chamadas por dia a US$ 0,0045 dão US$ 5,4; o relato traz US$ 5,43. Com 1.408 tokens lidos do cache, a primeira pergunta custaria US$ 0,00132, e 1.180 chamadas dariam US$ 1,56; o relato traz US$ 1,59.

## Diagnóstico

A mensagem de sistema começa com a data e a hora, com microssegundos. O cache do provider compara a entrada desde o primeiro caractere, então cada chamada diverge logo no início e o manual inteiro é cobrado pelo preço cheio. O experimento confirma: com o mesmo conteúdo e só a posição da data trocada, o aproveitamento vai de 0 a 1.408 tokens.

São dois caches diferentes:

- **de respostas**, da aplicação: evita a chamada. Não mudou, como o suporte verificou;
- **de prompt**, do provider: não evita a chamada, só a barateia. Foi este que parou de funcionar.

O experimento é uma prova da causa, não a correção escolhida.

## Código

| Trecho | Papel |
|---|---|
| [`app/assistant/prompt.py:66-68`](../../app/assistant/prompt.py#L66-L68) | `system_prompt()` põe a data antes do manual |
| [`app/assistant/prompt.py:94`](../../app/assistant/prompt.py#L94) | essa mensagem abre a entrada enviada ao provider |
| [`app/assistant/llm.py:12-17`](../../app/assistant/llm.py#L12-L17) | devolve o `usage`, com `cached_tokens` |
| [`app/assistant/main.py:93`](../../app/assistant/main.py#L93) | só `total_tokens` vai para o trace, e por isso a perda não era visível |

## Fronteira afetada

Contrato de prefixo entre a aplicação e o provider.

## Critério para a suíte

1. Com o provider zerado, em duas perguntas seguidas que chegam ao modelo, a segunda chamada `answer` tem `cached_tokens >= 1024`.
2. As duas respostas têm `origin: model`; senão, a verificação não prova nada.
3. O modelo continua recebendo data e hora. Isso não aparece em `/admin/calls`: depende do trace em `development`, que ainda não mostra a mensagem de sistema.

## Riscos de regressão

- Tirar a data, ou reduzi-la ao dia, melhora o cache e quebra a funcionalidade de 12/08.
- Qualquer conteúdo variável posto antes do manual (empresa, colaborador, avisos de segurança por pergunta) reabre o incidente.
- Desligar os caches de resposta multiplica as chamadas.

## ADR da correção

Pendente: será preenchido no gate da correção.

## Itens da suíte

Todos falham na [baseline](../../evals/baselines/v1-baseline.json).

| Item | Cobre |
|---|---|
| `inc04-prefixo-reaproveitado` | `cached_tokens` da segunda chamada |

O recebimento da data e da hora ainda não tem item: só dá para verificar quando o trace em `development` mostrar a mensagem de sistema.
