# AI 审查助手技术指南

[返回项目入口](../README.md)

这个项目把一份研发文档变成一份带原文证据的审查报告。以 SmartPlant 的设计报告为例，你先把文件登记到项目库，确认项目处于哪个阶段，程序再据此挑选标准，请模型逐条检查，最后把经过校验的结果导出为 Word 和 HTML。

第一次读代码，从 [project_flow.py](../project_flow.py) 的 `main()` 开始。先看命令怎样进入 `intake()`、`review()`、`finalize()`，然后跟着下面的数据流读各个函数。

## 1. 先看完整流程

| 你在做什么 | 程序怎么处理 | 生成什么 |
| --- | --- | --- |
| 收件 | 保存原文，提取段落和表格，识别或记录文档类型 | `source/`、`doc.json`、`case.json` |
| 第一遍审查并人工确认 | 模型根据文档和证据建议项目类型与阶段，你确认或修正 | `stage_profile.json`、`confirmed_stage_profile.json` |
| 第二遍审查 | Python 选条款，模型检查原文并生成补充记录，Python 校验结果 | `review/scope_filter.json`、`review/pack.md`、`review/findings.json`、`review/gate_report.json`、`review/review.json` |
| 归档 | 重查原文与审查结果，生成两种格式的报告并登记 | `reports/review-report.docx`、`reports/review-report.html`、`reports/archive.json` |

“项目类型”“项目阶段”“文档类型”是三个输入，会影响不同的地方。

| 输入 | 例子 | 用在哪里 |
| --- | --- | --- |
| 项目类型 | 嵌入式与 AI 结合 `embedded_ai` | 决定通用标准之外还加载哪份专项标准 |
| 项目阶段 | 开发 `development` | 决定哪些研发条款现阶段需要审查 |
| 文档类型 | 设计报告 `design_report` | 决定该文件应满足哪些格式和内容模板检查项 |

同一个项目处于开发阶段时，仍可以提交设计报告。程序会按开发阶段选研发条款，同时按设计报告加载模板项。

## 2. 收件如何把 Word 变成可引用的原文

`project_flow.intake()` 把文件复制到 `output/projects/项目编号/文件编号/source/`。项目编号和文件编号由你指定。`case.json` 是收件登记，记录文档类型、前置文件要求和文件的 SHA-256 指纹。审查和归档前，`check_source()` 会核对指纹，确保使用的是收件时保存的原文和解析结果。原文修订后，用新文件编号重新收件。

[core/document_parser.py](../core/document_parser.py) 的 `parse_docx()` 读取 `.docx`。段落和表格保留原有顺序，每个块得到一个编号，例如 `B0011`。块上的 `heading_path` 保存它所属的标题层级。审查文本中的 `R2C3` 表示表格第 2 行第 3 列。旧式 `.doc` 需要额外提供编辑器导出的 HTML，由 [core/html_to_docjson.py](../core/html_to_docjson.py) 转成同样的块结构。

打开 `doc.json` 时，先看 `metadata` 确认文件名，再找 `blocks`。如果报告引用了 `B0011`，在 `blocks` 里找到对应的 `block_id`，就能沿着标题路径和块内容回到 Word。Word 中使用标题样式的段落还会成为后续逐节审查的分节依据。

## 3. 第一遍怎样决定审查范围

[core/stage_probe.py](../core/stage_probe.py) 的 `run_stage_probe()` 把原文块整理成带编号的文本，请模型给出项目类型、阶段、理由和证据。`validate_stage_result()` 核对答复中的证据。此时的 `stage_profile.json` 保存的是待确认建议。

[core/stage_confirm.py](../core/stage_confirm.py) 的 `confirm_stage()` 在终端展示建议。接受就输入 `y`，需要修正就输入 `n` 并按提示填写。保存后的 `confirmed_project_kind` 和 `confirmed_stage` 才是筛选研发条款用的值。

