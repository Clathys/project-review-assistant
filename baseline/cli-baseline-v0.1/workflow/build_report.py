import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from core.review_gates import require_report_ready
from core.review_report import build_report_data, write_html, write_word
from core.scope_filter import load_json


REPORT_WRITERS = {
    "review-report.docx": write_word,
    "review-report.html": write_html,
}


def publish_reports(report, output_dir):
    """先完成两种格式的写入，再成组发布；发生替换错误时恢复旧版本。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    lock_path = output_dir / ".report-export.lock"
    try:
        lock_path.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError("这个目录已有正在进行的报告导出") from error

    try:
        with TemporaryDirectory(dir=output_dir) as staging_dir:
            staging = Path(staging_dir)
            backup = staging / "previous"
            backup.mkdir()
            for filename, writer in REPORT_WRITERS.items():
                writer(report, staging / filename)
                existing = output_dir / filename
                if existing.exists():
                    copyfile(existing, backup / filename)

            published = []
            try:
                for filename in REPORT_WRITERS:
                    (staging / filename).replace(output_dir / filename)
                    published.append(filename)
            except OSError:
                for filename in reversed(published):
                    target = output_dir / filename
                    previous = backup / filename
                    if previous.exists():
                        previous.replace(target)
                    else:
                        target.unlink()
                raise
    finally:
        lock_path.unlink()


def export_reports(document_path, findings_path, scope_path, output_dir, *, chain=None, references=None):
    """用本次输入重新运行门禁，通过后生成 Word 和 HTML 两份报告。"""
    inputs = (Path(document_path), Path(findings_path), Path(scope_path))
    output_dir = Path(output_dir)
    targets = {(output_dir / filename).resolve() for filename in REPORT_WRITERS}
    if targets.intersection(path.resolve() for path in inputs):
        raise ValueError("报告路径必须与输入文件不同")

    document, findings, scope = (load_json(path) for path in inputs)
    gate = require_report_ready(document, findings, scope)
    if findings.get("document_type", {}).get("type") == "prototype_test_report" and chain is None:
        raise ValueError("样机测试报告需要跨文件核对，请通过 project_flow.py finalize 归档")
    report = build_report_data(document, findings, scope, gate, chain=chain, references=references)
    publish_reports(report, output_dir)
    return [output_dir / filename for filename in REPORT_WRITERS]


def main():
    parser = argparse.ArgumentParser(description="从通过门禁的输入生成 Word 和 HTML 审查报告")
    parser.add_argument("document", help="Word 解析后的 doc.json")
    parser.add_argument("findings", help="同次审查的 findings.json")
    parser.add_argument("scope", help="同次审查的 scope_filter.json")
    parser.add_argument("-o", "--output", default="output/report", help="两份报告的输出目录")
    args = parser.parse_args()

    try:
        paths = export_reports(args.document, args.findings, args.scope, args.output)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"报告导出失败：{error}\n")

    print("三道门禁通过，报告已生成。")
    for path in paths:
        print(path.resolve())


if __name__ == "__main__":
    main()
