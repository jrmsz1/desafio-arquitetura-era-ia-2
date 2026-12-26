# 0001. Passar a telemetria pelo Collector, com captura por ambiente e redação

- Status: aceita
- Data: 2026-12-25
- Nível: solução

## Contexto

A auditoria do DPO encontrou CPF e salário nos traces de produção ([INC-06](../incidents/INC-06.md)). A aplicação gravava pergunta, prompt e resposta em qualquer ambiente e exportava direto para o Jaeger, que não filtra nada e é aberto a toda a engenharia. O suporte ainda precisa investigar reclamações, e um único span por requisição não mostrava em que etapa a resposta se formou.

## Opções consideradas

1. **Retirar o conteúdo só na aplicação.** Simples, mas um atributo novo gravado por engano volta a vazar.
2. **Redigir só no Collector.** Uma regra única para todos, mas pergunta e resposta podem ter outros dados pessoais, que expressões regulares não reconhecem.
3. **As duas camadas.** A aplicação decide se captura; o Collector redige CPF e salário de qualquer trace que passe por ele.

## Decisão

Opção 3. As camadas falham de formas diferentes, e uma cobre o erro da outra.

**Caminho.** A aplicação exporta por OTLP/HTTP para o `otel-collector` (Contrib 0.167.0), e só ele alcança o Jaeger. Os dois ficam numa rede do Compose da qual a aplicação não participa, então um endpoint errado não abre um caminho paralelo.

**Captura.** Vale `APP_ENV`, lido em um único ponto (`config.CAPTURE_CONTENT`) e aplicado em um único caminho (`telemetry.set_content`).

| | `production` (padrão) | `development` |
|---|---|---|
| Pergunta e resposta | não | na raiz: `app.question`, `app.answer` |
| Mensagens `system` e `user`, com data e hora | não | no span do modelo: `gen_ai.input.messages` |
| Exceções | só o tipo, em `error.type` | também mensagem e stack trace |
| Metadados das etapas | sim | sim |

Qualquer valor diferente de `development` se comporta como `production`.

**Redação.** Vale nos dois ambientes, em duas etapas. O processador `transform` (OTTL) trata os atributos de texto, os nomes de span, evento e escopo, a mensagem de status e o `tracestate`. O `redaction` examina de novo os atributos, inclusive listas e números. Se o `transform` falhar, o lote é descartado em vez de seguir sem redação. O que é redigido:

- CPF com o traço, com ou sem pontos;
- valor a partir de mil reais, logo depois de `R$` (só espaços no meio) ou no formato `N.NNN,NN`, que é o dos salários no sistema de RH;
- o primeiro número depois de "salário" ou "salary", inclusive em JSON, se estiver a até 40 caracteres e tiver três ou mais dígitos ou centavos;
- atributos com `cpf`, `salario` ou `salary` em qualquer parte do nome, por inteiro. Vale para o nome do atributo, não para chaves dentro de um mapa ou JSON.

**Spans.** `ask` é a raiz, com empresa e `origin`. Os filhos são `cache.exact`, `cache.semantic`, `retrieval` e `chat <modelo>`, e só existem quando a etapa acontece. O span do modelo segue as convenções GenAI do OpenTelemetry, com os tokens que o provider informou, inclusive os lidos do cache dele.

## Consequências

**Melhora:**
- O DPO tem um ponto único de controle, e o suporte vê etapa, documentos recuperados e custo em tokens sem ver conteúdo.
- Investigar conteúdo passa a exigir a reprodução do caso em `development`.

**Piora ou precisa de atenção:**
- Há mais um serviço para operar. Com ele parado, a aplicação continua respondendo, mas os traces desse período podem se perder.
- A redação é por formato. Escapam:
  - CPF só com dígitos (exceto em atributo com `cpf` no nome), com espaços, barra ou outro separador, ou codificado;
  - salário por extenso, em outro formato longe da palavra "salário", ou depois de outro número (`salário do mês 12 é 9876`);
  - a palavra "salário" com o acento em Unicode decomposto, quando só ela identificaria o valor;
  - dados em atributos de *links* entre spans e no próprio nome de um atributo. A aplicação não cria links nem nomes com dados.
- Nomes, saldo de férias e benefícios aparecem em `development`.
- Texto legítimo com a mesma forma também é redigido: valores a partir de mil reais, um número próximo depois de "salário" (como um ano, ou outro campo do mesmo JSON), códigos de nove dígitos, traço e dois dígitos, e números separados por espaço depois de `R$` (`R$ 900 200 pessoas` vira `[REDIGIDO] pessoas`). Um número JSON sem aspas vira `[REDIGIDO]` sem aspas, e o atributo deixa de ser JSON válido. Hoje nenhum documento da base cai nesses casos.
- A verificação de saúde do Collector valida a configuração, porque a imagem não tem cliente HTTP. Ela percebe a queda do processo, mas não um processo travado.
- `app.employee_id` continua no trace, como pseudônimo, para o suporte achar o caso. Quem tem acesso ao `hr-fake` chega à pessoa.
- CPF e salário continuam no contexto enviado ao provider. Esta decisão trata só da telemetria.
- As convenções GenAI ainda não são estáveis: os nomes podem mudar.

## Evolução

**2026-12-25, com o [ADR 0003](0003-nao-guardar-respostas-pessoais-em-cache.md).** A decisão acima não mudou. As perguntas pessoais deixaram de passar pelos caches de resposta, e o trace delas ficaria sem explicação para a falta dos spans de cache. No lugar deles entrou o span `cache.bypass`, filho de `ask`, com dois atributos: `app.tenant_id` e `app.cache.bypass_reason`.

- **Valor:** `app.cache.bypass_reason` é uma constante do código, e o único valor é `personal`. Diz que a pergunta era pessoal, e não o assunto nem o texto dela.
- **Ambiente:** aparece em `production` e em `development`, como os outros metadados, e por isso entrou na lista de atributos permitidos do `obs05`.
- **Redação:** nenhuma regra do Collector mudou. Elas valem também para este atributo.
- **O que revela:** junto de `app.employee_id`, que quem perguntou fez uma pergunta sobre si. O ADR 0003 registra essa consequência.

O `obs02` exige o span e o valor nas perguntas pessoais. Uma cópia com a pergunta gravada nesse atributo reprova em `obs02` e `obs05`.

## Evidência

`python evals/observability.py` confere os itens `obs01` a `obs12`; `inc06-production-sem-conteudo` e `inc06-sem-cpf-e-salario`, em `evals/run.py`, cobrem o incidente. Os comandos para verificar à mão estão em [GATE03.md](../gates/GATE03.md).
