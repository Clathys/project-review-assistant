from html import escape
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from core.design_test_review import STATUS_LABELS as CHAIN_STATUS_LABELS
from core.closure_review import CHANGE_LABELS, RESULT_LABELS
from core.format_review import check_format


STATUS_LABELS = {
    "satisfied": "已满足",
    "issue": "发现问题",
    "insufficient_evidence": "证据不足",
    "not_applicable": "不适用",
}
PROJECT_LABELS = {
    "embedded": "嵌入式项目",
    "artificial_intelligence": "人工智能项目",
    "embedded_ai": "单片机与人工智能协同研发项目",
}
STAGE_LABELS = {
    "planning": "立项与可行性",
    "design": "需求与方案设计",
    "development": "开发与实现",
    "integration_testing": "集成与测试",
    "acceptance": "验收与结题",
}


def merge_advisory_entries(entries, advisory_ids, rules):
    """按明确的 drop/keep 关系合并展示，原始条款与提示不参与改写。"""
    if not isinstance(rules, list):
        raise ValueError("dedup 必须是包含 drop 和 keep 编号的列表")
    targets = {}
    for item in rules:
        if not isinstance(item, dict):
            raise ValueError("dedup 条目必须是 JSON 对象")
        drop, keep = item.get("drop"), item.get("keep")
        if not isinstance(drop, str) or drop not in advisory_ids or drop in targets:
            raise ValueError(f"dedup 的 drop 必须是未重复的候选提示编号：{drop}")
        if not isinstance(keep, str) or keep not in entries or keep == drop:
            raise ValueError(f"dedup 的 keep 必须是报告中可见的另一条记录：{keep}")
        targets[drop] = keep
    if set(targets).intersection(targets.values()):
        raise ValueError("dedup 的 keep 应指向最终保留项，不能同时标为 drop")

    for drop, keep in targets.items():
        removed = entries.pop(drop)
        retained = entries[keep]
        retained["merged"].append(drop)
        for evidence in removed["evidence"]:
            if evidence not in retained["evidence"]:
                retained["evidence"].append(evidence)


def build_report_data(document, findings, scope, gate, *, chain=None, references=None):
    """生成 Word 与 HTML 共同使用的展示数据。"""
    project = findings["project"]
    source_file = project["source_file"]
    title = next(
        (block["text"] for block in document["blocks"] if block.get("style") == "Title"),
        Path(source_file).stem,
    )
    names = {
        item["requirement_id"]: item["name"]
        for item in scope["requirements"] + scope.get("template_requirements", [])
    }
    suppressed = findings["suppress"]
    entries = {}
    for item in findings["findings"]:
        code, status = item["requirement_id"], item["status"]
        if code in suppressed:
            continue
        details = [("审查判断", item["reason"])]
        if item["suggestion"]:
            details.append(("处理建议", item["suggestion"]))
        entries[code] = {
            "heading": f"{code}  {names[code]}（{STATUS_LABELS[status]}）",
            "group": "attention" if status in ("issue", "insufficient_evidence") else "outcomes",
            "details": details,
            "evidence": list(item["evidence"]),
            "merged": [],
        }

    advisory_ids = set()
    for field, prefix, id_key, label in (
        ("context_risks", "context", "direction", "项目特质"),
        ("stakeholder_reviews", "stakeholder", "role", "干系人"),
    ):
        for tip in findings[field]:
            code = f"{prefix}:{tip[id_key]}"
            advisory_ids.add(code)
            entries[code] = {
                "heading": f"{label}  {tip['label']}",
                "group": "advisories",
                "details": [("追问", tip["question"]), ("候选建议", tip["advice"])],
                "evidence": list(tip["sources"]),
                "merged": [],
            }

    merge_advisory_entries(entries, advisory_ids, findings.get("dedup", []))
    groups = {"attention": [], "outcomes": [], "advisories": []}
    for entry in entries.values():
        groups[entry["group"]].append(entry)

    summary = findings["summary"]
    project_label = PROJECT_LABELS.get(project["project_kind"], project["project_kind"])
    stage_label = STAGE_LABELS.get(project["stage"], project["stage"])
    return {
        "title": "研发文档审查报告",
        "subject": title,
        "metadata": [
            ("原文", source_file),
            ("审查范围", f"{project_label}，{stage_label}，{findings['document_type']['label']}"),
            ("报告门禁", f"三道门禁通过，覆盖 {gate['section_count']} 个文档部分"),
        ],
        "summary": [(label, summary[code]) for code, label in STATUS_LABELS.items()],
        "overview": [
            ("产品画像", f"本次审查围绕《{title}》的{stage_label}阶段文档展开。"),
            ("短板与补证", f"审查结果记录了 {summary['issue']} 条问题、{summary['insufficient_evidence']} 条证据不足。"),
            ("补充核对", f"本报告列出 {len(groups['advisories'])} 条独立候选提示，请结合对应原文章节判断。"),
        ],
        "suppressed": list(suppressed),
        "chain": chain,
        "format_review": check_format(document),
        "references": references,
        "sections": [
            ("问题与补证", groups["attention"], "当前展示范围内没有问题或待补证条款。"),
            ("其他条款结论", groups["outcomes"], "当前展示范围内没有其他条款结论。"),
            ("候选提示（待人工判断）", groups["advisories"], "当前展示范围内没有独立候选提示。"),
        ],
    }


