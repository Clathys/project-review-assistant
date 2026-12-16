
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

STANDARDS_DIR = PROJECT_ROOT / "standards"


# 项目类型与标准文件的对应关系
STANDARD_MAPPING = {
    "embedded": [
        "general.json",
        "embedded.json"
    ],
    "artificial_intelligence": [
        "general.json",
        "artificial_intelligence.json"
    ],
    "embedded_ai": [
        "general.json",
        "embedded.json",
        "artificial_intelligence.json",
        "embedded_ai.json"
    ]
}


def load_standard(file_name):
    """读取一份标准 JSON。"""

    file_path = STANDARDS_DIR / file_name

    if not file_path.exists():
        raise FileNotFoundError(
            f"找不到标准文件：{file_path}"
        )

    with file_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    validate_standard(data, file_name)

    return data


def validate_standard(data, file_name):
    """检查标准文件结构。"""

    if not isinstance(data, dict):
        raise ValueError(f"{file_name} 必须是 JSON 对象")

    required_fields = [
        "standard_id",
        "standard_version",
        "requirements"
    ]

    for field in required_fields:
        if field not in data:
            raise ValueError(
                f"{file_name} 缺少字段：{field}"
            )

    if not isinstance(data["requirements"], list):
        raise ValueError(
            f"{file_name} 的 requirements 必须是列表"
        )

    seen_ids = set()

    for item in data["requirements"]:

        if not isinstance(item, dict):
            raise ValueError("审查条款必须是 JSON 对象")

        required_item_fields = [
            "requirement_id",
            "name",
            "description",
            "applicability",
            "applicable_stages",
            "review_questions",
            "evidence_requirements"
        ]

        for field in required_item_fields:
            if field not in item:
                raise ValueError(
                    f"{file_name} 的条款缺少字段：{field}"
                )

        requirement_id = item["requirement_id"]

        if requirement_id in seen_ids:
            raise ValueError(
                f"{file_name} 存在重复编号：{requirement_id}"
            )

        seen_ids.add(requirement_id)

        if item["applicability"] not in [
            "required",
            "conditional"
        ]:
            raise ValueError(
                f"{requirement_id} 的 applicability 不合法"
            )

        if not isinstance(item["applicable_stages"], list):
            raise ValueError(
                f"{requirement_id} 的 applicable_stages 必须是列表"
            )
        if "min_issue_evidence" in item:
            minimum = item["min_issue_evidence"]
            if type(minimum) is not int or minimum < 1:
                raise ValueError(f"{file_name} 的 {requirement_id} 最低问题证据数必须是正整数")


def load_standards(project_kind, document_type=None, *, include_substantive=True):
    """根据项目类型加载对应标准。"""

    if project_kind not in STANDARD_MAPPING:
        raise ValueError(
            f"暂不支持的项目类型：{project_kind}"
        )

    file_names = list(STANDARD_MAPPING[project_kind])
    if include_substantive:
        file_names.append("consistency.json")
        if document_type == "design_report":
            file_names.append("design_review.json")

    all_requirements = []
    standard_versions = {}

    for file_name in file_names:

        standard = load_standard(file_name)

        standard_versions[standard["standard_id"]] = (
            standard["standard_version"]
        )

        for requirement in standard["requirements"]:

            # 记录条款来源
            requirement = requirement.copy()

            requirement["source_standard"] = (
                standard["standard_id"]
            )

            all_requirements.append(requirement)

    # 检查跨文件重复编号
    ids = [
        item["requirement_id"]
        for item in all_requirements
    ]

    if len(ids) != len(set(ids)):
        raise ValueError("不同标准文件之间存在重复条款编号")

    return {
        "requirements": all_requirements,
        "standard_versions": standard_versions
    }
