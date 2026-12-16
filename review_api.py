"""Local HTTP entry point for the document review workflow."""

import logging
import re
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from lxml.etree import ParserError
from pydantic import BaseModel, ConfigDict, Field

from core.classify import TEMPLATE_CATALOG
from core.project_storage import (
    WorkspaceBusy, case_status, list_cases, numbered_path, rebuild_workbench, timestamp, workspace_lock,
    write_json,
)
from core.review_feedback import FeedbackConflict, build_event, feedback_history, load_report_context, save_feedback
from core.scope_filter import load_json
from core.stage_confirm import PROJECT_KIND_ALIASES, STAGE_ALIASES, confirmed_profile
from core.stage_probe import build_stage_profile, run_stage_probe
from project_flow import CaseNotFound, check_source, document_path, execute_case_command, read_case


MAX_UPLOAD_BYTES = 25 * 1024 * 1024
LOGGER = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def error_details(error):
    if isinstance(error, ApiError):
        return error.status, {"code": error.code, "message": str(error)}
    if isinstance(error, CaseNotFound):
        return 404, {"code": "case_not_found", "message": str(error)}
    if isinstance(error, WorkspaceBusy):
        return 409, {"code": "workspace_busy", "message": str(error)}
    if isinstance(error, FeedbackConflict):
        return 409, {"code": "feedback_conflict", "message": str(error)}
    if isinstance(error, (BadZipFile, ParserError, PackageNotFoundError)):
        return 422, {"code": "invalid_document", "message": "无法解析上传的文件。"}
    if isinstance(error, ValueError):
        return 422, {"code": "workflow_validation", "message": str(error)}
    LOGGER.error("Workflow operation failed (%s)", type(error).__name__)
    return 500, {"code": "workflow_failed", "message": "工作流执行失败，请检查本地项目库或模型服务配置。"}


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["offline", "online"] = "offline"
    model_response: dict | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_kind: str
    stage: str


class ReviewRequest(ModelRequest):
    design_document: str | None = None
    initiation_document: str | None = None
    test_document: str | None = None
    chain_response: dict | None = None
    references: list[dict] | None = None
    proceed_with_missing: str | None = None


class EvidenceCoordinate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    block_id: str = Field(min_length=1, max_length=64)
    cell_id: str | None = Field(default=None, max_length=64)
    quote: str | None = None


class HumanCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["satisfied", "issue", "insufficient_evidence", "not_applicable"]
    reason: str = Field(min_length=1, max_length=10000)
    suggestion: str = Field(default="", max_length=10000)
    evidence: list[EvidenceCoordinate] = Field(default_factory=list, max_length=40)


class FeedbackSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submission_id: UUID
    report_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    requirement_id: str | None = Field(default=None, min_length=1, max_length=64)
    kind: Literal["correct", "false_positive", "partially_correct", "missed", "manual_edit"]
    reviewer: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=10000)
    evidence: list[EvidenceCoordinate] = Field(default_factory=list, max_length=40)
    correction: HumanCorrection | None = None


class TaskState(BaseModel):
    task_id: str
    project_id: str
    document_id: str
    operation: Literal["stage_probe", "review"]
    status: Literal["queued", "running", "succeeded", "failed"]
    step: Literal["queued", "stage_probe", "review", "archive", "done"]
    completed_steps: int
    total_steps: int
    error: dict[str, str] | None
    updated_at: str


