
def validate_document(data):
    """
    检查解析结果是否符合文档数据规范。
    返回所有发现的问题。
    """

    errors = []

    # 检查顶层字段
    required_fields = [
        "schema_version",
        "metadata",
        "blocks"
    ]

    for field in required_fields:
        if field not in data:
            errors.append(f"缺少顶层字段：{field}")

    if errors:
        return errors

    # 检查版本
    if data["schema_version"] != "1.0":
        errors.append("不支持的 schema_version")

    # 检查 metadata
    metadata = data["metadata"]

    for field in ["file_name", "file_type", "block_count"]:
        if field not in metadata:
            errors.append(f"metadata 缺少字段：{field}")

    # 检查 blocks
    blocks = data["blocks"]

    if not isinstance(blocks, list):
        errors.append("blocks 必须是列表")
        return errors

    if metadata.get("block_count") != len(blocks):
        errors.append("block_count 与实际内容块数量不一致")

    seen_ids = set()

    for index, block in enumerate(blocks):

        required_block_fields = [
            "block_id",
            "block_index",
            "type",
            "heading_path"
        ]

        for field in required_block_fields:
            if field not in block:
                errors.append(
                    f"第 {index} 个内容块缺少字段：{field}"
                )

        if "block_id" not in block:
            continue

        block_id = block["block_id"]

        if block_id in seen_ids:
            errors.append(f"重复的 block_id：{block_id}")

        seen_ids.add(block_id)

        if block.get("block_index") != index:
            errors.append(
                f"{block_id} 的 block_index 不正确"
            )

        if block.get("type") == "paragraph":
            if "text" not in block:
                errors.append(f"{block_id} 缺少 text")

        elif block.get("type") == "table":
            if "rows" not in block:
                errors.append(f"{block_id} 缺少 rows")

        else:
            errors.append(
                f"{block_id} 的 type 不合法"
            )

    return errors
