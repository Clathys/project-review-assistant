"""Replay the frozen cases through the CLI and check their expected results."""

import argparse
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
WORKFLOW = ROOT / "workflow"
sys.path.insert(0, str(WORKFLOW))

import project_flow
from core.project_storage import file_digest
from core.scope_filter import load_json


def check_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def replay_cases(output):
    def cli(project, document, command, *args):
        argv = ["project_flow.py", "--root", str(output), command,
                "--project", project.lower(), "--document", document, *map(str, args)]
        with patch.object(sys, "argv", argv):
            project_flow.main()
        return output / project.lower() / document

    def intake(project, name):
        source = ROOT / "cases" / project / "inputs" / name
        cli(project, source.stem, "intake", source)

    def review(project, document, *options):
        fixture = ROOT / "cases" / project / "replay" / document
        cli(project, document, "review",
            "--stage-profile", fixture.with_suffix(".stage.json"),
            "--model-response", fixture.with_suffix(".response.json"), *options)
        case = cli(project, document, "finalize")
        reports = case / "reports"
        archive = load_json(reports / "archive.json")
        check_equal(set(archive["reports"]), {"review-report.docx", "review-report.html"}, document)
        for name, digest in archive["reports"].items():
            check_equal(file_digest(reports / name), digest, name)
        result = case / "review"
        check_equal(load_json(result / "gate_report.json")["passed"], True, f"{project}/{document} gates")
        return result

    def finding(result, code):
        return next(row for row in load_json(result / "findings.json")["findings"]
                    if row["requirement_id"] == code)

    def add_chain(project, name, design):
        return review(project, name, "--design-document", design, "--chain-response",
                      ROOT / "cases" / project / "replay" / f"{name}.chain.json")

    intake("SP-001", "test.docx")
    history = review("SP-001", "test")
    check_equal(load_json(history / "findings.json"),
                load_json(ROOT / "reference/historical/SP-001/review/findings.json"), "SP-001 historical findings")
    print("PASS SP-001 historical replay / watering case awaits manual review")

    for name in ("design-heading.docx", "design-conflict.docx"):
        intake("SP-002", name)
    heading = finding(review("SP-002", "design-heading"), "DES-001")
    check_equal(heading["status"], "satisfied", "SP-002 design validation plan")
    check_equal([row["block_id"] for row in heading["evidence"]], ["B0104", "B0106"], "SP-002 validation evidence")
    conflict = finding(review("SP-002", "design-conflict"), "CON-001")
    check_equal(conflict["status"], "issue", "SP-002 baud rate conflict")
    check_equal([row["block_id"] for row in conflict["evidence"]], ["B0093", "B0147"], "SP-002 conflict evidence")
    print("PASS SP-002 title change and conflict (two cases)")

    for name in ("design.docx", "prototype-test.docx"):
        intake("SP-003", name)
    test = add_chain("SP-003", "prototype-test", "design")
    chain = load_json(test / "design_test_review.json")
    check_equal([row["status"] for row in chain["rows"]], ["matched", "deviated", "missing"], "SP-003 findings")
    check_equal(chain["design"]["document_id"], "design", "SP-003 design binding")
    print("PASS SP-003 design-to-test replay")

    for name in ("initiation.docx", "design.docx", "test.docx", "closure.docx"):
        intake("SP-004", name)
    add_chain("SP-004", "test", "design")
    closure = review("SP-004", "closure", "--initiation-document", "initiation", "--test-document", "test",
                     "--chain-response", ROOT / "cases/SP-004/replay/closure.chain.json")
    chain = load_json(closure / "closure_review.json")
    check_equal([(row["change_status"], row["result_status"]) for row in chain["rows"]],
                [("documented", "supported"), ("unjustified", "contradicted"), ("unchanged", "missing")],
                "SP-004 closure findings")
    check_equal(chain["rows"][0]["change_evidence"][0]["block_id"], "B0008", "SP-004 CR-01 evidence")
    check_equal({key: row["document_id"] for key, row in chain["sources"].items()},
                {"initiation": "initiation", "design": "design", "test": "test", "closure": "closure"},
                "SP-004 source binding")
    print("PASS SP-004 initiation-to-closure replay")

    intake("SP-005", "design.docx")
    fmt = review("SP-005", "design", "--references", ROOT / "cases/SP-005/inputs/references.json")
    check_equal([(row["code"], row["evidence"]["block_id"]) for row in load_json(fmt / "format_report.json")["issues"]],
                [("LAY-01", "B0005"), ("LAY-02", "B0006")], "SP-005 format positions")
    findings = load_json(fmt / "findings.json")
    check_equal(findings["required_stakeholder_role"], "system_architect", "SP-005 fixed role")
    check_equal([row["role"] for row in findings["stakeholder_trace"] if row["selected"]],
                ["system_architect"], "SP-005 selected role")
    references = load_json(fmt / "external_references.json")
    check_equal(references[0]["quote"], "现场核对 USB 供电条件", "SP-005 snapshot quotation")
    check_equal(references[0]["evidence"][0]["block_id"], "B0004", "SP-005 project evidence")
    print("PASS SP-005 format, role and reference snapshot")


def run(output):
    # Block project-level model calls. SYS-001 supplies its own test doubles.
    with patch("core.llm_client.LLMClient", side_effect=AssertionError("Live model calls are disabled")), \
         patch("core.llm_client.OpenAI", side_effect=AssertionError("Live model calls are disabled")):
        replay_cases(output)
    print("PASS frozen samples (7 reviewed and archived documents)")
    suite = unittest.defaultTestLoader.discover(str(WORKFLOW / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(f"PASS SYS-001 ({result.testsRun} tests)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New directory for keeping the replay artifacts")
    args = parser.parse_args()
    if args.output is None:
        with TemporaryDirectory(prefix="cli-baseline-v0.1-") as directory:
            run(Path(directory))
    else:
        args.output.mkdir(parents=True, exist_ok=False)
        run(args.output.resolve())


if __name__ == "__main__":
    main()
