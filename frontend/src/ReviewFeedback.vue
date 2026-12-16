<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { casePath, request } from './api'

const props = defineProps({ record: Object, rules: Array })
const emit = defineEmits(['history-change'])
const url = computed(() => casePath(props.record) + '/feedback')
const report = ref(null)
const items = ref([])
const loadError = ref('')
const formError = ref('')
const saving = ref(false)
const formVisible = ref(false)
const historyVisible = ref(false)
const original = ref(null)
const submissionId = ref('')
const reviewer = ref('')
const form = reactive({
  kind: 'correct', requirement_id: '', note: '', evidence: '', status: '',
  reason: '', suggestion: '', correctedEvidence: '',
})

const labels = {
  correct: '评价正确', false_positive: '误报', partially_correct: '部分正确',
  missed: '漏检', manual_edit: '人工修改',
}
const statuses = { satisfied: '已满足', issue: '发现问题', insufficient_evidence: '证据不足', not_applicable: '不适用' }
const clauseActions = ['correct', 'false_positive', 'partially_correct', 'manual_edit']
const currentCount = computed(() => items.value.filter(item => item.report_id === report.value?.report_id).length)

function location(reference) {
  return [reference.block_id, reference.cell_id].filter(Boolean).join(' / ')
}

function coordinates(text, previous = []) {
  return text.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {
    const match = line.match(/^(B\d+)\s*(?:\/\s*(R\d+C\d+))?$/i)
    if (!match) throw new Error(`证据位置「${line}」应填写为 B0001 或 B0001 / R1C1。`)
    const blockId = match[1].toUpperCase()
    const cellId = match[2]?.toUpperCase()
    const saved = previous.find(reference => reference.block_id === blockId && reference.cell_id === cellId)
    return { block_id: blockId, cell_id: cellId, quote: saved?.quote }
  })
}

function publishHistory() {
  emit('history-change', { report: report.value, items: items.value })
}

async function loadHistory() {
  loadError.value = ''
  try {
    const data = await request(url.value)
    report.value = data.report
    items.value = data.items
    publishHistory()
  } catch (problem) {
    loadError.value = problem.message
  }
}

onMounted(loadHistory)

function open(finding = null) {
  original.value = finding
  submissionId.value = crypto.randomUUID()
  const latest = finding && items.value.find(item => item.report_id === report.value?.report_id
    && item.requirement_id === finding.requirement_id && item.correction)?.correction
  const startingPoint = latest || finding
  Object.assign(form, {
    kind: finding ? 'correct' : 'missed', requirement_id: finding?.requirement_id || '',
    note: '', evidence: '', status: startingPoint?.status || '',
    reason: startingPoint?.reason || '', suggestion: startingPoint?.suggestion || '',
    correctedEvidence: (startingPoint?.evidence || []).map(location).join('\n'),
  })
  formError.value = ''
  formVisible.value = true
}

function showHistory() {
  historyVisible.value = true
  return loadHistory()
}

function titleFor(item) {
  const id = item.requirement_id
  return id ? `${id} · ${item.rule?.snapshot.name || '审查条款'}` : '报告级漏检'
}

function modelText(provenance) {
  const names = provenance.models.map(model => model.reported || `${model.requested}（请求标识）`)
  if (names.length) return names.join('、')
  return provenance.mode === 'offline_replay' ? '离线回放 · 原模型版本未记录' : '模型版本未记录'
}

function timeText(value) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value))
}

async function submit() {
  if (saving.value || !report.value) return
  saving.value = true
  formError.value = ''
  try {
    const body = {
      submission_id: submissionId.value, report_id: report.value.report_id,
      kind: form.kind, requirement_id: form.requirement_id || null, reviewer: reviewer.value.trim(),
      note: form.note, evidence: coordinates(form.evidence),
    }
    if (form.kind === 'manual_edit') {
      body.correction = {
        status: form.status, reason: form.reason, suggestion: form.suggestion,
        evidence: coordinates(form.correctedEvidence, original.value?.evidence),
      }
    }
    const event = await request(url.value, { method: 'POST', body })
    items.value = [event, ...items.value.filter(item => item.id !== event.id)]
    publishHistory()
    formVisible.value = false
  } catch (problem) {
    formError.value = problem.message
  } finally {
    saving.value = false
  }
}

defineExpose({ open })
</script>

