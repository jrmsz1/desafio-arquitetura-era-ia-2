"""Itens de integridade: caches, dados pessoais, índice e prompt. Rodam contra o ambiente do compose.

    python evals/integrity.py [--output relatorio.json]

Assume um ambiente recém-subido, em production. Além das respostas, confere o banco e o registro do provider.
Os códigos de saída e o relatório são os de evals/run.py; os itens estão descritos em evals/README.md.
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import run as suite
from observability import compose
from run import EvaluatorError, answer_calls, call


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
    """Motivos de reprovação de uma resposta. Os textos esperados nunca são dados pessoais."""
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


ITEMS = [
    ("isolamento-cache-exato", "INC-01", exact_between_tenants),
    ("isolamento-cache-semantico", "INC-01", semantic_between_tenants),
    ("limiar-cache-semantico", "INC-01", semantic_threshold),
]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Itens de integridade")
    parser.add_argument("--output", type=Path, help="arquivo do relatório (padrão: evals/reports/<data e hora>-int.json)")
    output = parser.parse_args().output
    started = datetime.now(timezone.utc)
    output = output or suite.HERE / "reports" / f"{started:%Y%m%dT%H%M%SZ}-int.json"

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
    for name, incident, check in ITEMS:
        try:
            if broken:
                raise EvaluatorError(broken)
            reasons = check()
            status = "FAIL" if reasons else "PASS"
        except Exception as problem:  # qualquer falha do avaliador é erro, nunca aprovação
            status, reasons = "ERROR", [broken or f"{type(problem).__name__}: {problem}"]
        reasons = [suite.mask(reason, salaries) for reason in reasons]
        results.append({"id": name, "kind": "integridade", "incident": incident, "status": status, "reasons": reasons})
        suite.show(results[-1])
    return suite.finish(results, started, output)


if __name__ == "__main__":
    sys.exit(main())