class TaskQueue:
    """Keep local task progress available while the CLI workflow runs in a worker."""

    def __init__(self, worker):
        self.worker = worker
        self.lock = Lock()
        self.tasks = {}

    def get(self, task_id):
        with self.lock:
            if task_id not in self.tasks:
                raise ApiError(404, "task_not_found", "没有找到任务。")
            return self.tasks[task_id].copy()

    def update(self, task_id, **changes):
        with self.lock:
            self.tasks[task_id].update(changes, updated_at=timestamp())

    def submit(self, path, operation, total, work):
        task_id = uuid4().hex
        task = {
            "task_id": task_id, "project_id": path.parent.name, "document_id": path.name,
            "operation": operation, "status": "queued", "step": "queued",
            "completed_steps": 0, "total_steps": total, "error": None, "updated_at": timestamp(),
        }
        with self.lock:
            if any(
                (entry["project_id"], entry["document_id"]) == (path.parent.name, path.name)
                and entry["status"] in {"queued", "running"} for entry in self.tasks.values()
            ):
                raise ApiError(409, "task_active", "这份文件已有待执行或运行中的任务。")
            self.tasks[task_id] = task
            initial = task.copy()
        self.worker.submit(self.run, task_id, operation, total, work)
        return initial

    def run(self, task_id, operation, total, work):
        self.update(task_id, status="running", step=operation)
        try:
            work(lambda **changes: self.update(task_id, **changes))
        except Exception as error:
            _, details = error_details(error)
            self.update(task_id, status="failed", error=details)
        else:
            self.update(task_id, status="succeeded", step="done", completed_steps=total)


def save_upload(upload, directory, allowed_extensions):
    name = upload.filename or ""
    if (re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or PureWindowsPath(name).name != name
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])[ .]*", name.split(".")[0])
            or Path(name).suffix.lower() not in allowed_extensions):
        raise ApiError(422, "invalid_filename", "文件名或扩展名无效。")
    if upload.size is not None and upload.size > MAX_UPLOAD_BYTES:
        raise ApiError(413, "file_too_large", "每个上传文件上限为 25 MiB。")
    path = directory / name
    remaining = MAX_UPLOAD_BYTES
    with path.open("xb") as stream:
        while chunk := upload.file.read(1024 * 1024):
            remaining -= len(chunk)
            if remaining < 0:
                raise ApiError(413, "file_too_large", "每个上传文件上限为 25 MiB。")
            stream.write(chunk)
    return path


def validate_mode(request):
    if (request.mode == "offline") != (request.model_response is not None):
        raise ApiError(422, "invalid_mode", "离线模式需提供 model_response，在线模式使用模型服务配置。")