<template>
  <div class="feedback-tools">
    <div><strong>人工反馈</strong><small v-if="report">{{ currentCount }} 条已记录</small></div>
    <div class="feedback-actions">
      <el-button size="small" :disabled="!report" @click="open()">记录漏检</el-button>
      <el-button size="small" @click="showHistory">反馈历史</el-button>
    </div>
    <p v-if="loadError" class="helper">{{ loadError }} <el-button text type="primary" @click="loadHistory">重试</el-button></p>
  </div>

  <el-dialog v-model="formVisible" :title="original ? original.requirement_id + ' · 条款反馈' : '记录漏检'"
    width="min(620px, calc(100vw - 28px))" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving">
    <form class="feedback-form" @submit.prevent="submit">
      <el-alert v-if="formError" :title="formError" type="error" show-icon :closable="false" />
      <div class="field-grid">
        <div class="field"><label for="feedback-reviewer">评审人</label>
          <el-input id="feedback-reviewer" v-model="reviewer" maxlength="100" required />
        </div>
        <div v-if="original" class="field"><label for="feedback-kind">反馈类型</label>
          <el-select id="feedback-kind" v-model="form.kind" aria-label="反馈类型">
            <el-option v-for="kind in clauseActions" :key="kind" :label="labels[kind]" :value="kind" />
          </el-select>
        </div>
        <div v-else class="field"><label for="feedback-rule">关联条款</label>
          <el-select id="feedback-rule" v-model="form.requirement_id" aria-label="关联条款" placeholder="报告级漏检" clearable>
            <el-option v-for="rule in rules" :key="rule.requirement_id" :value="rule.requirement_id"
              :label="rule.requirement_id + ' · ' + rule.name" />
          </el-select>
        </div>
      </div>
      <template v-if="form.kind === 'manual_edit'">
        <div class="field"><label for="correction-status">修改后结论</label>
          <el-select id="correction-status" v-model="form.status" aria-label="修改后结论">
            <el-option v-for="(label, key) in statuses" :key="key" :label="label" :value="key" />
          </el-select>
        </div>
        <div class="field"><label for="correction-reason">修改后理由</label>
          <el-input id="correction-reason" v-model="form.reason" type="textarea" :rows="3" required />
        </div>
        <div class="field"><label for="correction-suggestion">修改后建议</label>
          <el-input id="correction-suggestion" v-model="form.suggestion" type="textarea" :rows="2" />
        </div>
        <div class="field"><label for="correction-evidence">修改后证据位置</label>
          <el-input id="correction-evidence" v-model="form.correctedEvidence" type="textarea" :rows="2"
            placeholder="每行一处，例如 B0011 / R2C3" />
        </div>
      </template>
      <div class="field"><label for="feedback-note">{{ form.kind === 'missed' ? '漏检说明' : '反馈备注' }}</label>
        <el-input id="feedback-note" v-model="form.note" type="textarea" :rows="2" :required="form.kind === 'missed'" />
      </div>
      <div v-if="form.kind !== 'manual_edit'" class="field"><label for="feedback-evidence">补充证据位置</label>
        <el-input id="feedback-evidence" v-model="form.evidence" type="textarea" :rows="2"
          placeholder="选填，每行一处，例如 B0011 / R2C3" />
      </div>
      <div class="panel-actions">
        <el-button :disabled="saving" @click="formVisible = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving">保存反馈</el-button>
      </div>
    </form>
  </el-dialog>

  <el-dialog v-model="historyVisible" title="反馈历史" width="min(780px, calc(100vw - 28px))">
    <div class="feedback-history">
      <a class="download-link secondary" :href="url + '/export'">导出本文件反馈 JSON</a>
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" />
      <el-empty v-else-if="!items.length" description="暂无反馈记录" :image-size="72" />
      <article v-for="item in items" :key="item.id" class="finding feedback-event">
        <div class="finding-title"><h3>{{ titleFor(item) }}</h3><el-tag>{{ labels[item.kind] }}</el-tag></div>
        <p class="helper">{{ item.reviewer }} · {{ timeText(item.created_at) }}</p>
        <p class="helper">报告 <code :title="item.report_id">{{ item.report_id.slice(0, 12) }}</code>
          · {{ item.rule ? `${item.rule.source} ${item.rule.version || '版本未知'}` : '未关联现有规则' }}
          · {{ modelText(item.report.model_provenance) }}</p>
        <p v-if="item.note">{{ item.note }}</p>
        <p v-if="item.original_finding"><strong>原结论</strong> {{ statuses[item.original_finding.status] }} · {{ item.original_finding.reason }}</p>
        <div v-if="item.correction" class="human-correction">
          <p><strong>修改后</strong> {{ statuses[item.correction.status] }} · {{ item.correction.reason }}</p>
          <p v-if="item.correction.suggestion">{{ item.correction.suggestion }}</p>
        </div>
        <p v-for="(reference, index) in [...item.evidence, ...(item.correction?.evidence || [])]" :key="index" class="helper">
          <code>{{ location(reference) }}</code> {{ reference.quote }}
        </p>
      </article>
    </div>
  </el-dialog>
</template>
