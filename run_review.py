import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from core.classify import build_template_scope
from core.document_schema import validate_document
from core.document_text import build_document_text
from core.format_review import check_format
from core.review_advisories import ADVISORY_FIELDS, PROTECTED_FIELDS, REQUIRED_STAGE_ROLES, build_advisories, request_advisories
from core.review_execution import EXECUTION_FIELDS, request_execution_review
from core.review_findings import build_findings, parse_findings_response, request_findings
from core.review_gates import require_report_ready
from core.scope_filter import build_scope_profile, load_json


def render_requirement(requirement, source_label):
    requirement_id = requirement["requirement_id"]
    name = requirement["name"]
    lines = ["", f"### {requirement_id} {name}", "", f"标准来源：{source_label}"]
    if requirement["status"] == "conditional_pending":
        lines.append(f"适用性：待判断。适用条件：{requirement['reason']}")
    else:
        lines.append("适用性：必查")
    if "min_issue_evidence" in requirement:
        lines.append(f"判为问题时至少引用 {requirement['min_issue_evidence']} 处不同的原文位置。")

    lines.extend(["", requirement["description"], "", "检查问题", ""])
    lines.extend(f"- {question}" for question in requirement["review_questions"])
    lines.extend(["", "所需证据", ""])
    lines.extend(f"- {evidence}" for evidence in requirement["evidence_requirements"])
    return lines


def build_review_pack(document, scope):
    """把待审条款和可引用原文整理成 Markdown。"""
    project = scope["project"]
    summary = scope["summary"]
    lines = [
        "# 第二遍审查包",
        "",
        f"- 原文件：{project['source_file']}",
        f"- 项目类型：{project['project_kind']}",
        f"- 研发阶段：{project['stage']}",
        f"- 原文内容块：{len(document['blocks'])}",
        f"- 必查：{summary['in_scope']} 条",
        f"- 待判断适用性：{summary['conditional_pending']} 条",
        f"- 超出阶段范围：{summary['out_of_scope']} 条（详见 `scope_filter.json`）",
        "",
        "## 本次审查条款",
        "",
        "请按条款编号审查。条件条款先判断适用性。引用段落时提供内容块编号，引用表格时再提供单元格编号，程序会提取原文。",
    ]
    if summary["in_scope"] + summary["conditional_pending"] == 0:
        lines.extend(["", "当前范围没有待审条款。"])

    for requirement in scope["requirements"]:
        if requirement["status"] == "out_of_scope":
            continue

        source = requirement["source_standard"]
        version = scope["standard_versions"][source]
        lines.extend(render_requirement(requirement, f"{source} {version}"))

    if "document_type" in scope:
        template = scope["document_type"]
        lines.extend(["", "## 文档模板检查", "", f"文档类型：{template['label']}（{template['type']}）"])
        if template["evidence"] is not None:
            lines.append(f"类型识别依据：[{template['evidence']['block_id']}]")
        else:
            lines.append("文档类型由命令参数指定。")
        source_label = f"{template['label']}模板 {template['template_version']}"
        for requirement in scope["template_requirements"]:
            lines.extend(render_requirement(requirement, source_label))

    source_text = build_document_text(document, include_cell_ids=True).lstrip("\n")
    # 原文可能含 Markdown 代码围栏，外层围栏须比原文里的反引号更长。
    longest_backticks = max((len(run) for run in re.findall(r"`+", source_text)), default=0)
    fence = "`" * max(3, longest_backticks + 1)
    lines.extend(["", "## 原文内容块", "", fence, source_text, fence, ""])
    return "\n".join(lines)