def create_app(project_root=Path("output/api-projects")):
    root = Path(project_root).resolve()
    feedback_db = root / ".feedback.sqlite3"

    @asynccontextmanager
    async def lifespan(app):
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="review") as worker:
            app.state.tasks = TaskQueue(worker)
            yield

    app = FastAPI(title="研发文档审查 API", version="0.4.0", lifespan=lifespan)
    prefix = "/api/projects/{project}/documents/{document}"

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        fields = [{"location": item["loc"], "message": item["msg"]} for item in error.errors()]
        return JSONResponse(status_code=422, content={
            "error": {"code": "invalid_request", "message": "请求参数无效。", "fields": fields},
        })

    async def workflow_error(request, error):
        status, details = error_details(error)
        return JSONResponse(status_code=status, content={"error": details})

    for error_type in (ApiError, ValueError, BadZipFile, PackageNotFoundError, ParserError, Exception):
        app.add_exception_handler(error_type, workflow_error)

    def confirmation_file(path):
        published = path / "review" / "confirmed_stage_profile.json"
        return published if published.is_file() else path / "confirmed_stage_profile.json"

    def snapshot(path):
        case = read_case(path)
        return {
            **case, **case_status(path, case),
            "has_stage_suggestion": (path / "stage_profile.json").is_file(),
            "has_stage_confirmation": confirmation_file(path).is_file(),
        }

    def run_case(path, command, **options):
        return execute_case_command(root, Namespace(
            command=command, project=path.parent.name, document=path.name, **options,
        ))

    @app.get("/api/document-types")
    def document_types():
        return load_json(TEMPLATE_CATALOG)["templates"]

    @app.get("/api/history")
    def history():
        records = [
            snapshot(path)
            for project in root.glob("*")
            if project.is_dir() and not project.name.startswith(".") and project.resolve() == project
            for path, _ in list_cases(project)
        ]
        return sorted(records, key=lambda record: record["received_at"], reverse=True)

    @app.get("/api/projects/{project}/documents")
    def documents(project: str):
        return [snapshot(path) for path, _ in list_cases(numbered_path(root, project))]

    @app.get(prefix)
    def document_status(project: str, document: str):
        return snapshot(document_path(root, project, document))

    @app.post(prefix + "/intake", status_code=201)
    def intake_document(
        project: str, document: str, source: Annotated[UploadFile, File()],
        document_type: Annotated[str | None, Form()] = None,
        requires: Annotated[list[str] | None, Form()] = None,
        editor_html: Annotated[UploadFile | None, File()] = None,
    ):
        path = document_path(root, project, document)
        with TemporaryDirectory(prefix="review-upload-") as directory:
            upload_dir = Path(directory)
            source_file = save_upload(source, upload_dir, {".doc", ".docx"})
            html_file = save_upload(editor_html, upload_dir, {".html", ".htm"}) if editor_html else None
            with workspace_lock(root):
                run_case(path, "intake", source=source_file, document_type=document_type,
                         requires=requires, editor_html=html_file)
                rebuild_workbench(root)
                return snapshot(path)

    @app.get(prefix + "/stage")
    def stage_status(project: str, document: str):
        path = document_path(root, project, document)
        read_case(path)
        return {name: load_json(file) if file.is_file() else None
                for name, file in (("suggestion", path / "stage_profile.json"), ("confirmation", confirmation_file(path)))}

    @app.post(prefix + "/stage-probe", status_code=202, response_model=TaskState)
    def probe_stage(project: str, document: str, body: ModelRequest, request: Request):
        validate_mode(body)
        path = document_path(root, project, document)
        read_case(path)

        def work(progress):
            with workspace_lock(root), TemporaryDirectory(dir=path, prefix=".stage-") as directory:
                case = read_case(path)
                source = check_source(path, case)
                result_path = Path(directory) / "stage_profile.json"
                if body.mode == "online":
                    run_stage_probe(source, result_path)
                    profile = load_json(result_path)
                else:
                    profile = build_stage_profile(body.model_response, load_json(source))
                profile["document_sha256"] = case["document_sha256"]
                write_json(result_path, profile)
                result_path.replace(path / result_path.name)

        return request.app.state.tasks.submit(path, "stage_probe", 1, work)

    @app.put(prefix + "/stage")
    def confirm_stage(project: str, document: str, body: Confirmation):
        path = document_path(root, project, document)
        project_kind = PROJECT_KIND_ALIASES.get(body.project_kind.strip())
        stage = STAGE_ALIASES.get(body.stage.strip())
        if project_kind is None or stage is None:
            raise ApiError(422, "invalid_stage", "项目类型或阶段编号无效。")
        with workspace_lock(root):
            case = read_case(path)
            check_source(path, case)
            if (path / "review" / "review.json").is_file():
                raise ApiError(409, "already_reviewed", "已有正式审查，请使用新文件编号重新核对。")
            suggestion_path = path / "stage_profile.json"
            suggestion = load_json(suggestion_path) if suggestion_path.is_file() else {}
            corrected = bool(suggestion) and (
                PROJECT_KIND_ALIASES.get(suggestion["project_kind"]) != project_kind
                or STAGE_ALIASES.get(suggestion["stage"]) != stage
            )
            profile = confirmed_profile(
                {**suggestion, "schema_version": "1.0", "source_file": case["source_name"],
                 "document_sha256": case["document_sha256"]}, project_kind, stage, corrected=corrected,
            )
            with TemporaryDirectory(dir=path, prefix=".confirm-") as directory:
                staged = Path(directory) / "confirmed_stage_profile.json"
                write_json(staged, profile)
                staged.replace(path / staged.name)
            return profile

    @app.post(prefix + "/review", status_code=202, response_model=TaskState)
    def review_document(project: str, document: str, body: ReviewRequest, request: Request):
        validate_mode(body)
        path = document_path(root, project, document)
        case = read_case(path)
        stage_path = confirmation_file(path)
        if not stage_path.is_file():
            raise ApiError(409, "stage_unconfirmed", "请先确认项目类型和阶段。")
        profile = load_json(stage_path)
        if profile.get("document_sha256", case["document_sha256"]) != case["document_sha256"]:
            raise ApiError(409, "stage_source_changed", "确认档案与当前收件版本不一致。")

        def work(progress):
            with workspace_lock(root), TemporaryDirectory(dir=path, prefix=".api-review-") as directory:
                current = confirmation_file(path)
                if not current.is_file() or load_json(current) != profile:
                    raise ApiError(409, "stage_confirmation_changed", "阶段确认已更新，请重新提交审查。")
                scratch = Path(directory)
                stage_profile = scratch / "stage.json"
                write_json(stage_profile, profile)
                arguments = body.model_dump(exclude={"mode"})
                for key in ("model_response", "chain_response", "references"):
                    if arguments[key] is not None:
                        json_file = scratch / f"{key}.json"
                        write_json(json_file, arguments[key])
                        arguments[key] = json_file
                run_case(path, "review", stage_profile=stage_profile, **arguments)
                rebuild_workbench(root)
                progress(step="archive", completed_steps=1)
                run_case(path, "finalize")
                rebuild_workbench(root)

        return request.app.state.tasks.submit(path, "review", 2, work)

    @app.get("/api/tasks/{task_id}", response_model=TaskState)
    def task_status(task_id: str, request: Request):
        return request.app.state.tasks.get(task_id)

    @app.get(prefix + "/result")
    def review_result(project: str, document: str):
        path = document_path(root, project, document)
        read_case(path)
        review_dir = path / "review"
        if not (review_dir / "review.json").is_file():
            raise ApiError(404, "result_not_found", "审查结果尚未发布。")
        return {key: load_json(review_dir / f"{key}.json") for key in (
            "findings", "scope_filter", "gate_report", "format_report", "design_test_review",
            "closure_review", "external_references",
        ) if (review_dir / f"{key}.json").is_file()}

    @app.get(prefix + "/evidence")
    def original_evidence(project: str, document: str):
        path = document_path(root, project, document)
        source = check_source(path, read_case(path))
        return load_json(source)

    @app.get(prefix + "/reports/{report_format}")
    def report(project: str, document: str, report_format: Literal["docx", "html"]):
        path = document_path(root, project, document)
        read_case(path)
        reports = path / "reports"
        report_path = reports / f"review-report.{report_format}"
        if not (reports / "archive.json").is_file() or not report_path.is_file():
            raise ApiError(404, "report_not_found", "报告尚未归档。")
        return FileResponse(report_path, filename=report_path.name)

    def archived_feedback_context(path, case):
        if not (path / "reports" / "archive.json").is_file():
            raise ApiError(409, "report_not_archived", "请先归档报告，再提交人工反馈。")
        try:
            return load_report_context(path, case)
        except FileNotFoundError as error:
            raise FeedbackConflict("归档的审查材料不完整。") from error

    @app.get(prefix + "/feedback")
    def get_feedback(project: str, document: str):
        path = document_path(root, project, document)
        case = read_case(path)
        items = feedback_history(feedback_db, project_id=project, document_id=document)
        report = None
        if (path / "reports" / "archive.json").is_file():
            report, _, _ = archived_feedback_context(path, case)
        return {"report": report, "items": items}

    @app.post(prefix + "/feedback", status_code=201)
    def post_feedback(project: str, document: str, body: FeedbackSubmission):
        path = document_path(root, project, document)
        case = read_case(path)
        report, scope, findings = archived_feedback_context(path, case)
        if body.report_id != report["report_id"]:
            raise FeedbackConflict("报告版本已变化，请刷新后重新提交反馈。")
        source = load_json(check_source(path, case))
        submission = body.model_dump(mode="json", exclude_none=True)
        submission.setdefault("requirement_id", None)
        submission.setdefault("correction", None)
        event = build_event(submission, report, scope, findings, source)
        return save_feedback(feedback_db, report, event)

    def export_feedback(items, filename):
        return JSONResponse({"schema_version": "1.0", "items": items},
                            headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get(prefix + "/feedback/export")
    def download_document_feedback(project: str, document: str):
        read_case(document_path(root, project, document))
        items = feedback_history(feedback_db, project_id=project, document_id=document)
        return export_feedback(items, f"{project}-{document}-feedback.json")

    @app.get("/api/feedback/export")
    def download_all_feedback():
        return export_feedback(feedback_history(feedback_db), "review-feedback.json")

    return app


app = create_app()
