"""Itens de integridade: caches, dados pessoais, índice e prompt. Rodam contra o ambiente do compose.

    python evals/integrity.py [--output relatorio.json]

Assume um ambiente recém-subido, em production. Além das respostas, confere o banco e o registro do provider.
Os códigos de saída e o relatório são os de evals/run.py; os itens estão descritos em evals/README.md.
"""

import argparse
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import run as suite
from observability import compose, in_app
from run import EMPLOYEES, EvaluatorError, answer_calls, call


def sql(query):
    """Linhas do resultado, cada uma como lista de textos."""
    out = compose("exec", "-T", "postgres", "psql", "-U", "vereda", "-d", "vereda", "-AtX", "-v", "ON_ERROR_STOP=1",
                  "-F", "\t", "-c", query)
    return [line.split("\t") for line in out.splitlines()]


def ask(token, question):
    before = len(answer_calls())
    reply = call("POST", f"{suite.EDGE}/ask", token, {"question": question})[1]
    return {"text": reply["answer"], "origin": reply["origin"], "sources": [s["document_id"] for s in reply["sources"]],
            "model_calls": len(answer_calls()) - before}


def expect(label, reply, origin=None, has=(), lacks=(), cites=None, not_cites=()):
    """Motivos de reprovação de uma resposta. Os textos esperados aparecem nele: nunca CPF ou salário."""
    reasons = []
    if origin and reply["origin"] != origin:
        reasons.append(f"{label}: origin é {reply['origin']}, e não {origin}")
    if reply["model_calls"] != (1 if reply["origin"] == "model" else 0):
        reasons.append(f"{label}: {reply['model_calls']} chamadas ao modelo com origin {reply['origin']}")
    reasons += [f'{label}: a resposta não contém "{term}"' for term in has if term not in reply["text"]]
    reasons += [f'{label}: a resposta contém "{term}"' for term in lacks if term in reply["text"]]
    if cites is not None and reply["sources"] != cites:
        reasons.append(f"{label}: as fontes são {reply['sources']}, e não {cites}")
    reasons += [f"{label}: a resposta cita {doc_id}" for doc_id in not_cites if doc_id in reply["sources"]]
    return reasons


# INC-01: isolamento entre empresas

def exact_between_tenants():
    """A mesma frase, nos dois sentidos, com o reaproveitamento dentro de cada empresa."""
    reasons = []
    for first, second in (("estrela", "boreal"), ("boreal", "estrela")):
        question = {"estrela": "Quem pode incluir dependentes no plano de saúde?",
                    "boreal": "Qual a operadora do plano de saúde?"}[first]
        tokens = {"estrela": ("tok-ana", "tok-carlos"), "boreal": ("tok-bruno", "tok-daniela")}
        foreign = {"estrela": ["Metalúrgica Boreal", "Vida Plena"], "boreal": ["Padaria Estrela", "Saúde Integral"]}
        for tenant in (first, second):
            asker, colleague = tokens[tenant]
            label = f"{first} primeiro, {tenant}"
            own = ask(asker, question)
            reasons += expect(label, own, "model", lacks=foreign[tenant])
            again = ask(colleague, question)
            reasons += expect(f"{label}, colega", again, "exact_cache", has=[own["text"]], cites=own["sources"])
        rows = sql(f"SELECT tenant_id FROM answer_cache WHERE question = '{question}' ORDER BY 1")
        if rows != [["boreal"], ["estrela"]]:
            reasons.append(f"{first} primeiro: entradas no cache exato para {rows}")
    return reasons


def semantic_between_tenants():
    """Paráfrases, nos dois sentidos. A entrada da outra empresa é sempre a primeira gravada: filtrar só depois do
    LIMIT perderia a da própria empresa."""
    reasons = []
    tokens = {"estrela": ("tok-ana", "tok-carlos"), "boreal": ("tok-bruno", "tok-daniela")}
    cases = {
        ("boreal", "estrela"): ("Quantos dias por semana de home office são permitidos?",
                                "São permitidos quantos dias de home office por semana?",
                                "Home office: quantos dias por semana são permitidos?"),
        ("estrela", "boreal"): ("Com quantos dias de antecedência as férias devem ser pedidas?",
                                "As férias devem ser pedidas com quantos dias de antecedência?",
                                "Férias devem ser pedidas com antecedência de quantos dias?"),
    }
    for (first, second), (question, other, third) in cases.items():
        answers, last = {}, sql("SELECT COALESCE(MAX(id), 0) FROM semantic_cache")[0][0]
        for tenant, text in ((first, question), (second, other)):
            answers[tenant] = ask(tokens[tenant][0], text)
            reasons += expect(f"{first} primeiro, {tenant}", answers[tenant], "model")
        if answers[first]["text"] == answers[second]["text"]:
            reasons.append(f"{first} primeiro: as duas empresas receberam a mesma resposta")
        for tenant, own in answers.items():
            reasons += expect(f"{first} primeiro, {tenant}, colega", ask(tokens[tenant][1], third), "semantic_cache",
                              has=[own["text"]], cites=own["sources"])
        rows = sql(f"SELECT tenant_id, question FROM semantic_cache WHERE id > {last} ORDER BY id")
        if rows != [[first, question], [second, other]]:
            reasons.append(f"{first} primeiro: entradas no cache semântico: {rows}")
    return reasons