def prepare_review(
    document_path, stage_profile_path, output_dir, *,
    run_model=False, model_response_path=None, document_type=None,
    run_advisories=False, run_execution=False,
):
    """准备第二遍审查包，按需执行逐条审查或校验已有答复。"""
    if run_advisories and (run_model or model_response_path is None):
        raise ValueError("--advisories-only 需配合 --model-response 指定第三步或更新的结果")
    if run_execution and (run_model or run_advisories or model_response_path is None):
        raise ValueError("--execution-only 需单独配合 --model-response 指定第四步或更新的结果")

    document = load_json(document_path)
    if not isinstance(document, dict):
        raise ValueError("结构化文档必须是 JSON 对象")
    errors = validate_document(document)
    if errors:
        raise ValueError("结构化文档校验失败：" + "；".join(errors))

    profile = load_json(stage_profile_path)
    if not isinstance(profile, dict):
        raise ValueError("阶段档案必须是 JSON 对象")
    source_name = document["metadata"]["file_name"]
    if profile.get("source_file") != source_name:
        raise ValueError(f"阶段档案来源与原文件不一致，当前原文件为 {source_name}")

    response = None
    replay = None
    if not run_model and model_response_path is not None:
        response = Path(model_response_path).read_text(encoding="utf-8-sig")
        replay = parse_findings_response(response)

    replay_has_advisories = replay is not None and (
        replay.get("schema_version") in ("1.2", "1.3") or any(field in replay for field in ADVISORY_FIELDS)
    )
    replay_has_execution = replay is not None and (
        replay.get("schema_version") == "1.3" or any(field in replay for field in EXECUTION_FIELDS)
    )
    if (run_execution or replay_has_execution) and not replay_has_advisories:
        raise ValueError("执行门禁需要第四步的项目特质和干系人轨迹")

    # 已保存的 1.0 审查结果可按历史范围复核。新答复必须包含模板检查项。
    legacy_replay = (
        document_type is None and replay is not None and not run_advisories and not replay_has_advisories
        and replay.get("schema_version") == "1.0"
        and isinstance(replay.get("project"), dict)
        and "document_type" not in replay
    )
    template_scope = {} if legacy_replay else build_template_scope(document, document_type)
    recorded_versions = replay.get("standard_versions") if replay is not None else None
    # 完整的历史结果按当时的标准复核，新审查及原始模型答复使用当前标准。
    historical = (
        replay is not None and replay.get("schema_version") in ("1.0", "1.1", "1.2", "1.3")
        and isinstance(recorded_versions, dict) and "GENERAL" in recorded_versions
        and "CONSISTENCY" not in recorded_versions and "DESIGN_REVIEW" not in recorded_versions
    )
    scope = build_scope_profile(
        profile, template_scope.get("document_type", {}).get("type"), include_substantive=not historical,
    )
    if template_scope:
        scope.update(template_scope)
        scope["schema_version"] = "1.1"
        if replay is not None and replay.get("schema_version") in ("1.1", "1.2", "1.3"):
            recorded_type = replay.get("document_type")
            if not isinstance(recorded_type, dict) or recorded_type.get("type") != scope["document_type"]["type"]:
                raise ValueError("已保存结果的文档类型与本次模板不一致，请确认文档类型后重跑")
    if run_model or run_advisories or (replay is not None and "required_stakeholder_role" in replay):
        scope["required_stakeholder_role"] = REQUIRED_STAGE_ROLES[scope["project"]["stage"]]
    pack = build_review_pack(document, scope)
    artifacts = {
        "scope_filter.json": json.dumps(scope, ensure_ascii=False, indent=4) + "\n",
        "pack.md": pack,
        "format_report.json": json.dumps(check_format(document), ensure_ascii=False, indent=4) + "\n",
    }
    if run_model:
        summary = scope["summary"]
        if scope.get("template_requirements") or summary["in_scope"] or summary["conditional_pending"]:
            response = request_findings(pack)
        else:
            response = '{"findings": []}'

    output_dir = Path(output_dir)
    if response is not None:
        if replay_has_execution and replay.get("schema_version") == "1.3":
            # 已发布的结果先检查原样，避免重新整理时悄悄补回缺失字段。
            require_report_ready(document, replay, scope)
        findings = build_findings(response, document, scope)
        if replay_has_advisories or run_model or run_advisories:
            if replay_has_advisories:
                advisory_data = replay
            else:
                print("正在生成项目特质和干系人盘查提示。", flush=True)
                advisory_data = request_advisories(pack, findings, required_role=scope.get("required_stakeholder_role"))
            findings.update(build_advisories(advisory_data, document))
            if "required_stakeholder_role" in scope:
                findings["required_stakeholder_role"] = scope["required_stakeholder_role"]
            findings["schema_version"] = "1.2"
        else:
            existing_path = output_dir / "findings.json"
            if existing_path.is_file():
                existing = load_json(existing_path)
                if isinstance(existing, dict) and any(field in existing for field in PROTECTED_FIELDS):
                    raise ValueError("输出目录已有补充审查提示，请换一个输出目录复核旧结果")
        if replay_has_execution or run_model or run_execution:
            if replay_has_execution:
                execution_data = replay
            else:
                print("正在生成逐节记录并核对三道门禁。", flush=True)
                execution_data = request_execution_review(pack, document, findings)
            if not isinstance(execution_data, dict):
                raise ValueError("逐节审查答复必须是 JSON 对象")
            findings.update({field: execution_data.get(field) for field in EXECUTION_FIELDS})
            findings["schema_version"] = "1.3"
            report = require_report_ready(document, findings, scope)
            artifacts["gate_report.json"] = json.dumps(report, ensure_ascii=False, indent=4) + "\n"
        artifacts["findings.json"] = json.dumps(findings, ensure_ascii=False, indent=4) + "\n"

    if "gate_report.json" not in artifacts and (output_dir / "gate_report.json").is_file():
        raise ValueError("输出目录已有门禁记录，请换一个输出目录保存这次结果")
    output_dir.mkdir(parents=True, exist_ok=True)

    # 先完成校验和写入，再替换输出目录中的文件。
    with TemporaryDirectory(dir=output_dir) as staging_dir:
        staged = Path(staging_dir)
        for filename, content in artifacts.items():
            (staged / filename).write_text(content, encoding="utf-8")
        for filename in artifacts:
            (staged / filename).replace(output_dir / filename)

    return scope


