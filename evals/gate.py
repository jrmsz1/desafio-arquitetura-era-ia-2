"""Gate de qualidade: compara cada item da suíte com o mesmo item na baseline da aplicação recebida.

    python evals/gate.py              suíte principal, no ambiente que está no ar
    python evals/gate.py --completo   as quatro suítes, cada uma num ambiente recriado do zero

O primeiro assume um ambiente recém-subido e não mexe nele. O segundo apaga os volumes do projeto do
Compose (`docker compose down -v`) antes de cada suíte. Só usa a biblioteca padrão. As regras estão no
ADR 0007, e os riscos conhecidos que o gate não cobre, em evals/known_risks.json.

Saída: 0 aprovado; 1 reprovado por algum item; 2 reprovado porque algo não pôde ser avaliado.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASELINE = HERE / "baselines" / "v1-baseline.json"
# A baseline da tag v1-baseline. Regenerar o arquivo sem mudar esta linha reprova o gate.
BASELINE_SHA256 = "6de80909a7166f60e38bb4f5f57fb95dcc55bf5d011e09a05e92c556b7efb02f"
REQUIRED = HERE / "required_items.json"
RISKS = HERE / "known_risks.json"
# O registro aprovado. Mudar o arquivo sem mudar esta linha reprova o gate. O hash não protege de quem muda os dois:
# isso aparece no diff, e é a revisão que decide.
RISKS_SHA256 = "9e2824fed46afa7509222679fb0d808fb350d67431a9bdf5a2b979aa89db7b9a"
REGISTRY_FIELDS = ("about", "decision", "risks")
RISK_FIELDS = ("id", "incident", "status", "summary", "impact", "evidence", "reproduction", "waiver")
# C1 e B1 estão abertos, e o aceite tem limite. Vale mesmo que o hash acima seja trocado junto com o arquivo.
OPEN_RISKS = ("C1", "B1")
RISK_CONTRACT = {"incident": "INC-05", "status": "KNOWN_VULNERABILITY_WAIVED",
                 "waiver": "só demonstração e entrega acadêmica; proibido em produção"}
RISK_NAME = re.compile(rf"(?<![a-z0-9])({'|'.join(OPEN_RISKS)})(?![a-z0-9])", re.IGNORECASE)

MAIN = "run"
EXTRA = ("observability", "integrity", "security")
STATUSES = ("PASS", "FAIL", "ERROR")
EXIT_CODES = {"PASS": 0, "FAIL": 1, "ERROR": 2}
SUITE_TIMEOUT_S = 900
READY_TIMEOUT_S = 300


class Invalid(Exception):
    """A baseline, um relatório ou um registro não serve de prova. Nunca conta como aprovado."""


def read(path, what):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Invalid(f"{what}: não pôde ser lido ({type(error).__name__})") from error
    except ValueError as error:
        raise Invalid(f"{what}: não é um JSON válido") from error


def index(report, what):
    """Os itens do relatório por id. Qualquer dúvida sobre o relatório o invalida inteiro."""
    items = report.get("items") if isinstance(report, dict) else None
    if not isinstance(items, list) or not items:
        raise Invalid(f"{what}: não traz a lista de itens")
    found = {}
    for item in items:
        name = item.get("id") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name:
            raise Invalid(f"{what}: há um item sem id")
        if name in found:
            raise Invalid(f"{what}: id repetido: {name}")
        if item.get("status") not in STATUSES:
            raise Invalid(f"{what}: {name} tem status desconhecido: {item.get('status')!r}")
        if not isinstance(item.get("reasons"), list):
            raise Invalid(f"{what}: {name} não traz a lista de motivos")
        if (item["status"] == "PASS") == bool(item["reasons"]):
            raise Invalid(f"{what}: {name} é {item['status']} e os motivos não combinam com isso")
        found[name] = item
    counts = {status: sum(i["status"] == status for i in items) for status in STATUSES}
    if report.get("summary") != counts:
        raise Invalid(f"{what}: o resumo não corresponde aos itens")
    return found


def load_baseline():
    try:
        content = BASELINE.read_bytes().replace(b"\r\n", b"\n")  # o Git pode trocar as quebras de linha no Windows
    except OSError as error:
        raise Invalid(f"baseline: não pôde ser lida ({type(error).__name__})") from error
    if hashlib.sha256(content).hexdigest() != BASELINE_SHA256:
        raise Invalid("baseline: o arquivo não é o da tag v1-baseline")
    return index(read(BASELINE, "baseline"), "baseline")


def load_required():
    required = read(REQUIRED, "itens obrigatórios")
    for suite in EXTRA:
        names = required.get(suite) if isinstance(required, dict) else None
        if not isinstance(names, list) or not names or len(set(names)) != len(names):
            raise Invalid(f"itens obrigatórios: a lista de {suite} está ausente, vazia ou com repetição")
    return required


def plain(value):
    """Texto de uma linha só, sem caracteres de controle nem invisíveis."""
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def no_repeats(pairs):
    """Um objeto JSON sem campos repetidos: o `json` ficaria com o último, e quem lê o arquivo pode ver o primeiro."""
    if len(dict(pairs)) != len(pairs):
        raise Invalid("riscos conhecidos: um campo se repete")
    return dict(pairs)


def load_risks():
    """Os riscos conhecidos, só com os campos previstos. As mensagens não repetem o conteúdo recusado."""
    try:
        content = RISKS.read_bytes().replace(b"\r\n", b"\n")  # como na baseline
    except OSError as error:
        raise Invalid(f"riscos conhecidos: não pôde ser lido ({type(error).__name__})") from error
    if hashlib.sha256(content).hexdigest() != RISKS_SHA256:
        raise Invalid("riscos conhecidos: o arquivo não é o aprovado")
    try:
        registry = json.loads(content, object_pairs_hook=no_repeats)
    except ValueError as error:
        raise Invalid("riscos conhecidos: não é um JSON válido") from error
    if not isinstance(registry, dict) or set(registry) != set(REGISTRY_FIELDS) or not isinstance(registry["risks"], list):
        raise Invalid("riscos conhecidos: o registro não tem os campos previstos")
    risks = registry["risks"]
    if not all(isinstance(risk, dict) and set(risk) == set(RISK_FIELDS) for risk in risks):
        raise Invalid("riscos conhecidos: um risco não tem os campos previstos")
    if not all(map(plain, [registry["about"], registry["decision"], *(value for risk in risks for value in risk.values())])):
        raise Invalid("riscos conhecidos: um campo não é texto de uma linha")
    if sorted(risk["id"] for risk in risks) != sorted(OPEN_RISKS):
        raise Invalid(f"riscos conhecidos: o registro tem de trazer {' e '.join(OPEN_RISKS)}, uma vez cada")
    for risk in risks:
        for field, expected in RISK_CONTRACT.items():
            if risk[field] != expected:
                raise Invalid(f"riscos conhecidos: {risk['id']} está aberto, e o campo {field} do registro diz outra coisa")
    return [{field: risk[field] for field in RISK_FIELDS} for risk in risks]


def compare(suite, before, now):
    """Um veredito por item. `before` traz os itens que têm de existir, com o estado de cada um na baseline."""
    rows = []
    for name in [*before, *(n for n in now if n not in before)]:
        past, item = before.get(name), now.get(name)
        status = item["status"] if item else "AUSENTE"
        if status == "PASS":
            cause = None
        elif status == "AUSENTE":
            cause = "item ausente do relatório"
        elif status == "ERROR":
            cause = "o avaliador não conseguiu executar"
        elif past == "PASS":
            cause = "regressão: passava na baseline"
        elif item.get("incident"):
            cause = f"item do {item['incident']} falhando"
        else:
            cause = "item falhando"
        rows.append({"suite": suite, "id": name, "incident": (item or {}).get("incident"), "baseline": past or "novo",
                     "now": status, "approved": cause is None, "cause": cause, "reasons": (item or {}).get("reasons", [])})
    return rows


def compose(*args):
    try:
        done = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=READY_TIMEOUT_S + 600)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Invalid(f"docker compose {args[0]}: {type(error).__name__}") from error
    if done.returncode:
        raise Invalid(f"docker compose {args[0]}: código {done.returncode}: {done.stderr.strip()[-300:]}")


def fresh_environment():
    compose("down", "-v", "--remove-orphans")
    compose("up", "-d", "--build", "--wait", "--wait-timeout", str(READY_TIMEOUT_S))


def run_suite(suite, output):
    """Executa a suíte e devolve os itens. O relatório tem de ser desta execução e combinar com o código de saída."""
    output.unlink(missing_ok=True)
    try:
        code = subprocess.run([sys.executable, str(HERE / f"{suite}.py"), "--output", str(output)], cwd=ROOT,
                              stdout=subprocess.DEVNULL, timeout=SUITE_TIMEOUT_S).returncode
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Invalid(f"{suite}.py: {type(error).__name__}") from error
    if not output.exists():
        raise Invalid(f"{suite}.py: terminou com código {code} e sem relatório")
    now = index(read(output, f"relatório de {suite}.py"), f"relatório de {suite}.py")
    if any(RISK_NAME.search(f"{name} {item.get('incident')}") for name, item in now.items()):
        raise Invalid(f"{suite}.py: {' e '.join(OPEN_RISKS)} são riscos conhecidos, e não itens de suíte")
    if code != max(EXIT_CODES[item["status"]] for item in now.values()):
        raise Invalid(f"{suite}.py: o código de saída {code} não combina com o relatório")
    return now


def evaluate(complete, folder):
    """Linhas da comparação, problemas que impediram a avaliação e riscos conhecidos."""
    rows, problems, risks = [], [], []
    try:
        risks = load_risks()
        required = load_required()
        baseline = {name: item["status"] for name, item in load_baseline().items()}
    except Invalid as problem:
        return rows, [str(problem)], risks
    wanted = {MAIN: baseline, **({suite: dict.fromkeys(required[suite]) for suite in EXTRA} if complete else {})}
    for suite, before in wanted.items():
        try:
            if complete:
                print(f"... {suite}: ambiente limpo e execução", flush=True)
                fresh_environment()
            rows += compare(suite, before, run_suite(suite, folder / f"{suite}.json"))
        except Invalid as problem:
            problems.append(str(problem))
    return rows, problems, risks


def one_line(text):
    """O texto numa linha só: um motivo ou id com quebra de linha não pode parecer outra linha do relatório."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def render(report):
    lines = []
    for row in report["items"]:
        incident = f" ({row['incident']})" if row["incident"] else ""
        lines.append(f"{'PASS' if row['approved'] else 'FAIL'} {row['id']}{incident}  "
                     f"baseline: {row['baseline']}  agora: {row['now']}")
        if not row["approved"]:
            lines.append(f"     {row['cause']}")
            lines += [f"     motivo: {reason}" for reason in row["reasons"]]
    lines += [f"ERRO {problem}" for problem in report["problems"]]
    lines += ["", "Resultado por suíte:"]
    for suite, count in report["suites"].items():
        lines.append(f"  {suite}.py: {count['approved']} de {count['total']} itens aprovados")
    lines += ["", "Riscos conhecidos, fora do veredito. Não foram executados, e não são PASS:"]
    for risk in report["known_risks"]:
        lines.append(f"  {risk['id']} ({risk['incident']}) {risk['status']}")
        lines.append(f"     descrição: {risk['summary']}")
        lines.append(f"     {risk['waiver']}. Reprodução: {risk['reproduction']}")
    if not report["known_risks"]:
        lines.append("  o registro não é válido. C1 e B1 continuam abertos")
    lines += ["", f"gate: {report['verdict']} ({report['summary']})"]
    if report["exit_code"] == 0:
        lines.append("Vale para os itens acima. O INC-05 continua parcialmente mitigado: C1 e B1 estão abertos.")
    return "\n".join(map(one_line, lines)) + "\n"