收件时识别的文档类型走另一条路线。[core/classify.py](../core/classify.py) 的 `build_template_scope()` 用封面标题匹配 [standards/document_templates.json](../standards/document_templates.json)。封面无法唯一匹配时，可以用 `--document-type` 指定设计报告 `design_report`、阶段总结 `progress_report`、立项分析报告 `initiation_analysis`、样机测试报告 `prototype_test_report` 或结题报告 `final_report`。这份配置会选出相应的 `FMT-…` 模板检查项。

## 4. 跟着 GEN-001 读一遍第二遍审查

你可以边读这一节，边打开 [standards/general.json](../standards/general.json)，搜索 `GEN-001`。这一条叫“研发目标明确性”。规则有哪些问题要问、要找哪类证据、适用于哪些阶段，都写在这个 JSON 对象里。

1. **加载标准。** [core/standard_loader.py](../core/standard_loader.py) 的 `load_standards()` 检查标准文件结构，按确认的项目类型加载通用标准和对应专项标准。`GEN-001` 来自通用标准。
2. **筛选条款。** [core/scope_filter.py](../core/scope_filter.py) 的 `filter_requirements()` 检查每条规则的 `applicable_stages` 和 `applicability`。`GEN-001` 包含 `development`，且标为 `required`，所以在开发阶段被标为 `in_scope`。阶段不匹配的条款记为 `out_of_scope`。适用于当下阶段但有额外适用条件的条款记为 `conditional_pending`，第二遍还要结合原文判断条件是否满足。
3. **把规则和原文交给模型。** [run_review.py](../run_review.py) 的 `prepare_review()` 读取 `doc.json` 和确认档案，构建范围并加入模板项。`build_review_pack()` 把本次要审的条款、审查问题和证据要求，与带编号的文档正文拼成 `pack.md`。[core/review_findings.py](../core/review_findings.py) 的 `request_findings()` 用它发起逐条审查。这里就是标准 JSON 进入模型上下文的地方。
4. **把模型答案对回原文。** 假设模型将 `GEN-001` 的证据定位到 `B0011` 的 `R2C3`。`build_findings()` 检查条款覆盖和结论字段，`validate_evidence()` 检查块与单元格，`resolve_evidence_quote()` 从对应位置取原文。答复若显式提供引文，程序会检查它能否在该位置找到。经过核验的定位和引文一起写进 `findings.json`。

`scope_filter.json` 回答“这次审哪些规则”。`findings.json` 回答“每条规则查出了什么，以及证据在哪里”。条款结论会标为 `satisfied`（满足）、`issue`（有问题）、`insufficient_evidence`（证据不足）或 `not_applicable`（不适用）。代码能核对字段、覆盖和引用位置，条款判断仍要结合原文阅读。

### 单份文档的实质审查

[standards/consistency.json](../standards/consistency.json) 给各阶段提供通用自洽条款，核对重复指标的口径、实测与结论、时间线，以及标题中具体的事实判断。比如两处记录都指同一串口的波特率，却分别写了 115200 和 9600。模型需要说明它们为何指向同一对象。Python 会要求两处不同的原文位置，并取回对应的引文。

[standards/design_review.json](../standards/design_review.json) 的 `DES-001` 用于设计报告，从方案设计阶段起逐项核对主要目标能否关联到技术措施和验证安排。验证计划可以放在正文、表格或其他章节。只要目标、方案和验证之间的关系可查，换章节名也能核对。设计阶段的验证计划本身可以作为安排的证据。

## 5. 条款审完后，为什么还要检查章节和报告门禁

第二遍还处理两类记录。[core/review_advisories.py](../core/review_advisories.py) 根据 [config/advisory_catalog.json](../config/advisory_catalog.json) 盘查项目特质和干系人，整理文档中值得追问的覆盖缺口。补充提示有自己的记录字段，条款结论仍保存在 `findings` 列表中。[core/review_execution.py](../core/review_execution.py) 的 `build_section_plan()` 按标题切章节，再按已核验引文，把条款命中关联到相应章节。

[core/review_gates.py](../core/review_gates.py) 的 `require_report_ready()` 重查以下三组记录。这里的“通过”表示审查记录满足报告生成要求。报告仍会展示发现的问题和证据不足项。

