import argparse
import json
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from lxml.etree import ParserError

from build_report import export_reports
from core.classify import TEMPLATE_CATALOG, build_template_scope
from core.closure_review import build_closure_review, request_closure_review
from core.design_test_review import build_chain_review, request_chain_review
from core.document_parser import parse_docx
from core.external_references import check_reference
from core.html_to_docjson import parse_editor_html
from core.llm_client import capture_review_models
from core.project_storage import (
    case_status, file_digest, numbered_path, rebuild_workbench, timestamp, workspace_lock, write_json,
)
from core.review_gates import require_report_ready
from core.scope_filter import load_json
from run_review import prepare_review


class CaseNotFound(ValueError):
    """The document has no intake receipt."""


def document_path(root, project_id, document_id):
    return numbered_path(numbered_path(root, project_id), document_id)


def read_case(path):
    receipt = path / "case.json"
    if not receipt.is_file():
        raise CaseNotFound(f"该项目没有收件记录：{path.parent.name}/{path.name}")
    return load_json(receipt)


def intake(path, args, document_types):
    source = args.source
    if source.suffix.lower() not in (".docx", ".doc"):
        raise ValueError("收件只接受 .docx 或 .doc 文件")
    if args.editor_html is not None and source.suffix.lower() != ".doc":
        raise ValueError("--editor-html 用于旧式 .doc 的编辑器导出文件")

    prerequisites = list(dict.fromkeys(args.requires or []))
    for kind in prerequisites:
        if kind not in document_types:
            raise ValueError(f"前置文件类型无效：{kind}")
    if path.exists():
        case = read_case(path)
        if case["document_type"]["type"] == "prototype_test_report" and "design_report" not in prerequisites:
            prerequisites.append("design_report")
        if (
            source.name != case["source_name"] or file_digest(source) != case["source_sha256"]
            or (args.document_type is not None and args.document_type != case["document_type"]["type"])
            or (args.requires is not None and set(prerequisites) != set(case["required_predecessors"]))
            or (args.editor_html is not None and file_digest(args.editor_html) != case.get("editor_html_sha256"))
        ):
            raise ValueError(f"文件编号 {path.name} 已用于不同的收件记录，请使用新的编号")
        print(f"已收件，使用现有记录：{path}")
        return case

    if source.suffix.lower() == ".doc" and args.editor_html is None:
        raise ValueError("旧式 .doc 请同时提供编辑器导出的 HTML（--editor-html 文件路径）")

    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".intake-") as staging_dir:
        staged = Path(staging_dir) / "case"
        source_dir = staged / "source"
        source_dir.mkdir(parents=True)
        archived_source = source_dir / source.name
        copyfile(source, archived_source)
        if args.editor_html is None:
            document = parse_docx(archived_source)
        else:
            editor_export = source_dir / "editor-export.html"
            copyfile(args.editor_html, editor_export)
            document = parse_editor_html(editor_export, source.name)

        document_type = build_template_scope(document, args.document_type)["document_type"]
        if document_type["type"] == "prototype_test_report" and "design_report" not in prerequisites:
            prerequisites.append("design_report")
        write_json(staged / "doc.json", document)
        case = {
            "schema_version": "1.0",
            "project_id": path.parent.name,
            "document_id": path.name,
            "source_name": source.name,
            "source_sha256": file_digest(archived_source),
            "document_sha256": file_digest(staged / "doc.json"),
            "document_type": document_type,
            "required_predecessors": prerequisites,
            "received_at": timestamp(),
        }
        if args.editor_html is not None:
            case["editor_html_sha256"] = file_digest(editor_export)
        write_json(staged / "case.json", case)
        staged.rename(path)

    print(f"已收件：{path}")
    return case


def check_source(path, case):
    source = path / "source" / case["source_name"]
    doc_path = path / "doc.json"
    if file_digest(source) != case["source_sha256"] or file_digest(doc_path) != case["document_sha256"]:
        raise ValueError("原文件或解析结果与收件时的快照不一致，请用新的文件编号重新收件")
    if "editor_html_sha256" in case:
        exported = path / "source" / "editor-export.html"
        if file_digest(exported) != case["editor_html_sha256"]:
            raise ValueError("编辑器导出文件与收件时的快照不一致，请用新的文件编号重新收件")
    return doc_path


