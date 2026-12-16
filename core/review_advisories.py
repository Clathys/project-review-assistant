import json
from pathlib import Path

from core.review_findings import parse_review_json, validate_evidence
from core.scope_filter import load_json


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = PROJECT_ROOT / "config" / "advisory_catalog.json"
PROMPT_PATH = PROJECT_ROOT / "prompts" / "advisories_system.md"
PROTECTED_FIELDS = ("context_risks", "stakeholder_reviews")
ADVISORY_FIELDS = ("context_trace", "stakeholder_trace", *PROTECTED_FIELDS)
REQUIRED_STAGE_ROLES = {
    "planning": "project_owner",
    "design": "system_architect",
    "development": "project_owner",
    "integration_testing": "test_engineer",
    "acceptance": "quality_reviewer",
}


def text_field(entry, field, label, *, allow_empty=False):
    value = entry.get(field)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"{label} 的 {field} 缺少有效文字")
    return value.strip()


def order_trace(entries, catalog, id_key, label):
    """核对轨迹编号，按目录顺序返回，方便人对照。"""
    if not isinstance(entries, list):
        raise ValueError(f"{label}轨迹必须是列表")

    by_id = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{label}轨迹条目必须是 JSON 对象")
        code = entry.get(id_key)
        if not isinstance(code, str) or code not in catalog:
            raise ValueError(f"{label}轨迹编号无效：{code}")
        if code in by_id:
            raise ValueError(f"{label}轨迹编号重复：{code}")
        by_id[code] = entry

    missing = [code for code in catalog if code not in by_id]
    if missing:
        raise ValueError(f"{label}遗漏轨迹：{', '.join(missing)}")
    return [by_id[code] for code in catalog]


def validate_coverage(entry, allowed, blocks, label):
    coverage = entry.get("coverage")
    if coverage not in allowed:
        raise ValueError(f"{label}覆盖状态无效：{coverage}")

    sources = validate_evidence(entry.get("sources"), blocks, label)
    if coverage in ("covered", "gap") and not sources:
        raise ValueError(f"{label}缺少已查阅的原文位置")
    if coverage == "not_selected" and sources:
        raise ValueError(f"{label}未上场，查阅来源应为空")

    advice = text_field(entry, "advice", label, allow_empty=True)
    if bool(advice) != (coverage == "gap"):
        raise ValueError(f"{label}的候选提示与覆盖状态不一致，只有 gap 应填写提示")
    return {"sources": sources, "coverage": coverage, "advice": advice}


def validate_context_trace(entries, directions, blocks):
    trace = []
    for entry in order_trace(entries, directions, "direction", "项目特质"):
        direction = entry["direction"]
        label = directions[direction]
        trace.append({
            "direction": direction,
            "label": label,
            "observation": text_field(entry, "observation", label),
            "question": text_field(entry, "question", label),
            "cross_check": text_field(entry, "cross_check", label),
            **validate_coverage(entry, ("covered", "gap", "not_applicable"), blocks, label),
        })
    return trace


def validate_stakeholder_trace(entries, roles, blocks):
    trace = []
    for entry in order_trace(entries, roles, "role", "干系人"):
        role = entry["role"]
        label = roles[role]["label"]
        selected = entry.get("selected")
        if not isinstance(selected, bool):
            raise ValueError(f"{label}的 selected 必须为 true 或 false")

        assessment = text_field(entry, "assessment", label, allow_empty=not selected)
        if not selected and assessment:
            raise ValueError(f"{label}未上场，追问回答应为空")
        allowed = ("covered", "gap") if selected else ("not_selected",)
        trace.append({
            "role": role,
            "label": label,
            "selected": selected,
            "selection_reason": text_field(entry, "selection_reason", label),
            "question": roles[role]["question"],
            "assessment": assessment,
            **validate_coverage(entry, allowed, blocks, label),
        })
    return trace


def candidate_tips(trace, id_key):
    return [
        {field: entry[field] for field in (id_key, "label", "question", "advice", "sources")}
        for entry in trace if entry["coverage"] == "gap"
    ]


def build_advisories(data, document):
    """从两份轨迹构建供人工判断的提示，并核对历史提示的完整性。"""
    if not isinstance(data, dict):
        raise ValueError("补充审查答复必须是 JSON 对象")
    catalog = load_json(CATALOG_PATH)
    if "advisory_catalog_version" in data and data["advisory_catalog_version"] != catalog["version"]:
        raise ValueError("历史提示的目录版本与当前目录不一致")
    blocks = {block["block_id"]: block for block in document["blocks"]}
    context = validate_context_trace(data.get("context_trace"), catalog["context_directions"], blocks)
    stakeholders = validate_stakeholder_trace(data.get("stakeholder_trace"), catalog["stakeholder_roles"], blocks)
    result = {
        "advisory_catalog_version": catalog["version"],
        "context_trace": context,
        "stakeholder_trace": stakeholders,
        "context_risks": candidate_tips(context, "direction"),
        "stakeholder_reviews": candidate_tips(stakeholders, "role"),
    }
    for field in PROTECTED_FIELDS:
        if (field in data or data.get("schema_version") == "1.2") and data.get(field) != result[field]:
            raise ValueError(f"历史结果的 {field} 与轨迹不一致，请核对原有提示")
    return result


def request_advisories(pack, findings, *, required_role=None):
    """用原文和已完成的逐条审查摘要生成两份补充轨迹。"""
    from core.llm_client import LLMClient

    catalog = json.dumps(load_json(CATALOG_PATH), ensure_ascii=False, indent=2)
    summary = "\n".join(
        f"- {item['requirement_id']}（{item['status']}）：{item['reason']}"
        for item in findings["findings"]
    )
    response = LLMClient().chat(
        system_prompt=PROMPT_PATH.read_text(encoding="utf-8"),
        user_prompt=f"## 补充审查目录\n{catalog}\n\n本阶段固定上场角色：{required_role or '未指定'}\n\n"
        f"## 已完成的逐条审查摘要\n{summary}\n\n{pack}",
    )
    return parse_review_json(response)
