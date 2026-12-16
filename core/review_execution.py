import json
from pathlib import Path

from core.document_parser import get_heading_level
from core.review_findings import parse_review_json


PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "execution_system.md"
EXECUTION_FIELDS = ("section_reviews", "suppress")


def build_section_plan(document, findings):
    """按 Word 标题切节，并从已经核验的引文建立章节与条款的对应关系。"""
    sections = {}
    section_by_block = {}
    section_id = None
    for block in document["blocks"]:
        block_id = block["block_id"]
        is_heading = get_heading_level(block.get("style", "")) is not None
        if section_id is None or is_heading:
            section_id = block_id
            title = " > ".join(block["heading_path"]) if is_heading else "文档开头"
            sections[section_id] = {"section_id": section_id, "title": title, "requirement_ids": []}
        section_by_block[block_id] = section_id

    for finding in findings:
        requirement_id = finding["requirement_id"]
        for evidence in finding["evidence"]:
            section = sections[section_by_block[evidence["block_id"]]]
            if requirement_id not in section["requirement_ids"]:
                section["requirement_ids"].append(requirement_id)
    return sections


def check_section_reviews(records, plan):
    """分别返回 E1 章节覆盖错误和 E2 命中处理错误。"""
    if not plan:
        return ["原文没有可审章节"], []
    if not isinstance(records, list):
        return ["缺少 section_reviews 列表"], []

    coverage_errors = []
    hit_errors = []
    seen = set()
    for entry in records:
        if not isinstance(entry, dict):
            coverage_errors.append("逐节记录必须是 JSON 对象")
            continue
        section_id = entry.get("section_id")
        if not isinstance(section_id, str) or section_id not in plan:
            coverage_errors.append(f"不存在的章节编号：{section_id}")
            continue
        if section_id in seen:
            coverage_errors.append(f"章节记录重复：{section_id}")
            continue
        seen.add(section_id)

        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            hit_errors.append(f"{section_id} 缺少逐节核对说明")

        expected = plan[section_id]["requirement_ids"]
        expected_status = "hit" if expected else "no_hit"
        if entry.get("status") != expected_status:
            hit_errors.append(f"{section_id} 的命中状态应为 {expected_status}")
        ids = entry.get("requirement_ids")
        if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            hit_errors.append(f"{section_id} 的 requirement_ids 必须是条款编号列表")
        elif sorted(ids) != sorted(expected):
            expected_text = "、".join(expected) if expected else "空列表"
            hit_errors.append(f"{section_id} 的条款引用与实际引文不一致，预期 {expected_text}")

    missing = [section_id for section_id in plan if section_id not in seen]
    if missing:
        coverage_errors.append("漏审章节：" + "、".join(missing))
    return coverage_errors, hit_errors


def request_execution_review(pack, document, findings):
    """请模型补写逐节记录，并由门禁核对是否与条款引文一致。"""
    from core.llm_client import LLMClient

    plan = build_section_plan(document, findings["findings"])
    coverage = json.dumps(list(plan.values()), ensure_ascii=False, indent=2)
    response = LLMClient().chat(
        system_prompt=PROMPT_PATH.read_text(encoding="utf-8"),
        user_prompt=f"## 待核对章节与已校验的引文命中\n{coverage}\n\n{pack}",
    )
    return parse_review_json(response)
