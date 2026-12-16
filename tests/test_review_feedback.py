import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from core.llm_client import LLMClient, capture_review_models
from core.project_storage import file_digest
from review_api import create_app


BASELINE = Path(__file__).resolve().parents[1] / "baseline" / "cli-baseline-v0.1"
PREFIX = "/api/projects/sp-001/documents/test"


class ReviewFeedbackTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="review-feedback-test-"))
        self.root = Path(directory) / "projects"
        self.case = self.root / "sp-001" / "test"
        copytree(BASELINE / "reference" / "offline" / "sp-001" / "test", self.case)
        self.report_id = file_digest(self.case / "reports" / "archive.json")

    def payload(self, kind="correct", **changes):
        return {
            "submission_id": str(uuid4()), "report_id": self.report_id, "requirement_id": "CON-002",
            "kind": kind, "reviewer": "离线评审", **changes,
        }

    def test_five_feedback_types_persist_across_app_restart_and_export(self):
        report_file = self.case / "reports" / "review-report.docx"
        report_hash = file_digest(report_file)
        findings_file = self.case / "review" / "findings.json"
        findings_hash = file_digest(findings_file)
        with TestClient(create_app(self.root)) as client:
            current = client.get(PREFIX + "/feedback").json()
            self.assertEqual(current["report"]["report_id"], self.report_id)
            self.assertEqual(current["report"]["model_provenance"]["mode"], "unknown")
            self.assertEqual(current["report"]["review_binding"], "legacy_unverified")
            self.assertEqual(current["items"], [])
            submissions = [
                self.payload(),
                self.payload("false_positive", requirement_id="FMT-01", note="检查模板条款"),
                self.payload("partially_correct", note="旧标定值可作为历史参考"),
                self.payload("missed", requirement_id="CON-001", note="补查正文与附录",
                             evidence=[{"block_id": "B0062"}]),
                self.payload("manual_edit", correction={
                    "status": "insufficient_evidence", "reason": "修订后的理由",
                    "suggestion": "补充现场测量", "evidence": [{"block_id": "B0105", "cell_id": "R2C4"}],
                }),
            ]
            for submission in submissions:
                response = client.post(PREFIX + "/feedback", json=submission)
                self.assertEqual(response.status_code, 201, response.text)
            retry = client.post(PREFIX + "/feedback", json=submissions[0])
            self.assertEqual(retry.status_code, 201, retry.text)
            conflict = client.post(PREFIX + "/feedback", json={**submissions[0], "note": "不同内容"})
            self.assertEqual(conflict.status_code, 409, conflict.text)

        with TestClient(create_app(self.root)) as client:
            items = client.get(PREFIX + "/feedback").json()["items"]
            self.assertEqual(len(items), 5)
            by_kind = {item["kind"]: item for item in items}
            self.assertEqual(set(by_kind), {item["kind"] for item in submissions})
            correction = by_kind["manual_edit"]
            self.assertEqual(correction["original_finding"]["status"], "issue")
            self.assertEqual(correction["correction"]["status"], "insufficient_evidence")
            self.assertEqual(correction["correction"]["evidence"][0]["quote"], "未测试")
            self.assertEqual((correction["rule"]["source"], correction["rule"]["version"]), ("CONSISTENCY", "0.1"))
            template = by_kind["false_positive"]["rule"]
            self.assertEqual((template["source"], template["version"]), ("DOCUMENT_TEMPLATE", "0.1"))
            for url in (PREFIX + "/feedback/export", "/api/feedback/export"):
                exported = client.get(url)
                self.assertIn("attachment", exported.headers["content-disposition"])
                self.assertEqual(exported.json(), {"schema_version": "1.0", "items": items})
            self.assertTrue(all(item["report_id"] == self.report_id for item in items))
            self.assertEqual(file_digest(report_file), report_hash)
            self.assertEqual(file_digest(findings_file), findings_hash)
        with closing(sqlite3.connect(self.root / ".feedback.sqlite3")) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("SELECT count(*) FROM feedback_events").fetchone()[0], 5)

    def test_rejects_stale_report_invalid_evidence_and_mismatched_archive(self):
        with TestClient(create_app(self.root)) as client:
            for payload, status in [
                (self.payload(report_id="0" * 64), 409),
                (self.payload(requirement_id="MISSING"), 422),
                (self.payload("missed", evidence=[{"block_id": "B0062"}]), 422),
                (self.payload("missed", note="漏检", evidence=[{"block_id": "B9999"}]), 422),
                (self.payload("manual_edit"), 422),
            ]:
                response = client.post(PREFIX + "/feedback", json=payload)
                self.assertEqual(response.status_code, status, response.text)
            no_rule = self.payload("missed", requirement_id=None, note="新增报告级检查项")
            response = client.post(PREFIX + "/feedback", json=no_rule)
            self.assertEqual(response.status_code, 201, response.text)
            self.assertIsNone(response.json()["rule"])
            archive_path = self.case / "reports" / "archive.json"
            archive = json.loads(archive_path.read_bytes())
            archive["review_files"] = {"findings.json": "0" * 64}
            archive_path.write_text(json.dumps(archive), encoding="utf-8")
            response = client.post(PREFIX + "/feedback", json=self.payload(report_id=file_digest(archive_path)))
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(len(client.get(PREFIX + "/feedback/export").json()["items"]), 1)

    def test_capture_requested_and_reported_models_without_network(self):
        client = object.__new__(LLMClient)
        client.model = "fixture-requested"
        result = SimpleNamespace(model="fixture-version", choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])
        with patch.object(client, "client", create=True) as fake, capture_review_models() as identities:
            fake.chat.completions.create.return_value = result
            self.assertEqual(client.chat("test"), "{}")
            self.assertEqual(client.chat("test again"), "{}")
            self.assertEqual(identities, [{"requested": "fixture-requested", "reported": "fixture-version"}])
