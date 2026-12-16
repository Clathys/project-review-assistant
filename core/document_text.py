def iter_numbered_table_rows(block):
    """按表格中的行列顺序给单元格编制从 1 开始的位置编号。"""
    for row_number, row in enumerate(block["rows"], start=1):
        yield {
            f"R{row_number}C{column_number}": cell["text"]
            for column_number, cell in enumerate(row["cells"], start=1)
        }


def build_document_text(document, *, include_cell_ids=False):
    """按原文顺序显示内容块编号、章节、段落和表格。"""
    lines = []
    for block in document["blocks"]:
        block_id = block["block_id"]
        heading_path = " > ".join(block.get("heading_path", []))
        lines.append(f"\n[{block_id}]")
        lines.append(f"章节：{heading_path}")

        if block["type"] == "paragraph":
            lines.append(block["text"])
        elif block["type"] == "table":
            lines.append("[表格]")
            for row in iter_numbered_table_rows(block):
                if include_cell_ids:
                    lines.append(" | ".join(f"[{cell_id}] {text}" for cell_id, text in row.items()))
                else:
                    lines.append(" | ".join(row.values()))

    return "\n".join(lines)


def get_block_passages(block):
    """返回可引用的原文片段，每个表格单元格单独处理。"""
    if block["type"] == "paragraph":
        return [block["text"]]
    if block["type"] == "table":
        return [cell["text"] for row in block["rows"] for cell in row["cells"]]
    raise ValueError(f"{block['block_id']} 的内容类型不支持")