def main():
    parser = argparse.ArgumentParser(description="准备第二遍审查包或执行逐条审查")
    parser.add_argument("document", help="Word 解析后生成的 JSON 文件")
    parser.add_argument("--stage-profile", required=True, help="人工确认后的阶段档案 JSON")
    parser.add_argument("--document-type", help="手动确认文档类型，如 design_report、progress_report 或 final_report")
    parser.add_argument("-o", "--output-dir", default="output", help="审查包输出目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="调用配置的大模型逐条审查")
    mode.add_argument("--model-response", help="从已有答复 JSON 读取并校验逐条审查结果")
    partial = parser.add_mutually_exclusive_group()
    partial.add_argument("--advisories-only", action="store_true", help="复用 --model-response 的条款结论，仅生成补充提示")
    partial.add_argument("--execution-only", action="store_true", help="复用第四步结果，仅生成逐节记录并检查门禁")
    args = parser.parse_args()

    try:
        scope = prepare_review(
            args.document,
            args.stage_profile,
            args.output_dir,
            run_model=args.review,
            model_response_path=args.model_response,
            document_type=args.document_type,
            run_advisories=args.advisories_only,
            run_execution=args.execution_only,
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"第二遍审查失败：{error}\n")

    summary = scope["summary"]
    output_dir = Path(args.output_dir).resolve()
    print(f"审查包：{output_dir / 'pack.md'}")
    print(f"范围记录：{output_dir / 'scope_filter.json'}")
    print(
        f"必查 {summary['in_scope']} 条，待判断 {summary['conditional_pending']} 条，"
        f"排除 {summary['out_of_scope']} 条。"
    )
    if "document_type" in scope:
        template = scope["document_type"]
        print(f"文档类型：{template['label']}（{template['type']}），模板检查 {len(scope['template_requirements'])} 条。")
    elif args.model_response is not None:
        print("按旧版审查范围复核历史结果。")
    if args.review or args.model_response is not None:
        print(f"逐条校验通过：{output_dir / 'findings.json'}")
    gate_path = output_dir / "gate_report.json"
    if gate_path.is_file():
        print(f"三道门禁通过：{gate_path}")


if __name__ == "__main__":
    main()