| 门禁 | 检查内容 |
| --- | --- |
| `context_gate` | 项目特质的审查记录、覆盖状态和证据 |
| `stakeholder_gate` | 干系人的审查记录、覆盖状态和证据 |
| `execution_gate` | E1 检查章节覆盖，E2 核对条款结果及各节命中，E3 校验被隐藏的模板项属于当次模板，E4 核对固定的项目特质方向，E5 核对选中干系人的问题、评估及证据 |

`gate_report.json` 记录检查结果和通过状态。`project_flow.review()` 先在临时目录完成审查，校验通过后才发布 `review/` 并写入审查回执。看到 `reviewed` 时，说明已经有这次审查的回执，可以执行归档。

## 6. 从审查结果到 Word、HTML 和工作台

`project_flow.finalize()` 要求已有审查回执，并核对前置文件情况。[build_report.py](../build_report.py) 的 `export_reports()` 用原文、范围和审查结果重新检查门禁。通过后，[core/review_report.py](../core/review_report.py) 的 `build_report_data()` 组装报告内容，`write_word()` 和 `write_html()` 读取同一份数据输出两个版本。

[core/project_storage.py](../core/project_storage.py) 的 `rebuild_workbench()` 维护项目库根目录下的 `workbench.md`。其中的状态由实际收件、前置文件和回执推导。

| 状态 | 含义 |
| --- | --- |
| `blocked` | 缺少这份文件要求的前置文件 |
| `ready` | 已收件，当前没有缺件阻塞，可以准备审查 |
| `reviewed` | 审查记录已通过门禁并保存 |
| `archived` | Word 和 HTML 已生成，并写入归档回执 |

### 样机测试报告怎样核对上游设计

样机测试报告的文档类型为 `prototype_test_report`。收件时会登记设计报告为前置材料。审查时用 `--design-document` 传入同项目的设计文件编号，例如 `design-v2`。编号对应收件时固定的文件快照。即使同项目已有更新的设计稿，这份报告仍会追溯到你选定的版本。

[core/design_test_review.py](../core/design_test_review.py) 先从设计原文提取指标、目标、单位、验证阶段和证据，再用这份清单逐项对照测试原文。每个指标得到一致、偏离、未找到证据或待人工核实的结论。程序会检查编号覆盖和两份文档各自的证据位置。`review/design_test_review.json` 保存逐项结果和设计快照指纹，Word 和 HTML 报告会显示所选设计编号以及双方原文。上游设计稿收件后即可作为核对材料，其待审状态仍可在工作台看到。

如果收件时用 `--requires` 声明了前置文档类型，程序会在同一个项目下查找。前置文件已经收件但还没审，会显示为待审。前置文件缺失时，补件后可继续，也可以用 `review --proceed-with-missing "理由"` 记录明确的开审决定。

### 结题报告怎样追溯立项目标和测试实证

立项分析报告的文档类型为 `initiation_analysis`。当前的检查项参考 v2.9 立项内容基线中的目标分析和可行性分析，供试点定位。正式模板的必填项应以实际使用的 Word 模板为准。

结题审查同时指定 `--initiation-document` 和 `--test-document` 后，会启用完整文件链核对。程序根据样机测试审查回执找到当时锁定的设计版本。立项和设计可直接使用已收件的文件，样机测试必须已完成跨文件审查。

[core/closure_review.py](../core/closure_review.py) 对每项立项目标分别检查两件事。第一是目标是否沿用。如有变更，要查设计原文里有没有变更依据。第二是结题中的达成声明能否回到样机测试记录。测试值支持结题所述和测试指标合格是两件事，例如结题如实写明某项未达标，可以有测试证据支持。每个已证实或被反驳的达成声明要引用结题原文和既有测试核对项中的原文位置。

结果保存在 `review/closure_review.json`，归档时写入 Word 和 HTML。未提供两个上游编号的结题审查仍可按单份文档流程运行。

## 7. 日常操作

