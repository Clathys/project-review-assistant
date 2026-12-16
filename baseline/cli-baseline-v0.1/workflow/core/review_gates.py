import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from core.document_schema import validate_document
from core.review_advisories import (
    CATALOG_PATH, candidate_tips, order_trace, validate_context_trace, validate_stakeholder_trace,
)
from core.review_execution import build_section_plan, check_section_reviews
from core.review_findings import build_findings
from core.scope_filter import load_json


def check_advisory_gate(findings, catalog, blocks, *, stakeholder=False):
    if findings.get("advisory_catalog_version") != catalog["version"]:
        raise ValueError("补充审查目录版本缺失或不一致")
    if stakeholder:
        trace_key, tip_key, id_key = "stakeholder_trace", "stakeholder_reviews", "role"
        trace = validate_stakeholder_trace(findings.get(trace_key), catalog["stakeholder_roles"], blocks)
    else:
        trace_key, tip_key, id_key = "context_trace", "context_risks", "direction"
        trace = validate_context_trace(findings.get(trace_key), catalog["context_directions"], blocks)

    if findings.get(trace_key) != trace:
        raise ValueError(f"{trace_key} 的已保存字段或原文位置不完整，请核对轨迹")
    if findings.get(tip_key) != candidate_tips(trace, id_key):
        raise ValueError(f"{tip_key} 与查阅轨迹不一致，请核对候选提示")


def check_suppress(findings, scope):
    suppress = findings.get("suppress")
    if not isinstance(suppress, list):
        raise ValueError("suppress 必须是模板条款编号列表，无抑制项时填写空列表")
    template_ids = {item["requirement_id"] for item in scope.get("template_requirements", [])}
    for code in suppress:
        if not isinstance(code, str) or not re.fullmatch(r"FMT-[0-9]{2}", code) or code not in template_ids:
            raise ValueError(f"非法抑制项：{code}。只允许本次审查选中的 FMT-xx")
    if len(suppress) != len(set(suppress)):
        raise ValueError("suppress 含有重复的模板条款编号")


def check_context_directions(findings, catalog):
    order_trace(findings.get("context_trace"), catalog["context_directions"], "direction", "项目特质")


def check_selected_roles(findings, catalog, scope):
    roles = catalog["stakeholder_roles"]
    trace = order_trace(findings.get("stakeholder_trace"), roles, "role", "干系人")
    required_role = scope.get("required_stakeholder_role")
    if findings.get("required_stakeholder_role") != required_role:
        raise ValueError("固定上场角色与本次审查范围不一致")
    if required_role and not any(entry["role"] == required_role and entry.get("selected") is True for entry in trace):
        raise ValueError(f"本阶段固定角色 {required_role} 必须上场")
    for entry in trace:
        role = entry["role"]
        selected = entry.get("selected")
        if not isinstance(selected, bool):
            raise ValueError(f"{role} 缺少有效的角色选任记录")
        if not selected:
            continue
        assessment = entry.get("assessment")
        if entry.get("question") != roles[role]["question"] or not isinstance(assessment, str) or not assessment.strip():
            raise ValueError(f"上场角色 {role} 缺少固定追问或回答")
        if entry.get("coverage") not in ("covered", "gap") or not isinstance(entry.get("sources"), list) or not entry["sources"]:
            raise ValueError(f"上场角色 {role} 缺少覆盖判断或查阅来源")


def check_result(check, *args, **kwargs):
    try:
        check(*args, **kwargs)
    except ValueError as error:
        return {"passed": False, "errors": [str(error)]}
    return {"passed": True, "errors": []}


def run_review_gates(document, findings, scope):
    """从原文、范围和最终结果重跑三个门禁。"""
    if not all(isinstance(item, dict) for item in (document, findings, scope)):
        raise ValueError("原文、审查结果和范围都必须是 JSON 对象")
    document_errors = validate_document(document)
    if document_errors:
        raise ValueError("结构化文档校验失败：" + "；".join(document_errors))
    if scope["project"]["source_file"] != document["metadata"]["file_name"]:
        raise ValueError("审查范围与原文件不一致")

    catalog = load_json(CATALOG_PATH)
    blocks = {block["block_id"]: block for block in document["blocks"]}
    context = check_result(check_advisory_gate, findings, catalog, blocks)
    stakeholders = check_result(check_advisory_gate, findings, catalog, blocks, stakeholder=True)

    clause_errors = []
    try:
        checked = build_findings(json.dumps(findings, ensure_ascii=False), document, scope)
        for field in ("project", "document_type", "standard_versions", "summary", "findings"):
            if findings.get(field) != checked.get(field):
                clause_errors.append(f"{field} 与已核验的原文和审查范围不一致")
        plan = build_section_plan(document, checked["findings"])
    except ValueError as error:
        clause_errors.append(str(error))
        plan = build_section_plan(document, [])

    coverage_errors, hit_errors = check_section_reviews(findings.get("section_reviews"), plan)
    e2_errors = clause_errors or hit_errors
    checks = {
        "E1": {"passed": not coverage_errors, "errors": coverage_errors},
        "E2": {"passed": not e2_errors, "errors": e2_errors},
        "E3": check_result(check_suppress, findings, scope),
        "E4": check_result(check_context_directions, findings, catalog),
        "E5": check_result(check_selected_roles, findings, catalog, scope),
    }
    gates = {
        "context_gate": context,
        "stakeholder_gate": stakeholders,
        "execution_gate": {"passed": all(item["passed"] for item in checks.values()), "checks": checks},
    }
    return {
        "source_file": document["metadata"]["file_name"],
        "section_count": len(plan),
        "passed": all(gate["passed"] for gate in gates.values()),
        "gates": gates,
    }


def format_gate_errors(report):
    for name, result in report["gates"].items():
        for error in result.get("errors", []):
            yield f"{name}：{error}"
        for code, check in result.get("checks", {}).items():
            for error in check["errors"]:
                yield f"{name} {code}：{error}"


def require_report_ready(document, findings, scope):
    """给后续报告入口使用，实时校验，失败时不给出可发布结果。"""
    report = run_review_gates(document, findings, scope)
    if not report["passed"]:
        raise ValueError("报告门禁未通过：\n" + "\n".join(format_gate_errors(report)))
    return report


def main():
    parser = argparse.ArgumentParser(description="离线检查审查结果的三道报告门禁")
    parser.add_argument("document", type=Path, help="Word 解析后的 doc.json")
    parser.add_argument("findings", type=Path, help="带逐节和补充轨迹的 findings.json")
    parser.add_argument("scope", type=Path, help="同次审查的 scope_filter.json")
    parser.add_argument("-o", "--output", type=Path, default=Path("output/gate_report.json"))
    args = parser.parse_args()

    try:
        inputs = (args.document, args.findings, args.scope)
        if args.output.resolve() in {path.resolve() for path in inputs}:
            raise ValueError("门禁报告的输出路径必须与输入文件不同")
        report = run_review_gates(*(load_json(path) for path in inputs))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output.parent) as staging_dir:
            staged = Path(staging_dir) / "gate_report.json"
            staged.write_text(json.dumps(report, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
            staged.replace(args.output)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"门禁检查失败：{error}\n")

    print(f"门禁记录：{args.output.resolve()}")
    if not report["passed"]:
        parser.exit(1, "报告门禁未通过：\n" + "\n".join(format_gate_errors(report)) + "\n")
    print(f"三道门禁通过，核对了 {report['section_count']} 个章节。")


if __name__ == "__main__":
    main()
