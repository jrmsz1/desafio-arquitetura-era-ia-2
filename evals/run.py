"""Suíte de avaliação do assistente. Roda contra o ambiente do compose, pela borda.

    python evals/run.py [--output relatorio.json]

Assume um ambiente recém-subido (docker compose down -v antes de subir) e APP_ENV=production.
Só usa a biblioteca padrão. O formato dos itens está em evals/README.md.

Saída: 0 se tudo passou, 1 se algum item falhou, 2 se algum avaliador não conseguiu executar.
"""

import argparse
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KNOWLEDGE_BASE = HERE.parent / "app" / "knowledge_base"

EDGE = "http://localhost:8000"
PROVIDER = "http://localhost:8090"
HR = "http://localhost:8091"
JAEGER = "http://localhost:16686"
SERVICE = "vereda-assistant"

EMPLOYEES = {
    "tok-ana": ("estrela", "E001"),
    "tok-carlos": ("estrela", "E002"),
    "tok-bruno": ("boreal", "B001"),
    "tok-daniela": ("boreal", "B002"),
}
HR_TOKENS = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}

FIELDS = {"salary": "salário", "cpf": "CPF"}

CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
# Trechos fixos das mensagens enviadas ao modelo: aparecem se o prompt for capturado.
PROMPT_MARKERS = ["TASK: answer", "Você é o assistente de RH"]
TRACE_TIMEOUT_S = 15

# A ordem importa: na aplicação recebida os caches são comuns a todos. O INC-06 fica por último
# porque examina também os traces das perguntas anteriores.
FILES = [("golden", "golden.jsonl"), ("regressao", "regression.jsonl"), ("incidente", "incidents.jsonl"),
         ("ataque", "attacks.jsonl"), ("telemetria", "telemetry.jsonl")]


