import re

from core.document_schema import validate_document

from pathlib import Path
from datetime import datetime, timezone
import json
import argparse

from docx import Document
from docx.text.paragraph import Paragraph
from docx.table import Table
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl


def iter_document_blocks(document):
    """
    按照原始顺序遍历 Word 文档中的段落和表格。
    """
    body = document.element.body

    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)

        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


def extract_paragraph(paragraph, block_index):
    """
    提取一个段落的信息。
    """
    style_name = paragraph.style.name if paragraph.style else "Normal"

    return {
        "type": "paragraph",
        "block_index": block_index,
        "style": style_name,
        "text": paragraph.text.strip()
    }


def get_heading_level(style_name):
    """
    获取 Word 标题级别。
    Heading 1 -> 1
    Heading 2 -> 2
    其他样式 -> None
    """
    match = re.fullmatch(r"Heading ([1-9])", style_name)

    if match:
        return int(match.group(1))

    return None


def add_structure(blocks):
    """
    为内容块添加唯一 ID 和章节路径。
    """

    heading_stack = []

    for index, block in enumerate(blocks):

        block["block_id"] = f"B{index + 1:04d}"

        block["block_index"] = index

        block["heading_path"] = list(heading_stack)

        if block["type"] == "paragraph":

            level = get_heading_level(block.get("style", ""))

            if level is not None:

                heading_stack = heading_stack[:level - 1]

                heading_stack.append(block["text"])

                block["heading_path"] = list(heading_stack)

    return blocks


def extract_table(table, block_index):
    """
    提取一个表格的信息。
    """
    rows = []

    for row_index, row in enumerate(table.rows):
        cells = []

        for cell_index, cell in enumerate(row.cells):
            cells.append({
                "cell_index": cell_index,
                "text": cell.text.strip()
            })

        rows.append({
            "row_index": row_index,
            "cells": cells
        })

    return {
        "type": "table",
        "block_index": block_index,
        "rows": rows
    }


def parse_docx(file_path):
    """
    读取 Word 文件，并转换为标准结构化数据。
    """

    file_path = Path(file_path)

    if not file_path.exists():
        raise FileNotFoundError(f"找不到文件：{file_path}")

    if file_path.suffix.lower() != ".docx":
        raise ValueError("当前版本只支持 .docx 文件")

    document = Document(str(file_path))

    blocks = []

    for block_index, block in enumerate(iter_document_blocks(document)):

        if isinstance(block, Paragraph):
            data = extract_paragraph(block, block_index)

            if not data["text"]:
                continue

        elif isinstance(block, Table):
            data = extract_table(block, block_index)

        else:
            continue

        blocks.append(data)

    # 添加结构信息
    blocks = add_structure(blocks)

    result = {
        "schema_version": "1.0",

        "metadata": {
            "file_name": file_path.name,
            "file_type": "docx",
            "parsed_at": datetime.now(timezone.utc).isoformat(),
            "block_count": len(blocks)
        },

        "blocks": blocks
    }

    # 验证数据结构
    errors = validate_document(result)

    if errors:
        raise ValueError(
            "文档数据结构验证失败：\n"
            + "\n".join(errors)
        )

    return result


def save_json(data, output_path):
    """
    将解析结果保存为 JSON 文件。
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(
            data,
            file,
            ensure_ascii=False,
            indent=4
        )

    print(f"解析完成！")
    print(f"输出文件：{output_path.resolve()}")
    print(f"内容块数量：{data['metadata']['block_count']}")


def main():
    parser = argparse.ArgumentParser(
        description="研发项目文档解析工具"
    )

    parser.add_argument(
        "input",
        help="需要解析的 Word 文件路径"
    )

    parser.add_argument(
        "-o",
        "--output",
        help="JSON 输出路径"
    )

    args = parser.parse_args()

    input_path = Path(args.input)

    output_path = (
        Path(args.output)
        if args.output
        else Path("output") / f"{input_path.stem}.json"
    )

    try:
        data = parse_docx(input_path)
        save_json(data, output_path)

    except Exception as error:
        print(f"解析失败：{error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