def snapshot_info(path, case):
    return {"document_id": path.name, **{
        key: case[key] for key in ("source_name", "source_sha256", "document_sha256")
    }}


def read_review_chain(review_dir, receipt, filename):
    chain_path = review_dir / filename
    if not chain_path.is_file() or file_digest(chain_path) != receipt.get("chain_sha256"):
        raise ValueError("跨文件核对记录缺失或与审查回执不一致")
    return load_json(chain_path)


def closure_sources(project, initiation_id, test_id):
    if not initiation_id or not test_id:
        raise ValueError("结题链核对需要同时指定 --initiation-document 和 --test-document")
    paths = {name: numbered_path(project, code) for name, code in (("initiation", initiation_id), ("test", test_id))}
    cases = {name: read_case(path) for name, path in paths.items()}
    if (cases["initiation"]["document_type"]["type"] != "initiation_analysis"
            or cases["test"]["document_type"]["type"] != "prototype_test_report"):
        raise ValueError("结题链上游需选择同项目的立项分析报告和样机测试报告")
    test_review = paths["test"] / "review"
    if not (test_review / "review.json").is_file():
        raise ValueError("所选样机测试报告尚未完成跨文件审查")
    test_receipt = load_json(test_review / "review.json")
    chain = read_review_chain(test_review, test_receipt, "design_test_review.json")
    paths["design"] = numbered_path(project, test_receipt["design_document"])
    cases["design"] = read_case(paths["design"])
    sources = {name: snapshot_info(path, cases[name]) for name, path in paths.items()}
    if cases["design"]["document_type"]["type"] != "design_report" or sources["design"] != chain.get("design"):
        raise ValueError("上游设计与样机测试审查所用快照不一致")
    if chain.get("test") != {"document_id": test_id, "source_name": sources["test"]["source_name"]}:
        raise ValueError("测试核对记录与所选样机测试报告不一致")
    documents = {name: load_json(check_source(path, cases[name])) for name, path in paths.items()}
    sources["test"]["review_chain_sha256"] = test_receipt["chain_sha256"]
    return documents, sources, chain


