
import json
import argparse
from pathlib import Path

from core.stage_confirm import PROJECT_KIND_ALIASES, STAGE_ALIASES
from core.standard_loader import load_standards


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_json(file_path):
    """读取 JSON 文件。"""

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def normalize_project_info(profile):
    """将人工确认的信息转换为统一内部编号。"""

    if profile.get("review_status") not in [
        "human_confirmed",
        "human_corrected"
    ]:
        raise ValueError("项目阶段尚未经过人工确认")

    raw_kind = profile.get("confirmed_project_kind")
    raw_stage = profile.get("confirmed_stage")

    project_kind = PROJECT_KIND_ALIASES.get(raw_kind)
    stage = STAGE_ALIASES.get(raw_stage)

    if not project_kind:
        raise ValueError(
            f"无法识别项目类型：{raw_kind}"
        )

    if not stage:
        raise ValueError(
            f"无法识别项目阶段：{raw_stage}"
        )

    return project_kind, stage


def filter_requirements(requirements, stage):
    """根据项目阶段和适用条件筛选条款。"""

    results = []

    for item in requirements:

        applicable_stages = item["applicable_stages"]

        # 阶段不匹配，排除
        if stage not in applicable_stages:

            status = "out_of_scope"

            reason = (
                f"当前阶段为 {stage}，"
                "该条款不适用于当前阶段"
            )

        # required 条款直接纳入
        elif item["applicability"] == "required":

            status = "in_scope"

            reason = "该条款适用于当前项目阶段"

        # conditional 条款等待确认
        else:

            status = "conditional_pending"

            reason = item.get(
                "condition",
                "需要进一步确认适用条件"
            )

        results.append({
            "requirement_id": item["requirement_id"],
            "source_standard": item["source_standard"],
            "name": item["name"],
            "description": item["description"],
            "applicability": item["applicability"],
            "status": status,
            "reason": reason,
            "review_questions": item["review_questions"],
            "evidence_requirements": item["evidence_requirements"]
        })
        if "min_issue_evidence" in item:
            results[-1]["min_issue_evidence"] = item["min_issue_evidence"]

    return results


def build_scope_profile(profile, document_type=None, *, include_substantive=True):
    """构建本次审查范围。"""

    project_kind, stage = normalize_project_info(profile)

    standard_data = load_standards(project_kind, document_type, include_substantive=include_substantive)

    results = filter_requirements(
        standard_data["requirements"],
        stage
    )

    summary = {
        "in_scope": 0,
        "out_of_scope": 0,
        "conditional_pending": 0
    }

    for item in results:
        summary[item["status"]] += 1

    return {
        "schema_version": "1.0",

        "project": {
            "project_kind": project_kind,
            "stage": stage,
            "source_file": profile.get("source_file")
        },

        "standard_versions": standard_data["standard_versions"],

        "summary": summary,

        "requirements": results,

        "ready_for_review": (
            summary["conditional_pending"] == 0
        )
    }


def main():

    parser = argparse.ArgumentParser(
        description="研发项目审查范围过滤工具"
    )

    parser.add_argument(
        "input",
        nargs="?",
        default="output/confirmed_stage_profile.json"
    )

    parser.add_argument(
        "-o",
        "--output",
        default="output/scope_filter.json"
    )

    args = parser.parse_args()

    try:

        profile = load_json(args.input)

        scope = build_scope_profile(profile)

        output_path = Path(args.output)

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with output_path.open(
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                scope,
                file,
                ensure_ascii=False,
                indent=4
            )

        print("审查范围生成成功！")

        print("\n项目类型：", scope["project"]["project_kind"])
        print("项目阶段：", scope["project"]["stage"])

        print("\n条款统计：")

        for status, count in scope["summary"].items():
            print(f"{status}: {count}")

        print("\n是否可以开始正式审查：", scope["ready_for_review"])

        print("输出文件：", output_path.resolve())

    except Exception as error:

        print(f"范围过滤失败：{error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
