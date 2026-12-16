import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient

from core.project_storage import file_digest
from core.scope_filter import load_json
from review_api import create_app, execute_case_command


BASELINE = Path(__file__).resolve().parents[1] / "baseline" / "cli-baseline-v0.1"


class ReviewApiTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(prefix="review-api-test-"))
        self.root = Path(temp) / "projects"
        self.client = self.enterContext(TestClient(create_app(self.root)))
        network = self.enterContext(patch("core.llm_client.OpenAI", side_effect=AssertionError("Test called the model")))
        self.addCleanup(network.assert_not_called)

    def prefix(self, case, document):
        return f"/api/projects/{case.lower()}/documents/{document}"

    def upload(self, case, filename):
        source = BASELINE / "cases" / case / "inputs" / filename
        path = self.prefix(case, source.stem)
        response = self.client.post(path + "/intake", files={"source": (source.name, source.read_bytes())})
        self.assertEqual(response.status_code, 201, response.text)
        return path

    def fixture(self, case, document, kind):
        return load_json(BASELINE / "cases" / case / "replay" / f"{document}.{kind}.json")

    def confirm(self, case, document):
        profile = self.fixture(case, document, "stage")
        response = self.client.put(self.prefix(case, document) + "/stage", json={
            "project_kind": profile["confirmed_project_kind"], "stage": profile["confirmed_stage"],
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source_file"], profile["source_file"])

    def poll(self, task_id, until):
        end = monotonic() + 10
        while monotonic() < end:
            response = self.client.get(f"/api/tasks/{task_id}")
            self.assertEqual(response.status_code, 200, response.text)
            status = response.json()
            if until(status):
                return status
            sleep(0.02)
        self.fail(f"Task did not reach expected status: {status!r}")

    def submit(self, suffix, body):
        response = self.client.post(suffix, json=body)
        self.assertEqual(response.status_code, 202, response.text)
        task = response.json()
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["completed_steps"], 0)
        return task["task_id"]

    def terminal(self, task_id):
        return self.poll(task_id, lambda status: status["status"] in {"succeeded", "failed"})

    def check_snapshot(self, actual, expected, project):
        source = project / actual["document_id"]
        self.assertEqual(actual.pop("document_sha256"), file_digest(source / "doc.json"))
        expected.pop("document_sha256")
        if "review_chain_sha256" in actual:
            self.assertEqual(actual.pop("review_chain_sha256"),
                             file_digest(source / "review" / "design_test_review.json"))
            expected.pop("review_chain_sha256")
        self.assertEqual(actual, expected)

    def compare_archive(self, case, document, **options):
        path = self.prefix(case, document)
        self.confirm(case, document)
        body = {"model_response": self.fixture(case, document, "response"), **options}
        status = self.terminal(self.submit(path + "/review", body))
        self.assertEqual(status["status"], "succeeded", status)
        self.assertEqual(status["completed_steps"], 2)
        self.assertEqual(self.client.get(path).json()["status"], "archived")
        expected = BASELINE / "reference" / "offline" / case.lower() / document
        actual = self.client.get(path + "/result").json()
        for name, result in actual.items():
            expected_result = load_json(expected / "review" / f"{name}.json")
            if name == "design_test_review":
                self.check_snapshot(result["design"], expected_result["design"], self.root / case.lower())
            if name == "closure_review":
                for source, receipt in result["sources"].items():
                    self.check_snapshot(receipt, expected_result["sources"][source], self.root / case.lower())
            self.assertEqual(result, expected_result, name)
        self.assertEqual(set(actual), {p.stem for p in (expected / "review").glob("*.json")} -
                         {"review", "confirmed_stage_profile"})
        parsed = self.client.get(path + "/evidence").json()
        expected_parsed = load_json(expected / "doc.json")
        for evidence in (parsed, expected_parsed):
            self.assertTrue(evidence["metadata"].pop("parsed_at"))
        self.assertEqual(parsed, expected_parsed)
        html = self.client.get(path + "/reports/html")
        self.assertEqual(html.status_code, 200)
        self.assertEqual(html.content, (expected / "reports" / "review-report.html").read_bytes())
        word = self.client.get(path + "/reports/docx")
        self.assertEqual(word.status_code, 200)
        self.assertIn("attachment", word.headers["content-disposition"])
        self.assertEqual(Document(BytesIO(word.content)).element.body.xml,
                         Document(expected / "reports" / "review-report.docx").element.body.xml)

    def test_frozen_cases_match_cli_evidence_and_reports(self):
        path = self.upload("SP-001", "test.docx")
        historical = BASELINE / "reference" / "historical" / "SP-001" / "stage_profile.json"
        task = self.submit(path + "/stage-probe", {"model_response": load_json(historical)})
        self.assertEqual(self.terminal(task)["status"], "succeeded")
        self.assertEqual(self.client.get(path + "/stage").json()["suggestion"]["review_status"],
                         "pending_human_confirmation")
        self.compare_archive("SP-001", "test")

        for name in ("design-heading", "design-conflict"):
            self.upload("SP-002", f"{name}.docx")
            self.compare_archive("SP-002", name)

        self.upload("SP-003", "design.docx")
        self.upload("SP-003", "prototype-test.docx")
        self.compare_archive("SP-003", "prototype-test", design_document="design",
                             chain_response=self.fixture("SP-003", "prototype-test", "chain"))

        for name in ("initiation", "design", "test", "closure"):
            self.upload("SP-004", f"{name}.docx")
        self.compare_archive("SP-004", "test", design_document="design",
                             chain_response=self.fixture("SP-004", "test", "chain"))
        self.compare_archive("SP-004", "closure", initiation_document="initiation", test_document="test",
                             chain_response=self.fixture("SP-004", "closure", "chain"))

        self.upload("SP-005", "design.docx")
        self.compare_archive("SP-005", "design",
                             references=load_json(BASELINE / "cases" / "SP-005" / "inputs" / "references.json"))
        self.assertEqual(len(self.client.get("/api/projects/sp-004/documents").json()), 4)

    def test_failures_are_readable_and_can_be_retried(self):
        path = self.upload("SP-005", "design.docx")
        valid = self.fixture("SP-005", "design", "response")
        response = self.client.post(path + "/review", json={"model_response": valid})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "stage_unconfirmed")
        self.assertEqual(self.client.get("/api/tasks/missing").status_code, 404)
        self.confirm("SP-005", "design")

        bad = self.fixture("SP-005", "design", "response")
        bad["findings"].pop()
        task = self.submit(path + "/review", {"model_response": bad})
        failed = self.terminal(task)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"]["code"], "workflow_validation")
        self.assertEqual(self.client.get(path + "/result").status_code, 404)
        self.assertEqual(self.client.get(path + "/reports/docx").status_code, 404)

        released = Event()
        entered = Event()

        def wait_at_archive(root, args):
            if args.command == "finalize":
                entered.set()
                if not released.wait(5):
                    raise AssertionError("Archive was not released")
            return execute_case_command(root, args)

        with patch("review_api.execute_case_command", side_effect=wait_at_archive):
            task = self.submit(path + "/review", {"model_response": valid})
            try:
                self.assertTrue(entered.wait(5))
                in_progress = self.client.get(f"/api/tasks/{task}").json()
                self.assertEqual((in_progress["status"], in_progress["step"], in_progress["completed_steps"]),
                                 ("running", "archive", 1))
                duplicate = self.client.post(path + "/review", json={"model_response": valid})
                self.assertEqual(duplicate.status_code, 409)
                self.assertEqual(duplicate.json()["error"]["code"], "task_active")
            finally:
                released.set()
            self.assertEqual(self.terminal(task)["status"], "succeeded")
        response = self.client.put(path + "/stage", json={"project_kind": "embedded", "stage": "acceptance"})
        self.assertEqual(response.json()["error"]["code"], "already_reviewed")

    def test_invalid_upload_is_rejected_without_creating_case(self):
        path = self.prefix("SP-005", "design")
        response = self.client.post(path + "/intake", files={"source": ("design.docx", b"not a document")})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "invalid_document")
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)