def review(path, case, args):
    doc_path = check_source(path, case)
    confirmed_type = case["document_type"]
    is_prototype_test = confirmed_type["type"] == "prototype_test_report"
    closure_requested = bool(args.initiation_document or args.test_document)
    is_closure = confirmed_type["type"] == "final_report" and closure_requested
    if closure_requested and not is_closure:
        raise ValueError("只有结题报告可指定立项和样机测试文件")
    if args.design_document and not is_prototype_test:
        raise ValueError("只有样机测试报告可直接指定上游设计版本")
    if args.chain_response and not (is_prototype_test or is_closure):
        raise ValueError("需要先指定跨文件核对所用的上游文件")
    target = path / "review"
    if (target / "review.json").is_file():
        previous = load_json(target / "review.json")
        if args.references and file_digest(args.references) != previous.get("references_input_sha256"):
            raise ValueError("本次外部资料与已有审查不同，请用新的文件编号复核")
        if args.design_document and args.design_document != previous.get("design_document"):
            raise ValueError("已有审查使用了另一份上游设计，请用新的文件编号复核")
        if is_closure and (args.initiation_document != previous.get("initiation_document")
                           or args.test_document != previous.get("test_document")):
            raise ValueError("已有审查的结题链与本次选择不同，请用新的文件编号复核")
        print(f"已有通过门禁的审查：{target}")
        return

    if is_prototype_test:
        if not args.design_document:
            raise ValueError("请用 --design-document 明确指定同项目的上游设计文件编号")
        design_path = numbered_path(path.parent, args.design_document)
        design_case = read_case(design_path)
        if design_path == path or design_case["document_type"]["type"] != "design_report":
            raise ValueError("上游文件必须是同项目的设计报告")
        design = load_json(check_source(design_path, design_case))
    if (is_prototype_test or is_closure) and args.model_response and not args.chain_response:
        raise ValueError("离线复用跨文件审查时，还需要 --chain-response 提供核对答复")
    if is_closure:
        closure_docs, closure_info, test_chain = closure_sources(
            path.parent, args.initiation_document, args.test_document,
        )
    references = None
    if args.references:
        reference_bytes = args.references.read_bytes()
        references = check_reference(json.loads(reference_bytes), load_json(doc_path))
        references_input_sha256 = sha256(reference_bytes).hexdigest()

    readiness = case_status(path, case)
    missing = readiness["missing_predecessors"]
    reason = (args.proceed_with_missing or "").strip()
    if missing and not reason:
        raise ValueError("收件缺少前置文件，审查已暂停：" + "、".join(missing) + "。请补件，或明确指定 --proceed-with-missing 及理由")

    manual_type = confirmed_type["type"] if confirmed_type["source"] == "manual" else None
    with capture_review_models() as models, TemporaryDirectory(dir=path, prefix=".review-") as staging_dir:
        staged = Path(staging_dir) / "review"
        staged.mkdir()
        replay_inputs = {}
        for key in ("model_response", "chain_response"):
            original = getattr(args, key)
            if original is not None:
                copy = Path(staging_dir) / f"{key}.json"
                copyfile(original, copy)
                replay_inputs[key] = copy
        stage_profile = staged / "confirmed_stage_profile.json"
        copyfile(args.stage_profile, stage_profile)
        scope = prepare_review(
            doc_path, stage_profile, staged, run_model=args.model_response is None,
            model_response_path=replay_inputs.get("model_response"), document_type=manual_type,
        )
        if scope.get("document_type", {}).get("type") != confirmed_type["type"]:
            raise ValueError("审查范围的文档类型与收件记录不一致")
        findings = load_json(staged / "findings.json")
        document = load_json(doc_path)
        require_report_ready(document, findings, scope)
        receipt = {
            "completed_at": timestamp(),
            "approved_missing": missing,
            "approval_reason": reason if missing else "",
            "pending_predecessors": readiness["pending_predecessors"],
        }
        if references is not None:
            reference_path = staged / "external_references.json"
            write_json(reference_path, references)
            receipt.update(references_sha256=file_digest(reference_path), references_input_sha256=references_input_sha256)
        if is_prototype_test:
            print(f"正在核对上游设计：{design_path.name}", flush=True)
            raw = load_json(replay_inputs["chain_response"]) if args.chain_response else request_chain_review(design, document)
            chain = build_chain_review(raw, design, document)
            chain["design"] = snapshot_info(design_path, design_case)
            chain["test"] = {"document_id": path.name, "source_name": case["source_name"]}
            chain_path = staged / "design_test_review.json"
            write_json(chain_path, chain)
            receipt.update(design_document=design_path.name, chain_sha256=file_digest(chain_path))
        if is_closure:
            print("正在核对立项、设计、样机测试和结题的文件链", flush=True)
            closure_docs["closure"] = document
            raw = load_json(replay_inputs["chain_response"]) if args.chain_response else request_closure_review(closure_docs, test_chain)
            chain = build_closure_review(raw, closure_docs, test_chain)
            chain["sources"] = {**closure_info, "closure": snapshot_info(path, case)}
            chain_path = staged / "closure_review.json"
            write_json(chain_path, chain)
            receipt.update(initiation_document=args.initiation_document, test_document=args.test_document,
                           chain_sha256=file_digest(chain_path))
        receipt["model_provenance"] = {
            "mode": "offline_replay" if args.model_response else "online",
            "models": models,
            "replay_sha256": {key: file_digest(file) for key, file in replay_inputs.items()},
        }
        write_json(staged / "review.json", receipt)
        staged.rename(target)

    print(f"审查通过门禁：{target}")


