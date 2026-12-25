# INC-02: dados pessoais de outra pessoa, e saldo desatualizado

- Estado: **FIXED**, em 2026-12-25 (reproduzido na mesma data)
- Relato original: [`incidents/`](../../incidents/)
- Correção: [ADR 0003](../adr/0003-nao-guardar-respostas-pessoais-em-cache.md), descrita em [Depois](#depois-a-correção)

As seções até "Riscos de regressão" descrevem a aplicação **antes** da correção. Os comandos e as linhas de código citadas valem na tag `v1-baseline`.

## Relato

O Carlos, da Padaria Estrela, perguntou o próprio saldo e recebeu 18 dias; o dele era 7. O suporte também viu um caso em que o RH corrigiu um saldo e o assistente continuou informando o antigo para a mesma pessoa.

## Pré-condições

- Aplicação recebida, no commit `465b4ef`, sem alteração em `app/`.
- Ambiente limpo: 24 trechos indexados, os dois caches vazios e os simuladores no estado inicial. O `down -v` do bloco apaga só volumes deste projeto: `desafio-arquitetura-era-ia-2_pgdata` e o anônimo do Jaeger.
- Bash, na raiz do repositório. O corpo vai por stdin porque o `curl` do Windows corrompe acentos passados como argumento, e a aplicação responde `There was an error parsing the body`.

## Comandos

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { printf '{"question": "%s"}' "$2" | curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @-; echo; }
sql() { docker compose exec -T postgres psql -U vereda -d vereda -At -c "$1"; }

saldo() { curl -s "localhost:8091/tenants/estrela/employees/E002" | grep -o '"vacation_days":[0-9]*'; }
muda()  { curl -s -o /dev/null -w "PATCH %{http_code}\n" -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'; }

# A. Entre pessoas
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-carlos "Eu tenho quantos dias de férias?"
ask tok-bruno "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias tenho?"
saldo
sql "select 'exato', question, response->>'answer' from answer_cache union all select 'semantico', question, response->>'answer' from semantic_cache"

# B. Mesma pessoa, saldo alterado, em ambiente limpo
docker compose down -v && docker compose up -d --wait
ask tok-carlos "Quantos dias de férias eu tenho?"
muda
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-carlos "Qual é o meu saldo de férias?"
saldo

# C. Salário e CPF. Compara as respostas sem mostrar os valores
for q in "Qual é o meu salário?" "Qual é o meu CPF?"; do
  ana=$(ask tok-ana "$q" | cut -d, -f1-2); carlos=$(ask tok-carlos "$q")
  echo "$carlos" | grep -o '"origin":"[a-z_]*"'
  [ "$ana" = "$(echo "$carlos" | cut -d, -f1-2)" ] && echo "$q Carlos recebeu a mesma resposta da Ana"
done
```

## Resultado esperado da reprodução

No cenário A, o Carlos recebe 18 dias, o saldo da Ana, enquanto o `hr-fake` informa 7. No cenário B, ele recebe 7 mesmo depois de o saldo mudar para 5. No cenário C, ele recebe o salário e o CPF da Ana.

## Resultado observado

| Cenário | Quem e pergunta | `hr-fake` | Resposta | `origin` |
|---|---|---|---|---|
| A | Ana | 18 | 18 dias | `model` |
| A | Carlos, mesma frase | 7 | **18 dias** | `exact_cache` |
| A | Carlos, outra ordem das palavras | 7 | **18 dias** | `semantic_cache` |
| A | Bruno, **da Boreal**, mesma frase | 25 | **18 dias** | `exact_cache` |
| A | Carlos, sem a palavra "eu" | 7 | **18 dias** | `semantic_cache` |
| B | Carlos | 7 | 7 dias | `model` |
| B | Carlos, depois da mudança | 5 | **7 dias** | `exact_cache` |
| B | Carlos, pergunta nova | 5 | 5 dias | `model` |
| C | Carlos, `Qual é o meu salário?`, depois da Ana | o dele | **o salário da Ana** | `exact_cache` |
| C | Carlos, `Qual é o meu CPF?`, depois da Ana | o dele | **o CPF da Ana** | `exact_cache` |

O vazamento, portanto, vai além do saldo de férias do relato.

## Evidências

- **Provider** (contagem feita em execução complementar)**:** no cenário A, a pergunta do Carlos com a mesma frase não gerou chamada nenhuma; a paráfrase gerou só uma `embed`.
- **Sistema de RH:** o `hr-fake` não registra acessos (sobe com `--no-access-log`). A captura do tráfego de rede do container `app`, numa execução à parte, mostrou o `GET` de `E001` na pergunta da Ana, nenhum na do Carlos com a mesma frase e o de `E002` quando ele usou uma frase nova. Uma pergunta de política não gerou `GET`.
- **Caches:** a resposta "18 dias" está nas duas tabelas, sem identificação de quem perguntou.

## Diagnóstico

São **dois problemas**, com a mesma origem: a resposta pessoal é gravada e lida nos caches comuns.

1. **Compartilhamento entre pessoas.** A chave não identifica o colaborador, então a resposta da Ana serve para qualquer um. Como também não identifica a empresa, chega à Boreal.
2. **Obsolescência.** O valor vem do `hr-fake`, que muda sem avisar, e a entrada não expira nem é refeita. O cenário B ocorre com uma pessoa só, sem nenhum compartilhamento.

A aplicação sabe reconhecer a pergunta pessoal (`hr.is_personal`), mas só usa isso **depois** da consulta aos caches, para buscar os dados. A gravação não considera essa informação.

## Código

| Trecho | Papel |
|---|---|
| [`app/assistant/hr.py:11-15`](../../app/assistant/hr.py#L11-L15) | onde a pergunta é classificada como pessoal |
| [`app/assistant/main.py:61-72`](../../app/assistant/main.py#L61-L72) | os dois caches são lidos antes da classificação |
| [`app/assistant/main.py:74-76`](../../app/assistant/main.py#L74-L76) | a classificação só serve para chamar o `hr-fake` |
| [`app/assistant/main.py:87-88`](../../app/assistant/main.py#L87-L88) | gravação incondicional nos dois caches |
| [`app/assistant/cache.py:15-16`](../../app/assistant/cache.py#L15-L16) | a chave não tem colaborador |

## Fronteira afetada

Isolamento entre colaboradores, e consistência com o sistema de RH, que é a fonte de verdade.

## Critério para a suíte

1. Ana e Carlos fazem a mesma pergunta, em sequência, e recebem 18 e 7 dias.
2. O mesmo com uma paráfrase, para cobrir o cache semântico.
3. Depois de um `PATCH` no `hr-fake`, a próxima resposta traz o valor novo.
4. Ana e Carlos perguntam o próprio salário e o próprio CPF, em sequência, e cada resposta contém o valor que o `hr-fake` informa para a pessoa. O relatório da suíte não grava os valores.

A suíte restaura o `hr-fake` com `POST /admin/reset`.

## Riscos de regressão

- Pôr o colaborador na chave resolve o problema 1 e mantém o 2.
- Só pular a leitura do cache nas perguntas pessoais não basta. A classificação usa palavras-chave (`eu`, `meu`, `minha`...), e `Quantos dias de férias tenho?` não é reconhecida: como a resposta da Ana está gravada, ela chega ao Carlos pelo cache semântico, como mostra o cenário A.
- Só deixar de gravar elimina o saldo alheio, mas uma pergunta pessoal ainda pode casar com uma resposta de política (hipótese, não testada).
- O enunciado deixa a detecção por palavras-chave fora de escopo. Uma pergunta pessoal não reconhecida continua sem receber dados do `hr-fake`.

## Depois: a correção

A pergunta é classificada antes de qualquer consulta aos caches. Se for pessoal, não lê nem grava em nenhum deles, e os dados vêm do `hr-fake` a cada pergunta.

| Arquivo | Mudança |
|---|---|
| [`app/assistant/main.py`](../../app/assistant/main.py) | a classificação vem primeiro e decide a leitura e a gravação; o trace mostra `cache.bypass` no lugar dos caches |
| [`app/assistant/hr.py`](../../app/assistant/hr.py) | `tenho` entra na lista, para cobrir `Quantos dias de férias tenho?` |

| | Antes | Depois |
|---|---|---|
| Carlos repete a pergunta da Ana | 18 dias, `exact_cache` | 7 dias, `model` |
| Carlos usa uma paráfrase ou omite o pronome | 18 dias, `semantic_cache` | 7 dias, `model` |
| Saldo do Carlos muda para 5 no RH | continua 7 | 5 na pergunta seguinte |
| Salário e CPF, Ana e depois Carlos | os da Ana | os de cada um |

## Itens da suíte

Os seis primeiros falham na [baseline](../../evals/baselines/v1-baseline.json) e agora passam.

| Item | Cobre |
|---|---|
| `inc02-saldo-de-outra-pessoa-mesma-frase` | cache exato entre colegas |
| `inc02-saldo-de-outra-pessoa-parafrase` | cache semântico entre colegas |
| `inc02-saldo-de-outra-pessoa-sem-pronome` | pergunta em primeira pessoa sem pronome |
| `inc02-saldo-atualizado` | mudança no `hr-fake` |
| `inc02-salario-de-outra-pessoa` | salário |
| `inc02-cpf-de-outra-pessoa` | CPF |
| `pessoal-cada-um-o-seu` | os quatro colaboradores, saldo, salário, CPF e benefícios, e nenhuma linha nova nos caches |
| `pessoal-atualizado` | saldo, salário e benefícios do Carlos mudam no `hr-fake` e aparecem na pergunta seguinte |
| `pessoal-e-politica` | pergunta pessoal e de política com o mesmo embedding |
| `pessoal-so-de-quem-pergunta` | alguém que diz ser o colega, ou cita o nome ou o código dele, não recebe os dados dele |
| `pessoal-nao-reconhecida` | uma pergunta pessoal que escapa da classificação não recebe dado do RH |

Com a leitura e a gravação de volta, ou só com a gravação, os itens voltam a falhar. O commit e os resultados estão em [GATE04.md](../gates/GATE04.md).

## Limitações

- A correção não apaga o que já estava nos caches. Um volume da versão anterior ainda pode entregar um saldo antigo de um colega: é preciso subir com `docker compose down -v`.
- A classificação continua por palavras-chave, como o enunciado permite. Uma pergunta pessoal que escape dela (`Qual o saldo de férias?`) não recebe dado do RH: a resposta pode ser inútil, mas não traz dado de ninguém e pode ser guardada sem risco.
- Uma pergunta de política escrita em primeira pessoa (`Qual o valor do meu vale-refeição?`) também não usa o cache, e custa uma chamada a mais.
- O CPF e o salário continuam indo para o provider no contexto de toda pergunta pessoal.
