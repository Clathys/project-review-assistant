
import json
import argparse
from pathlib import Path

from core.document_text import build_document_text, get_block_passages
from core.llm_client import LLMClient


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_json(file_path):
    """读取 JSON 文件。"""

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def load_prompt():
    """读取阶段识别提示词。"""

    prompt_path = PROJECT_ROOT / "prompts" / "stage_probe_system.md"

    return prompt_path.read_text(encoding="utf-8")


def validate_stage_result(result, document):
    """检查模型结果及其原文证据。"""

    if not isinstance(result, dict):
        raise ValueError("模型结果必须是 JSON 对象")

    required_fields = [
        "project_kind",
        "stage",
        "confidence",
        "reasoning",
        "evidence",
        "uncertainties"
    ]

    for field in required_fields:
        if field not in result:
            raise ValueError(f"模型结果缺少字段：{field}")

    for field in ("project_kind", "stage", "reasoning"):
        if not isinstance(result[field], str) or not result[field].strip():
            raise ValueError(f"{field} 必须是非空文字")

    if not isinstance(result["confidence"], (int, float)):
        raise ValueError("confidence 必须是数字")

    if not 0 <= result["confidence"] <= 1:
        raise ValueError("confidence 必须在 0 到 1 之间")

    if not isinstance(result["evidence"], list):
        raise ValueError("evidence 必须是列表")

    if not isinstance(result["uncertainties"], list):
        raise ValueError("uncertainties 必须是列表")

    # 建立原文内容块索引
    block_map = {
        block["block_id"]: block
        for block in document["blocks"]
    }

    for item in result["evidence"]:

        if not isinstance(item, dict):
            raise ValueError("证据条目必须是 JSON 对象")

        block_id = item.get("block_id")
        quote = item.get("quote")

        if not isinstance(block_id, str) or block_id not in block_map:
            raise ValueError(
                f"模型引用了不存在的内容块：{block_id}"
            )

        if not isinstance(quote, str) or not quote.strip():
            raise ValueError(
                f"{block_id} 缺少有效的原文引用"
            )

        source_text = "\n".join(get_block_passages(block_map[block_id]))

        if quote not in source_text:
            raise ValueError(
                f"{block_id} 的引用与原文不一致：{quote}"
            )

    return result


def run_stage_probe(doc_path, output_path):
    """执行第一遍：项目阶段识别。"""

    document = load_json(doc_path)

    # 生成模型可阅读的文档文本
    document_text = build_document_text(document)

    # 加载系统提示词
    system_prompt = load_prompt()

    user_prompt = f"""
请分析以下研发项目文档。

请判断项目类型和当前阶段，并提供原文证据。

文档名称：
{document["metadata"]["file_name"]}

文档内容：
{document_text}
"""

    # 调用 DeepSeek
    llm = LLMClient()

    response = llm.chat(
        system_prompt=system_prompt,
        user_prompt=user_prompt
    )

    # 解析模型返回的 JSON
    try:
        result = json.loads(response)

    except json.JSONDecodeError as error:
        raise ValueError(
            "模型没有返回合法 JSON，请检查模型回答：\n"
            + response
        ) from error

    profile = build_stage_profile(result, document)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:

        json.dump(
            profile,
            file,
            ensure_ascii=False,
            indent=4
        )

    print("项目阶段识别完成！")
    print(f"项目类型：{profile['project_kind']}")
    print(f"项目阶段：{profile['stage']}")
    print(f"置信度：{profile['confidence']}")
    print(f"输出文件：{output_path.resolve()}")


def build_stage_profile(result, document):
    result = validate_stage_result(result, document)
    return {
        "schema_version": "1.0",
        "source_file": document["metadata"]["file_name"],
        "project_kind": result["project_kind"],
        "stage": result["stage"],
        "confidence": result["confidence"],
        "reasoning": result["reasoning"],
        "evidence": result["evidence"],
        "uncertainties": result["uncertainties"],
        "review_status": "pending_human_confirmation",
        "scope_status": "not_configured",
    }


def main():

    parser = argparse.ArgumentParser(
        description="研发项目阶段识别工具"
    )

    parser.add_argument(
        "input",
        help="解析后的 doc.json 路径"
    )

    parser.add_argument(
        "-o",
        "--output",
        default="output/stage_profile.json",
        help="阶段识别结果输出路径"
    )

    args = parser.parse_args()

    try:

        run_stage_probe(
            args.input,
            args.output
        )

    except Exception as error:

        print(f"阶段识别失败：{error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
