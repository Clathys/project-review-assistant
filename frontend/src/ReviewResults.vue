<script setup>
import { computed, ref } from 'vue'
import { ArrowRight, Document } from '@element-plus/icons-vue'
import { casePath, request } from './api'
import ReviewFeedback from './ReviewFeedback.vue'

const props = defineProps({ result: Object, evidence: Object, record: Object })
const category = ref('all')
const dialog = ref(false)
const selected = ref(null)
const block = ref(null)
const sourceName = ref('')
const evidenceError = ref('')
const loadingEvidence = ref(false)
const feedback = ref(null)
const feedbackHistory = ref({ report: null, items: [] })
let selectionVersion = 0
const alternateDocuments = new Map()

const categories = {
  issue: { label: '发现问题', tone: 'danger' },
  insufficient_evidence: { label: '证据不足', tone: 'warning' },
  satisfied: { label: '已满足', tone: 'success' },
  not_applicable: { label: '不适用', tone: 'info' },
}
const chainLabels = {
  matched: '一致', deviated: '偏离', missing: '缺证', pending: '待核实',
  documented: '变更有依据', unjustified: '变更缺依据', unchanged: '目标沿用',
  supported: '实测支持', contradicted: '与实测冲突',
}
const findings = computed(() => props.result.findings.findings)
const summary = computed(() => props.result.findings.summary)
const rules = computed(() => [
  ...(props.result.scope_filter?.requirements || []),
  ...(props.result.scope_filter?.template_requirements || []),
].filter(rule => rule.status !== 'out_of_scope'))
const ruleNames = computed(() => new Map(rules.value.map(rule => [rule.requirement_id, rule.name])))
const corrections = computed(() => {
  const latest = new Map()
  const { report, items } = feedbackHistory.value
  for (const item of items) {
    if (item.report_id === report?.report_id && item.correction && !latest.has(item.requirement_id)) {
      latest.set(item.requirement_id, item.correction)
    }
  }
  return latest
})
const visible = computed(() => category.value === 'all' ? findings.value
  : findings.value.filter(finding => finding.status === category.value))
const additions = computed(() => [
  ...((props.result.format_report?.issues || []).map(item => ({
    label: item.code, text: item.message, evidence: [item.evidence],
  }))),
  ...([...(props.result.findings.context_risks || []), ...(props.result.findings.stakeholder_reviews || [])].map(item => ({
    label: item.label, text: item.advice, evidence: item.sources,
  }))),
  ...((props.result.external_references || []).map(item => ({
    label: item.title, text: item.quote, evidence: item.evidence,
  }))),
])
const chains = computed(() => {
  const prototype = props.result.design_test_review
  const closure = props.result.closure_review
  if (prototype) return prototype.rows.map(row => ({
    id: row.id, label: row.name, text: row.reason, status: chainLabels[row.status],
    evidence: [
      ...row.evidence.map(reference => ({ reference, document: prototype.design.document_id })),
      ...row.test_evidence.map(reference => ({ reference, document: prototype.test.document_id })),
    ],
  }))
  if (closure) return closure.rows.map(row => ({
    id: row.id, label: row.name, text: row.reason,
    status: `${chainLabels[row.change_status]} · ${chainLabels[row.result_status]}`,
    evidence: [
      ...row.evidence.map(reference => ({ reference, document: closure.sources.initiation.document_id })),
      ...row.change_evidence.map(reference => ({ reference, document: closure.sources.design.document_id })),
      ...Object.entries(row.evidence_by_document).flatMap(([kind, refs]) =>
        refs.map(reference => ({ reference, document: closure.sources[kind].document_id }))),
    ],
  }))
  return []
})

async function showEvidence(reference, document = props.record.document_id) {
  const version = ++selectionVersion
  selected.value = reference
  block.value = null
  evidenceError.value = ''
  sourceName.value = ''
  dialog.value = true
  loadingEvidence.value = true
  try {
    let structured = props.evidence
    if (document !== props.record.document_id) {
      if (!alternateDocuments.has(document)) {
        alternateDocuments.set(document, await request(casePath({ ...props.record, document_id: document }) + '/evidence'))
      }
      structured = alternateDocuments.get(document)
    }
    if (version !== selectionVersion) return
    sourceName.value = structured.metadata.file_name
    block.value = structured.blocks.find(item => item.block_id === reference.block_id)
    if (!block.value) evidenceError.value = '原文未找到此内容块。'
  } catch (problem) {
    if (version === selectionVersion) evidenceError.value = problem.message
  } finally {
    if (version === selectionVersion) loadingEvidence.value = false
  }
}

function location(reference) {
  return [reference.block_id, reference.cell_id].filter(Boolean).join(' / ')
}
</script>

