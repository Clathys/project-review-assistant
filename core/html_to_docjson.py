from datetime import datetime, timezone
from pathlib import Path

from lxml import html

from core.document_parser import add_structure
from core.document_schema import validate_document


def visible_text(element):
    return " ".join(element.text_content().split())


def read_table(element):
    rows = []
    for row_index, row in enumerate(element.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr")):
        cells = [
            {"cell_index": index, "text": visible_text(cell)}
            for index, cell in enumerate(row.xpath("./th | ./td"))
        ]
        rows.append({"row_index": row_index, "cells": cells})
    return {"type": "table", "rows": rows}


def parse_editor_html(html_path, source_name):
    """把编辑器导出的本地 HTML 转成与 Word 解析相同的内容块。"""
    raw = Path(html_path).read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw
    tree = html.fromstring(content, parser=html.HTMLParser(no_network=True))
    for element in tree.xpath(".//script | .//style | .//head"):
        element.drop_tree()
    for element in tree.xpath(".//br"):
        element.tail = "\n" + (element.tail or "")

    blocks = []
    nodes = tree.xpath("descendant-or-self::*[self::h1 or self::h2 or self::h3 or self::h4 or self::h5 or self::h6 or self::p or self::li or self::table]")
    for element in nodes:
        if element.xpath("ancestor::table | ancestor::li"):
            continue
        if element.tag == "table":
            table = read_table(element)
            if table["rows"]:
                blocks.append(table)
            continue
        text = visible_text(element)
        if text:
            style = f"Heading {element.tag[1]}" if element.tag.startswith("h") else "Normal"
            blocks.append({"type": "paragraph", "style": style, "text": text})

    if not blocks:
        raise ValueError("编辑器 HTML 中没有可审查的标题、段落或表格")
    document = {
        "schema_version": "1.0",
        "metadata": {
            "file_name": source_name,
            "file_type": "doc",
            "parsed_at": datetime.now(timezone.utc).isoformat(),
            "block_count": len(blocks),
        },
        "blocks": add_structure(blocks),
    }
    errors = validate_document(document)
    if errors:
        raise ValueError("编辑器 HTML 转换结果无效：" + "；".join(errors))
    return document
