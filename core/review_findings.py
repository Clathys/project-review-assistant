import json
import re
from pathlib import Path

from core.document_text import get_block_passages, iter_numbered_table_rows


APPLICABILITY_BY_STATUS = {
    "satisfied": {"applicable"},
    "issue": {"applicable"},
    "insufficient_evidence": {"applicable", "undetermined"},
    "not_applicable": {"not_applicable"},
}
PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "review_system.md"


def resolve_evidence_quote(item, block, requirement_id):
    """按证据位置取原文，并逐字核对显式提供的旧格式引文。"""
    block_id = block["block_id"]
    if "cell_id" in item:
        cell_id = item["cell_id"]
        if block["type"] != "table" or not isinstance(cell_id, str):
            raise ValueError(f"{requirement_id} 的 {block_id} 单元格编号无效：{cell_id}")
        passage = next((row[cell_id] for row in iter_numbered_table_rows(block) if cell_id in row), None)
        if passage is None:
            raise ValueError(f"{requirement_id} 引用了不存在的单元格：{block_id} {cell_id}")
        passages = [passage]
    else:
        if block["type"] == "table" and "quote" not in item:
            raise ValueError(f"{requirement_id} 的表格 {block_id} 缺少单元格编号")
        passages = get_block_passages(block)

    quote = item.get("quote", passages[0] if passages else "")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError(f"{requirement_id} 的 {block_id} 缺少有效引文")
    if not any(quote in passage for passage in passages):
        raise ValueError(f"{requirement_id} 的 {block_id} 引文与原文不一致")
    return quote


def validate_evidence(evidence, blocks, requirement_id):
    if not isinstance(evidence, list):
        raise ValueError(f"{requirement_id} 的 evidence 必须是列表")

    validated = []
    for item in evidence:
        if not isinstance(item, dict):
            raise ValueError(f"{requirement_id} 的证据条目必须是 JSON 对象")

        block_id = item.get("block_id")
        if not isinstance(block_id, str) or block_id not in blocks:
            raise ValueError(f"{requirement_id} 引用了不存在的内容块：{block_id}")

        block = blocks[block_id]
        entry = {
            "block_id": block_id,
            "heading_path": block["heading_path"],
            "quote": resolve_evidence_quote(item, block, requirement_id),
        }
        if "cell_id" in item:
            entry["cell_id"] = item["cell_id"]
        validated.append(entry)
    return validated


def parse_review_json(response):
    """解析纯 JSON 或以单个代码块包裹的模型答复。"""
    fenced = re.fullmatch(
        r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*",
        response,
        re.DOTALL | re.IGNORECASE,
    )
    try:
        return json.loads(fenced.group(1) if fenced else response)
    except json.JSONDecodeError as error:
        raise ValueError(f"审查答复不是合法 JSON（第 {error.lineno} 行、第 {error.colno} 列）") from error


def parse_findings_response(response):
    """读取模型答复或已保存的 JSON 审查结果。"""
    data = parse_review_json(response)
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise ValueError("审查答复必须是含 findings 列表的 JSON 对象")
    return data


def build_findings(response, document, scope):
    """用筛选结果和原文校验答复，并补入程序确定的统计与证据位置。"""
    data = parse_findings_response(response)

    requirements = {
        item["requirement_id"]: item
        for item in scope["requirements"]
        if item["status"] in {"in_scope", "conditional_pending"}
    }
    for item in scope.get("template_requirements", []):
        requirement_id = item["requirement_id"]
        if requirement_id in requirements:
            raise ValueError(f"待审条款编号重复：{requirement_id}")
        requirements[requirement_id] = item
    blocks = {block["block_id"]: block for block in document["blocks"]}
    findings = {}
    summary = dict.fromkeys(APPLICABILITY_BY_STATUS, 0)

    for item in data["findings"]:
        if not isinstance(item, dict):
            raise ValueError("每条审查结果必须是 JSON 对象")

        requirement_id = item.get("requirement_id")
        if not isinstance(requirement_id, str) or requirement_id not in requirements:
            raise ValueError(f"条款超出本次审查范围或编号无效：{requirement_id}")
        if requirement_id in findings:
            raise ValueError(f"条款审查结果重复：{requirement_id}")

        status = item.get("status")
        if not isinstance(status, str) or status not in APPLICABILITY_BY_STATUS:
            raise ValueError(f"{requirement_id} 的审查结论无效：{status}")
        applicability = item.get("applicability")
        if not isinstance(applicability, str) or applicability not in APPLICABILITY_BY_STATUS[status]:
            raise ValueError(f"{requirement_id} 的适用性与审查结论不一致")
        if requirements[requirement_id]["status"] == "in_scope" and applicability != "applicable":
            raise ValueError(f"{requirement_id} 是必查条款，适用性必须为 applicable")

        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{requirement_id} 缺少判断理由")
        suggestion = item.get("suggestion")
        if not isinstance(suggestion, str):
            raise ValueError(f"{requirement_id} 的 suggestion 必须是字符串")
        if status in {"issue", "insufficient_evidence"} and not suggestion.strip():
            raise ValueError(f"{requirement_id} 缺少修改或补证建议")

        evidence = validate_evidence(item.get("evidence"), blocks, requirement_id)
        if status != "insufficient_evidence" and not evidence:
            raise ValueError(f"{requirement_id} 缺少支持审查结论的原文证据")
        min_issue_evidence = requirements[requirement_id].get("min_issue_evidence", 1)
        if status == "issue" and min_issue_evidence > 1:
            if any(blocks[entry["block_id"]]["type"] == "table" and "cell_id" not in entry for entry in evidence):
                raise ValueError(f"{requirement_id} 的表格证据必须给出单元格编号")
            locations = {(entry["block_id"], entry.get("cell_id")) for entry in evidence}
            if len(locations) < min_issue_evidence:
                raise ValueError(f"{requirement_id} 判为问题时至少需要 {min_issue_evidence} 处不同的原文位置")

        findings[requirement_id] = {
            "requirement_id": requirement_id,
            "applicability": applicability,
            "status": status,
            "reason": reason,
            "suggestion": suggestion,
            "evidence": evidence,
        }
        summary[status] += 1

    missing = [requirement_id for requirement_id in requirements if requirement_id not in findings]
    if missing:
        raise ValueError("遗漏待审条款：" + ", ".join(missing))

    result = {
        "schema_version": "1.0",
        "project": scope["project"],
        "standard_versions": scope["standard_versions"],
        "summary": summary,
        "findings": [findings[requirement_id] for requirement_id in requirements],
    }
    if "document_type" in scope:
        result["schema_version"] = "1.1"
        result["document_type"] = scope["document_type"]
    return result


def request_findings(pack):
    """把已准备好的审查包交给项目配置的模型。"""
    from core.llm_client import LLMClient

    return LLMClient().chat(
        user_prompt=pack,
        system_prompt=PROMPT_PATH.read_text(encoding="utf-8"),
    )