def entry_details(entry):
    yield from entry["details"]
    if entry["merged"]:
        yield "合并呈现", "候选提示 " + "、".join(entry["merged"])


def evidence_text(evidence):
    chapter = " / ".join(evidence["heading_path"]) or "文档开头"
    locator = evidence["block_id"]
    if "cell_id" in evidence:
        locator += f"，{evidence['cell_id']}"
    quote = evidence["quote"]
    excerpt = quote[:140] + ("…" if len(quote) > 140 else "")
    return f"{chapter}（{locator}）「{excerpt}」"


def closure_lines(chain):
    yield "heading", "立项到结题的文件链核对"
    labels = {"initiation": "立项", "design": "设计", "test": "样机测试", "closure": "结题"}
    for name, label in labels.items():
        source = chain["sources"][name]
        yield "meta", f"{label}  {source['document_id']} · {source['source_name']}"
    if not chain["rows"]:
        yield "body", f"待人工核实  {chain['no_targets_reason']}"
    for row in chain["rows"]:
        yield "entry", f"{row['id']}  {row['name']}"
        yield "body", f"立项目标  {row['target']}  {row['unit']}".rstrip()
        yield "body", f"目标承接  {CHANGE_LABELS[row['change_status']]}"
        yield "body", f"达成证据  {RESULT_LABELS[row['result_status']]}"
        if row["test_item_id"]:
            yield "body", f"测试核对项  {row['test_item_id']}"
        yield "body", f"核对说明  {row['reason']}"
        for name, entries in {"initiation": row["evidence"], **row["evidence_by_document"]}.items():
            for entry in entries:
                yield "evidence", f"{labels[name]}原文  {evidence_text(entry)}"
        for entry in row["change_evidence"]:
            yield "evidence", f"变更依据  {evidence_text(entry)}"


def report_lines(report):
    """两种载体共用内容顺序及段落文字。"""
    yield "title", report["title"]
    yield "subtitle", report["subject"]
    for label, value in report["metadata"]:
        yield "meta", f"{label}  {value}"
    yield "heading", "总体评价"
    yield "summary", report["summary"]
    for label, value in report["overview"]:
        yield "body", f"{label}  {value}"
    if report["suppressed"]:
        yield "meta", "模板展示抑制  " + "、".join(report["suppressed"])
    chain = report.get("chain")
    if chain is not None and chain.get("kind") == "closure":
        yield from closure_lines(chain)
    elif chain is not None:
        yield "heading", "设计方案与样机测试逐项核对"
        design, test = chain["design"], chain["test"]
        for label, source in (("上游设计", design), ("样机测试", test)):
            yield "meta", f"{label}  {source['document_id']} · {source['source_name']}"
        if not chain["rows"]:
            yield "body", f"待人工核实  {chain['no_targets_reason']}"
        for row in chain["rows"]:
            yield "entry", f"{row['id']}  {row['name']}（{CHAIN_STATUS_LABELS[row['status']]}）"
            yield "body", f"设计目标  {row['target']}  {row['unit']}".rstrip()
            yield "body", f"验证阶段  {row['verification_stage'] or '原文未注明'}"
            yield "body", f"核对说明  {row['reason']}"
            for label, evidence in (("设计原文", row["evidence"]), ("测试原文", row["test_evidence"])):
                for entry in evidence:
                    yield "evidence", f"{label}  {evidence_text(entry)}"
    for heading, entries, empty_message in report["sections"]:
        yield "heading", heading
        if not entries:
            yield "body", empty_message
        for entry in entries:
            yield "entry", entry["heading"]
            for label, value in entry_details(entry):
                yield "body", f"{label}  {value}"
            for evidence in entry["evidence"]:
                yield "evidence", "原文摘录  " + evidence_text(evidence)
    format_review = report["format_review"]
    yield "heading", "格式检查与人工核实"
    if not format_review["issues"]:
        yield "body", "当前自动规则没有命中。"
    for issue in format_review["issues"]:
        yield "entry", f"{issue['code']}  {issue['message']}"
        yield "evidence", evidence_text(issue["evidence"])
    for item in format_review["manual"]:
        yield "body", f"待人工核实  {item}"
    yield "heading", "外部参考（待人工判断）"
    if not report["references"]:
        yield "body", "本轮没有登记外部资料快照。"
    for item in report["references"] or []:
        yield "entry", f"{item['title']}  ·  {item['direction_label']}"
        yield "body", f"来源地址  {item['url']}"
        yield "body", f"人工查阅说明  {item['note']}"
        yield "evidence", f"外部快照摘录  「{item['quote']}」"
        for evidence in item["evidence"]:
            yield "evidence", "项目原文  " + evidence_text(evidence)


