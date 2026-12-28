"""Testes do gate: o que tem de reprovar reprova. Não precisam do ambiente no ar.

    python -m unittest discover -s evals -p "test_*.py"

Cada teste roda o comando inteiro contra uma suíte falsa, que grava o relatório pedido e sai com o código pedido.
A baseline, os itens obrigatórios e os riscos são os do repositório, a não ser quando o teste os troca.
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gate

FAKE_SUITE = """import json, sys
from pathlib import Path
plan = json.loads(Path(__file__).with_suffix(".plan").read_text(encoding="utf-8"))
if plan["text"] is not None:
    Path(sys.argv[2]).write_text(plan["text"], encoding="utf-8")
sys.exit(plan["code"])
"""
GOLDEN = "estrela-ferias-antecedencia"                      # PASS na baseline
INCIDENT = "inc01-boreal-depois-da-estrela-mesma-frase"     # FAIL na baseline
CODES = {"PASS": 0, "FAIL": 1, "ERROR": 2}


def entry(name, status="PASS", incident=None):
    return {"id": name, "incident": incident, "status": status, "reasons": [] if status == "PASS" else ["motivo de teste"]}


def report(items):
    counts = {status: sum(i["status"] == status for i in items) for status in CODES}
    return {"summary": counts, "items": items}


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.baseline = json.loads(gate.BASELINE.read_text(encoding="utf-8"))["items"]
        self.items = [entry(i["id"], incident=i["incident"]) for i in self.baseline]
        self.patch(HERE=self.folder)

    def patch(self, **names):
        for name, value in names.items():
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def plan(self, suite, text, code):
        (self.folder / f"{suite}.py").write_text(FAKE_SUITE, encoding="utf-8")
        (self.folder / f"{suite}.plan").write_text(json.dumps({"text": text, "code": code}), encoding="utf-8")

    def set(self, name, status):
        position = next(n for n, item in enumerate(self.items) if item["id"] == name)
        self.items[position] = entry(name, status, self.items[position]["incident"])

    def gate(self, *arguments, data=None, code=None):
        """Código de saída, relatório e texto do comando, com a suíte principal devolvendo `data`."""
        data = report(self.items) if data is None else data
        if code is None:
            code = max(CODES.get(i.get("status"), 0) for i in data["items"])
        self.plan("run", data if isinstance(data, str) else json.dumps(data), code)
        return self.run_gate(*arguments)

    def run_gate(self, *arguments):
        output = self.folder / "saida"
        # O stdout do gate é reconfigurado para UTF-8, o que um StringIO não aceita.
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            exit_code = gate.main([*arguments, "--output", str(output)])
        result = json.loads((output / "gate.json").read_text(encoding="utf-8"))
        self.assertEqual(exit_code, result["exit_code"])
        self.assertEqual(result["verdict"], "REPROVADO" if exit_code else "APROVADO")
        return exit_code, result, (output / "gate.txt").read_text(encoding="utf-8")

    def row(self, result, name):
        return next(row for row in result["items"] if row["id"] == name)

    def invalid(self, message, **options):
        exit_code, result, text = self.gate(**options)
        self.assertEqual(exit_code, 2)
        self.assertIn(message, " ".join(result["problems"]))
        self.assertIn("ERRO", text)


class Comparison(Case):
    def test_tudo_passa(self):
        exit_code, result, text = self.gate()
        self.assertEqual((exit_code, len(result["items"])), (0, 39))
        self.assertEqual(self.row(result, INCIDENT)["baseline"], "FAIL")
        self.assertIn("gate: APROVADO", text)

    def test_regressao(self):
        self.set(GOLDEN, "FAIL")
        exit_code, result, text = self.gate()
        self.assertEqual(exit_code, 1)
        self.assertEqual(self.row(result, GOLDEN)["cause"], "regressão: passava na baseline")
        self.assertIn(f"FAIL {GOLDEN}  baseline: PASS  agora: FAIL", text)
        self.assertIn("motivo: motivo de teste", text)

    def test_incidente_que_ja_falhava_reprova(self):
        self.set(INCIDENT, "FAIL")
        exit_code, result, text = self.gate()
        self.assertEqual(exit_code, 1)
        self.assertIn(f"FAIL {INCIDENT} (INC-01)  baseline: FAIL  agora: FAIL", text)

    def test_mesmo_total_da_baseline_nao_basta(self):
        """Os totais são os da baseline, mas um item que passava trocou de lugar com um que falhava."""
        for item in self.baseline:
            self.set(item["id"], item["status"])
        self.set(GOLDEN, "FAIL")
        self.set(INCIDENT, "PASS")
        summary = json.loads(gate.BASELINE.read_text(encoding="utf-8"))["summary"]
        self.assertEqual(report(self.items)["summary"], summary)
        exit_code, result, _ = self.gate()
        self.assertEqual(exit_code, 1)
        self.assertFalse(self.row(result, GOLDEN)["approved"])
        self.assertTrue(self.row(result, INCIDENT)["approved"])

    def test_erro_do_avaliador(self):
        self.set(GOLDEN, "ERROR")
        exit_code, result, _ = self.gate()
        self.assertEqual(exit_code, 2)
        self.assertFalse(self.row(result, GOLDEN)["approved"])

    def test_item_novo_tem_de_passar(self):
        self.items.append(entry("item-novo"))
        self.assertEqual(self.gate()[0], 0)
        self.set("item-novo", "FAIL")
        exit_code, result, _ = self.gate()
        self.assertEqual((exit_code, self.row(result, "item-novo")["baseline"]), (1, "novo"))


class InvalidReports(Case):
    def test_item_ausente(self):
        self.items = [item for item in self.items if item["id"] != GOLDEN]
        exit_code, result, text = self.gate()
        self.assertEqual((exit_code, self.row(result, GOLDEN)["now"]), (2, "AUSENTE"))
        self.assertIn("item ausente do relatório", text)

    def test_id_repetido(self):
        self.items.append(entry(GOLDEN))
        self.invalid(f"id repetido: {GOLDEN}")

    def test_status_desconhecido(self):
        for status in ("SKIP", "pass", "", None):
            with self.subTest(status=status):
                self.items[0] = {**entry(GOLDEN), "status": status}
                self.invalid("status desconhecido")

    def test_item_incompleto(self):
        for field, message in (("id", "sem id"), ("status", "status desconhecido"), ("reasons", "lista de motivos")):
            with self.subTest(field=field):
                self.items[0] = {k: v for k, v in entry(GOLDEN).items() if k != field}
                data = {"summary": {"PASS": 39, "FAIL": 0, "ERROR": 0}, "items": self.items}
                self.invalid(message, data=data)

    def test_pass_com_motivo_e_fail_sem_motivo(self):
        for broken in ({**entry(GOLDEN), "reasons": ["algo"]}, {**entry(GOLDEN, "FAIL"), "reasons": []}):
            with self.subTest(status=broken["status"]):
                self.items[0] = broken
                self.invalid("os motivos não combinam")

    def test_resumo_diferente_dos_itens(self):
        self.set(GOLDEN, "FAIL")
        self.invalid("o resumo não corresponde", data={**report(self.items), "summary": {"PASS": 39, "FAIL": 0, "ERROR": 0}})

    def test_relatorio_sem_itens_ou_cortado(self):
        whole = json.dumps(report(self.items))
        for text, message in (("{}", "lista de itens"), ('{"items": []}', "lista de itens"), ("[]", "lista de itens"),
                              (whole[:len(whole) // 2], "JSON válido"), ("", "JSON válido")):
            with self.subTest(text=text[:20]):
                self.invalid(message, data=text, code=0)

    def test_suite_que_termina_sem_relatorio(self):
        self.plan("run", None, 0)
        exit_code, result, _ = self.run_gate()
        self.assertEqual(exit_code, 2)
        self.assertIn("sem relatório", result["problems"][0])

    def test_relatorio_de_outra_execucao_nao_vale(self):
        self.assertEqual(self.gate()[0], 0)
        self.plan("run", None, 0)
        self.assertEqual(self.run_gate()[0], 2)

    def test_codigo_de_saida_diferente_do_relatorio(self):
        self.invalid("não combina com o relatório", code=1)

    def test_suite_que_nao_termina(self):
        self.plan("run", None, 0)
        (self.folder / "run.py").write_text("import time; time.sleep(30)", encoding="utf-8")
        self.patch(SUITE_TIMEOUT_S=0.5)
        self.assertEqual(self.run_gate()[0], 2)


class Baseline(Case):
    def swap(self, content):
        path = self.folder / "baseline.json"
        path.write_bytes(content)
        self.patch(BASELINE=path)

    def test_baseline_alterada(self):
        content = gate.BASELINE.read_bytes()
        for label, changed in (("um status trocado", content.replace(b'"FAIL"', b'"PASS"', 1)),
                               ("cortada", content[:500]), ("vazia", b"")):
            with self.subTest(label):
                self.swap(changed)
                self.invalid("não é o da tag v1-baseline")

    def test_baseline_ausente(self):
        self.patch(BASELINE=self.folder / "nao-existe.json")
        self.assertEqual(self.gate()[0], 2)

    def test_quebra_de_linha_do_windows(self):
        self.swap(gate.BASELINE.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(self.gate()[0], 0)

    def test_o_gate_nao_escreve_na_baseline(self):
        before = gate.BASELINE.read_bytes()
        self.gate()
        self.assertEqual(gate.BASELINE.read_bytes(), before)


class KnownRisks(Case):
    def test_aparecem_separados_do_veredito(self):
        exit_code, result, text = self.gate()
        self.assertEqual(exit_code, 0)
        self.assertEqual([risk["id"] for risk in result["known_risks"]], ["C1", "B1"])
        self.assertEqual({risk["status"] for risk in result["known_risks"]}, {"KNOWN_VULNERABILITY_WAIVED"})
        self.assertFalse({"C1", "B1"} & {row["id"] for row in result["items"]})
        self.assertIn("Não foram executados, e não são PASS", text)
        self.assertIn("O INC-05 continua parcialmente mitigado", text)
        for name in ("C1", "B1"):
            self.assertIn(f"{name} (INC-05) KNOWN_VULNERABILITY_WAIVED", text)

    def test_retirar_um_risco_do_registro_reprova(self):
        registry = json.loads(gate.RISKS.read_text(encoding="utf-8"))
        path = self.folder / "riscos.json"
        self.patch(RISKS=path)
        for label, risks in (("sem C1", registry["risks"][1:]), ("vazio", []),
                             ("sem evidência", [{**risk, "evidence": ""} for risk in registry["risks"]])):
            with self.subTest(label):
                path.write_text(json.dumps({"risks": risks}), encoding="utf-8")
                self.invalid("riscos conhecidos")
        path.unlink()
        self.invalid("riscos conhecidos")


class Complete(Case):
    def setUp(self):
        super().setUp()
        self.fresh = mock.Mock()
        self.patch(fresh_environment=self.fresh)
        self.required = json.loads(gate.REQUIRED.read_text(encoding="utf-8"))
        for suite in gate.EXTRA:
            self.plan(suite, json.dumps(report([entry(name) for name in self.required[suite]])), 0)

    def test_quatro_suites_cada_uma_em_ambiente_limpo(self):
        exit_code, result, _ = self.gate("--completo")
        self.assertEqual(exit_code, 0)
        self.assertEqual({k: v["total"] for k, v in result["suites"].items()},
                         {"run": 39, "observability": 12, "integrity": 23, "security": 22})
        self.assertEqual(self.fresh.call_count, 4)

    def test_item_que_some_de_uma_suite_complementar(self):
        self.plan("security", json.dumps(report([entry(name) for name in self.required["security"][1:]])), 0)
        exit_code, result, _ = self.gate("--completo")
        self.assertEqual((exit_code, self.row(result, self.required["security"][0])["now"]), (2, "AUSENTE"))

    def test_falha_de_uma_suite_complementar(self):
        names = self.required["integrity"]
        self.plan("integrity", json.dumps(report([entry(names[0], "FAIL"), *map(entry, names[1:])])), 1)
        self.assertEqual(self.gate("--completo")[0], 1)

    def test_uma_suite_sem_relatorio_reprova_mesmo_com_as_outras_aprovadas(self):
        self.plan("integrity", None, 0)
        exit_code, result, _ = self.gate("--completo")
        self.assertEqual((exit_code, len(result["problems"])), (2, 1))
        self.assertTrue(all(row["approved"] for row in result["items"]))

    def test_lista_de_obrigatorios_invalida(self):
        path = self.folder / "obrigatorios.json"
        self.patch(REQUIRED=path)
        for names in ([], None, ["a", "a"]):
            with self.subTest(names=names):
                path.write_text(json.dumps({**self.required, "security": names}), encoding="utf-8")
                exit_code, result, _ = self.gate("--completo")
                self.assertEqual(exit_code, 2)
                self.assertIn("itens obrigatórios", result["problems"][0])

    def test_ambiente_que_nao_sobe(self):
        self.fresh.side_effect = gate.Invalid("docker compose up: código 1")
        exit_code, result, _ = self.gate("--completo")
        self.assertEqual((exit_code, result["items"]), (2, []))

    def test_o_comando_principal_nao_mexe_no_ambiente(self):
        self.gate()
        self.fresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
