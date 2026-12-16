from pathlib import Path

from core.scope_filter import load_json


TEMPLATE_CATALOG = Path(__file__).resolve().parent.parent / "standards" / "document_templates.json"


def find_cover_matches(document, templates):
    """只从开头连续的短段落寻找标题标识。"""
    matches = {}
    for block in document["blocks"][:3]:
        if block["type"] != "paragraph" or len(block["text"]) > 100:
            break
        for document_type, template in templates.items():
            if document_type not in matches and any(
                marker in block["text"] for marker in template["title_markers"]
            ):
                matches[document_type] = {
                    "block_id": block["block_id"],
                    "text": block["text"],
                }
    return matches


def build_template_scope(document, document_type=None):
    """确认文档类型，并选出只由该类型决定的模板检查项。"""
    catalog = load_json(TEMPLATE_CATALOG)
    templates = catalog["templates"]
    options = "、".join(f"{key}（{item['label']}）" for key, item in templates.items())
    if document_type is not None:
        if document_type not in templates:
            raise ValueError(f"文档类型无效：{document_type}。可选 {options}")
        source = "manual"
        evidence = None
    else:
        matches = find_cover_matches(document, templates)
        if len(matches) != 1:
            reason = "封面未找到明确的类型标题" if not matches else "封面匹配多个文档类型"
            raise ValueError(f"{reason}，请用 --document-type 确认：{options}")
        document_type, evidence = next(iter(matches.items()))
        source = "title"

    template = templates[document_type]
    return {
        "document_type": {
            "type": document_type,
            "label": template["label"],
            "source": source,
            "evidence": evidence,
            "template_version": catalog["version"],
        },
        "template_requirements": [dict(item, status="in_scope") for item in template["requirements"]],
    }
