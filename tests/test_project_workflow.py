import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from docx import Document

import project_flow
from core.project_storage import file_digest
from core.review_advisories import CATALOG_PATH
from core.external_references import check_reference
from core.format_review import check_format
from core.classify import build_template_scope
from core.review_execution import build_section_plan
from core.review_findings import build_findings
from core.scope_filter import build_scope_profile, load_json
from core.stage_confirm import confirm_stage
from core.stage_probe import run_stage_probe


GOAL_TEXT = "用单片机采集并显示实验台温度。"
POWER_TEXT = "5 V USB"
OLD_REVIEW_MARKER = "仅属于上一轮的验收标记"


def make_sample(path):
    document = Document()
    document.add_heading("实验台温度显示装置", level=0)
    document.add_paragraph("设计报告 V1.0")
    document.add_heading("目标与范围", level=1)
    document.add_paragraph(GOAL_TEXT)
    document.add_heading("硬件方案", level=1)
    table = document.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [("模块", "规格"), ("供电", POWER_TEXT)]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    document.add_heading("验证安排", level=1)
    document.add_paragraph("设计阶段尚未完成样机实测。")
    document.save(path)


def make_chain_samples(design, test):
    samples = [
        (design, "设计报告 V1.0", (
            "串口监视器的目标波特率为 115200 bit/s，样机联调时验证。",
            "OLED 的状态刷新周期应不超过 1 秒，样机联调时验证。",
            "低水位触发后应在 2 秒内停泵，样机联调时验证。",
        )),
        (test, "样机测试报告 V1.0", (
            "样机联调期间，串口监视器按 115200 bit/s 正常收发，符合设计。",
            "OLED 连续观察 10 次，最长刷新周期为 2 秒，超过设计上限。",
            "本次为样机联调，低水位停泵尚未安排实测。",
        )),
    ]
    for path, title, statements in samples:
        document = Document()
        document.add_heading("SmartPlant 单盆样机", level=0)
        document.add_paragraph(title)
        document.add_heading("样机联调", level=1)
        for statement in statements:
            document.add_paragraph(statement)
        document.add_heading("范围说明", level=1)
        document.add_paragraph(
            "变更单 CR-01 已批准：为统一串口调试工具，波特率由 9600 调整为 115200 bit/s。"
            if path == design else "本文件记录当前样机联调范围。"
        )
        document.save(path)


def make_closure_samples(initiation, closure):
    for path, title, statements in (
        (initiation, "立项分析报告 V1.0", (
            "串口波特率目标为 9600 bit/s。",
            "OLED 状态刷新周期应不超过 3 秒。",
            "低水位触发后应在 2 秒内停泵。",
        )),
        (closure, "结题报告 V1.0", (
            "串口监视器实测按 115200 bit/s 正常收发。",
            "OLED 达成 1 秒刷新周期，验证通过。",
            "低水位停泵尚未取得实测证据。",
        )),
    ):
        doc = Document()
        doc.add_heading("SmartPlant 单盆样机", level=0)
        doc.add_paragraph(title)
        doc.add_heading("目标与验证", level=1)
        for statement in statements:
            doc.add_paragraph(statement)
        doc.add_heading("范围说明", level=1)
        doc.add_paragraph("本报告覆盖单盆样机。")
        doc.save(path)


def closure_response():
    raw = chain_response()
    raw["targets"][0]["target"] = "9600"
    raw["targets"][1]["target"] = "不超过 3"
    checks = []
    for target, change, result, reason, location in (
        ("D01", "documented", "supported", "CR-01 批准改为 115200，测试与结题值一致。", "B0004"),
        ("D02", "unjustified", "contradicted", "3 秒改为 1 秒未见变更依据，实测最长 2 秒。", "B0005"),
        ("D03", "unchanged", "missing", "保留 2 秒停泵目标，尚无实测。", "B0006"),
    ):
        evidence = [{"block_id": location}]
        checks.append({
            "id": target, "test_item_id": target, "change_status": change, "result_status": result,
            "reason": reason, "design_evidence": evidence, "test_evidence": evidence, "closure_evidence": evidence,
            "change_evidence": [{"block_id": "B0008"}] if change == "documented" else [],
        })
    raw["checks"] = checks
    return raw