从项目根目录打开 PowerShell。项目使用 `requirements.txt` 中的依赖。第一遍识别和第二遍在线审查会将处理后的文档文本随请求发给配置的模型服务。[config/settings.py](../config/settings.py) 从项目根目录的 `.env` 读取 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`，也支持可选的 `LLM_TIMEOUT`。

下面用项目里的 `input/test.docx` 演示完整操作。请逐行执行，等终端提示确认完项目类型和阶段后，再运行 `review`。换成自己的文档时，替换输入路径和编号，并让收件路径、后续命令和 `$caseDir` 保持一致。

```powershell
$python = '.\.venv\Scripts\python.exe'
$project = 'smart-plant'
$document = 'design-v1'
$root = 'output/guide-run/projects'
$caseDir = "$root/$project/$document"

& $python project_flow.py --root $root intake input/test.docx --project $project --document $document
& $python -m core.stage_probe "$caseDir/doc.json" -o "$caseDir/stage_profile.json"
& $python -m core.stage_confirm "$caseDir/stage_profile.json" -o "$caseDir/confirmed_stage_profile.json"
& $python project_flow.py --root $root review --project $project --document $document --stage-profile "$caseDir/confirmed_stage_profile.json"
& $python project_flow.py --root $root finalize --project $project --document $document
Invoke-Item "$caseDir/reports/review-report.html"
```

要查看所有项目的进度，在同一终端执行 `& $python project_flow.py --root $root status`，打开 `$root/workbench.md`。如果想用同一份原文再独立审一次，保留项目编号，换一个新的文件编号重新收件。同一个编号已经有通过门禁的审查时，`review` 会使用已有记录。

### 格式检查、干系人和外部参考

[core/format_review.py](../core/format_review.py) 直接检查 `doc.json`。目前 `LAY-01` 定位标题级别跳跃，`LAY-02` 定位独立出现的占位符，例如 `[TBD]` 或「待补充」。正文里正常的一句「线长待补充，采购前共同确认」不会按这一规则命中。格式结果在 `review/format_report.json` 和正式报告中可查。想只跑格式检查时，可以执行 `python -m core.format_review <doc.json>`。页眉页脚、文本框、图内文字及公式仍列入人工核实。

新审查按确认阶段指定一个必须参与核对的角色。

| 项目阶段 | 固定角色 |
| --- | --- |
| 立项、开发 | 项目负责人 |
| 设计 | 系统设计人员 |
| 集成与测试 | 测试人员 |
| 验收 | 质量复核人员 |

其余角色根据文档里的职责线索参与。固定角色即使没有发现缺口，仍要在 `findings.json` 的 `stakeholder_trace` 中保留覆盖判断和原文。E5 门禁会核对这一条。

已经人工查阅的外部资料可以在 `project_flow.py review` 时用 `--references 文件.json` 登记。文件是 JSON 列表，每条包含 `title`、`url`、`direction`、`snapshot_text`、`quote`、`note` 和项目原文的 `evidence`。例如 `direction` 可填 `interfaces`，`evidence` 可填 `[{"block_id":"B0004"}]`，表格证据再加 `cell_id`。

[core/external_references.py](../core/external_references.py) 校验摘录是否逐字出现在给定快照中，以及项目原文位置是否可回查。资料留存在 `review/external_references.json`，归档报告显示来源地址、摘录及相关项目原文。来源真实性和适用性仍由人工判断，程序不会访问这个网址。

### 安装与常见排查

若还没有虚拟环境，在项目根目录执行：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

模型连接问题先检查 `.env` 中的服务地址、模型名称和超时配置，日志及文档使用配置项名称即可。下面几种错误可从产物定位：

| 现象 | 从哪里核查 |
| --- | --- |
| 识别不了文件类型 | 看封面是否有明确类型标题，必要时在收件命令传 `--document-type`。 |
| 审查提示没有收件记录 | 确认 `--root`、项目编号、文件编号与收件时一致。 |
| 阶段档案来源不一致 | 从本次收件的 `doc.json` 重新识别和人工确认，检查 `source_file`。 |
| 审查门禁失败 | 看终端报出的门禁编号与错误，结合审查包、块号、条款覆盖和角色追问定位。未通过的临时结果不会形成审查回执。 |
| 归档或打开 HTML 失败 | 先确认 `review` 已成功，再执行 `finalize`，从该文件自己的 `reports/` 打开实际生成的 HTML。 |
| 前置文件已收件仍无法审查 | 样机测试要明确传入设计编号。结题完整链需要所选样机测试已完成跨文件审查。 |

完整自动化回归命令和预期见 [QUALITY.md](QUALITY.md)。使用临时或独立项目库跑演练，便于保留基准归档。

## 8. 回到代码时，从要回答的问题进入

| 你想弄清的事 | 先打开哪里 |
| --- | --- |
| 终端参数怎么变成 Python 函数调用？ | [project_flow.py](../project_flow.py) 的 `main()`。`argparse` 把命令行参数放进 `args`，例如 `args.command` 决定走哪个子命令。 |
| JSON 如何被 Python 使用？ | [core/scope_filter.py](../core/scope_filter.py) 的 `load_json()` 和 `filter_requirements()`。JSON 对象读进来是字典，数组读进来是列表。`item["applicable_stages"]` 取出一条标准里的阶段列表。 |
| 为什么这条规则进了审查包？ | `scope_filter.json` 里搜条款编号，再看 `filter_requirements()` 如何写入状态和理由。若是模板项，读 [core/classify.py](../core/classify.py) 的 `build_template_scope()`。 |
| 模型究竟收到了什么？ | 先打开 `review/pack.md`，再对照 [prompts/](../prompts/) 和 [core/llm_client.py](../core/llm_client.py)。审查包保存了条款和原文，各次请求还会配上对应的提示词或结构化上下文。 |
| 为什么报告指向这一段话？ | 在 `findings.json` 找对应条款的 `evidence`，沿 `block_id` 和可选的 `cell_id` 回到 `doc.json`。代码入口是 [core/review_findings.py](../core/review_findings.py) 的 `validate_evidence()`。 |
| 为什么这里有条审查记录，却还不能导出报告？ | 先看终端的门禁报错，再读 [core/review_gates.py](../core/review_gates.py) 的 `run_review_gates()`。项目流程只会发布通过门禁的正式审查目录。 |

## 9. 使用本地 API

在项目根目录安装依赖并启动服务。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn review_api:app --host 127.0.0.1 --port 8000
```

