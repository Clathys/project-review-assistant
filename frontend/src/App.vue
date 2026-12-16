<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowLeft, ArrowRight, Check, Clock, Document, Download, FolderOpened, UploadFilled } from '@element-plus/icons-vue'
import { casePath, readJson, request } from './api'
import ReviewResults from './ReviewResults.vue'

const types = ref({})
const history = ref([])
const view = ref('review')
const active = ref(null)
const suggestion = ref(null)
const confirmation = ref(null)
const editingStage = ref(false)
const result = ref(null)
const evidence = ref(null)
const task = ref(null)
const busy = ref(false)
const error = ref('')
const query = ref('')
const file = ref(null)
const editorHtml = ref(null)
const responseFile = ref(null)
const chainFile = ref(null)
const referenceFile = ref(null)
const dragging = ref(false)
const intake = reactive({ project_id: '', document_id: '', document_type: '' })
const stageFields = reactive({ project_kind: '', stage: '' })
const upstream = reactive({ design_document: '', initiation_document: '', test_document: '', proceed_with_missing: '' })

const kinds = {
  embedded: '嵌入式项目', artificial_intelligence: '人工智能项目', embedded_ai: '嵌入式与 AI 协同',
}
const stages = {
  planning: '立项与可行性', design: '需求与方案设计', development: '开发与实现',
  integration_testing: '集成与测试', acceptance: '验收与结题',
}
const taskLabels = {
  queued: '等待执行', stage_probe: '正在读取阶段建议', review: '正在核验条款与证据',
  archive: '正在生成报告', done: '处理完成',
}
const recordLabels = { ready: '已收件', blocked: '缺少前置材料', reviewed: '已审查', archived: '已归档' }
const currentPath = computed(() => active.value ? casePath(active.value) : '')
const archived = computed(() => active.value?.status === 'archived')
const progress = computed(() => task.value ? Math.round(task.value.completed_steps * 100 / task.value.total_steps) : 0)
const reviewType = computed(() => active.value?.document_type.type)
const historyRows = computed(() => {
  const term = query.value.trim().toLowerCase()
  return history.value.filter(row => [row.source_name, row.project_id, row.document_id].some(
    value => value.toLowerCase().includes(term),
  ))
})
const currentStep = computed(() => archived.value ? 3 : confirmation.value && !editingStage.value ? 2 : active.value ? 1 : 0)
const steps = [
  { label: '上传原稿', detail: '登记 Word 文件与类型' },
  { label: '确认阶段', detail: '核对项目类型及研发阶段' },
  { label: '审查归档', detail: '回放离线答复并生成报告' },
]

async function perform(action) {
  busy.value = true
  error.value = ''
  try {
    await action()
  } catch (problem) {
    error.value = problem.message
  } finally {
    busy.value = false
  }
}

async function refreshHistory() {
  history.value = await request('/api/history')
}

onMounted(() => perform(async () => {
  const [documentTypes] = await Promise.all([request('/api/document-types'), refreshHistory()])
  types.value = documentTypes
}))

function selectSource(source) {
  if (!source) return
  if (!/\.docx?$/i.test(source.name)) {
    error.value = '请选择 .docx 或 .doc 文件。'
    return
  }
  file.value = source
  editorHtml.value = null
  error.value = ''
  const stem = source.name.replace(/\.docx?$/i, '').toLowerCase()
  if (!intake.document_id && /^[a-z0-9][a-z0-9_-]{0,63}$/.test(stem)) intake.document_id = stem
}

function changeSource(event) {
  selectSource(event.target.files[0])
  event.target.value = ''
}

function dropSource(event) {
  dragging.value = false
  selectSource(event.dataTransfer.files[0])
}

function resetReview() {
  active.value = null
  suggestion.value = null
  confirmation.value = null
  editingStage.value = false
  result.value = null
  evidence.value = null
  task.value = null
  file.value = null
  editorHtml.value = null
  responseFile.value = null
  chainFile.value = null
  referenceFile.value = null
  Object.assign(intake, { project_id: '', document_id: '', document_type: '' })
  Object.assign(stageFields, { project_kind: '', stage: '' })
  Object.assign(upstream, { design_document: '', initiation_document: '', test_document: '', proceed_with_missing: '' })
}

function startNew() {
  resetReview()
  error.value = ''
  view.value = 'review'
}

async function loadCase(record) {
  const path = casePath(record)
  const [status, phase] = await Promise.all([request(path), request(path + '/stage')])
  active.value = status
  suggestion.value = phase.suggestion
  confirmation.value = phase.confirmation
  stageFields.project_kind = phase.confirmation?.confirmed_project_kind || phase.suggestion?.project_kind || ''
  stageFields.stage = phase.confirmation?.confirmed_stage || phase.suggestion?.stage || ''
  if (['archived', 'reviewed'].includes(status.status)) {
    const [findings, original] = await Promise.all([request(path + '/result'), request(path + '/evidence')])
    result.value = findings
    evidence.value = original
  }
}

