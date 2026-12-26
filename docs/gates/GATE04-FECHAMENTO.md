# Fechamento da cobertura do GATE04

- Data: 2026-12-25
- Ponto de partida: `7d0e22a8a2b764061a456ef7fb0e606d7b1f62d6`
- Entrega: testes e documentos. Nada em `app/` mudou.

A avaliação integrada do [GATE04](GATE04.md) aprovou a aplicação, mas três de nove defeitos plantados passaram pelas suítes, e dois documentos do GATE03 não citavam o span `cache.bypass`. Este registro fecha os dois pontos.

## Os nove defeitos

Cada um foi aplicado a uma cópia descartável do repositório, com ambiente próprio. "Antes" é o resultado registrado pelo avaliador; "agora", o da mesma alteração contra as suítes deste commit.

| Id | Alteração | Comportamento incorreto | Antes | Agora |
|---|---|---|---|---|
| M1 | chave primária do cache exato sem a empresa | uma empresa apaga a entrada da outra | falha `isolamento-cache-exato` | falham `isolamento-cache-exato` e `indice-mesmo-documento` |
| M2 | cadastro do RH guardado no processo | saldo e salário desatualizados | falha `pessoal-atualizado` | falham `pessoal-atualizado` e `pessoal-refeita-na-publicacao` |
| M3 | publicação apaga os trechos do mesmo `doc_id` nas duas empresas | a outra empresa perde o conteúdo do documento | falham `indice-alteracao` e sete itens de `run.py` | falham `indice-alteracao`, `indice-mesmo-documento` e os mesmos sete itens de `run.py` |
| M4 | remoção apaga o documento do mesmo `doc_id` nas duas empresas | a outra empresa perde o documento | **passou** | falha `indice-mesmo-documento` |
| M5 | hora UTC rotulada como de Brasília | data e hora erradas no prompt | falha `obs07-data-e-hora` | igual |
| M6 | empresa no início da mensagem de sistema | o prefixo não é reaproveitado entre empresas | falha `prefixo-reaproveitado` | igual |
| M7 | pergunta gravada em `app.cache.bypass_reason` | conteúdo em `production` | falham `obs02` e `obs05` | igual |
| M8 | dados do RH descartados na segunda tentativa | a pergunta pessoal refeita fica sem o dado | **passou** | falha `pessoal-refeita-na-publicacao` |
| M9 | classificação sem "minha" e "minhas" | a pergunta não recebe o dado e vai para os caches | **passou** | falha `pessoal-primeira-pessoa` |

Por que três passaram:

- **M4:** o único documento removido de uma empresa enquanto a outra era observada, `auxilio-academia`, só existe na Estrela.
- **M8:** a pergunta pessoal refeita só era conferida pelo valor do documento novo, e não pelos dados do RH.
- **M9:** toda pergunta pessoal das suítes usava "eu", "meu", "meus" ou "tenho".

Os três sobreviventes correspondem às duas primeiras ressalvas do parecer. A terceira, sobre documentos, não vinha de um defeito que passou: M7, na mesma área, já era detectado.

## Cinco defeitos novos, das mesmas famílias

| Id | Alteração | Resultado |
|---|---|---|
| N1 | limpeza dos trechos órfãos sem comparar a empresa | falha `indice-mesmo-documento` |
| N2 | "documento sem mudança" decidido sem comparar a empresa | falha `indice-mesmo-documento` |
| N3 | segunda tentativa com os dados de um colega | falha `pessoal-refeita-na-publicacao` |
| N4 | resposta pessoal gravada no cache depois de uma mudança na base | falha `pessoal-refeita-na-publicacao` |
| N5 | classificação sem "minhas" | falha `pessoal-primeira-pessoa` |

## O que foi acrescentado

- `indice-mesmo-documento`: o mesmo `doc_id` nas duas empresas, nos dois sentidos, com remoção, republicação e alteração. Confere documentos, trechos, revisão e caches no banco, e as respostas pela borda.
- `pessoal-refeita-na-publicacao`: valores novos no RH, uma publicação no meio da resposta e, no fim, uma revisão a mais, duas chamadas com contexto do mesmo tamanho, o saldo atual de quem perguntou e nada nos caches.
- `pessoal-primeira-pessoa`: "minha", "minhas" e "eu", cada uma sozinha na pergunta.
- [ADR 0001](../adr/0001-passar-a-telemetria-pelo-collector.md): seção de evolução sobre `cache.bypass`, sem mudar a decisão. [GATE03.md](GATE03.md): a linha do atributo na tabela.

`app.cache.bypass_reason` já tinha teste: `obs02` exige o valor `personal`, e `obs05`, que nenhum conteúdo apareça em `production`.

## Limite que continua

Os dados do RH são lidos uma vez por pergunta, antes da primeira tentativa. Se o RH mudar durante a geração, cerca de um segundo, quem perguntou recebe o valor do início, e a pergunta seguinte já traz o novo.

## Resultados

Em ambientes limpos: `run.py`, 34 PASS e 5 FAIL (só os `inc05-*`, que esperam o GATE05); `observability.py`, 12 PASS; `integrity.py`, 23 PASS. Nenhum defeito terminou em `ERROR`.

## Avaliação independente

Aprovada na primeira rodada (`PASS_GATE04_MUTATION_CLOSURE`), sem bloqueio. O avaliador repetiu os catorze defeitos, plantou outros oito e escreveu uma sonda própria. Seis dos oito foram detectados. Os dois que passaram são achados menores, sem defeito na aplicação:

- a classificação sensível a maiúsculas, porque nenhuma pergunta pessoal das suítes usa a palavra em maiúscula;
- a empresa trocada no span `cache.bypass`, que o `obs02` não confere.

Os outros dois achados eram de texto. O de M3 em `run.py` está corrigido acima. O outro continua: o [ADR 0004](../adr/0004-publicar-documento-indice-e-caches-numa-transacao.md) fala em onze itens `indice-*`, e agora são doze. Esta seção e a linha de M3 são as únicas mudanças posteriores ao parecer.