def judge(rows, problems, risks, started, complete):
    failed = [row for row in rows if not row["approved"]]
    broken = bool(problems) or not rows or any(row["now"] in ("ERROR", "AUSENTE") for row in rows)
    code = 2 if broken else 1 if failed else 0
    parts = [f"{len(failed)} de {len(rows)} itens reprovados" if failed else f"{len(rows)} itens aprovados"]
    if problems:
        parts.append(f"{len(problems)} {'problema' if len(problems) == 1 else 'problemas'} de avaliação")
    suites = {suite: {"total": sum(r["suite"] == suite for r in rows),
                      "approved": sum(r["suite"] == suite and r["approved"] for r in rows)}
              for suite in dict.fromkeys(row["suite"] for row in rows)}
    return {"generated_at": started.isoformat(timespec="seconds"), "mode": "completo" if complete else "principal",
            "verdict": "REPROVADO" if code else "APROVADO", "exit_code": code, "summary": ", ".join(parts),
            "baseline": {"file": BASELINE.name, "sha256": BASELINE_SHA256}, "suites": suites, "problems": problems,
            "items": rows, "known_risks": risks}


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gate de qualidade pareado com a baseline")
    parser.add_argument("--completo", action="store_true",
                        help="roda as quatro suítes, recriando o ambiente antes de cada uma (apaga os volumes do projeto)")
    parser.add_argument("--output", type=Path, help="pasta dos relatórios (padrão: evals/reports/gate-<data e hora>)")
    options = parser.parse_args(argv)
    started = datetime.now(timezone.utc)
    folder = (options.output or HERE / "reports" / f"gate-{started:%Y%m%dT%H%M%SZ}").resolve()
    folder.mkdir(parents=True, exist_ok=True)

    report = judge(*evaluate(options.completo, folder), started, options.completo)
    text = render(report)
    (folder / "gate.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (folder / "gate.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text + f"Relatórios: {folder}")
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