function openRecord(record) {
  return perform(async () => {
    resetReview()
    await loadCase(record)
    view.value = 'review'
  })
}

function showHistory() {
  view.value = 'history'
  return perform(refreshHistory)
}

function upload() {
  return perform(async () => {
    if (!file.value) throw new Error('请选择 Word 源文件。')
    if (!intake.project_id.trim() || !intake.document_id.trim()) throw new Error('请填写项目编号和文件编号。')
    if (/\.doc$/i.test(file.value.name) && !editorHtml.value) throw new Error('旧式 .doc 需要配套的 HTML 导出件。')
    const body = new FormData()
    body.append('source', file.value)
    if (intake.document_type) body.append('document_type', intake.document_type)
    if (editorHtml.value) body.append('editor_html', editorHtml.value)
    const status = await request(casePath({ project_id: intake.project_id.trim(), document_id: intake.document_id.trim() }) + '/intake',
      { method: 'POST', body })
    await loadCase(status)
    await refreshHistory()
  })
}

async function awaitTask(initial) {
  task.value = initial
  while (['queued', 'running'].includes(task.value.status)) {
    await new Promise(resolve => setTimeout(resolve, 350))
    task.value = await request(`/api/tasks/${initial.task_id}`)
  }
  if (task.value.status === 'failed') throw new Error(task.value.error?.message || '任务执行失败。')
}

function loadSuggestion(event) {
  const selected = event.target.files[0]
  event.target.value = ''
  if (!selected) return
  return perform(async () => {
    const body = { mode: 'offline', model_response: await readJson(selected, '阶段建议') }
    const initial = await request(currentPath.value + '/stage-probe', { method: 'POST', body })
    await awaitTask(initial)
    await loadCase(active.value)
  })
}

function confirmStage() {
  return perform(async () => {
    if (!stageFields.project_kind || !stageFields.stage) throw new Error('请选择项目类型和研发阶段。')
    confirmation.value = await request(currentPath.value + '/stage', { method: 'PUT', body: { ...stageFields } })
    await loadCase(active.value)
    editingStage.value = false
  })
}

function editStage() {
  responseFile.value = null
  chainFile.value = null
  referenceFile.value = null
  editingStage.value = true
}

function cancelStageEdit() {
  stageFields.project_kind = confirmation.value.confirmed_project_kind
  stageFields.stage = confirmation.value.confirmed_stage
  editingStage.value = false
}

function runReview() {
  return perform(async () => {
    const body = { mode: 'offline', model_response: await readJson(responseFile.value, '离线答复') }
    for (const [key, value] of Object.entries(upstream)) {
      if (value.trim()) body[key] = value.trim()
    }
    if (chainFile.value) body.chain_response = await readJson(chainFile.value, '跨文件答复')
    if (referenceFile.value) body.references = await readJson(referenceFile.value, '外部资料')
    const initial = await request(currentPath.value + '/review', { method: 'POST', body })
    await awaitTask(initial)
    await loadCase(active.value)
    await refreshHistory()
  })
}

function dateText(iso) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(iso))
}
</script>

