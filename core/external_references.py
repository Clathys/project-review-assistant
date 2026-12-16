from urllib.parse import urlsplit

from core.review_advisories import CATALOG_PATH, text_field
from core.review_findings import validate_evidence
from core.scope_filter import load_json


def check_reference(value, document):
    """核验人工提供的外部快照、逐字摘录和项目原文定位。"""
    if not isinstance(value, list):
        raise ValueError("外部资料清单必须为 JSON 列表")
    directions = load_json(CATALOG_PATH)["context_directions"]
    blocks = {block["block_id"]: block for block in document["blocks"]}
    results = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("外部资料条目必须为 JSON 对象")
        fields = {key: text_field(item, key, "外部资料") for key in (
            "title", "url", "direction", "snapshot_text", "quote", "note",
        )}
        url = urlsplit(fields["url"])
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or any(char.isspace() for char in fields["url"])):
            raise ValueError("外部资料 URL 必须是具备主机名的 HTTP(S) 地址")
        if fields["direction"] not in directions:
            raise ValueError("外部资料必须对应一个已知的项目特质方向")
        if fields["quote"] not in fields["snapshot_text"]:
            raise ValueError(f"外部资料《{fields['title']}》的引文未出现在所附快照中")
        evidence = validate_evidence(item.get("evidence"), blocks, f"外部资料《{fields['title']}》")
        if not evidence:
            raise ValueError("外部资料须关联至少一处被审文档的原文")
        results.append({**fields, "direction_label": directions[fields["direction"]], "evidence": evidence})
    return results
