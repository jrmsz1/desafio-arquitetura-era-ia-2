# 0003. Não guardar respostas pessoais em cache

- Status: aceita
- Data: 2026-12-25
- Nível: solução

## Contexto

No [INC-02](../incidents/INC-02.md), um colaborador recebeu o saldo de férias de um colega, e o próprio saldo continuou antigo depois de mudar no RH. O salário e o CPF se comportavam igual. O isolamento por empresa do [ADR 0002](0002-isolar-os-caches-por-empresa.md) não resolve: os dois são da mesma empresa.

A resposta pessoal depende de quem pergunta e do estado do sistema de RH naquele momento. Esse sistema muda sem avisar a aplicação. O cache semântico agrava o problema: `Quantos dias de férias?` e `Quantos dias de férias eu tenho?` têm o mesmo embedding.

## Opções consideradas

1. **Pôr o colaborador na chave.** Impede a troca entre pessoas, mas a resposta continua desatualizada depois de uma mudança no RH.
2. **Colaborador na chave e validade curta.** Reduz o tempo de desatualização, sem eliminá-lo: o saldo errado ainda apareceria por alguns minutos.
3. **Guardar com uma impressão dos dados do RH na chave.** Correto, mas exige consultar o RH a cada pergunta para quase nenhum reaproveitamento.
4. **Não ler nem gravar nos caches.**

## Decisão

Opção 4. A classificação acontece antes da primeira consulta aos caches, em `ask`:

- **Pergunta pessoal:** não consulta nem grava nos caches. Os dados vêm do sistema de RH, com a identidade que a borda informa, e nunca com um nome citado no texto.
- **Outras perguntas:** usam os caches da empresa, e o contexto delas nunca recebe dados do RH.

A segurança não depende de a classificação acertar sempre. A mesma decisão que libera o cache é a que impede o dado do RH de entrar no contexto. Uma pergunta pessoal não reconhecida fica sem resposta útil, mas não tem o que vazar.

A lista de palavras ganhou `tenho`, para cobrir a primeira pessoa sem pronome vista no incidente. Uma classificação melhor está fora do escopo do desafio.

## Consequências

**Melhora:** cada pessoa recebe os próprios dados, sempre atuais, e nenhum dado do RH entra nos caches.

**Piora ou precisa de atenção:**
- **Os caches precisam estar vazios na implantação.** A mudança não apaga entradas gravadas antes dela, e uma resposta pessoal antiga ainda seria servida a uma pergunta de política parecida. Subir com o volume limpo resolve.
- Toda pergunta pessoal custa uma chamada ao modelo, mesmo repetida, e uma ao RH quando a borda informa o colaborador. O ADR 0002 mantém o reaproveitamento das outras.
- Perguntas de política em primeira pessoa também ficam fora do cache.
- Se o RH estiver fora do ar, a pergunta pessoal falha, em vez de receber um valor antigo.
- O CPF e o salário continuam no contexto enviado ao provider.
- O trace informa que a pergunta era pessoal (`cache.bypass`), junto do identificador do colaborador. Não informa o assunto nem o conteúdo.

## Evidência

- Implementação: `app/assistant/main.py` e `hr.py`.
- `evals/run.py`: os seis itens `inc02-*` passam, e os dois itens de cache entre colegas continuam passando.
- `evals/integrity.py`: `pessoal-cada-um-o-seu`, `pessoal-atualizado`, `pessoal-e-politica`, `pessoal-so-de-quem-pergunta` e `pessoal-nao-reconhecida`. O último confere que a pergunta não reconhecida não recebe dado do RH.
- `evals/observability.py`: `obs02` exige `cache.bypass` nas perguntas pessoais.