<template>
  <div class="workspace">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-icon"><Document /></span>
        <span>研发审查台<small>项目文档工作台</small></span>
      </div>
      <nav aria-label="工作台">
        <button type="button" :class="{ selected: view === 'review' }" :aria-current="view === 'review' ? 'page' : undefined"
          :disabled="busy" @click="view = 'review'"><Document />文档审查</button>
        <button type="button" :class="{ selected: view === 'history' }" :aria-current="view === 'history' ? 'page' : undefined"
          :disabled="busy" @click="showHistory"><Clock />历史记录</button>
      </nav>
      <div class="sidebar-footer"><span></span>本地项目库</div>
    </aside>

    <main class="content">
      <header class="page-header">
        <div>
          <h1>{{ view === 'history' ? '历史记录' : '文档审查' }}</h1>
          <p>{{ view === 'history' ? '按项目、文件编号或文件名查找已登记的文档。' : '上传研发文档，确认审查范围并查看原文证据。' }}</p>
        </div>
        <span class="mode-tag"><span></span>离线回放</span>
      </header>
      <el-alert v-if="error" class="notice" title="操作未完成" :description="error" type="error" show-icon
        @close="error = ''" />

      <section v-if="view === 'history'" class="panel history-panel" aria-label="历史记录列表">
        <div class="panel-heading history-heading">
          <div><h2>项目文档</h2><p>{{ history.length }} 份已登记文档</p></div>
          <div class="history-actions">
            <el-input v-model="query" aria-label="搜索历史记录" placeholder="搜索历史记录" clearable />
            <a class="download-link secondary" href="/api/feedback/export"><Download />导出全部反馈</a>
          </div>
        </div>
        <div v-if="historyRows.length" class="table-scroll">
          <table class="history-table">
            <thead><tr><th>文件</th><th>项目 / 文件编号</th><th>状态</th><th>收件时间</th><th><span class="sr-only">操作</span></th></tr></thead>
            <tbody>
              <tr v-for="row in historyRows" :key="casePath(row)">
                <td><strong>{{ row.source_name }}</strong><small>{{ row.document_type.label }}</small></td>
                <td>{{ row.project_id }} / {{ row.document_id }}</td>
                <td><el-tag :type="row.status === 'archived' ? 'success' : 'info'" effect="light">{{ recordLabels[row.status] }}</el-tag></td>
                <td>{{ dateText(row.received_at) }}</td>
                <td><el-button text type="primary" :disabled="busy" @click="openRecord(row)">打开<ArrowRight class="button-icon" /></el-button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <el-empty v-else :description="query ? '没有符合条件的记录' : '暂无项目文档'" :image-size="86" />
      </section>

      <div v-else class="review-grid">
        <div class="main-column">
          <section v-if="!active" class="panel">
            <div class="panel-heading"><h2>上传文档</h2><p>项目编号用于关联同一项目的设计、测试与结题材料。</p></div>
            <form class="panel-body" @submit.prevent="upload">
              <div class="field-grid">
                <div class="field"><label for="project-id">项目编号</label><el-input id="project-id" v-model="intake.project_id" placeholder="例如 smart-plant" /></div>
                <div class="field"><label for="document-id">文件编号</label><el-input id="document-id" v-model="intake.document_id" placeholder="例如 design-v1" /></div>
              </div>
              <div class="field">
                <label for="document-type">文档类型</label>
                <el-select id="document-type" v-model="intake.document_type" aria-label="文档类型" placeholder="自动识别" clearable>
                  <el-option v-for="(type, code) in types" :key="code" :label="type.label" :value="code" />
                </el-select>
              </div>
              <label class="dropzone" :class="{ dragging }" @dragover.prevent="dragging = true"
                @dragleave="dragging = false" @drop.prevent="dropSource">
                <input id="source-file" class="sr-only" type="file" accept=".doc,.docx" aria-label="选择 Word 文件" @change="changeSource">
                <span class="upload-icon"><UploadFilled /></span>
                <strong>{{ file ? file.name : '拖放 Word 文件，或点击选择' }}</strong>
                <small>{{ file ? `${(file.size / 1024).toFixed(1)} KiB · 点击可更换文件` : '支持 .docx 和 .doc · 单个文件不超过 25 MiB' }}</small>
              </label>
              <div v-if="file && /\.doc$/i.test(file.name)" class="field file-field">
                <label for="editor-html">配套 HTML 导出件</label>
                <input id="editor-html" type="file" accept=".html,.htm" @change="editorHtml = $event.target.files[0]">
              </div>
              <div class="panel-actions"><el-button type="primary" native-type="submit" :loading="busy">上传文档<ArrowRight class="button-icon" /></el-button></div>
            </form>
          </section>

          <template v-else>
            <section class="panel file-bar">
              <span class="file-icon"><Document /></span>
              <div><strong>{{ active.source_name }}</strong><p>{{ active.project_id }} / {{ active.document_id }} · {{ active.document_type.label }}</p></div>
              <el-button text :disabled="busy" @click="startNew"><ArrowLeft class="button-icon" />新建审查</el-button>
            </section>

            <section v-if="!confirmation || editingStage" class="panel">
              <div class="panel-heading"><h2>确认项目类型与阶段</h2><p>确认值用于筛选本次审查的研发条款。</p></div>
              <form class="panel-body" @submit.prevent="confirmStage">
                <div class="field file-field">
                  <label for="stage-file">载入离线阶段建议 <small>选填</small></label>
                  <input id="stage-file" type="file" accept=".json" :disabled="busy" @change="loadSuggestion">
                  <p v-if="suggestion" class="helper">{{ suggestion.reasoning }}</p>
                </div>
                <div class="field-grid">
                  <div class="field"><label for="project-kind">项目类型</label>
                    <el-select id="project-kind" v-model="stageFields.project_kind" aria-label="项目类型" placeholder="请选择">
                      <el-option v-for="(label, code) in kinds" :key="code" :label="label" :value="code" />
                    </el-select>
                  </div>
                  <div class="field"><label for="project-stage">研发阶段</label>
                    <el-select id="project-stage" v-model="stageFields.stage" aria-label="研发阶段" placeholder="请选择">
                      <el-option v-for="(label, code) in stages" :key="code" :label="label" :value="code" />
                    </el-select>
                  </div>
                </div>
                <div class="panel-actions">
                  <el-button v-if="editingStage" :disabled="busy" @click="cancelStageEdit">取消修改</el-button>
                  <el-button type="primary" native-type="submit" :loading="busy">确认阶段</el-button>
                </div>
              </form>
            </section>

            <section v-if="confirmation && !archived && !editingStage" class="panel">
              <div class="panel-heading result-heading">
                <div><h2>离线审查</h2><p>上传与本次原稿及确认阶段配套的固定答复。</p></div>
                <el-button v-if="!result" text type="primary" :disabled="busy" @click="editStage">修改阶段</el-button>
              </div>
              <form class="panel-body" @submit.prevent="runReview">
                <div class="field file-field">
                  <label for="review-file">离线审查答复</label>
                  <input id="review-file" type="file" accept=".json" :disabled="busy" @change="responseFile = $event.target.files[0]">
                </div>
                <div v-if="reviewType === 'prototype_test_report'" class="field">
                  <label for="design-id">上游设计文件编号</label><el-input id="design-id" v-model="upstream.design_document" />
                </div>
                <div v-if="reviewType === 'final_report'" class="field-grid">
                  <div class="field"><label for="initiation-id">立项文件编号</label><el-input id="initiation-id" v-model="upstream.initiation_document" /></div>
                  <div class="field"><label for="test-id">样机测试文件编号</label><el-input id="test-id" v-model="upstream.test_document" /></div>
                </div>
                <div v-if="['prototype_test_report', 'final_report'].includes(reviewType)" class="field file-field">
                  <label for="chain-file">跨文件答复</label>
                  <input id="chain-file" type="file" accept=".json" :disabled="busy" @change="chainFile = $event.target.files[0]">
                </div>
                <details class="options">
                  <summary>外部资料和缺件处理</summary>
                  <div class="field file-field"><label for="reference-file">外部资料快照</label>
                    <input id="reference-file" type="file" accept=".json" :disabled="busy" @change="referenceFile = $event.target.files[0]">
                  </div>
                  <div class="field"><label for="missing-reason">缺件开审理由</label><el-input id="missing-reason" v-model="upstream.proceed_with_missing" /></div>
                </details>
                <div class="panel-actions"><el-button type="primary" native-type="submit" :loading="busy">开始离线审查</el-button></div>
              </form>
            </section>

            <ReviewResults v-if="result" :result="result" :evidence="evidence" :record="active" :key="currentPath">
              <div v-if="archived" class="downloads">
                <a class="download-link" :href="currentPath + '/reports/docx'"><Download />下载 Word</a>
                <a class="download-link secondary" :href="currentPath + '/reports/html'"><Download />下载 HTML</a>
              </div>
            </ReviewResults>
          </template>
        </div>

        <aside class="progress-column">
          <section class="panel progress-panel">
            <div class="panel-heading"><h2>审查进度</h2></div>
            <ol class="steps">
              <li v-for="(step, index) in steps" :key="step.label" :class="{ done: currentStep > index, current: currentStep === index }">
                <span class="step-marker"><Check v-if="currentStep > index" /><template v-else>{{ index + 1 }}</template></span>
                <div><strong>{{ step.label }}</strong><small>{{ step.detail }}</small></div>
              </li>
            </ol>
            <div v-if="task" class="task-progress" aria-live="polite">
              <div><strong>{{ task.status === 'failed' ? '任务失败' : taskLabels[task.step] }}</strong><span>{{ task.completed_steps }} / {{ task.total_steps }}</span></div>
              <el-progress :percentage="progress" :show-text="false"
                :status="task.status === 'failed' ? 'exception' : task.status === 'succeeded' ? 'success' : undefined" />
            </div>
          </section>
          <section v-if="active" class="panel context-panel">
            <div class="panel-heading"><h2>审查范围</h2></div>
            <dl>
              <div><dt>文档类型</dt><dd>{{ active.document_type.label }}</dd></div>
              <div><dt>项目类型</dt><dd>{{ kinds[confirmation?.confirmed_project_kind] || '待确认' }}</dd></div>
              <div><dt>研发阶段</dt><dd>{{ stages[confirmation?.confirmed_stage] || '待确认' }}</dd></div>
            </dl>
            <p v-if="active.missing_predecessors?.length" class="missing">缺少前置材料：{{ active.missing_predecessors.map(code => types[code]?.label || code).join('、') }}</p>
          </section>
        </aside>
      </div>
    </main>
  </div>
</template>