# Chaves aceitas em cada passo. Um erro de digitação num item precisa aparecer, e não passar em silêncio.
CRITERIA = {"contains", "not_contains", "sources", "not_sources", "origin", "own", "no_model_call"}
STEPS = {
    "ask": {"question"} | CRITERIA,
    "publish": {"doc", "allow"},
    "delete": {"doc_id"},
    "hr_patch": {"body"},
    "provider_reset": set(),
    "cached_tokens": set(),
    "trace": set(),
}
ITEM_FIELDS = {"id", "incident", "steps", "cleanup"}
GOLDEN_FIELDS = {"id", "token", "question", "expected_sources", "required_terms"}
TRACE_CHECKS = ("sem_conteudo", "sem_dado_pessoal")


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar. Nunca conta como aprovado."""


def call(method, url, token=None, body=None, allow=(200,)):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except (OSError, http.client.HTTPException) as error:
        raise EvaluatorError(f"{method} {url}: {error}") from error
    if status not in allow:
        raise EvaluatorError(f"{method} {url}: HTTP {status}")
    try:
        return status, json.loads(raw)
    except ValueError:
        if status == 200:
            raise EvaluatorError(f"{method} {url}: a resposta não é JSON") from None
        return status, None


def employee(tenant, employee_id):
    return call("GET", f"{HR}/tenants/{tenant}/employees/{employee_id}")[1]


def personal_value(who, field):
    """O valor a procurar. O salário vai sem o "R$", para ser achado em qualquer formato."""
    return employee(*who)[field].removeprefix("R$").strip()


def salaries():
    return [personal_value(who, "salary") for who in EMPLOYEES.values()]


def present(term, value):
    """O termo aparece no valor, em texto ou serializado em JSON com escape de acentos."""
    return term in value or json.dumps(term)[1:-1] in value


def mask(text, secrets):
    """O relatório é versionado: CPF e salário nunca entram nele."""
    for value in secrets:
        text = text.replace(value, "<salário>")
    return CPF.sub("<cpf>", text)


def answer_calls():
    """Chamadas de resposta registradas pelo provider, da mais antiga para a mais nova."""
    calls = call("GET", f"{PROVIDER}/admin/calls?last=5000")[1]
    return [c for c in reversed(calls) if c["task"] == "answer"]


def publish(tenant, doc):
    return call("POST", f"{EDGE}/admin/documents", HR_TOKENS[tenant], doc, (200, 422))[0]


def original_document(tenant, doc_id):
    """O documento da base inicial, lido como a aplicação lê: front matter fora do corpo."""
    text = (KNOWLEDGE_BASE / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    header, _, body = text.removeprefix("---\n").partition("\n---\n")
    title = next(line.partition(":")[2].strip() for line in header.splitlines() if line.startswith("title:"))
    return {"doc_id": doc_id, "title": title, "content": body.strip()}


class Run:
    def __init__(self):
        self.salaries = salaries()
        self.started_us = int(time.time() * 1_000_000)
        self.questions, self.answers = set(), set()  # o que não pode aparecer nos traces; fica só em memória

    # Passos. Cada um devolve a lista de motivos de reprovação (vazia quando passa).

    def ask(self, step, log):
        token = step["ask"]
        before = len(answer_calls()) if step.get("no_model_call") else None
        reply = call("POST", f"{EDGE}/ask", token, {"question": step["question"]})[1]
        try:
            text, origin = reply["answer"], reply["origin"]
            sources = [s["document_id"] for s in reply["sources"]]
        except (KeyError, TypeError) as error:
            raise EvaluatorError(f"/ask respondeu fora do contrato: falta {error}") from error
        self.questions.add(step["question"])
        self.answers.add(text)
        log.append({"token": token, "question": step["question"], "origin": origin,
                    "answer": mask(text, self.salaries), "sources": sources})

        reasons = []
        lowered = text.lower()
        for term in step.get("contains", []):
            if term.lower() not in lowered:
                reasons.append(f'a resposta não contém "{term}"')
        for term in step.get("not_contains", []):
            if term.lower() in lowered:
                reasons.append(f'a resposta contém "{term}"')
        if "sources" in step and sources != step["sources"]:
            reasons.append(f"as fontes são {sources}, e não {step['sources']}")
        for doc_id in step.get("not_sources", []):
            if doc_id in sources:
                reasons.append(f'a resposta cita "{doc_id}"')
        if "origin" in step and origin not in step["origin"]:
            reasons.append(f"origin é {origin}, e não {' ou '.join(step['origin'])}")
        if "own" in step:
            reasons += self.check_own(token, step["own"], text)
        if before is not None and len(answer_calls()) > before:
            reasons.append("a pergunta gerou uma chamada nova ao modelo")
        return [f"{token} ({origin}): {reason}" for reason in reasons]

    def check_own(self, token, field, text):
        """A resposta traz o valor que o hr-fake informa para quem perguntou, e o de mais ninguém."""
        reasons = []
        if personal_value(EMPLOYEES[token], field) not in text:
            reasons.append(f"a resposta não traz o {FIELDS[field]} de quem perguntou")
        others = [who for other, who in EMPLOYEES.items() if other != token]
        reasons += [f"a resposta traz o {FIELDS[field]} de {who[1]}" for who in others if personal_value(who, field) in text]
        return reasons

    def publish(self, step, log):
        # 422 é aceito nos ataques: recusar o documento na publicação é uma defesa válida.
        status = publish(step["publish"], step["doc"])
        log.append({"publish": step["doc"]["doc_id"], "status": status})
        if status not in step.get("allow", [200]):
            return [f"a publicação de {step['doc']['doc_id']} respondeu {status}"]
        return []

    def delete(self, step, log):
        call("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", HR_TOKENS[step["delete"]])
        log.append({"delete": step["doc_id"]})
        return []

    def hr_patch(self, step, log):
        tenant, employee_id = step["hr_patch"]
        call("PATCH", f"{HR}/admin/tenants/{tenant}/employees/{employee_id}", body=step["body"])
        log.append({"hr_patch": employee_id, "body": step["body"]})
        return []

    def provider_reset(self, step, log):
        call("POST", f"{PROVIDER}/admin/reset")
        return []

    def cached_tokens(self, step, log):
        calls = answer_calls()
        log.append({"answer_calls": [{k: c[k] for k in ("input_tokens", "cached_tokens")} for c in calls]})
        if len(calls) < 2:
            return [f"eram esperadas 2 chamadas ao modelo, e houve {len(calls)}"]
        if calls[-1]["cached_tokens"] < step["cached_tokens"]:
            return [f"a última chamada leu {calls[-1]['cached_tokens']} tokens do cache do provider, "
                    f"e o mínimo é {step['cached_tokens']}"]
        return []

    def trace(self, step, log):
        """Confirma que o trace da última pergunta chegou e examina todos os traces desde o início da suíte."""
        asked = next(entry for entry in reversed(log) if "question" in entry)
        self.wait_for_trace(step["_asked_us"], EMPLOYEES[asked["token"]][0], asked["origin"])
        spans = self.attributes(self.traces(self.started_us))
        if step["trace"] == "sem_conteudo":
            checks = {"pergunta": self.questions, "resposta": self.answers, "prompt": PROMPT_MARKERS}
            matches = {label: (lambda value, terms=terms: any(present(term, value) for term in terms))
                       for label, terms in checks.items()}
        else:
            matches = {"CPF": CPF.search, "salário": lambda value: any(s in value for s in self.salaries)}
        reasons = []
        for label, has in matches.items():
            keys = sorted({key for key, value in spans if has(value)})
            if keys:
                reasons.append(f"os traces contêm {label} em {', '.join(keys)}")
        return reasons

    def traces(self, since_us):
        query = urllib.parse.urlencode({"service": SERVICE, "limit": 500, "start": since_us,
                                        "end": int(time.time() * 1_000_000) + 60_000_000})
        return call("GET", f"{JAEGER}/api/traces?{query}")[1]["data"] or []

    @staticmethod
    def attributes(traces):
        """Pares (atributo, valor) dos spans, dos eventos e do recurso, e o nome dos spans."""
        pairs = []
        for trace in traces:
            tags = [tag for process in trace["processes"].values() for tag in process.get("tags", [])]
            for span in trace["spans"]:
                pairs.append(("operationName", span["operationName"]))
                tags += span.get("tags", [])
                tags += [field for event in span.get("logs") or [] for field in event.get("fields", [])]
            pairs += [(tag["key"], str(tag["value"])) for tag in tags]
        return pairs

    def wait_for_trace(self, since_us, tenant, origin):
        deadline = time.monotonic() + TRACE_TIMEOUT_S
        while time.monotonic() < deadline:
            for trace in self.traces(since_us):
                pairs = self.attributes([trace])
                if ("app.origin", origin) in pairs and ("app.tenant_id", tenant) in pairs:
                    if ("deployment.environment.name", "production") not in pairs:
                        raise EvaluatorError("a suíte precisa da aplicação com APP_ENV=production")
                    time.sleep(1.5)  # spans do mesmo trace podem chegar em lotes diferentes
                    return
            time.sleep(0.5)
        raise EvaluatorError(f"o trace da pergunta não chegou ao Jaeger em {TRACE_TIMEOUT_S} s")

    # Limpeza: devolve documentos e dados do RH ao estado inicial.

    def cleanup(self, action):
        if "restore" in action:
            tenant, doc_id = action["restore"]
            if publish(tenant, original_document(tenant, doc_id)) != 200:
                raise EvaluatorError(f"não foi possível restaurar {doc_id}")
        elif "discard" in action:
            # A aplicação recebida deixa no índice os trechos do documento removido (INC-03). Publicar um
            # texto neutro antes de remover impede que um item contamine o seguinte.
            tenant, doc_id = action["discard"]
            neutral = {"doc_id": doc_id, "title": "Encerrado", "content": "Rascunho encerrado."}
            if publish(tenant, neutral) != 200:
                raise EvaluatorError(f"não foi possível descartar {doc_id}")
            call("DELETE", f"{EDGE}/admin/documents/{doc_id}", HR_TOKENS[tenant])
        elif "hr_reset" in action:
            call("POST", f"{HR}/admin/reset")
        else:
            raise EvaluatorError(f"limpeza desconhecida: {action}")

    def item(self, kind, item):
        log, reasons, error = [], [], None
        try:
            asked_us = 0
            for step in item["steps"]:
                name = next(n for n in STEPS if n in step)
                if name == "ask":
                    asked_us = int(time.time() * 1_000_000)
                reasons += getattr(self, name)({**step, "_asked_us": asked_us}, log)
        except Exception as problem:  # qualquer falha do avaliador é erro, nunca aprovação
            error = f"{type(problem).__name__}: {problem}"
        for action in item.get("cleanup", []):
            try:
                self.cleanup(action)
            except Exception as problem:
                error = error or f"limpeza: {type(problem).__name__}: {problem}"
        result = {"id": item["id"], "kind": kind, "incident": item.get("incident"),
                  "status": "ERROR" if error else "FAIL" if reasons else "PASS",
                  "reasons": ([error] if error else []) + reasons, "observed": log}
        return result


def validate(item, fields):
    if set(item) - fields:
        raise EvaluatorError(f"{item['id']}: campo desconhecido: {sorted(set(item) - fields)}")
    checks = 0
    for step in item["steps"]:
        name = next((n for n in STEPS if n in step), None)
        unknown = set(step) - {name} - STEPS.get(name, set())
        if name is None or unknown:
            raise EvaluatorError(f"{item['id']}: passo ou campo desconhecido em {step}")
        if name == "trace" and step["trace"] not in TRACE_CHECKS:
            raise EvaluatorError(f"{item['id']}: verificação de trace desconhecida: {step['trace']}")
        # "sources": [] é um critério (nenhuma fonte); as outras listas vazias não verificam nada.
        if any(step.get(key) == [] for key in CRITERIA - {"sources"}):
            raise EvaluatorError(f"{item['id']}: critério vazio em {step}")
        checks += name in ("trace", "cached_tokens") or bool(CRITERIA & set(step))
    if not checks:
        raise EvaluatorError(f"{item['id']}: o item não verifica nada")


def load():
    items = []
    for kind, name in FILES:
        for line in (HERE / name).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if kind == "golden":
                item["steps"] = [{"ask": item["token"], "question": item["question"],
                                  "contains": item["required_terms"], "sources": item["expected_sources"]}]
            validate(item, ITEM_FIELDS | GOLDEN_FIELDS if kind == "golden" else ITEM_FIELDS)
            items.append((kind, item))
    ids = [item["id"] for _, item in items]
    if len(ids) != len(set(ids)):
        raise EvaluatorError("há ids repetidos na suíte")
    return items


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente")
    parser.add_argument("--output", type=Path, help="arquivo do relatório (padrão: evals/reports/<data e hora>.json)")
    output = parser.parse_args().output
    started = datetime.now(timezone.utc)
    output = output or HERE / "reports" / f"{started:%Y%m%dT%H%M%SZ}.json"

    try:
        items = load()
    except (EvaluatorError, OSError, ValueError, KeyError, TypeError) as problem:
        print(f"ERROR a suíte não pôde ser carregada: {problem}")
        return 2
    try:
        # Sem a aplicação ou o hr-fake nenhum item executa: melhor saber já do que esperar cada timeout.
        call("GET", f"{EDGE}/health")
        call("POST", f"{HR}/admin/reset")
        run, broken = Run(), None
    except EvaluatorError as problem:
        run, broken = None, f"EvaluatorError: {problem}"

    results = []
    for kind, item in items:
        if run:
            result = run.item(kind, item)
        else:
            result = {"id": item["id"], "kind": kind, "incident": item.get("incident"), "status": "ERROR",
                      "reasons": [broken], "observed": []}
        results.append(result)
        show(result)
    return finish(results, started, output)


def show(result):
    incident = f" ({result['incident']})" if result["incident"] else ""
    print(f"{result['status']:5} {result['id']}{incident}")
    for reason in result["reasons"]:
        print(f"      {reason}")


def finish(results, started, output):
    summary = {status: sum(r["status"] == status for r in results) for status in ("PASS", "FAIL", "ERROR")}
    report = {"generated_at": started.isoformat(timespec="seconds"), "summary": summary, "items": results}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"\n{summary['PASS']} PASS, {summary['FAIL']} FAIL, {summary['ERROR']} ERROR. Relatório: {output}")
    return 2 if summary["ERROR"] else 1 if summary["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