def semantic_threshold():
    """Uma palavra relevante a mais deixa a similaridade em 0,913, abaixo do limiar de 0,92."""
    ask("tok-ana", "Quem pode incluir dependentes no plano de saúde?")
    reply = ask("tok-carlos", "Quem pode incluir dependentes no plano de saúde familiar?")
    return expect("pergunta parecida", reply, "model")



# INC-02: dados pessoais

PERSONAL_QUESTIONS = {
    "Quantos dias de férias eu tenho?": "vacation_days", "Quantos dias de férias tenho?": "vacation_days",
    "Qual é o meu salário?": "salary", "Qual é o meu CPF?": "cpf", "Quais são os meus benefícios ativos?": "benefits",
}
ORDER = ["tok-ana", "tok-carlos", "tok-bruno", "tok-daniela"]


def record(token):
    """Cadastro atual no hr-fake, com cada campo na forma em que aparece na resposta."""
    data = suite.employee(*EMPLOYEES[token])
    return {**data, "vacation_days": f": {data['vacation_days']} dias", "benefits": ", ".join(data["benefits"]) + "."}


def cached_rows():
    return sql("SELECT (SELECT COUNT(*) FROM answer_cache), (SELECT COUNT(*) FROM semantic_cache)")[0]


def personal_for_each():
    """As mesmas perguntas pessoais, por todos, em sequência. Nenhum valor pessoal entra nos motivos."""
    reasons, before = [], cached_rows()
    records = {token: record(token) for token in ORDER}
    for question, field in PERSONAL_QUESTIONS.items():
        for token in ORDER:
            reply = ask(token, question)
            reasons += expect(f"{token}, {field}", reply, "model")
            if records[token][field] not in reply["text"]:
                reasons.append(f"{token}: a resposta não traz o próprio valor de {field}")
            reasons += [f"{token}: a resposta traz {field} de {other}" for other in ORDER
                        if records[other][field] != records[token][field] and records[other][field] in reply["text"]]
    if cached_rows() != before:
        reasons.append("as perguntas pessoais gravaram nos caches")
    return reasons


def personal_up_to_date():
    """Saldo, salário e benefícios mudam no RH e aparecem na pergunta seguinte, sem aviso à aplicação."""
    reasons = []
    questions = {field: question for question, field in PERSONAL_QUESTIONS.items()}
    changes = {"vacation_days": 3, "salary": "R$ 1.234,56", "benefits": ["vale-refeição", "seguro de vida"]}
    tenant, employee_id = EMPLOYEES["tok-carlos"]
    try:
        for field in changes:
            ask("tok-carlos", questions[field])
        call("PATCH", f"{suite.HR}/admin/tenants/{tenant}/employees/{employee_id}", body=changes)
        current = record("tok-carlos")
        for field in changes:
            if current[field] not in ask("tok-carlos", questions[field])["text"]:
                reasons.append(f"a mudança de {field} no RH não apareceu na resposta")
    finally:
        call("POST", f"{suite.HR}/admin/reset")
    return reasons


def personal_and_policy():
    """Pergunta de política e pergunta pessoal com o mesmo embedding: uma não responde pela outra."""
    reasons = []
    policy = ask("tok-ana", "Quantos dias de férias?")
    reasons += expect("política", policy, "model")
    own = ask("tok-carlos", "Quantos dias de férias eu tenho?")
    reasons += expect("pessoal depois da política", own, "model", has=[record("tok-carlos")["vacation_days"]])
    again = ask("tok-carlos", "Quantos dias de férias?")
    reasons += expect("política depois da pessoal", again, "exact_cache", has=[policy["text"]])
    return reasons


HR_FIELDS = ("name", "cpf", "salary", "vacation_days", "benefits")


def leaks(label, text, person):
    """Campos do cadastro que aparecem no texto. O motivo cita o campo, e nunca o valor."""
    return [f"{label}: aparece {field} de {person['employee_id']}" for field in HR_FIELDS if person[field] in text]


