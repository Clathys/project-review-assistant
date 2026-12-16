import argparse
import json

from core.document_parser import get_heading_level
from core.document_schema import validate_document
from core.document_text import iter_numbered_table_rows


PLACEHOLDERS = {"tbd", "待定", "待补充", "待填写", "待完善"}


def check_format(document):
    """对解析结果执行可重复、有定位的格式检查。"""
    issues = []

    def add(code, message, block, text, cell_id=None):
        evidence = {"block_id": block["block_id"], "heading_path": block["heading_path"], "quote": text}
        if cell_id is not None:
            evidence["cell_id"] = cell_id
        issues.append({"code": code, "message": message, "evidence": evidence})

    previous_level = 0
    for block in document["blocks"]:
        if block["type"] == "paragraph":
            text = block["text"]
            level = get_heading_level(block.get("style", ""))
            if level is not None:
                if level > previous_level + 1:
                    add("LAY-01", f"标题从 {previous_level or '文档开头'} 跳到 {level} 级。", block, text)
                previous_level = level
            passages = [(None, text)]
        else:
            passages = [(cell_id, text) for row in iter_numbered_table_rows(block) for cell_id, text in row.items()]
        for cell_id, text in passages:
            if text.strip().strip("[]［］【】()（）<>《》").strip().casefold() in PLACEHOLDERS:
                add("LAY-02", "保留了独立的待填写占位符。", block, text, cell_id)

    return {
        "version": "0.1",
        "issues": issues,
        "manual": ["页眉页脚、文本框、图内文字和公式的内容及排版请对照原文件核实。"],
    }


def main():
    parser = argparse.ArgumentParser(description="检查结构化文档的标题跳级和独立占位符")
    parser.add_argument("document", help="收件后的 doc.json")
    args = parser.parse_args()
    try:
        with open(args.document, encoding="utf-8") as source:
            document = json.load(source)
        errors = validate_document(document)
        if errors:
            raise ValueError("；".join(errors))
        print(json.dumps(check_format(document), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"格式检查失败：{error}\n")


if __name__ == "__main__":
    main()