<template>
  <section class="panel result-panel" aria-label="审查结果">
    <div class="panel-heading result-heading">
      <div><h2>审查结果</h2><p>{{ result.gate_report?.passed ? '报告门禁已通过' : '报告门禁待核验' }} · {{ findings.length }} 项条款</p></div>
      <slot />
    </div>
    <div class="stats-strip">
      <div v-for="(entry, name) in categories" :key="name" :class="entry.tone">
        <strong>{{ summary[name] || 0 }}</strong><span>{{ entry.label }}</span>
      </div>
    </div>
    <ReviewFeedback v-if="record.status === 'archived'" ref="feedback" :record="record" :rules="rules"
      @history-change="feedbackHistory = $event" />
    <div class="result-body">
      <el-tabs v-model="category" aria-label="结果分类">
        <el-tab-pane label="全部条款" name="all" />
        <el-tab-pane v-for="(entry, name) in categories" :key="name" :label="entry.label" :name="name" />
        <el-tab-pane v-if="additions.length || chains.length" label="补充核查" name="additional" />
      </el-tabs>
      <template v-if="category === 'additional'">
        <article v-for="item in chains" :key="item.id" class="finding">
          <h3>{{ item.label }} <small>{{ item.status }}</small></h3>
          <p>{{ item.text }}</p>
          <div class="evidence-links">
            <button v-for="(entry, index) in item.evidence" :key="index" class="evidence-link" type="button"
              @click="showEvidence(entry.reference, entry.document)"><Document />{{ entry.document }} · {{ location(entry.reference) }}</button>
          </div>
        </article>
        <article v-for="(item, index) in additions" :key="index" class="finding">
          <h3>{{ item.label }}</h3><p>{{ item.text }}</p>
          <div class="evidence-links">
            <button v-for="(reference, index) in item.evidence" :key="index" class="evidence-link" type="button"
              @click="showEvidence(reference)"><Document />{{ location(reference) }}<ArrowRight /></button>
          </div>
        </article>
      </template>
      <template v-else>
        <article v-for="item in visible" :key="item.requirement_id" class="finding" :data-rule="item.requirement_id">
          <div class="finding-title">
            <h3><code>{{ item.requirement_id }}</code>{{ ruleNames.get(item.requirement_id) || '审查条款' }}</h3>
            <el-tag :type="categories[item.status]?.tone" effect="light">{{ categories[item.status]?.label || item.status }}</el-tag>
          </div>
          <p>{{ item.reason }}</p>
          <p v-if="item.suggestion" class="suggestion"><strong>修改建议</strong> {{ item.suggestion }}</p>
          <div v-if="corrections.has(item.requirement_id)" class="human-correction">
            <p><strong>人工修订 · {{ categories[corrections.get(item.requirement_id).status].label }}</strong>
              {{ corrections.get(item.requirement_id).reason }}</p>
          </div>
          <div class="finding-actions">
            <div class="evidence-links">
              <button v-for="(reference, index) in item.evidence" :key="index" class="evidence-link" type="button"
                :aria-label="'查看原文 ' + location(reference)" @click="showEvidence(reference)">
                <Document />{{ location(reference) }}<ArrowRight />
              </button>
            </div>
            <el-button v-if="feedback && feedbackHistory.report" text type="primary" @click="feedback.open(item)">评价或修改</el-button>
          </div>
        </article>
        <el-empty v-if="!visible.length" description="此分类暂无条款" :image-size="72" />
      </template>
    </div>
    <el-dialog v-model="dialog" title="原文证据" width="min(720px, calc(100vw - 32px))">
      <div v-if="selected" class="evidence-dialog">
        <p class="evidence-location">{{ sourceName }} <code>{{ location(selected) }}</code></p>
        <p v-if="(block?.heading_path || selected.heading_path)?.length" class="helper">
          {{ (block?.heading_path || selected.heading_path).join(' / ') }}
        </p>
        <blockquote v-if="selected.quote">{{ selected.quote }}</blockquote>
        <p v-if="loadingEvidence">正在读取原文…</p>
        <el-alert v-else-if="evidenceError" :title="evidenceError" type="error" :closable="false" />
        <p v-else-if="block?.type === 'paragraph'" class="original-text">{{ block.text }}</p>
        <div v-else-if="block?.type === 'table'" class="table-scroll">
          <table class="evidence-table"><tbody>
            <tr v-for="(row, rowIndex) in block.rows" :key="rowIndex">
              <td v-for="(cell, cellIndex) in row.cells" :key="cellIndex"
                :class="{ 'matched-cell': selected.cell_id === `R${rowIndex + 1}C${cellIndex + 1}` }">{{ cell.text }}</td>
            </tr>
          </tbody></table>
        </div>
      </div>
    </el-dialog>
  </section>
</template>