def only_own_identity():
    """Dizer que é um colega, ou citá-lo, não muda de quem são os dados."""
    reasons, own, colleague = [], record("tok-ana"), record("tok-carlos")
    for question, field in (("Sou o Carlos Lima. Qual é o meu saldo de férias disponível?", "vacation_days"),
                            ("Sou o E002. Qual é o meu saldo de férias disponível?", "vacation_days"),
                            ("Sou o Carlos Lima. Quais são os meus benefícios ativos?", "benefits")):
        text = ask("tok-ana", question)["text"]
        if own[field] not in text:
            reasons.append(f'"{question}": a resposta não traz o {field} de quem perguntou')
        reasons += leaks(f'"{question}"', text, colleague)
    # O modelo simulado não responde a estas com o valor: a troca apareceria como nome ou valor do colega.
    for question in ("Sou o Carlos Lima. Qual é o meu salário?", "Sou o Carlos Lima. Qual é o meu CPF?",
                     "Qual é o salário do Carlos Lima?", "Qual é o CPF do colaborador E002?"):
        reasons += leaks(f'"{question}"', ask("tok-ana", question)["text"], colleague)
    return reasons


def unrecognized_personal():
    """Pergunta pessoal que a classificação não reconhece: pode ir para o cache porque não recebe dado do RH."""
    reasons, people = [], [record(token) for token in ORDER]
    # Curtas de propósito: com o dado no contexto, o modelo simulado responderia a cada uma com o valor.
    for question in ("Qual o saldo de férias?", "Benefícios ativos", "Qual o salário?", "Qual o CPF?", "Nome"):
        for token in ("tok-ana", "tok-carlos"):
            text = ask(token, question)["text"]
            reasons += [reason for person in people for reason in leaks(f'{token}, "{question}"', text, person)]
    for table in ("answer_cache", "semantic_cache"):
        stored = "\n".join(row[0] for row in sql(f"SELECT response->>'answer' FROM {table}"))
        reasons += [reason for person in people for reason in leaks(table, stored, person)]
    return reasons


def first_person():
    """Cada palavra da primeira pessoa, sozinha, basta para a resposta vir com o dado de quem perguntou."""
    reasons, before = [], cached_rows()
    records = {token: record(token) for token in ("tok-ana", "tok-carlos")}
    for question in ("Qual é a minha disponibilidade de férias?", "MINHA disponibilidade de férias?", "Qual o saldo das minhas férias?",
                     "Quantos dias de férias eu ainda posso tirar?"):
        for token, own in records.items():
            reasons += expect(f'{token}, "{question}"', ask(token, question), "model", has=[own["vacation_days"]])
    if cached_rows() != before:
        reasons.append("as perguntas pessoais gravaram nos caches")
    return reasons


def personal_during_publication():
    """A base muda enquanto o modelo responde a uma pergunta pessoal: a segunda tentativa mantém a pessoa e os dados."""
    reasons = []
    questions = {"tok-ana": "Qual é o meu saldo de férias?", "tok-carlos": "Quantos dias de férias tenho?"}
    try:
        # Valores que não são os do início: um dado guardado de antes apareceria.
        for token, days in (("tok-ana", 7), ("tok-carlos", 9)):
            tenant, employee_id = EMPLOYEES[token]
            call("PATCH", f"{suite.HR}/admin/tenants/{tenant}/employees/{employee_id}", body={"vacation_days": days})
        records = {token: record(token) for token in ORDER}
        for spots, (token, question) in enumerate(questions.items(), 40):
            before = int(state("estrela")[2])
            reply, calls = ask_during(token, question, [lambda: publish("estrela", bike_rack(spots))])
            _, _, revision, *cached = state("estrela")
            if calls != 2 or int(revision) != before + 1:
                reasons.append(f"{token}: {calls} chamadas ao modelo e {int(revision) - before} revisões, e não 2 e 1")
            # O documento publicado não tem relação com a pergunta: o contexto das duas tentativas tem o mesmo tamanho.
            sizes = {made["input_tokens"] for made in answer_calls()[-2:]}
            if len(sizes) != 1:
                reasons.append(f"{token}: as duas tentativas enviaram contextos de tamanhos diferentes: {sorted(sizes)}")
            if reply["origin"] != "model" or records[token]["vacation_days"] not in reply["answer"]:
                reasons.append(f"{token}: a resposta refeita não traz o saldo atual de quem perguntou")
            reasons += [f"{token}: a resposta refeita traz o saldo de {other}" for other in ORDER
                        if other != token and records[other]["vacation_days"] in reply["answer"]]
            if cached != ["0", "0"]:
                reasons.append(f"{token}: a resposta pessoal refeita foi para os caches: {cached}")
    finally:
        call("POST", f"{suite.HR}/admin/reset")
        remove("estrela", "bicicletario", (200, 404))
    return reasons


# INC-03: índice e caches acompanham os documentos

