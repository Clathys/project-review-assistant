# AI 研发文档审查工作流

这是一个用 Python 和大模型审查研发文档的工具。它把 Word 原文、研发阶段和对应规则连起来，输出可逐条回查证据的报告。适合用于设计、样机测试和结题材料的初审与人工复核。

## 新对话接手指南

1. **先读本文件。** 确认项目目的、当前阶段与用户这次授权的范围。
2. **读 [AGENTS.md](AGENTS.md)**，遵守项目开发与记录规则。
3. **读 [ROADMAP.md](docs/ROADMAP.md)**，确认当前进度、下一项任务和验收条件。
4. 按任务选读 [GUIDE.md](docs/GUIDE.md) 的相关章节。改架构或技术方案时查 [DECISIONS.md](docs/DECISIONS.md)，改审查行为、测试或评估时查 [QUALITY.md](docs/QUALITY.md)。
5. 需要核实时，从对应代码入口和已有产物查证，处理文档与代码的差异。理解当前状态后，再开始执行用户的新任务。

一次会话只读任务涉及的文档和代码。新增任务仍以用户当次指令为准。

## 当前状态

**CLI 基线、FastAPI 封装和 Vue 3 + Element Plus 工作台已验收。第四阶段的 SQLite 人工反馈已实现并通过离线验证，待用户验收。** 网页支持 Word 上传、阶段确认、审查、证据回查、报告下载和历史记录。已归档报告可追加逐条评价、漏检和人工修订，并导出反馈。进度与验收条件见 [ROADMAP.md](docs/ROADMAP.md)。

## 技术架构与主要目录

本地 CLI 和 FastAPI 复用同一 Python 工作流。Python 解析文档、选规则、核验引文和归档，配置的大模型服务负责在线阶段建议和语义审查。项目库通过文件目录、JSON 回执和 Markdown 工作台记录状态。API 提供任务进度、证据查询和报告下载，启动与调用方式见 [GUIDE.md](docs/GUIDE.md#9-使用本地-api)。

| 路径 | 作用 |
| --- | --- |
| [project_flow.py](project_flow.py)、[run_review.py](run_review.py)、[build_report.py](build_report.py) | 项目操作入口、审查编排、报告导出 |
| [review_api.py](review_api.py) | 本地 HTTP 接口、任务状态和报告下载 |
| [frontend/](frontend/) | Vue 3 + Element Plus 审查工作台与浏览器端到端验证。启动与样本回放见 [GUIDE.md](docs/GUIDE.md#10-使用网页审查工作台) |
| [core/review_feedback.py](core/review_feedback.py) | SQLite 反馈记录、归档及条款来源绑定 |
| [core/](core/)、[config/](config/) | 解析、范围、证据、门禁、存储及模型配置 |
| [standards/](standards/)、[prompts/](prompts/) | 规则、模板和模型指令 |
| [input/](input/)、[output/](output/)、[tests/](tests/) | 输入样本、已有审查产物、自动化回归 |
| [docs/](docs/) | 技术指南、路线与进度、已确认决策、测试和质量记录 |

旧的 [project-review-assistant-guide.md](project-review-assistant-guide.md) 保留为兼容入口。根目录的 [审查工作流_流程图.html](审查工作流_流程图.html) 原样保留，供查看早期流程构想。日常操作、数据格式和模块职责以 [GUIDE.md](docs/GUIDE.md) 和实际代码为准。