def write_word(report, path):
    document = Document()
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Inches(1)
    section.left_margin = section.right_margin = Inches(1)
    for name, size in [("Normal", 12), ("Title", 19), ("Subtitle", 12), ("Heading 1", 15), ("Heading 2", 13), ("List Bullet", 11)]:
        style = document.styles[name]
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.get_or_add_rPr().rFonts
        fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{attribute}"), None)
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    normal = document.styles["Normal"].paragraph_format
    normal.space_after = Pt(6)
    normal.line_spacing = 1.1
    styles = {"title": "Title", "subtitle": "Subtitle", "heading": "Heading 1",
              "entry": "Heading 2", "evidence": "List Bullet", "meta": "Normal", "body": "Normal"}
    for kind, value in report_lines(report):
        if kind == "summary":
            table = document.add_table(rows=2, cols=len(value), style="Light Shading Accent 1")
            for index, (label, count) in enumerate(value):
                table.cell(0, index).text = label
                table.cell(1, index).text = str(count)
            continue
        document.add_paragraph(value, style=styles[kind])
    document.save(path)


def write_html(report, path):
    tags = {"title": "h1", "subtitle": "p", "heading": "h2", "entry": "h3",
            "meta": "p", "body": "p", "evidence": "blockquote"}
    lines = []
    for kind, value in report_lines(report):
        if kind == "summary":
            headers = "".join(f'<th scope="col">{escape(label)}</th>' for label, _ in value)
            cells = "".join(f"<td>{count}</td>" for _, count in value)
            lines.append(f"<table><thead><tr>{headers}</tr></thead><tbody><tr>{cells}</tr></tbody></table>")
            continue
        tag = tags[kind]
        lines.append(f'<{tag} class="{kind}">{escape(value)}</{tag}>')

    content = "\n".join(lines)
    path.write_text(f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(report['title'])}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; color: #172435; background: #f3f6f9; font: 16px/1.7 system-ui, "Microsoft YaHei", sans-serif; }}
main {{ max-width: 76ch; margin: 2rem auto; padding: clamp(1.2rem, 4vw, 3.2rem); background: #fff; overflow-wrap: anywhere; }}
h1, h2, h3 {{ line-height: 1.35; }}
h1 {{ margin: 0 0 .4rem; font-size: clamp(1.65rem, 5vw, 2.35rem); }}
h2 {{ margin: 2rem 0 .8rem; padding-bottom: .4rem; border-bottom: 1px solid #dbe3ec; }}
h3 {{ margin: 1.1rem 0 .5rem; }}
p {{ margin: .4rem 0; }}
p, blockquote {{ white-space: pre-wrap; }}
.subtitle {{ color: #274e6a; font-weight: 600; margin-bottom: .8rem; }}
.meta {{ color: #47576a; font-size: .92rem; }}
table {{ border-collapse: collapse; width: 100%; table-layout: fixed; margin: .8rem 0; text-align: left; }}
th, td {{ padding: .45rem .6rem; border-bottom: 1px solid #dbe3ec; }}
th {{ background: #eaf0f6; }}
blockquote {{ margin: .35rem 0 .45rem; padding-left: .8rem; border-left: 3px solid #8eabc0; color: #34475c; }}
@media (max-width: 600px) {{ main {{ margin: 0; }} }}
@media print {{ body {{ background: #fff; }} main {{ margin: 0; padding: 0; }} h2, h3 {{ break-after: avoid; }} }}
</style>
</head>
<body>
<main>
{content}
</main>
</body>
</html>
""", encoding="utf-8")