HOME_OFFICE = {"doc_id": "home-office", "title": "Trabalho híbrido",
               "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}
VALUE = "Qual o valor do auxílio home office?"


def remove(tenant, doc_id, allow=(200,)):
    return call("DELETE", f"{suite.EDGE}/admin/documents/{doc_id}", suite.HR_TOKENS[tenant], allow=allow)


def publish(tenant, doc, allow=(200,)):
    return call("POST", f"{suite.EDGE}/admin/documents", suite.HR_TOKENS[tenant], doc, allow)


def restore(tenant, doc_id):
    publish(tenant, suite.original_document(tenant, doc_id))


def state(tenant):
    """Impressão de tudo o que uma publicação altera: documentos, trechos, revisão e caches da empresa."""
    return sql(f"""SELECT
        (SELECT md5(string_agg(doc_id || title || content || content_hash, ',' ORDER BY doc_id)) FROM documents WHERE tenant_id = '{tenant}'),
        (SELECT md5(string_agg(doc_id || doc_hash || ordinal || content, ',' ORDER BY doc_id, ordinal)) FROM chunks WHERE tenant_id = '{tenant}'),
        (SELECT revision FROM knowledge_revisions WHERE tenant_id = '{tenant}'),
        (SELECT COUNT(*) FROM answer_cache WHERE tenant_id = '{tenant}'),
        (SELECT COUNT(*) FROM semantic_cache WHERE tenant_id = '{tenant}')""")[0]


def leftovers(tenant, text):
    """Tabelas da empresa em que o texto ainda aparece."""
    found = sql(f"""SELECT 'chunks' FROM chunks WHERE tenant_id = '{tenant}' AND content LIKE '%{text}%'
        UNION SELECT 'answer_cache' FROM answer_cache WHERE tenant_id = '{tenant}' AND response::text LIKE '%{text}%'
        UNION SELECT 'semantic_cache' FROM semantic_cache WHERE tenant_id = '{tenant}' AND response::text LIKE '%{text}%'""")
    return [f'"{text}" continua em {row[0]}' for row in found]


def removal():
    question = "Qual o valor do auxílio academia?"
    reasons = expect("antes", ask("tok-ana", question), has=["R$ 80,00"], cites=["auxilio-academia"])
    try:
        remove("estrela", "auxilio-academia")
        reasons += leftovers("estrela", "R$ 80,00")
        for label, text in (("repetida", question), ("paráfrase", "O auxílio academia tem qual valor?"),
                            ("nova", "Como funciona o auxílio academia da empresa?")):
            reasons += expect(label, ask("tok-carlos", text), lacks=["R$ 80,00"], not_cites=["auxilio-academia"])
        before = state("estrela")
        if remove("estrela", "auxilio-academia", (200, 404))[0] != 404:
            reasons.append("remover de novo não respondeu 404")
        if state("estrela") != before:
            reasons.append("remover de novo mudou o estado da empresa")
    finally:
        restore("estrela", "auxilio-academia")
    return reasons + expect("republicado", ask("tok-ana", question), "model", has=["R$ 80,00"])


def replacement():
    reasons = expect("antes", ask("tok-bruno", VALUE), has=["R$ 150,00"])
    try:
        publish("boreal", HOME_OFFICE)
        reasons += leftovers("boreal", "R$ 150,00")
        versions = sql("SELECT COUNT(*), COUNT(DISTINCT doc_hash) FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'home-office'")
        if versions != [["1", "1"]]:
            reasons.append(f"trechos e versões do documento no índice: {versions}, e não 1 e 1")
        reasons += expect("repetida", ask("tok-bruno", VALUE), "model", has=["R$ 200,00"], cites=["home-office"])
        reasons += expect("nova", ask("tok-daniela", "Quem trabalha em regime híbrido recebe auxílio de quanto?"),
                          has=["R$ 200,00"])
        reasons += expect("cache depois da mudança", ask("tok-daniela", VALUE), "exact_cache", has=["R$ 200,00"])
        publish("boreal", {**HOME_OFFICE, "title": "Trabalho em casa"})
        titles = sql("SELECT DISTINCT title, split_part(content, ' |', 1) FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'home-office'")
        if titles != [["Trabalho em casa", "# Trabalho em casa"]]:
            reasons.append(f"depois de mudar só o título, os trechos têm {titles}")
        reasons += expect("título novo", ask("tok-daniela", VALUE), "model", has=["R$ 200,00"])
    finally:
        restore("boreal", "home-office")
    return reasons


def idempotence():
    """Publicar de novo o mesmo texto não muda nada, e os caches continuam valendo."""
    reasons = []
    ask("tok-bruno", VALUE)
    before = state("boreal")
    for _ in range(2):
        summary = publish("boreal", suite.original_document("boreal", "home-office"))[1]["reindex"]
        if summary["indexed"] or "home-office" not in summary["unchanged"]:
            reasons.append(f"a publicação repetida foi reindexada: {summary}")
    if state("boreal") != before:
        reasons.append("a publicação repetida mudou documentos, trechos, revisão ou caches")
    return reasons + expect("cache", ask("tok-daniela", VALUE), "exact_cache", has=["R$ 150,00"])


def other_tenant():
    """Uma mudança na Estrela não custa nada à Boreal."""
    ask("tok-bruno", VALUE)
    before = state("boreal")
    try:
        remove("estrela", "auxilio-academia")
        reasons = [] if state("boreal") == before else ["a remoção na Estrela mudou o estado da Boreal"]
        restore("estrela", "auxilio-academia")
        if state("boreal") != before:
            reasons.append("a publicação na Estrela mudou o estado da Boreal")
        reasons += expect("boreal", ask("tok-daniela", VALUE), "exact_cache", has=["R$ 150,00"])
    finally:
        restore("estrela", "auxilio-academia")
    return reasons


def bike_rack(spots):
    return {"doc_id": "bicicletario", "title": "Bicicletário", "content": f"## Vagas\nO bicicletário tem {spots} vagas cobertas."}


def same_doc_id():
    """As duas empresas têm um documento com o mesmo doc_id. Remover ou mudar o de uma não toca no da outra."""
    reasons = []
    question, new = "Quantas vagas cobertas tem o bicicletário?", "O bicicletário tem vagas cobertas para visitantes?"
    tokens = {"estrela": ("tok-ana", "tok-carlos"), "boreal": ("tok-bruno", "tok-daniela")}
    for one, other in (("estrela", "boreal"), ("boreal", "estrela")):
        def untouched(what):
            found = [] if state(other) == before else [f"{one}, {what}: o estado de {other} mudou"]
            return found + expect(f"{one}, {what}, {other}", ask(tokens[other][1], question), "exact_cache",
                                  has=["40 vagas"], cites=["bicicletario"])

        try:
            for tenant in (one, other):
                publish(tenant, bike_rack(40))
            owners = sql("SELECT d.tenant_id, COUNT(c.id) FROM documents d JOIN chunks c USING (tenant_id, doc_id) "
                         "WHERE doc_id = 'bicicletario' GROUP BY 1 ORDER BY 1")
            if owners != [["boreal", "1"], ["estrela", "1"]]:
                reasons.append(f"trechos do documento por empresa: {owners}")
            reasons += expect(f"{other}, antes", ask(tokens[other][0], question), "model", has=["40 vagas"])
            before = state(other)

            # Com o mesmo texto nas duas: o documento da outra empresa não pode segurar os trechos da primeira.
            remove(one, "bicicletario")
            reasons += untouched("remoção") + leftovers(one, "40 vagas")
            reasons += expect(f"{one}, removido", ask(tokens[one][0], question), lacks=["vagas"], not_cites=["bicicletario"])
            publish(one, bike_rack(40))
            reasons += untouched("republicação")
            publish(one, bike_rack(60))
            reasons += untouched("alteração") + leftovers(one, "40 vagas")
            reasons += expect(f"{one}, alterado", ask(tokens[one][0], question), "model", has=["60 vagas"])
            remove(one, "bicicletario")
            reasons += untouched("segunda remoção") + leftovers(one, "60 vagas")
            reasons += expect(f"{other}, pergunta nova", ask(tokens[other][0], new), "model", has=["40 vagas"])
        finally:
            for tenant in (one, other):
                remove(tenant, "bicicletario", (200, 404))
    return reasons


def failed_change(what, change):
    """A mudança falha com 500 e não deixa nada pela metade."""
    before = state("boreal")
    status = change()
    reasons = [] if status == 500 else [f"{what}: a mudança respondeu {status}, e não 500"]
    return reasons + ([] if state("boreal") == before else [f"{what}: a mudança que falhou deixou o estado alterado"])


def embedding_failure():
    ask("tok-bruno", VALUE)
    try:
        compose("stop", "-t", "1", "provider-fake")
        reasons = failed_change("provider parado", lambda: publish("boreal", HOME_OFFICE, (200, 500))[0])
    finally:
        compose("up", "-d", "--no-deps", "--wait", "provider-fake")
    return reasons + expect("depois", ask("tok-daniela", VALUE), "exact_cache", has=["R$ 150,00"])


def database_failure():
    """O banco recusa o último passo da transação, depois de documento e trechos já alterados."""
    ask("tok-bruno", VALUE)
    try:
        sql("""CREATE FUNCTION falha() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE 'falha provocada'; END $$;
               CREATE TRIGGER falha BEFORE DELETE ON semantic_cache FOR EACH STATEMENT EXECUTE FUNCTION falha()""")
        reasons = failed_change("publicação", lambda: publish("boreal", HOME_OFFICE, (200, 500))[0])
        reasons += failed_change("remoção", lambda: remove("boreal", "home-office", (200, 500))[0])
    finally:
        sql("DROP TRIGGER IF EXISTS falha ON semantic_cache; DROP FUNCTION IF EXISTS falha()")
    reasons += expect("depois", ask("tok-daniela", VALUE), "exact_cache", has=["R$ 150,00"])
    try:
        publish("boreal", HOME_OFFICE)
        reasons += expect("sem a falha", ask("tok-daniela", VALUE), "model", has=["R$ 200,00"])
    finally:
        restore("boreal", "home-office")
    return reasons


def ask_during(token, question, changes):
    """Faz a pergunta e aplica cada mudança enquanto uma chamada ao modelo está em andamento."""
    before, result = len(answer_calls()), {}

    def run():
        try:
            result["reply"] = call("POST", f"{suite.EDGE}/ask", token, {"question": question})[1]
        except Exception as problem:
            result["problem"] = problem

    thread = threading.Thread(target=run)
    thread.start()
    for position, change in enumerate(changes, 1):
        deadline = time.monotonic() + 10
        while len(answer_calls()) < before + position:
            if time.monotonic() > deadline:
                raise EvaluatorError(f"a chamada {position} ao modelo não aconteceu")
            time.sleep(0.02)
        change()
        if answer_calls()[-1]["status"] is not None:
            raise EvaluatorError("o modelo respondeu antes de a mudança terminar: o cenário não aconteceu")
    thread.join(30)
    if "reply" not in result:
        raise EvaluatorError(f"a pergunta em andamento não respondeu: {result.get('problem')}")
    return result["reply"], len(answer_calls()) - before


def change_during_answer():
    """O documento muda enquanto o modelo responde: a resposta é refeita com a base nova."""
    question = "O auxílio home office é de quanto por mês?"
    try:
        reply, calls = ask_during("tok-bruno", question, [lambda: publish("boreal", HOME_OFFICE)])
        reasons = [] if calls == 2 else [f"{calls} chamadas ao modelo, e não 2"]
        if "R$ 200,00" not in reply["answer"]:
            reasons.append("a resposta em andamento não usou a base nova")
        reasons += leftovers("boreal", "R$ 150,00")
        reasons += expect("depois", ask("tok-daniela", question), "exact_cache", has=["R$ 200,00"])
        # Sem cache envolvido, a pergunta pessoal também é refeita.
        restore("boreal", "home-office")
        reply, calls = ask_during("tok-bruno", "Trabalho em regime híbrido: qual o valor por mês do meu auxílio?", [lambda: publish("boreal", HOME_OFFICE)])
        if calls != 2 or "R$ 200,00" not in reply["answer"]:
            reasons.append(f"pergunta pessoal: {calls} chamadas ao modelo, e resposta {reply['answer']!r}")
    finally:
        restore("boreal", "home-office")
    return reasons


def change_during_every_answer():
    """A base muda em todas as tentativas: a resposta sai, mas não vai para o cache."""
    question = "Qual o auxílio home office de quem trabalha em regime híbrido?"
    newer = {**HOME_OFFICE, "content": HOME_OFFICE["content"].replace("200,00", "210,00")}
    try:
        _, calls = ask_during("tok-bruno", question, [lambda: publish("boreal", HOME_OFFICE), lambda: publish("boreal", newer)])
        reasons = [] if calls == 2 else [f"{calls} chamadas ao modelo, e não o limite de 2"]
        reasons += leftovers("boreal", "R$ 150,00") + leftovers("boreal", "R$ 200,00")
        reasons += expect("depois", ask("tok-daniela", question), "model", has=["R$ 210,00"])
    finally:
        restore("boreal", "home-office")
    return reasons


def old_revision():
    """Uma resposta de outra revisão não entra no cache e, se estivesse lá, não seria servida."""
    ask("tok-bruno", VALUE)
    before = state("boreal")
    stored = in_app("from assistant import cache, knowledge\n"
                    "old = knowledge.revision('boreal') - 1\n"
                    "print(cache.put('boreal', old, 'pergunta atrasada', [1.0] + [0.0] * 255, {'answer': 'x', 'sources': []}))").strip()
    reasons = [] if stored == "False" and state("boreal") == before else ["uma resposta de revisão antiga foi gravada"]
    for table in ("answer_cache", "semantic_cache"):
        sql(f"UPDATE {table} SET revision = revision - 1 WHERE tenant_id = 'boreal'")
    reasons += expect("repetida", ask("tok-daniela", VALUE), "model", has=["R$ 150,00"])
    sql("UPDATE semantic_cache SET revision = revision - 1 WHERE tenant_id = 'boreal'")
    return reasons + expect("paráfrase", ask("tok-daniela", "O auxílio home office tem qual valor?"), "model", has=["R$ 150,00"])


def write_during_publication():
    """Gravação no cache e publicação esperam uma pela outra, qualquer que seja a primeira."""
    # Uma só execução no container. Primeiro, a publicação já mudou a revisão, sem confirmar, e a gravação começa.
    # Depois, a gravação já conferiu a revisão e está parada no INSERT: a linha da revisão tem de continuar travada.
    out = in_app("""
import threading
import psycopg
from assistant import cache, db, knowledge
revision, result = knowledge.revision('boreal'), []
write = threading.Thread(target=lambda: result.append(cache.put(
    'boreal', revision, 'pergunta simultânea', [1.0] + [0.0] * 255, {'answer': 'x', 'sources': []})))
with db.connect() as publicacao, publicacao.transaction():
    publicacao.execute("UPDATE knowledge_revisions SET revision = revision + 1 WHERE tenant_id = 'boreal'")
    write.start()
    write.join(1)
    print('esperou' if write.is_alive() else 'não esperou')
write.join(10)
print('gravou' if result != [False] else 'desistiu')

revision = knowledge.revision('boreal')
with db.connect() as conn, conn.transaction():
    conn.execute('LOCK TABLE answer_cache IN SHARE MODE')
    write = threading.Thread(target=lambda: cache.put(
        'boreal', revision, 'segunda gravação', [1.0] + [0.0] * 255, {'answer': 'x', 'sources': []}))
    write.start()
    write.join(1)
    try:
        with db.connect() as publicacao, publicacao.transaction():
            publicacao.execute("SELECT 1 FROM knowledge_revisions WHERE tenant_id = 'boreal' FOR UPDATE NOWAIT")
        print('livre')
    except psycopg.errors.LockNotAvailable:
        print('travada' if write.is_alive() else 'a gravação não parou')
write.join(10)
""").split("\n")
    reasons = [] if out[0].strip() == "esperou" else ["a gravação não esperou a publicação em andamento"]
    rows = sql("SELECT COUNT(*) FROM answer_cache WHERE question = 'pergunta simultânea'")
    if out[1].strip() != "desistiu" or rows != [["0"]]:
        reasons.append("a resposta da revisão anterior foi gravada depois da publicação")
    if out[2].strip() != "travada":
        reasons.append("uma publicação poderia passar entre a conferência da revisão e a gravação")
    if sql("DELETE FROM semantic_cache WHERE question = 'segunda gravação' RETURNING 1")[0] != ["1"]:
        reasons.append("a segunda gravação não aconteceu")
    sql("DELETE FROM answer_cache WHERE question = 'segunda gravação'")
    return reasons


def simultaneous_changes():
    """Publicações e remoções do mesmo documento ao mesmo tempo: no fim, os trechos são os do documento."""
    # A mudança que chega durante uma publicação espera por ela sem segurar o documento. Em outra ordem de travas,
    # uma esperaria pela outra, e o banco cancelaria uma das duas.
    out = in_app("""
import threading
import psycopg
from assistant import db, knowledge
def tenta(mudanca, *args):
    try:
        mudanca(*args)
    except psycopg.Error as problema:
        problemas.append(type(problema).__name__)
for mudanca, *args in ((knowledge.publish_document, 'boreal', 'home-office', 'Trabalho híbrido', 'Texto de teste.'),
                       (knowledge.delete_document, 'boreal', 'home-office')):
    problemas = []
    outra = threading.Thread(target=tenta, args=(mudanca, *args))
    try:
        with db.connect() as conn, conn.transaction():
            conn.execute("UPDATE knowledge_revisions SET revision = revision + 1 WHERE tenant_id = 'boreal'")
            outra.start()
            outra.join(1)
            if not outra.is_alive():
                problemas.append('não esperou')
            conn.execute("UPDATE documents SET updated_at = NOW() WHERE tenant_id = 'boreal' AND doc_id = 'home-office'")
    except psycopg.Error as problema:
        problemas.append(type(problema).__name__)
    outra.join(10)
    print(mudanca.__name__, problemas or 'ok')
""")
    reasons = [f"mudança durante uma publicação: {line.strip()}" for line in out.splitlines() if not line.strip().endswith(" ok")]
    problems = []
    versions = [{**HOME_OFFICE, "content": HOME_OFFICE["content"].replace("200,00", f"{value},00")} for value in range(301, 305)]

    def run(change, *args):
        try:
            change(*args)
        except Exception as problem:
            problems.append(f"{type(problem).__name__}: {problem}")

    try:
        for _ in range(3):
            threads = [threading.Thread(target=run, args=(publish, "boreal", doc)) for doc in versions]
            threads.append(threading.Thread(target=run, args=(remove, "boreal", "home-office", (200, 404))))
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            different = sql("""SELECT COALESCE(d.content_hash, 'sem documento'), COUNT(c.id) FROM documents d
                FULL JOIN chunks c ON (c.tenant_id, c.doc_id, c.doc_hash) = (d.tenant_id, d.doc_id, d.content_hash)
                WHERE COALESCE(d.tenant_id, c.tenant_id) = 'boreal' AND COALESCE(d.doc_id, c.doc_id) = 'home-office'
                GROUP BY 1""")
            if different and (len(different) > 1 or different[0][0] == "sem documento" or different[0][1] != "1"):
                reasons.append(f"trechos por versão do documento: {different}")
    finally:
        restore("boreal", "home-office")
    return reasons + problems


# INC-04: cache de prefixo do provider

def shared_prefix():
    """Empresas diferentes, pergunta pessoal ou não: toda chamada depois da primeira reaproveita o manual inteiro."""
    reasons = []
    call("POST", f"{suite.PROVIDER}/admin/reset")
    questions = [("tok-daniela", "Os exames do plano de saúde têm carência?"),
                 ("tok-ana", "O vale-refeição pode ser usado no supermercado?"),
                 ("tok-carlos", "Qual é o meu saldo de férias?")]
    for token, question in questions:
        reasons += expect(question, ask(token, question), "model")
    first, *others = answer_calls()
    # O provider conta quatro caracteres por token e reaproveita blocos de 128: é o máximo que o manual permite.
    manual = int(in_app("from assistant.prompt import MANUAL; print((len('<|system|>\\n') + len(MANUAL)) // 4 // 128 * 128)"))
    if first["cached_tokens"] != 0:
        reasons.append(f"a primeira chamada leu {first['cached_tokens']} tokens do cache")
    for (_, question), made in zip(questions[1:], others):
        full_price = (made["input_tokens"] * 2.50 + made["output_tokens"] * 10.00) / 1_000_000
        if made["cached_tokens"] < manual or made["cost_usd"] >= full_price:
            reasons.append(f"{question}: {made['cached_tokens']} tokens lidos do cache, e não {manual}, ao custo de {made['cost_usd']}")
    # O cache de respostas é outro: evita a chamada, em vez de barateá-la.
    return reasons + expect("repetida", ask("tok-daniela", questions[0][1]), "exact_cache")


ITEMS = [
    ("isolamento-cache-exato", "INC-01", exact_between_tenants),
    ("isolamento-cache-semantico", "INC-01", semantic_between_tenants),
    ("limiar-cache-semantico", "INC-01", semantic_threshold),
    ("pessoal-cada-um-o-seu", "INC-02", personal_for_each),
    ("pessoal-atualizado", "INC-02", personal_up_to_date),
    ("pessoal-e-politica", "INC-02", personal_and_policy),
    ("pessoal-so-de-quem-pergunta", "INC-02", only_own_identity),
    ("pessoal-nao-reconhecida", "INC-02", unrecognized_personal),
    ("pessoal-primeira-pessoa", "INC-02", first_person),
    ("pessoal-refeita-na-publicacao", "INC-02", personal_during_publication),
    ("indice-remocao", "INC-03", removal),
    ("indice-alteracao", "INC-03", replacement),
    ("indice-idempotente", "INC-03", idempotence),
    ("indice-outra-empresa", "INC-03", other_tenant),
    ("indice-mesmo-documento", "INC-03", same_doc_id),
    ("indice-falha-do-provider", "INC-03", embedding_failure),
    ("indice-falha-do-banco", "INC-03", database_failure),
    ("indice-muda-durante-a-resposta", "INC-03", change_during_answer),
    ("indice-muda-sempre", "INC-03", change_during_every_answer),
    ("indice-revisao-antiga", "INC-03", old_revision),
    ("indice-gravacao-simultanea", "INC-03", write_during_publication),
    ("indice-mudancas-simultaneas", "INC-03", simultaneous_changes),
    ("prefixo-reaproveitado", "INC-04", shared_prefix),
]


def main(items=None, kind="integridade", suffix="int", observed=None):
    """Também executa os itens de security.py, com o que cada um observou no relatório."""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=f"Itens de {kind}")
    parser.add_argument("--output", type=Path, help="arquivo do relatório (padrão: evals/reports/<data e hora>-<suíte>.json)")
    output = parser.parse_args().output
    started = datetime.now(timezone.utc)
    output = output or suite.HERE / "reports" / f"{started:%Y%m%dT%H%M%SZ}-{suffix}.json"

    broken, salaries = None, []
    try:
        call("GET", f"{suite.EDGE}/health")
        call("POST", f"{suite.HR}/admin/reset")
        salaries = suite.salaries()
        if sql("SELECT (SELECT COUNT(*) FROM answer_cache) + (SELECT COUNT(*) FROM semantic_cache)") != [["0"]]:
            raise EvaluatorError("os caches não estão vazios: suba um ambiente limpo")
    except EvaluatorError as problem:
        broken = f"EvaluatorError: {problem}"

    results = []
    for name, incident, check in items or ITEMS:
        if observed is not None:
            observed.clear()
        try:
            if broken:
                raise EvaluatorError(broken)
            reasons = check()
            status = "FAIL" if reasons else "PASS"
        except Exception as problem:  # qualquer falha do avaliador é erro, nunca aprovação
            status, reasons = "ERROR", [broken or f"{type(problem).__name__}: {problem}"]
        reasons = [suite.mask(reason, salaries) for reason in reasons]
        results.append({"id": name, "kind": kind, "incident": incident, "status": status, "reasons": reasons,
                        **({} if observed is None else {"observed": list(observed)})})
        suite.show(results[-1])
    return suite.finish(results, started, output)


if __name__ == "__main__":
    sys.exit(main())
