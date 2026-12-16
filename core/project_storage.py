import json
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from core.scope_filter import load_json


class WorkspaceBusy(ValueError):
    """Another operation holds the project library lock."""


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def file_digest(path):
    digest = sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


def numbered_path(parent, identifier):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", identifier) or re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", identifier):
        raise ValueError(f"编号无效：{identifier}。请用小写字母、数字、连字符或下划线")
    path = parent / identifier
    if path.resolve() != path:
        raise ValueError(f"项目库编号路径必须是普通目录：{identifier}")
    return path


@contextmanager
def workspace_lock(root):
    """串行更新同一项目库里的收件、审查和工作台。"""
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".project-flow.lock"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise WorkspaceBusy("项目库正在更新，请在当前操作完成后重试") from error
    try:
        yield
    finally:
        lock.unlink()


def list_cases(project):
    for receipt in sorted(project.glob("*/case.json")):
        if not receipt.parent.name.startswith(".") and receipt.resolve() == receipt:
            yield receipt.parent, load_json(receipt)


def predecessor_status(case_path, case):
    candidates = [(path, data) for path, data in list_cases(case_path.parent) if path != case_path]
    missing, pending = [], []
    for kind in case["required_predecessors"]:
        found = [
            path for path, other in candidates
            if other["document_type"]["type"] == kind and (path / "source" / other["source_name"]).is_file()
        ]
        if not found:
            missing.append(kind)
        elif not any((path / "review" / "review.json").is_file() for path in found):
            pending.append(kind)
    return {"missing_predecessors": missing, "pending_predecessors": pending}


def case_status(path, case):
    status = predecessor_status(path, case)
    if (path / "reports" / "archive.json").is_file():
        state = "archived"
    elif (path / "review" / "review.json").is_file():
        state = "reviewed"
    elif status["missing_predecessors"]:
        state = "blocked"
    else:
        state = "ready"
    return {"status": state, **status}


def rebuild_workbench(root):
    rows = ["# 项目审查工作台", "", "| 项目 | 文件编号 | 类型 | 状态 | 缺失 | 待审 | HTML 报告 |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    for project in sorted(root.iterdir()):
        if not project.is_dir() or project.name.startswith(".") or project.resolve() != project:
            continue
        for path, case in list_cases(project):
            state = case_status(path, case)
            missing = "、".join(state["missing_predecessors"]) or "无"
            pending = "、".join(state["pending_predecessors"]) or "无"
            relative = path.relative_to(root).as_posix()
            report = f"[打开]({relative}/reports/review-report.html)" if state["status"] == "archived" else "待归档"
            rows.append(f"| {project.name} | {path.name} | {case['document_type']['label']} | {state['status']} | {missing} | {pending} | {report} |")

    destination = root / "workbench.md"
    with TemporaryDirectory(dir=root) as staging_dir:
        staged = Path(staging_dir) / destination.name
        staged.write_text("\n".join(rows) + "\n", encoding="utf-8")
        staged.replace(destination)
    return destination