def chain_response():
    return {
        "targets": [
            {"id": code, "name": name, "target": target, "unit": unit, "verification_stage": "样机联调",
             "evidence": [{"block_id": block}]}
            for code, name, target, unit, block in (
                ("D01", "串口波特率", "115200", "bit/s", "B0004"),
                ("D02", "OLED 刷新周期", "不超过 1", "秒", "B0005"),
                ("D03", "低水位停泵", "2 秒内停泵", "", "B0006"),
            )
        ],
        "checks": [
            {"id": code, "status": status, "reason": reason, "evidence": [{"block_id": block}]}
            for code, status, reason, block in (
                ("D01", "matched", "按设计波特率正常收发。", "B0004"),
                ("D02", "deviated", "最长周期 2 秒，超过 1 秒上限。", "B0005"),
                ("D03", "missing", "测试稿明确尚未实测。", "B0006"),
            )
        ],
    }

def finding(code, reason, evidence, suggestion=""):
    return {
        "requirement_id": code,
        "status": "issue" if suggestion else "satisfied",
        "applicability": "applicable",
        "reason": reason,
        "suggestion": suggestion,
        "evidence": evidence,
    }


def model_responses(review_marker=""):
    """模拟三个阶段生成的原始 JSON，内容块来自小型 Word 样文。"""
    design = finding("DES-001", "目标已写明，但没有给出对应的样机测试方法。",
                     [{"block_id": "B0004"}, {"block_id": "B0008"}], "补充温度采集与显示的验证办法。")
    design["status"] = "insufficient_evidence"
    primary = {
        "findings": [
            finding("GEN-001", "目标明确写为采集并显示温度。", [{"block_id": "B0004"}]),
            finding("GEN-002", "方案还需补充故障后的显示策略。" + review_marker,
                    [{"block_id": "B0004"}, {"block_id": "B0005"}], "说明传感器失效时的显示行为。"),
            finding("EMB-001", "供电规格可查。", [{"block_id": "B0006", "cell_id": "R2C2"}]),
            design,
            finding("FMT-01", "文档分别列出目标和硬件方案。", [{"block_id": "B0003"}, {"block_id": "B0005"}]),
            finding("FMT-02", "封面列出设计版本。", [{"block_id": "B0002"}]),
        ]
    }
    for code in ("CON-001", "CON-002", "CON-003", "CON-004"):
        entry = finding(code, "这份样文没有触发这项检查。", [{"block_id": "B0008"}])
        entry.update(status="not_applicable", applicability="not_applicable")
        primary["findings"].append(entry)
    catalog = load_json(CATALOG_PATH)
    advisories = {
        "context_trace": [
            {
                "direction": code, "observation": label, "question": f"需要怎样核实{label}？",
                "cross_check": "当前记录为设计阶段说明。", "coverage": "covered",
                "sources": [{"block_id": "B0008"}], "advice": "",
            }
            for code, label in catalog["context_directions"].items()
        ],
        "stakeholder_trace": [],
    }
    for role in catalog["stakeholder_roles"]:
        selected = role in {"test_engineer", "system_architect", "quality_reviewer"}
        advisories["stakeholder_trace"].append({
            "role": role, "selected": selected,
            "selection_reason": "负责样机验证。" if selected else "样文没有涉及该角色的工作。",
            "assessment": "待补样机实测验收记录。" if selected else "",
            "coverage": "gap" if selected else "not_selected",
            "sources": [{"block_id": "B0008"}] if selected else [],
            "advice": "增加样机实测验收记录。" if selected else "",
        })

    sections = {
        "B0001": ("封面标识", ["FMT-02"]),
        "B0003": ("目标和文档结构", ["GEN-001", "GEN-002", "DES-001", "FMT-01"]),
        "B0005": ("硬件方案和供电规格", ["GEN-002", "EMB-001", "FMT-01"]),
        "B0007": ("记录了验证进度，没有给出验证办法。", ["CON-001", "CON-002", "CON-003", "CON-004", "DES-001"]),
    }
    execution = {
        "section_reviews": [
            {"section_id": code, "status": "hit" if ids else "no_hit", "requirement_ids": ids, "reason": reason}
            for code, (reason, ids) in sections.items()
        ],
        "suppress": [],
    }
    return primary, advisories, execution


class ProjectWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="review-workflow-test-")
        self.addCleanup(directory.cleanup)
        scratch = Path(directory.name)
        self.root = scratch / "projects"
        self.source = scratch / "temperature-design.docx"
        self.stage = scratch / "confirmed_stage_profile.json"
        self.pending_stage = scratch / "stage_profile.json"
        make_sample(self.source)
        network_guard = patch("core.llm_client.OpenAI", side_effect=AssertionError("离线验收不得建立真实模型连接"))
        network_guard.start()
        self.addCleanup(network_guard.stop)

    def flow(self, command, *args, project="demo", document="design-v1", expected_exit=0):
        argv = ["project_flow.py", "--root", str(self.root), command,
                "--project", project, "--document", document, *map(str, args)]
        output = io.StringIO()
        exit_code = 0
        with patch.object(sys, "argv", argv), redirect_stdout(output), redirect_stderr(output):
            try:
                project_flow.main()
            except SystemExit as error:
                exit_code = error.code
        self.assertEqual(exit_code, expected_exit, output.getvalue())
        return output.getvalue()

    def intake_and_confirm(self):
        self.assertIn("文件状态：ready", self.flow("intake", self.source))
        case = self.root / "demo" / "design-v1"
        answer = {
            "project_kind": "单片机",
            "stage": "需求与方案设计",
            "confidence": 0.9,
            "reasoning": "样文描述单片机装置的设计。",
            "evidence": [{"block_id": "B0004", "quote": GOAL_TEXT, "reason": "目标定义"}],
            "uncertainties": [],
        }
        with redirect_stdout(io.StringIO()), patch("core.stage_probe.LLMClient") as model:
            model.return_value.chat.return_value = json.dumps(answer, ensure_ascii=False)
            run_stage_probe(case / "doc.json", self.pending_stage)
        self.assertEqual(load_json(self.pending_stage)["review_status"], "pending_human_confirmation")
        with redirect_stdout(io.StringIO()), patch("builtins.input", return_value="y"):
            confirm_stage(self.pending_stage, self.stage)
        approved = load_json(self.stage)
        self.assertEqual(approved["review_status"], "human_confirmed")
        self.assertEqual((approved["confirmed_project_kind"], approved["confirmed_stage"]), ("embedded", "design"))
        return case

    def review_with_mock(self, replies, *, document="design-v1", expected_exit=0):
        with patch("core.llm_client.LLMClient") as model:
            chat = model.return_value.chat
            chat.side_effect = [json.dumps(answer, ensure_ascii=False) for answer in replies]
            output = self.flow("review", "--stage-profile", self.stage, document=document, expected_exit=expected_exit)
            return output, chat.call_args_list

    def test_archives_confirmed_review_and_both_reports(self):
        """阶段确认、条款审查、证据定位和报告归档贯通。"""
        case = self.intake_and_confirm()
        output, calls = self.review_with_mock(model_responses())
        self.assertIn("文件状态：reviewed", output)
        self.assertEqual(len(calls), 3)
        results = load_json(case / "review" / "findings.json")
        self.assertEqual(results["summary"], {"satisfied": 4, "issue": 1, "insufficient_evidence": 1, "not_applicable": 4})
        for clause in ("CON-001", "DES-001"):
            self.assertIn(clause, calls[0].kwargs["user_prompt"])
        evidence = next(item["evidence"][0] for item in results["findings"] if item["requirement_id"] == "EMB-001")
        self.assertEqual((evidence["heading_path"], evidence["cell_id"], evidence["quote"]), (["硬件方案"], "R2C2", POWER_TEXT))
        gate = load_json(case / "review" / "gate_report.json")
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["section_count"], 4)

        self.assertIn("文件状态：archived", self.flow("finalize"))
        report_dir = case / "reports"
        archive = report_dir / "archive.json"
        archive_before = archive.read_bytes()
        before = load_json(archive)
        self.assertEqual(before["source_sha256"], file_digest(self.source))
        self.assertEqual(file_digest(case / "source" / self.source.name), file_digest(self.source))
        self.assertEqual(set(before["reports"]), {"review-report.html", "review-report.docx"})
        for filename, digest in before["reports"].items():
            self.assertEqual(file_digest(report_dir / filename), digest)
        self.assertEqual([cell.text for cell in Document(report_dir / "review-report.docx").tables[0].rows[1].cells], ["4", "1", "1", "4"])
        self.assertIn("硬件方案（B0006，R2C2）", (report_dir / "review-report.html").read_text(encoding="utf-8"))
        self.assertIn("demo/design-v1/reports/review-report.html", (self.root / "workbench.md").read_text(encoding="utf-8"))
        self.assertIn("报告已归档", self.flow("finalize"))
        self.assertEqual(archive.read_bytes(), archive_before)

    def test_format_fixed_role_and_external_snapshot(self):
        case = self.intake_and_confirm()
        document = load_json(case / "doc.json")
        heading = next(block for block in document["blocks"] if block["block_id"] == "B0007")
        heading["style"] = "Heading 3"
        paragraph = next(block for block in document["blocks"] if block["block_id"] == "B0008")
        paragraph["text"] = "适用条件待补充，需核实。"
        table = next(block for block in document["blocks"] if block["block_id"] == "B0006")
        table["rows"][1]["cells"][1]["text"] = "[TBD]"
        first = check_format(document)
        self.assertEqual(first, check_format(document))
        self.assertEqual([(row["code"], row["evidence"]["block_id"]) for row in first["issues"]],
                         [("LAY-02", "B0006"), ("LAY-01", "B0007")])
        self.assertEqual(first["issues"][0]["evidence"]["cell_id"], "R2C2")

        entry = {"title": "本地验收示例", "url": "https://example.com/reference", "direction": "interfaces",
                 "snapshot_text": "此处是供电接口示例。", "quote": "供电接口示例", "note": "人工复核供电规格。",
                 "evidence": [{"block_id": "B0006", "cell_id": "R2C2"}]}
        with self.assertRaisesRegex(ValueError, "未出现在所附快照"):
            check_reference([{**entry, "quote": "不存在的摘录"}], document)
        references = self.stage.with_name("references.json")
        references.write_text(json.dumps([entry]), encoding="utf-8")
        primary, advisories, execution = model_responses()
        role = next(item for item in advisories["stakeholder_trace"] if item["role"] == "system_architect")
        original = role.copy()
        role.update(selected=False, coverage="not_selected", assessment="", sources=[], advice="")
        output, _ = self.review_with_mock((primary, advisories, execution), expected_exit=1)
        self.assertIn("固定角色 system_architect 必须上场", output)
        role.update(original)
        with patch("core.llm_client.LLMClient") as model:
            model.return_value.chat.side_effect = [json.dumps(item) for item in (primary, advisories, execution)]
            self.flow("review", "--stage-profile", self.stage, "--references", references)
        self.flow("finalize")
        report = (case / "reports" / "review-report.html").read_text(encoding="utf-8")
        for text in ("人工核实", "供电接口示例", "本地验收示例", "5 V USB"):
            self.assertIn(text, report)

    def test_predecessor_is_checked_inside_the_same_project(self):
        """缺件先拦截，其他项目的同类型文件不能补件。"""
        self.assertIn("文件状态：blocked", self.flow("intake", self.source, "--requires", "design_report"))
        self.flow("intake", self.source, project="other", document="baseline")
        with patch("project_flow.prepare_review") as prepare:
            blocked = self.flow("review", "--stage-profile", self.stage, expected_exit=1)
            self.assertIn("审查已暂停：design_report", blocked)
            prepare.assert_not_called()
        self.assertFalse((self.root / "demo" / "design-v1" / "review").exists())

        baseline = self.source.with_name("baseline-design.docx")
        copyfile(self.source, baseline)
        self.flow("intake", baseline, document="baseline")
        workbench = (self.root / "workbench.md").read_text(encoding="utf-8")
        self.assertIn("| demo | design-v1 | 设计报告 | ready | 无 | design_report |", workbench)

    def test_invalid_evidence_or_coverage_cannot_be_archived(self):
        """错误单元格与漏审章节产生拦截，临时结果不进入项目库。"""
        case = self.intake_and_confirm()
        primary, advisories, execution = model_responses()
        primary["findings"][2]["evidence"][0]["cell_id"] = "R9C9"
        output, calls = self.review_with_mock((primary, advisories, execution), expected_exit=1)
        self.assertIn("不存在的单元格", output)
        self.assertEqual(len(calls), 1)
        self.assertFalse((case / "review").exists())

        primary, advisories, execution = model_responses()
        execution["section_reviews"].pop()
        output, calls = self.review_with_mock((primary, advisories, execution), expected_exit=1)
        self.assertIn("漏审章节：B0007", output)
        self.assertEqual(len(calls), 3)
        self.assertFalse((case / "review").exists())
        self.assertIn("尚未完成项目审查", self.flow("finalize", expected_exit=1))
        self.assertFalse((case / "reports").exists())
        self.assertFalse(list(case.glob(".review-*")))

    def test_fresh_review_does_not_send_previous_results(self):
        """同一原文用新编号复核时，模型请求与旧报告隔离。"""
        first = self.intake_and_confirm()
        self.review_with_mock(model_responses(OLD_REVIEW_MARKER))
        self.flow("finalize")
        old_findings = first / "review" / "findings.json"
        old_report = first / "reports" / "review-report.html"
        old_bytes = old_findings.read_bytes()
        old_report_bytes = old_report.read_bytes()
        self.assertIn(OLD_REVIEW_MARKER, old_report_bytes.decode("utf-8"))

        self.flow("intake", self.source, document="recheck-v1")
        _, calls = self.review_with_mock(model_responses(), document="recheck-v1")
        self.assertEqual(len(calls), 3)
        for call in calls:
            self.assertIn(GOAL_TEXT, call.kwargs["user_prompt"])
            self.assertNotIn(OLD_REVIEW_MARKER, call.kwargs["user_prompt"])
            self.assertNotIn(OLD_REVIEW_MARKER, call.kwargs["system_prompt"])
        self.flow("finalize", document="recheck-v1")
        new_findings = self.root / "demo" / "recheck-v1" / "review" / "findings.json"
        self.assertNotIn(OLD_REVIEW_MARKER, new_findings.read_text(encoding="utf-8"))
        self.assertEqual(old_findings.read_bytes(), old_bytes)
        self.assertEqual(old_report.read_bytes(), old_report_bytes)

    def test_design_scope_and_conflict_evidence_follow_document_content(self):
        case = self.intake_and_confirm()
        profile = load_json(self.stage)
        self.assertNotIn("DESIGN_REVIEW", build_scope_profile(profile, "progress_report")["standard_versions"])
        self.review_with_mock(model_responses())
        scope = load_json(case / "review" / "scope_filter.json")
        document = load_json(case / "doc.json")
        primary, _, _ = model_responses()
        renamed = next(block for block in document["blocks"] if block["block_id"] == "B0007")
        renamed["text"] = "后续如何检查"
        for block in document["blocks"]:
            block["heading_path"] = ["后续如何检查" if title == "验证安排" else title for title in block["heading_path"]]
        results = build_findings(json.dumps(primary), document, scope)
        design = next(item for item in results["findings"] if item["requirement_id"] == "DES-001")
        self.assertEqual(design["status"], "insufficient_evidence")
        self.assertEqual(design["evidence"][1]["heading_path"], ["后续如何检查"])

        first = {"block_id": "B0006", "cell_id": "R2C2"}
        second = {"block_id": "B0008"}
        paragraph = next(block for block in document["blocks"] if block["block_id"] == second["block_id"])
        paragraph["text"] = "同一个供电接口的额定值为 9 V。"
        conflict = finding("CON-001", "同一接口分别记录为 5 V 和 9 V。", [first, first], "统一额定电压。")
        primary["findings"] = [conflict if item["requirement_id"] == "CON-001" else item for item in primary["findings"]]
        with self.assertRaisesRegex(ValueError, "2 处不同"):
            build_findings(json.dumps(primary), document, scope)
        conflict["evidence"][1] = second
        results = build_findings(json.dumps(primary), document, scope)
        evidence = next(item["evidence"] for item in results["findings"] if item["requirement_id"] == "CON-001")
        self.assertEqual([item["quote"] for item in evidence], [POWER_TEXT, paragraph["text"]])

    def test_archived_review_replays_with_its_original_standard_set(self):
        old_case = self.intake_and_confirm()
        primary, advisories, execution = model_responses()
        primary["findings"] = [
            item for item in primary["findings"] if not item["requirement_id"].startswith(("CON-", "DES-"))
        ]
        old_ids = {item["requirement_id"] for item in primary["findings"]}
        for section in execution["section_reviews"]:
            section["requirement_ids"] = [code for code in section["requirement_ids"] if code in old_ids]
            section["status"] = "hit" if section["requirement_ids"] else "no_hit"

        def original_scope(profile, document_type, **_):
            return build_scope_profile(profile, document_type, include_substantive=False)

        with patch("run_review.build_scope_profile", side_effect=original_scope):
            self.review_with_mock((primary, advisories, execution))
        original = old_case / "review" / "findings.json"
        self.assertNotIn("CONSISTENCY", load_json(original)["standard_versions"])
        self.flow("intake", self.source, document="historic-replay")
        self.assertIn("文件状态：reviewed", self.flow(
            "review", "--stage-profile", self.stage, "--model-response", original, document="historic-replay",
        ))
        self.assertIn("文件状态：archived", self.flow("finalize", document="historic-replay"))

    def test_prototype_test_compares_the_selected_design_and_archives_both_reports(self):
        test_source = self.source.with_name("prototype-test.docx")
        make_chain_samples(self.source, test_source)
        self.flow("intake", self.source, document="design-v1")
        self.flow("intake", self.source, document="design-v2")
        self.flow("intake", self.source, document="foreign", project="other")
        self.flow("intake", test_source, document="sample-test")
        case = self.root / "demo" / "sample-test"
        document = load_json(case / "doc.json")
        profile = {"source_file": test_source.name, "review_status": "human_confirmed",
                   "confirmed_project_kind": "embedded", "confirmed_stage": "integration_testing"}
        self.stage.write_text(json.dumps(profile), encoding="utf-8")
        scope = build_scope_profile(profile, "prototype_test_report")
        scope.update(build_template_scope(document))
        requirements = [item for item in scope["requirements"] if item["status"] != "out_of_scope"]
        requirements.extend(scope["template_requirements"])
        primary = {"findings": [
            {**finding(item["requirement_id"], "示例条款需进一步补证。", [], "补充记录。"),
             "status": "insufficient_evidence"} for item in requirements
        ]}
        _, advisories, _ = model_responses()
        plan = build_section_plan(document, build_findings(json.dumps(primary), document, scope)["findings"])
        execution = {"section_reviews": [
            {"section_id": code, "status": "no_hit", "requirement_ids": [], "reason": "示例无证据定位。"}
            for code in plan
        ], "suppress": []}

        def run_review(design_id, raw, expected_exit=0):
            with patch("project_flow.request_chain_review", return_value=raw), patch("core.llm_client.LLMClient") as model:
                model.return_value.chat.side_effect = [json.dumps(value) for value in (primary, advisories, execution)]
                args = ["--design-document", design_id] if design_id else []
                return self.flow("review", "--stage-profile", self.stage, *args,
                                 document="sample-test", expected_exit=expected_exit)

        self.assertIn("明确指定", run_review(None, {}, 1))
        self.assertIn("没有收件记录", run_review("foreign", {}, 1))
        raw = chain_response()
        raw["checks"].pop()
        self.assertIn("漏核对设计指标", run_review("design-v2", raw, 1))
        self.assertFalse((case / "review").exists())
        self.assertIn("文件状态：reviewed", run_review("design-v2", chain_response()))
        self.assertIn("另一份上游设计", run_review("design-v1", {}, 1))
        chain_path = case / "review" / "design_test_review.json"
        archived_chain = chain_path.read_bytes()
        chain_path.write_bytes(archived_chain + b" ")
        self.assertIn("与审查回执不一致", self.flow("finalize", document="sample-test", expected_exit=1))
        chain_path.write_bytes(archived_chain)
        self.assertIn("文件状态：archived", self.flow("finalize", document="sample-test"))
        report_path = case / "reports"
        reports = (
            (report_path / "review-report.html").read_text(encoding="utf-8"),
            "\n".join(p.text for p in Document(report_path / "review-report.docx").paragraphs),
        )
        for report in reports:
            for text in ("design-v2", "一致", "偏离", "未找到证据", "设计原文", "测试原文", "115200"):
                self.assertIn(text, report)

        initiation = self.source.with_name("initiation.docx")
        closure = self.source.with_name("closure.docx")
        make_closure_samples(initiation, closure)
        self.flow("intake", initiation, document="initiation-v1")
        self.flow("intake", closure, document="closure-v1")
        closure_case = self.root / "demo" / "closure-v1"
        doc = load_json(closure_case / "doc.json")
        profile.update(source_file=closure.name, confirmed_stage="acceptance")
        self.stage.write_text(json.dumps(profile), encoding="utf-8")
        closure_scope = build_scope_profile(profile, "final_report")
        closure_scope.update(build_template_scope(doc))
        requirements = [item for item in closure_scope["requirements"] if item["status"] != "out_of_scope"]
        requirements.extend(closure_scope["template_requirements"])
        closure_primary = {"findings": [
            {**finding(item["requirement_id"], "示例条款需进一步补证。", [], "补充记录。"),
             "status": "insufficient_evidence"} for item in requirements
        ]}
        for scenario in ("missing-basis", "wrong-test-evidence", "valid"):
            raw = closure_response()
            if scenario == "missing-basis":
                raw["checks"][0]["change_evidence"] = []
            elif scenario == "wrong-test-evidence":
                raw["checks"][0]["test_evidence"] = [{"block_id": "B0005"}]
            with patch("project_flow.request_closure_review", return_value=raw), patch("core.llm_client.LLMClient") as model:
                model.return_value.chat.side_effect = [json.dumps(item) for item in (closure_primary, advisories, execution)]
                output = self.flow("review", "--stage-profile", self.stage,
                                   "--initiation-document", "initiation-v1", "--test-document", "sample-test",
                                   document="closure-v1", expected_exit=0 if scenario == "valid" else 1)
            if scenario == "missing-basis":
                self.assertIn("缺少设计中记录的变更依据", output)
            elif scenario == "wrong-test-evidence":
                self.assertIn("与所选测试核对项不对应", output)
        self.assertIn("文件状态：archived", self.flow("finalize", document="closure-v1"))
        for report in (
            (closure_case / "reports" / "review-report.html").read_text(encoding="utf-8"),
            "\n".join(p.text for p in Document(closure_case / "reports" / "review-report.docx").paragraphs),
        ):
            for label in ("initiation-v1", "design-v2", "sample-test", "变更有依据", "变更未见依据", "与测试冲突", "CR-01"):
                self.assertIn(label, report)