在浏览器打开 `http://127.0.0.1:8000/docs` 查看接口。API 默认写入 `output/api-projects`，这是独立的本地项目库。CLI 可用 `--root output/api-projects` 打开同一库。

以下用 `P` 表示 `/api/projects/{project}/documents/{document}`，项目与文件编号遵循 CLI 的小写编号规则。

| 接口 | 输入与结果 |
| --- | --- |
| `GET /api/document-types` | 查询收件支持的文档类型。 |
| `POST P/intake` | 通过 multipart 上传 `source`。可传 `document_type`、可重复的 `requires`，以及旧式 Word 对应的 `editor_html`。单个上传文件上限 25 MiB。 |
| `POST P/stage-probe` | 排队执行第一遍识别。离线请求将固定阶段建议放在 `model_response`，在线请求显式设置 `"mode": "online"`。返回任务编号和初始进度。 |
| `GET P/stage`、`PUT P/stage` | 获取建议与确认档案，或用 `project_kind`、`stage` 提交确认。也可以跳过模型建议直接人工确认。 |
| `POST P/review` | 排队执行第二遍审查，门禁通过后自动归档。离线请求将固定答复放在 `model_response`，跨文档核对另传 `chain_response`。上游文档通过 `design_document` 或 `initiation_document` 与 `test_document` 指定。可传外部快照 `references` 和缺件开审理由 `proceed_with_missing`。 |
| `GET /api/tasks/{task_id}` | 轮询 `status`、`step`、`completed_steps`、`total_steps` 与 `error`。状态为 `queued`、`running`、`succeeded` 或 `failed`。审查任务的两步为审查和归档。 |
| `GET /api/projects/{project}/documents`、`GET P` | 列出项目文件或查询单份文件、前置材料及归档状态。 |
| `GET P/result`、`GET P/evidence` | 获取已发布的结论与门禁信息，或按块号和单元格号回查结构化原文。 |
| `GET P/reports/docx`、`GET P/reports/html` | 下载已归档报告。 |

