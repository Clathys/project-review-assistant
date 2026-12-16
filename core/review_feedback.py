"""Persist append-only human feedback against an archived review."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256

from core.project_storage import file_digest, timestamp
from core.review_findings import validate_evidence


SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback_reports (
    report_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    metadata TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_reports_document
    ON feedback_reports(project_id, document_id);
CREATE TABLE IF NOT EXISTS feedback_events (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES feedback_reports(report_id),
    requirement_id TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('correct', 'false_positive', 'partially_correct', 'missed', 'manual_edit')),
    reviewer TEXT NOT NULL,
    created_at TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_events_report ON feedback_events(report_id, created_at);
"""
REVIEW_FILES = ("review.json", "findings.json", "scope_filter.json")
REPORT_FILES = {"review-report.docx", "review-report.html"}


class FeedbackConflict(ValueError):
    pass


def dump(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def load_report_context(path, case):
    """Load the report identity and the exact archived review data used to resolve rules."""
    archive_path = path / "reports" / "archive.json"
    archive_bytes = archive_path.read_bytes()
    archive = json.loads(archive_bytes)
    if any(archive.get(field) != case[field] for field in ("project_id", "document_id", "source_sha256")):
        raise FeedbackConflict("归档回执与收件记录不一致。")
    if set(archive["reports"]) != REPORT_FILES or any(
        not (archive_path.parent / name).is_file() or file_digest(archive_path.parent / name) != digest
        for name, digest in archive["reports"].items()
    ):
        raise FeedbackConflict("报告文件与归档回执不一致。")
    review_dir = path / "review"
    contents = {name: (review_dir / name).read_bytes() for name in REVIEW_FILES}
    digests = {name: sha256(content).hexdigest() for name, content in contents.items()}
    if "review_files" in archive and archive["review_files"] != digests:
        raise FeedbackConflict("审查文件与归档回执不一致。")
    receipt, findings, scope = (json.loads(contents[name]) for name in REVIEW_FILES)
    report = {
        "report_id": sha256(archive_bytes).hexdigest(),
        "project_id": case["project_id"],
        "document_id": case["document_id"],
        "source_name": case["source_name"],
        "source_sha256": archive["source_sha256"],
        "archived_at": archive["archived_at"],
        "report_files": archive["reports"],
        "review_files": digests,
        "review_binding": "archive" if "review_files" in archive else "legacy_unverified",
        "standard_versions": scope["standard_versions"],
        "template_version": scope.get("document_type", {}).get("template_version"),
        "model_provenance": receipt.get("model_provenance", {
            "mode": "unknown", "models": [], "replay_sha256": {},
        }),
    }
    return report, scope, findings


def build_event(submission, report, scope, findings, document):
    requirement_id = submission["requirement_id"]
    kind = submission["kind"]
    reviewer = submission["reviewer"].strip()
    note = submission["note"].strip()
    correction = submission["correction"]
    if not reviewer:
        raise ValueError("请填写评审人。")
    if kind == "missed" and not note:
        raise ValueError("请描述漏检问题。")
    if (kind == "manual_edit") != (correction is not None):
        raise ValueError("人工修改须提供修订结论，其他类型使用原有结论。")

    original = next((row for row in findings["findings"] if row["requirement_id"] == requirement_id), None)
    if kind != "missed" and original is None:
        raise ValueError("请选择报告中已有的条款。")
    rule = None
    if requirement_id:
        rule = next((row for row in scope["requirements"] + scope.get("template_requirements", [])
                     if row["requirement_id"] == requirement_id and row["status"] != "out_of_scope"), None)
        if rule is None:
            raise ValueError("条款不在当次审查范围内。")
        standard = rule.get("source_standard")
        rule = {
            "source": standard or "DOCUMENT_TEMPLATE",
            "version": report["standard_versions"][standard] if standard else report["template_version"],
            "snapshot": rule,
        }

    blocks = {block["block_id"]: block for block in document["blocks"]}
    evidence = validate_evidence(submission["evidence"], blocks, requirement_id or "漏检反馈")
    if correction is not None:
        reason = correction["reason"].strip()
        if not reason:
            raise ValueError("请填写修订后的判断理由。")
        correction = {
            "status": correction["status"], "reason": reason, "suggestion": correction["suggestion"].strip(),
            "evidence": validate_evidence(correction["evidence"], blocks, requirement_id),
        }
    return {
        "id": submission["submission_id"], "report_id": report["report_id"], "requirement_id": requirement_id,
        "kind": kind, "reviewer": reviewer, "note": note, "rule": rule, "original_finding": original,
        "correction": correction, "evidence": evidence,
    }


def connect(database):
    connection = sqlite3.connect(database, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def decode(row):
    return {
        **{key: row[key] for key in ("id", "report_id", "requirement_id", "kind", "reviewer", "created_at")},
        **json.loads(row["details"]),
        "report": json.loads(row["metadata"]),
    }


def save_feedback(database, report, event):
    """Append one event. Retrying the same submission ID returns the original record."""
    with closing(connect(database)) as connection, connection:
        connection.executescript(SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO feedback_reports VALUES (?, ?, ?, ?) ON CONFLICT(report_id) DO NOTHING",
            (report["report_id"], report["project_id"], report["document_id"], dump(report)),
        )
        details = dump({key: event[key] for key in ("note", "rule", "original_finding", "correction", "evidence")})
        connection.execute(
            "INSERT INTO feedback_events VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (event["id"], event["report_id"], event["requirement_id"], event["kind"],
             event["reviewer"], timestamp(), details),
        )
        row = connection.execute(
            """SELECT feedback_events.*, feedback_reports.metadata FROM feedback_events
               JOIN feedback_reports USING(report_id) WHERE id = ?""", (event["id"],),
        ).fetchone()
        stored = decode(row)
        if any(stored[key] != value for key, value in event.items()) or stored["report"] != report:
            raise FeedbackConflict("该提交编号已使用，或已记录的归档来源发生变化。")
        return stored


def feedback_history(database, *, project_id=None, document_id=None):
    if not database.is_file():
        return []
    with closing(connect(database)) as connection:
        # The file can exist briefly before a first writer has created its tables.
        connection.executescript(SCHEMA)
        rows = connection.execute(
            """SELECT feedback_events.*, feedback_reports.metadata FROM feedback_events
               JOIN feedback_reports USING(report_id)
               WHERE (? IS NULL OR project_id = ?) AND (? IS NULL OR document_id = ?)
               ORDER BY created_at DESC, feedback_events.rowid DESC""",
            (project_id, project_id, document_id, document_id),
        )
        return [decode(row) for row in rows]
