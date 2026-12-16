
import argparse
import json
from pathlib import Path

# 中文名称和标准编号都可作为人工输入。
PROJECT_KIND_ALIASES = {
    "单片机": "embedded",
    "单片机项目": "embedded",
    "embedded": "embedded",
    "人工智能": "artificial_intelligence",
    "AI项目": "artificial_intelligence",
    "artificial_intelligence": "artificial_intelligence",
    "单片机与人工智能协同研发项目": "embedded_ai",
    "单片机+AI": "embedded_ai",
    "embedded_ai": "embedded_ai",
}

STAGE_ALIASES = {
    "立项与可行性": "planning",
    "planning": "planning",
    "需求与方案设计": "design",
    "design": "design",
    "开发与实现": "development",
    "正在开发和实现": "development",
    "development": "development",
    "集成与测试": "integration_testing",
    "integration_testing": "integration_testing",
    "验收与结题": "acceptance",
    "acceptance": "acceptance",
}


def load_profile(file_path):
    """读取 AI 生成的阶段判断结果。"""

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_profile(profile, file_path):
    """保存人工确认后的阶段信息。"""

    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    with file_path.open("w", encoding="utf-8") as file:
        json.dump(
            profile,
            file,
            ensure_ascii=False,
            indent=4
        )


def choose_value(label, aliases):
    """要求人工选择范围筛选能识别的类型或阶段。"""
    options = ", ".join(dict.fromkeys(aliases.values()))
    while True:
        answer = input(f"{label}（{options}）：").strip()
        value = aliases.get(answer)
        if value is not None:
            return value
        print(f"无法识别{label}，请从提示的编号中选择。")


def confirmed_profile(profile, project_kind, stage, *, corrected):
    return {
        **profile,
        "review_status": "human_corrected" if corrected else "human_confirmed",
        "confirmed_project_kind": project_kind,
        "confirmed_stage": stage,
        "scope_status": "not_configured",
    }


def confirm_stage(input_path, output_path):
    """人工确认项目类型和阶段。"""

    profile = load_profile(input_path)

    print("\n========== AI 阶段识别结果 ==========")

    print(f"项目类型：{profile['project_kind']}")
    print(f"项目阶段：{profile['stage']}")
    print(f"置信度：{profile['confidence']}")

    print("\n判断理由：")
    print(profile["reasoning"])

    print("\n证据：")

    for item in profile["evidence"]:
        print(f"\n内容块：{item['block_id']}")
        print(f"引用：{item['quote']}")
        print(f"理由：{item['reason']}")

    print("\n====================================")

    confirm = input(
        "\n是否确认 AI 的判断？(y/n)："
    ).strip().lower()

    if confirm not in {"y", "n"}:
        print("输入无效，未保存确认结果。")
        return

    project_kind = None
    stage = None
    if confirm == "y":
        raw_kind = profile["project_kind"]
        raw_stage = profile["stage"]
        if isinstance(raw_kind, str):
            project_kind = PROJECT_KIND_ALIASES.get(raw_kind.strip())
        if isinstance(raw_stage, str):
            stage = STAGE_ALIASES.get(raw_stage.strip())

    corrected = project_kind is None or stage is None
    if corrected:
        print("\n请为待确认项选择标准编号，也可输入已有的中文名称。")
        if project_kind is None:
            project_kind = choose_value("项目类型", PROJECT_KIND_ALIASES)
        if stage is None:
            stage = choose_value("项目阶段", STAGE_ALIASES)
    profile = confirmed_profile(profile, project_kind, stage, corrected=corrected)
    save_profile(profile, output_path)

    print("\n人工确认完成！")
    print(f"项目类型：{profile['confirmed_project_kind']}")
    print(f"项目阶段：{profile['confirmed_stage']}")
    print(f"输出文件：{Path(output_path).resolve()}")


def main():
    parser = argparse.ArgumentParser(description="人工确认研发项目类型和阶段")
    parser.add_argument("input", nargs="?", default="output/stage_profile.json")
    parser.add_argument("-o", "--output", default="output/confirmed_stage_profile.json")
    args = parser.parse_args()

    try:
        confirm_stage(args.input, args.output)

    except Exception as error:
        print(f"确认失败：{error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