普通请求失败返回 HTTP 状态码和 `error.code`、`error.message`。已进入队列的失败任务返回 `status: failed`，错误原因在任务的 `error` 中。按错误提示修正后可以重试。已通过审查但归档失败的文件可以重提原审查请求，让工作流继续归档。

离线验证可用 [CLI 基线](../baseline/cli-baseline-v0.1/README.md) 中的 Word 原件、阶段档案和答复 JSON。API 服务设计用于单进程本机运行。任务编号与进度保存在内存中，重启后可通过项目和文件编号查询磁盘上的收件、确认、结论及归档。

## 10. 使用网页审查工作台

先按上节启动 FastAPI。在另一个 PowerShell 窗口从项目根目录运行以下命令，打开 `http://127.0.0.1:5173`。

```powershell
cd frontend
npm ci
npm run dev
```

前端通过 Vite 将 `/api` 请求转给本机 FastAPI，默认端口为 `8000`。API 若使用其他端口，在启动 Vite 前设置 `$env:REVIEW_API_TARGET`，例如 `http://127.0.0.1:8010`。

用 SP-001 验收一次网页流程。

1. 输入项目编号及文件编号，例如 `smart-plant` 和 `design-v1`，选择或拖入 [原稿 test.docx](../baseline/cli-baseline-v0.1/cases/SP-001/inputs/test.docx)。文档类型可自动识别，也可手动指定，然后点「上传文档」。
2. 选填 [冻结的阶段建议](../baseline/cli-baseline-v0.1/reference/historical/SP-001/stage_profile.json) 以查看建议。项目类型选「嵌入式项目」，研发阶段选「需求与方案设计」，再点「确认阶段」。
3. 选择 [冻结的审查答复](../baseline/cli-baseline-v0.1/cases/SP-001/replay/test.response.json)，点「开始离线审查」。右侧显示任务进度。审查归档后可按条款结论筛选，点块号或单元格号查看原文。
4. 从结果页下载 Word 或 HTML。切到「历史记录」，按项目编号、文件编号或文件名查找并重开已归档结果。

SP-003 和 SP-004 先把上游文件收件到同一项目，再按网页提示填文件编号和 `*.chain.json`。SP-005 的 `references.json` 在「外部资料和缺件处理」中选择。全部冻结样本及预期见 [基线清单](../baseline/cli-baseline-v0.1/README.md)。

在 `frontend` 下运行 `npm run build` 可构建前端，运行 `npm run test:e2e` 可用已安装的 Chrome 和仓库根目录的 Python 虚拟环境复跑浏览器验收。测试会在临时项目库中运行。

## 11. 记录和导出人工反馈

1. 在「历史记录」打开已归档文档，在条款旁点「评价或修改」。填写评审人，并选择「评价正确」「误报」「部分正确」或「人工修改」。人工修改可填写修订状态、理由、建议和原文证据位置。
2. 用「记录漏检」补记遗漏问题。可关联当次范围内的条款，也可保存为报告级漏检。例如，定位到表格时填写 `B0105 / R2C4`，定位到段落时填写 `B0062`。每行一处，程序会从原稿快照取回引文。
3. 点「反馈历史」回查历次记录、原结论和修改后内容。结果页显示该报告最近的人工修订，归档 Word 和 HTML 保留原审结果。反馈历史可导出本文件的 JSON，项目历史页可导出全部反馈。

默认数据库是 `output/api-projects/.feedback.sqlite3`。同一提交编号重试时返回原记录。API 用 `GET P/feedback` 回查、`POST P/feedback` 追加记录、`GET P/feedback/export` 导出本文件、`GET /api/feedback/export` 导出全部反馈。

导出包含项目和文件编号、归档标识、报告文件指纹、条款编号、当次规则来源与版本、原审查结论、评审人、反馈时间、人工修订和证据。在线审查采集实际请求的模型标识和服务返回的标识。服务返回别名时保留该别名。离线回放保存答复 SHA-256，历史模型版本缺失时标记为未记录。旧归档通过报告文件指纹回查，缺少归档时审查文件指纹的记录标为 `legacy_unverified`。