def finalize(path, case):
    doc_path = check_source(path, case)
    review_dir = path / "review"
    receipt = review_dir / "review.json"
    if not receipt.is_file():
        raise ValueError("当前文件尚未完成项目审查，请先运行 review 子命令")
    approval = load_json(receipt)
    missing = case_status(path, case)["missing_predecessors"]
    if any(kind not in approval["approved_missing"] for kind in missing):
        raise ValueError("仍缺少未获确认的前置文件：" + "、".join(missing))

    target = path / "reports"
    if (target / "archive.json").is_file():
        print(f"报告已归档：{target}")
        return

    chain = None
    if case["document_type"]["type"] == "prototype_test_report":
        chain = read_review_chain(review_dir, approval, "design_test_review.json")
    elif "test_document" in approval:
        chain = read_review_chain(review_dir, approval, "closure_review.json")
    references = None
    if "references_sha256" in approval:
        reference_path = review_dir / "external_references.json"
        if not reference_path.is_file() or file_digest(reference_path) != approval["references_sha256"]:
            raise ValueError("外部资料记录缺失或与审查回执不一致")
        references = check_reference(load_json(reference_path), load_json(doc_path))
    with TemporaryDirectory(dir=path, prefix=".finalize-") as staging_dir:
        staged = Path(staging_dir) / "reports"
        paths = export_reports(doc_path, review_dir / "findings.json", review_dir / "scope_filter.json", staged,
                               chain=chain, references=references)
        write_json(staged / "archive.json", {
            "archived_at": timestamp(),
            "project_id": case["project_id"],
            "document_id": case["document_id"],
            "source_sha256": case["source_sha256"],
            "reports": {item.name: file_digest(item) for item in paths},
            "review_files": {name: file_digest(review_dir / name)
                             for name in ("review.json", "findings.json", "scope_filter.json")},
        })
        staged.rename(target)

    print(f"报告已归档：{target}")


def execute_case_command(root, args):
    """Apply a CLI or API operation while the caller holds the workspace lock."""
    path = document_path(root, args.project, args.document)
    if args.command == "intake":
        case = intake(path, args, load_json(TEMPLATE_CATALOG)["templates"])
    else:
        case = read_case(path)
        if args.command == "review":
            review(path, case, args)
        elif args.command == "finalize":
            finalize(path, case)
    return case_status(path, case)


def main():
    parser = argparse.ArgumentParser(description="研发审查的项目收件与归档")
    parser.add_argument("--root", type=Path, default=Path("output/projects"), help="项目库目录")
    commands = parser.add_subparsers(dest="command", required=True)

    intake_command = commands.add_parser("intake", help="归档原文、识别类型并登记前置文件")
    intake_command.add_argument("source", type=Path)
    intake_command.add_argument("--document-type", help="标题不足以确定类型时，由人工指定")
    intake_command.add_argument("--editor-html", type=Path, help="旧式 .doc 对应的编辑器导出 HTML")
    intake_command.add_argument("--requires", action="append", help="本次实际需要的前置文档类型，可重复")

    review_command = commands.add_parser("review", help="检查缺件状态、审查并执行门禁")
    review_command.add_argument("--stage-profile", type=Path, required=True)
    review_command.add_argument("--model-response", type=Path, help="复用完整的审查结果，离线运行")
    review_command.add_argument("--design-document", help="样机测试报告所依据的同项目设计文件编号")
    review_command.add_argument("--initiation-document", help="结题核对所用的同项目立项分析报告编号")
    review_command.add_argument("--test-document", help="结题核对所用的已审查样机测试报告编号")
    review_command.add_argument("--chain-response", type=Path, help="读取跨文件核对答复 JSON")
    review_command.add_argument("--references", type=Path, help="人工查阅的外部资料快照与引用 JSON")
    review_command.add_argument("--proceed-with-missing", help="确认缺件时仍开审的理由")

    finalize_command = commands.add_parser("finalize", help="再次核对门禁并归档 Word 和 HTML 报告")
    commands.add_parser("status", help="按当前收件和归档记录重建工作台")
    for command in (intake_command, review_command, finalize_command):
        command.add_argument("--project", required=True, help="用于匹配或创建项目的编号")
        command.add_argument("--document", required=True, help="本项目内的文件编号")
    args = parser.parse_args()

    root = args.root.resolve()
    try:
        with workspace_lock(root):
            if args.command != "status":
                state = execute_case_command(root, args)
                print(f"文件状态：{state['status']}")
                for key, label in (("missing_predecessors", "缺少前置文件"), ("pending_predecessors", "已收件待审的前置文件")):
                    if state[key]:
                        print(f"{label}：{'、'.join(state[key])}")
            print(f"工作台：{rebuild_workbench(root)}")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, BadZipFile, ParserError) as error:
        parser.exit(1, f"项目流程失败：{error}\n")


if __name__ == "__main__":
    main()
