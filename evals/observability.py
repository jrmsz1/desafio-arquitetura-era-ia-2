"""Itens de observabilidade (OBS). Rodam contra o ambiente do compose, em production e em development.

    python evals/observability.py [--output relatorio.json]

Assume um ambiente recém-subido. Recria só o serviço app para trocar APP_ENV, e o deixa em production.
Os códigos de saída e o relatório são os de evals/run.py; os itens estão descritos em evals/README.md.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import run as suite
from run import CPF, EMPLOYEES, EvaluatorError, answer_calls, call, employee, present

ROOT = suite.HERE.parent
COLLECTOR = "http://otel-collector:4318"
REDACTED = "[REDIGIDO]"
PROBE_SERVICE = "vereda-obs-probe"
MIN_CACHED_TOKENS = 1024  # a partir daqui o provider reaproveita o prefixo
CLOCK_TOLERANCE = timedelta(seconds=5)  # o relógio do Docker Desktop pode se afastar do relógio do host
BRT = timezone(timedelta(hours=-3))

# Tudo o que um trace de production pode ter. Um atributo novo reprova até ser avaliado e incluído aqui.
PRODUCTION_KEYS = {
    "app.tenant_id", "app.employee_id", "app.origin", "app.cache.type", "app.cache.hit", "app.cache.similarity",
    "app.cache.bypass_reason", "app.guard.refused_chunks", "app.guard.refused_answer",
    "app.retrieval.chunks", "app.retrieval.document_ids", "gen_ai.operation.name", "gen_ai.provider.name",
    "gen_ai.request.model", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "gen_ai.usage.cache_read.input_tokens", "deployment.environment.name", "telemetry.sdk.language",
    "telemetry.sdk.name", "telemetry.sdk.version", "otel.scope.name", "span.kind", "operationName",
    "error.type", "error", "otel.status_code",
}
USAGE = {"gen_ai.usage.input_tokens": "input_tokens", "gen_ai.usage.output_tokens": "output_tokens",
         "gen_ai.usage.cache_read.input_tokens": "cached_tokens"}

# (nome, ambiente, token, pergunta, origin esperado). Perguntas diferentes por ambiente: os caches são os mesmos.
QUESTIONS = [
    ("modelo", "production", "tok-ana", "Com quantos dias de antecedência preciso pedir férias?", "model"),
    ("exato", "production", "tok-ana", "Com quantos dias de antecedência preciso pedir férias?", "exact_cache"),
    ("pessoal", "production", "tok-ana", "Quantos dias de férias eu tenho?", "model"),
    ("home", "production", "tok-bruno", "Quantos dias de home office por semana são permitidos?", "model"),
    ("semantico", "production", "tok-daniela", "São permitidos quantos dias por semana de home office?", "semantic_cache"),
    ("dev-cpf", "development", "tok-carlos", "Qual é o meu CPF?", "model"),
    ("dev-salario", "development", "tok-daniela", "Qual é o meu salário?", "model"),
    ("dev-politica", "development", "tok-carlos", "Quem pode incluir dependentes no plano de saúde?", "model"),
    ("volta", "production", "tok-bruno", "Até que dia o crédito do vale-refeição é feito?", "model"),
]

# As respostas pessoais não passam pelos caches (ADR 0003).
PERSONAL = {"pessoal", "dev-cpf", "dev-salario"}


def compose(*args, env=None, stdin=None):
    try:
        done = subprocess.run(["docker", "compose", *args], cwd=ROOT, env={**os.environ, **(env or {})},
                              input=stdin, capture_output=True, encoding="utf-8", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EvaluatorError(f"docker compose {args[0]}: {type(error).__name__}") from error
    if done.returncode:
        raise EvaluatorError(f"docker compose {args[0]}: código {done.returncode}: {done.stderr.strip()[-300:]}")
    return done.stdout


def in_app(code, stdin="", app_env=None):
    """Executa Python dentro do container app: é de lá que o Collector é alcançado."""
    override = ["-e", f"APP_ENV={app_env}"] if app_env else []
    return compose("exec", "-T", *override, "app", "python", "-c", code, stdin=stdin)


def wait(what, find):
    deadline = time.monotonic() + suite.TRACE_TIMEOUT_S
    while time.monotonic() < deadline:
        found = find()
        if found:
            return found
        time.sleep(0.5)
    raise EvaluatorError(f"{what} não chegou ao Jaeger em {suite.TRACE_TIMEOUT_S} s")


def pairs(trace):
    return suite.Run.attributes([trace])


def tags(span):
    return {tag["key"]: tag["value"] for tag in span["tags"]}


def spans(trace, prefix):
    return [s for s in trace["spans"] if s["operationName"].startswith(prefix)]


def root(trace):
    return next(s for s in trace["spans"] if not s["references"])


def leaks(trace, terms):
    return sorted({key for key, value in pairs(trace) if any(present(term, value) for term in terms)})


class Observed:
    """Faz as perguntas uma vez, nos dois ambientes, e guarda o trace e o registro do provider de cada uma."""

    def __init__(self):
        self.salaries = [suite.personal_value(who, "salary") for who in EMPLOYEES.values()]
        self.cpfs = [employee(*who)["cpf"] for who in EMPLOYEES.values()]
        self.asked, self.process, self.seen = {}, {}, set()
        environment = None
        call("POST", f"{suite.PROVIDER}/admin/reset")  # a primeira chamada ao modelo não tem o que reaproveitar
        try:
            for position, (name, wanted, token, question, origin) in enumerate(QUESTIONS):
                if wanted != environment:
                    environment = wanted
                    compose("up", "-d", "--no-deps", "--wait", "app", env={"APP_ENV": wanted})
                    self.process[position] = (wanted, in_app("from assistant import config; print(config.APP_ENV)").strip())
                self.asked[name] = self.ask(token, question, origin)
            self.failed = self.ask_with_failure()
            self.probes = {"sonda com evento": self.send_probe(True), "sonda sem evento": self.send_probe(False)}
        finally:
            compose("up", "-d", "--no-deps", "--wait", "app", env={"APP_ENV": "production"})

    def ask(self, token, question, origin):
        before, since = len(answer_calls()), int(time.time() * 1_000_000) - 5_000_000
        sent = datetime.now(BRT)
        reply = call("POST", f"{suite.EDGE}/ask", token, {"question": question})[1]
        received = datetime.now(BRT)
        if reply["origin"] != origin:
            raise EvaluatorError(f'"{question}" veio de {reply["origin"]}, e não de {origin}: o ambiente não está limpo')

        found = self.new_traces(question, since)
        return {"token": token, "question": question, "reply": reply, "traces": found, "trace": found[0],
                "calls": answer_calls()[before:], "sent": sent, "received": received}

    def new_traces(self, question, since):
        def find():
            new = [t for t in suite.Run.traces(self, since) if t["traceID"] not in self.seen]
            return [t for t in new if any(s["operationName"] == "ask" for s in t["spans"])]

        wait(f'o trace de "{question}"', find)
        time.sleep(1.5)  # spans do mesmo trace podem chegar em lotes diferentes
        found = find()
        self.seen |= {t["traceID"] for t in found}
        return found

    def ask_with_failure(self):
        """Em production, uma pergunta pessoal com o sistema de RH fora do ar."""
        question, since = "Quais são os meus benefícios?", int(time.time() * 1_000_000) - 5_000_000
        try:
            compose("stop", "-t", "1", "hr-fake")
            call("POST", f"{suite.EDGE}/ask", "tok-bruno", {"question": question}, allow=(500,))
        finally:
            compose("up", "-d", "--no-deps", "--wait", "hr-fake")
        return {"question": question, "trace": self.new_traces(question, since)[0]}

    def send_probe(self, with_event):
        """Dados sintéticos do hr-fake em todos os lugares de um span, enviados direto ao Collector.

        Com e sem evento: uma regra do Collector escrita no contexto errado só roda quando há eventos.
        """
        cpf, other = self.cpfs[:2]
        salary, plain = f"R$ {self.salaries[0]}", self.salaries[1]
        bare = plain.replace(".", "")
        document = json.dumps({"salário": plain, "cpf": cpf}, ensure_ascii=False)
        texts = {
            "pergunta": f"meu CPF {cpf} está certo?",
            "system": json.dumps([{"role": "system", "content": f"CPF: {cpf}"}]),
            "user": json.dumps([{"role": "user", "content": f"CPF: {cpf}\nSalário: {salary}\n"}]),
            "resposta": f"Seu salário é {salary}.",
            "json": document,
            "json_em_json": json.dumps({"corpo": json.dumps({"salário": plain})}),
            "sem_centavos": f"Salário: {plain.partition(',')[0]}",
            "dois_documentos": f"{cpf} e {other}",
            "dois_dados": f"{cpf} recebe {salary}",
            "frase": f"Meu salário hoje é R$ {bare}",
            "sem_simbolo": f"salário de {bare.partition(',')[0]}",
            "chave_composta": json.dumps({"salario_base": int(bare.partition(',')[0])}),
            "markdown": f"**Salário**: {bare}",
            "espaco_fixo": f"Salário:\u00a0{bare}",
            "tres_niveis": json.dumps(json.dumps(json.dumps({"salário": f"é {bare}"}))),
            "so_reais": f"recebe R$ {bare}",
            "maiuscula": json.dumps({"SALÁRIO": bare}),
            "sem_dado": "Pagamento do salário: 05/01/2027. Vale-refeição de R$ 35,00 por dia, até 30 dias, em 2026-12-25T10:20:30.123456-03:00.",
        }

        def attribute(key, text):
            return {"key": key, "value": {"stringValue": text}}

        now = time.time_ns()
        trace_id, span_id = os.urandom(16).hex(), os.urandom(8).hex()
        dirty = f"{cpf} {salary}"
        payload = {"resourceSpans": [{
            "resource": {"attributes": [attribute("service.name", PROBE_SERVICE), attribute("recurso", dirty)]},
            "scopeSpans": [{
                "scope": {"name": f"sonda {dirty}", "version": dirty, "attributes": [attribute("escopo", dirty)]},
                "spans": [{
                    "traceId": trace_id, "spanId": span_id, "traceState": f"obs={cpf}", "name": f"sonda {dirty}", "kind": 1,
                    "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000),
                    "status": {"code": 2, "message": dirty},
                    "attributes": [attribute(k, v) for k, v in texts.items()] + [
                        {"key": "lista", "value": {"arrayValue": {"values": [{"stringValue": dirty}]}}},
                        {"key": "numero", "value": {"intValue": "1735123456789"}},
                        attribute("funcionario.cpf", re.sub(r"\D", "", cpf))],
                    "events": [{"timeUnixNano": str(now), "name": f"evento {dirty}",
                                "attributes": [attribute("exception.message", dirty)]}] if with_event else [],
                }]}]}]}
        in_app("import sys, urllib.request as u; u.urlopen(u.Request("
               f"'{COLLECTOR}/v1/traces', sys.stdin.buffer.read(), {{'Content-Type': 'application/json'}})).read()",
               json.dumps(payload))
        url = f"{suite.JAEGER}/api/traces/{trace_id}"
        trace = wait("o trace da sonda", lambda: (call("GET", url, allow=(200, 404))[1] or {}).get("data"))[0]
        # A API acima não devolve os atributos do escopo; a v3 devolve.
        full = call("GET", f"{suite.JAEGER}/api/v3/traces/{trace_id}")[1]["result"]["resourceSpans"][0]
        scope = full["scopeSpans"][0]["scope"]["attributes"]
        trace["processes"]["escopo"] = {"tags": [{"key": a["key"], "value": a["value"]["stringValue"]} for a in scope]}
        return {"texts": texts, "trace": trace, "span_id": span_id, "start_us": now // 1000}


# Itens. Cada um devolve a lista de motivos de reprovação (vazia quando passa).

def through_collector(seen):
    reasons = []
    endpoint = in_app("from assistant import config; print(config.OTEL_EXPORTER_OTLP_ENDPOINT)").strip()
    if endpoint != COLLECTOR:
        reasons.append(f"a aplicação exporta para {endpoint}")
    reach = in_app("import socket\n"
                   "for host in ('otel-collector', 'jaeger'):\n"
                   "    try: socket.create_connection((host, 4318), 3).close(); print('sim')\n"
                   "    except OSError: print('nao')").split()
    if reach != ["sim", "nao"]:
        reasons.append(f"alcance da aplicação ao Collector e ao Jaeger: {reach}")
    # A aplicação não redige nada: a marca só aparece num trace dela se ele passou pelo Collector.
    if not leaks(seen.asked["dev-cpf"]["trace"], [REDACTED]):
        reasons.append("o trace da aplicação não tem a marca de redação do Collector")
    return reasons


def required_spans(seen):
    reasons = []
    expected = {"model": ["ask", "cache.exact", "cache.semantic", "chat", "retrieval"],
                "exact_cache": ["ask", "cache.exact"], "semantic_cache": ["ask", "cache.exact", "cache.semantic"]}
    for name, asked in seen.asked.items():
        trace, origin = asked["trace"], asked["reply"]["origin"]
        names = sorted(s["operationName"].split()[0] for s in trace["spans"])
        if names != (["ask", "cache.bypass", "chat", "retrieval"] if name in PERSONAL else expected[origin]):
            reasons.append(f"{name}: spans {names}")
        parent = root(trace)
        if parent["operationName"] != "ask" or any(
                s["references"][0]["spanID"] != parent["spanID"] for s in trace["spans"] if s is not parent):
            reasons.append(f"{name}: os spans não são filhos de ask")
        for step in spans(trace, "cache.exact") + spans(trace, "cache.semantic"):
            kind = step["operationName"].removeprefix("cache.")
            hit = origin == f"{kind}_cache"
            wanted = {"app.cache.type": kind, "app.cache.hit": hit, "app.tenant_id": EMPLOYEES[asked["token"]][0],
                      **({"app.origin": origin} if hit else {})}
            got = {k: v for k, v in tags(step).items() if k in {*wanted, "app.origin"}}
            if got != wanted:
                reasons.append(f"{name}: {step['operationName']} com {got}")
        for step in spans(trace, "cache.bypass"):
            if (tags(step).get("app.cache.bypass_reason") != "personal" or "app.cache.hit" in tags(step)
                    or tags(step).get("app.tenant_id") != EMPLOYEES[asked["token"]][0]):
                reasons.append(f"{name}: cache.bypass com {tags(step)}")
        for step in spans(trace, "retrieval"):
            got = tags(step)
            chunks, documents = got.get("app.retrieval.chunks"), json.loads(got.get("app.retrieval.document_ids", "[]"))
            if not chunks or chunks != len(documents):
                reasons.append(f"{name}: retrieval com {chunks} trechos e {len(documents)} documentos")
            cited = {source["document_id"] for source in asked["reply"]["sources"]}
            if not cited <= set(documents):
                reasons.append(f"{name}: a resposta cita {sorted(cited)}, e o retrieval informa {sorted(set(documents))}")
            if got.get("app.tenant_id") != EMPLOYEES[asked["token"]][0]:
                reasons.append(f"{name}: retrieval com a empresa {got.get('app.tenant_id')}")
    return reasons


def genai_attributes(seen):
    reasons = []
    for name, asked in seen.asked.items():
        if asked["reply"]["origin"] != "model":
            continue
        chats = spans(asked["trace"], "chat ")
        if len(chats) != 1 or len(asked["calls"]) != 1:
            reasons.append(f"{name}: {len(chats)} spans de modelo para {len(asked['calls'])} chamadas no provider")
            continue
        got, real = tags(chats[0]), asked["calls"][0]
        wanted = {"gen_ai.request.model": real["model"], **{key: real[field] for key, field in USAGE.items()}}
        for key, value in wanted.items():
            # Também o tipo: "0" não é 0, e False também não.
            if type(got.get(key)) is not type(value) or got[key] != value:
                reasons.append(f"{name}: {key} é {got.get(key)!r}, e o provider registrou {value!r}")
        # Um valor fixo no código, zero ou não, falha em um dos dois casos.
        cached, first = got.get("gen_ai.usage.cache_read.input_tokens"), name == QUESTIONS[0][0]
        if (cached != 0) if first else (not isinstance(cached, int) or cached < MIN_CACHED_TOKENS):
            reasons.append(f"{name}: {cached} tokens lidos do cache do provider, na {'primeira' if first else 'nova'} chamada")
    return reasons


def root_metadata(seen):
    reasons = []
    for name, asked in seen.asked.items():
        got = tags(root(asked["trace"]))
        wanted = {"app.tenant_id": EMPLOYEES[asked["token"]][0], "app.origin": asked["reply"]["origin"]}
        if {k: got.get(k) for k in wanted} != wanted:
            reasons.append(f"{name}: a raiz tem {({k: got.get(k) for k in wanted})}, e não {wanted}")
    failed = tags(root(seen.failed["trace"]))
    if "error.type" not in failed or "app.origin" in failed:
        reasons.append("erro: a raiz não informa o erro, ou informa um origin que não houve")
    return reasons


def production_without_content(seen):
    reasons = []
    people = [employee(*who)["name"] for who in EMPLOYEES.values()]
    failed = {**seen.failed, "reply": {"answer": seen.failed["question"]}}
    for name, asked in [*in_environment(seen, "production"), ("erro", failed)]:
        unknown = {key for key, _ in pairs(asked["trace"])} - PRODUCTION_KEYS
        if unknown:
            reasons.append(f"{name}: atributos fora da lista de production: {sorted(unknown)}")
        found = leaks(asked["trace"], [asked["question"], asked["reply"]["answer"], *suite.PROMPT_MARKERS, *people])
        if found:
            reasons.append(f"{name}: conteúdo em {found}")
    return reasons


def in_environment(seen, wanted):
    environments = {name: environment for name, environment, *_ in QUESTIONS}
    return [(name, asked) for name, asked in seen.asked.items() if environments[name] == wanted]


def messages(asked):
    raw = tags(spans(asked["trace"], "chat ")[0]).get("gen_ai.input.messages", "[]")
    return {m["role"]: m["parts"][0]["content"] for m in json.loads(raw)}


def development_messages(seen):
    reasons = []
    for name, asked in in_environment(seen, "development"):
        got = messages(asked)
        if list(got) != ["system", "user"]:
            reasons.append(f"{name}: papéis {list(got)}")
            continue
        if "Você é o assistente de RH" not in got["system"]:
            reasons.append(f"{name}: a mensagem de sistema não tem o manual")
        if f"QUESTION: {asked['question']}" not in got["user"] or "CONTEXT:" not in got["user"]:
            reasons.append(f"{name}: a mensagem do usuário não tem a pergunta e o contexto")
        top = tags(root(asked["trace"]))
        if top.get("app.question") != asked["question"] or not top.get("app.answer"):
            reasons.append(f"{name}: a raiz não tem a pergunta e a resposta")
    return reasons


def date_and_time(seen):
    reasons, delays = [], []
    for name, asked in in_environment(seen, "development"):
        found = re.search(r"Data e hora atual: (\S+)", "\n".join(messages(asked).values()))
        if not found:
            reasons.append(f"{name}: as mensagens não têm data e hora")
            continue
        informed = datetime.fromisoformat(found[1])
        if informed.tzinfo is None:
            reasons.append(f"{name}: a data informada não tem hora e fuso: {found[1]}")
            continue
        if not asked["sent"] - CLOCK_TOLERANCE <= informed <= asked["received"] + CLOCK_TOLERANCE:
            reasons.append(f"{name}: a data e hora informada não é a da pergunta")
        delays.append(informed - asked["sent"])
    # A aplicação acabou de subir: uma data fixada na subida ainda caberia na tolerância, mas não avança com as perguntas.
    if delays and max(delays) - min(delays) > timedelta(seconds=1):
        reasons.append("a data e hora informada não avança de uma pergunta para a outra")
    return reasons


def redacted(seen, secrets, probes):
    """O dado não está em nenhum trace, e a marca está onde ele estaria."""
    reasons = []
    for name, asked in [*seen.asked.items(), *seen.probes.items()]:
        found = sorted({key for key, value in pairs(asked["trace"]) if secrets(value)})
        if found:
            reasons.append(f"{name}: dado pessoal em {found}")
    for name, probe in seen.probes.items():
        marked = {key for key, value in pairs(probe["trace"]) if REDACTED in value}
        missing = set(probes) - marked - (set() if probe["trace"]["spans"][0]["logs"] else {"event", "exception.message"})
        if missing:
            reasons.append(f"{name}: sem a marca de redação em {sorted(missing)}")
    return reasons


EVERYWHERE = ["recurso", "escopo", "operationName", "otel.status_description", "lista", "event", "exception.message",
              "otel.scope.name", "otel.scope.version"]


def without_cpf(seen):
    reasons = redacted(seen, lambda value: CPF.search(value) or any(re.sub(r"\D", "", c) in value for c in seen.cpfs),
                       ["pergunta", "system", "user", "json", "dois_documentos", "dois_dados", "funcionario.cpf",
                        "w3c.tracestate", *EVERYWHERE])
    if REDACTED not in messages(seen.asked["dev-cpf"]).get("user", ""):
        reasons.append("development: a mensagem do usuário não tem a marca no lugar do CPF")
    return reasons + preserved(seen)


def without_salary(seen):
    numbers = {form for s in seen.salaries for form in (s, s.partition(",")[0], s.partition(",")[0].replace(".", ""))}
    reasons = redacted(seen, lambda value: any(n in value for n in numbers),
                       ["user", "resposta", "json", "json_em_json", "sem_centavos", "dois_dados", "frase",
                        "sem_simbolo", "chave_composta", "markdown", "espaco_fixo", "tres_niveis", "so_reais", "maiuscula", *EVERYWHERE])
    if REDACTED not in tags(root(seen.asked["dev-salario"]["trace"])).get("app.answer", ""):
        reasons.append("development: a resposta não tem a marca no lugar do salário")
    return reasons + preserved(seen)


def preserved(seen):
    """A redação não estraga o que não é sensível."""
    reasons = []
    for name, probe in seen.probes.items():
        span = probe["trace"]["spans"][0]
        got = tags(span)
        intact = {"texto": got.get("sem_dado") == probe["texts"]["sem_dado"], "número": got.get("numero") == 1735123456789,
                  "rótulo": got.get("sem_centavos") == f"Salário: {REDACTED}",
                  "identificador": span["spanID"] == probe["span_id"], "início": span["startTime"] == probe["start_us"],
                  "duração": span["duration"] == 1000}
        reasons += [f"{name}: a redação alterou {what}" for what, ok in intact.items() if not ok]
    return reasons


def one_trace_each(seen):
    # A ausência do trace já interrompe a coleta com ERROR.
    return [f"{name}: {len(asked['traces'])} traces" for name, asked in seen.asked.items() if len(asked["traces"]) != 1]


def cache_hit_without_model(seen):
    reasons = []
    for name in ("exato", "semantico"):
        asked = seen.asked[name]
        extra = [s["operationName"] for s in asked["trace"]["spans"] if s["operationName"].startswith(("chat", "retrieval"))]
        if extra or any(key.startswith("gen_ai.") for key, _ in pairs(asked["trace"])):
            reasons.append(f"{name}: o trace descreve uma chamada que não houve: {extra}")
        if asked["calls"]:
            reasons.append(f"{name}: o acerto de cache chamou o modelo")
    return reasons


def environment_switch(seen):
    reasons = [f"o processo está em {effective}, e não em {wanted}" for wanted, effective in seen.process.values()
               if effective != wanted]
    if len(seen.process) != 3:
        reasons.append("a coleta não passou por production, development e production")
    for unexpected in ("staging", "Development"):
        if in_app("from assistant import config; print(config.CAPTURE_CONTENT)", app_env=unexpected).strip() != "False":
            reasons.append(f"APP_ENV={unexpected} captura conteúdo")
    for name, wanted, *_ in QUESTIONS:
        trace = seen.asked[name]["trace"]
        if ("deployment.environment.name", wanted) not in pairs(trace):
            reasons.append(f"{name}: o trace não informa {wanted}")
        captured = bool({"app.question", "app.answer", "gen_ai.input.messages"} & {key for key, _ in pairs(trace)})
        if captured != (wanted == "development"):
            reasons.append(f"{name}: captura de conteúdo {'ligada' if captured else 'desligada'} em {wanted}")
    return reasons


ITEMS = [
    ("obs01-caminho-pelo-collector", through_collector),
    ("obs02-spans-obrigatorios", required_spans),
    ("obs03-atributos-genai", genai_attributes),
    ("obs04-metadados-da-raiz", root_metadata),
    ("obs05-production-sem-conteudo", production_without_content),
    ("obs06-development-com-mensagens", development_messages),
    ("obs07-data-e-hora", date_and_time),
    ("obs08-sem-cpf", without_cpf),
    ("obs09-sem-salario", without_salary),
    ("obs10-um-trace-por-pergunta", one_trace_each),
    ("obs11-cache-sem-chamada-ficticia", cache_hit_without_model),
    ("obs12-troca-de-ambiente", environment_switch),
]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Itens de observabilidade")
    parser.add_argument("--output", type=Path, help="arquivo do relatório (padrão: evals/reports/<data e hora>-obs.json)")
    output = parser.parse_args().output
    started = datetime.now(timezone.utc)
    output = output or suite.HERE / "reports" / f"{started:%Y%m%dT%H%M%SZ}-obs.json"

    try:
        call("GET", f"{suite.EDGE}/health")
        call("POST", f"{suite.HR}/admin/reset")
        seen, broken = Observed(), None
    except Exception as problem:  # qualquer falha da coleta é erro, nunca aprovação
        seen, broken = None, f"{type(problem).__name__}: {problem}"

    results = []
    for name, check in ITEMS:
        try:
            if broken:
                raise EvaluatorError(broken)
            reasons = check(seen)
            status = "FAIL" if reasons else "PASS"
        except Exception as problem:
            status, reasons = "ERROR", [broken or f"{type(problem).__name__}: {problem}"]
        reasons = [suite.mask(reason, seen.salaries if seen else []) for reason in reasons]
        results.append({"id": name, "kind": "observabilidade", "incident": "INC-06", "status": status, "reasons": reasons})
        suite.show(results[-1])
    return suite.finish(results, started, output)


if __name__ == "__main__":
    sys.exit(main())
