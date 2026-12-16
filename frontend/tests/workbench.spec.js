import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

const root = new URL('../../baseline/cli-baseline-v0.1/', import.meta.url)
const baseline = path => fileURLToPath(new URL(path, root))
const file = (sample, name) => baseline(`cases/${sample}/inputs/${name}`)
const replay = (sample, name) => baseline(`cases/${sample}/replay/${name}`)

async function upload(page, sample, filename, { project, document = filename.replace('.docx', '') }) {
  await page.getByLabel('选择 Word 文件').setInputFiles(file(sample, filename))
  await page.getByLabel('项目编号', { exact: true }).fill(project)
  await page.getByLabel('文件编号', { exact: true }).fill(document)
  await page.getByRole('button', { name: '上传文档', exact: true }).click()
  await expect(page.getByRole('heading', { name: '确认项目类型与阶段' })).toBeVisible()
}

async function select(page, label, option) {
  await page.getByRole('combobox', { name: label }).press('ArrowDown')
  await page.getByRole('option', { name: option, exact: true }).click()
}

async function confirm(page, stage = '需求与方案设计') {
  await select(page, '项目类型', '嵌入式项目')
  await select(page, '研发阶段', stage)
  await page.getByRole('button', { name: '确认阶段', exact: true }).click()
  await expect(page.getByRole('heading', { name: '离线审查' })).toBeVisible()
}

async function review(page, sample, name, { chain = false } = {}) {
  await page.getByLabel('离线审查答复').setInputFiles(replay(sample, `${name}.response.json`))
  if (chain) await page.getByLabel('跨文件答复').setInputFiles(replay(sample, `${name}.chain.json`))
  await page.getByRole('button', { name: '开始离线审查' }).click()
  await expect(page.getByRole('heading', { name: '审查结果', exact: true })).toBeVisible()
  await expect(page.getByText('处理完成', { exact: true })).toBeVisible()
}

test('SP-001 uploads, confirms, shows live progress, opens evidence, downloads and reopens history', async ({ page }, testInfo) => {
  const runtimeErrors = []
  page.on('pageerror', error => runtimeErrors.push(error.message))
  await page.goto('/')
  await upload(page, 'SP-001', 'test.docx', { project: 'smart-plant', document: 'design-v1' })
  await page.getByLabel('载入离线阶段建议').setInputFiles(baseline('reference/historical/SP-001/stage_profile.json'))
  await expect(page.getByText('处理完成', { exact: true })).toBeVisible()
  await confirm(page)
  await page.getByRole('button', { name: '修改阶段' }).click()
  await select(page, '研发阶段', '开发与实现')
  await page.getByRole('button', { name: '取消修改' }).click()
  await expect(page.getByText('需求与方案设计', { exact: true })).toBeVisible()

  // Hold the real poll response briefly so the in-progress view is observable.
  let releasePoll
  const firstPoll = new Promise(resolve => { releasePoll = resolve })
  await page.route('**/api/tasks/*', async route => {
    await firstPoll
    await route.continue()
  })

  await page.getByLabel('离线审查答复').setInputFiles(replay('SP-001', 'test.response.json'))
  const submitting = page.waitForRequest(request => request.url().endsWith('/review') && request.method() === 'POST')
  await page.getByRole('button', { name: '开始离线审查' }).click()
  expect((await submitting).postDataJSON().mode).toBe('offline')
  try {
    await expect(page.getByText('等待执行', { exact: true })).toBeVisible()
    await expect(page.getByRole('progressbar')).toBeVisible()
  } finally {
    releasePoll()
  }

  await expect(page.getByRole('heading', { name: '审查结果', exact: true })).toBeVisible()
  await expect(page.getByText('处理完成', { exact: true })).toBeVisible()
  await page.getByRole('tab', { name: '发现问题' }).click()
  await expect(page.locator('[data-rule="CON-002"]')).toBeVisible()
  await expect(page.locator('[data-rule="GEN-001"]')).toHaveCount(0)
  await page.locator('[data-rule="CON-002"]').getByRole('button', { name: /^查看原文/ }).first().click()
  const dialog = page.getByRole('dialog', { name: '原文证据' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText('test.docx', { exact: false }).first()).toBeVisible()
  await expect(dialog.locator('.original-text, .matched-cell').first()).toBeVisible()
  await dialog.getByRole('button', { name: /close|关闭/i }).click()
  await page.getByRole('button', { name: '查看原文 B0105 / R2C4' }).click()
  await expect(dialog.locator('.matched-cell')).toHaveText('未测试')
  await page.screenshot({ path: testInfo.outputPath('sp-001-evidence.png'), animations: 'disabled' })
  await dialog.getByRole('button', { name: /close|关闭/i }).click()

  const word = page.waitForEvent('download')
  await page.getByRole('link', { name: '下载 Word' }).click()
  const wordDownload = await word
  expect(wordDownload.suggestedFilename()).toBe('review-report.docx')
  expect((await readFile(await wordDownload.path())).subarray(0, 2).toString()).toBe('PK')
  const html = page.waitForEvent('download')
  await page.getByRole('link', { name: '下载 HTML' }).click()
  expect(await readFile(await (await html).path(), 'utf8')).toContain('CON-002')

  await page.reload()
  await page.getByRole('button', { name: '历史记录', exact: true }).click()
  await page.getByRole('textbox', { name: '搜索历史记录' }).fill('design-v1')
  const row = page.getByRole('row').filter({ hasText: 'smart-plant / design-v1' })
  await expect(row.getByText('已归档', { exact: true })).toBeVisible()
  await row.getByRole('button', { name: '打开' }).click()
  await expect(page.getByRole('link', { name: '下载 Word' })).toBeVisible()
  await expect(page.locator('[data-rule="CON-002"]')).toBeVisible()
  expect(runtimeErrors).toEqual([])
})

test('SP-002 and SP-005 cover conflict, retryable failure, format checks and reference evidence', async ({ page }) => {
  await page.goto('/')
  await upload(page, 'SP-002', 'design-conflict.docx', { project: 'sp-002' })
  await confirm(page)
  await page.getByLabel('离线审查答复').setInputFiles({
    name: 'incomplete.json', mimeType: 'application/json', buffer: Buffer.from('{"findings":[]}'),
  })
  await page.getByRole('button', { name: '开始离线审查' }).click()
  await expect(page.getByText('操作未完成')).toBeVisible()
  await expect(page.getByText('任务失败')).toBeVisible()
  await review(page, 'SP-002', 'design-conflict')
  await page.getByRole('tab', { name: '发现问题' }).click()
  const conflict = page.locator('[data-rule="CON-001"]')
  await expect(conflict.getByRole('button', { name: '查看原文 B0093' })).toBeVisible()
  await expect(conflict.getByRole('button', { name: '查看原文 B0147' })).toBeVisible()

  await page.getByRole('button', { name: '新建审查' }).click()
  await upload(page, 'SP-002', 'design-heading.docx', { project: 'sp-002' })
  await confirm(page)
  await review(page, 'SP-002', 'design-heading')
  await expect(page.locator('[data-rule="DES-001"]').getByRole('button', { name: '查看原文 B0106' })).toBeVisible()

  await page.getByRole('button', { name: '新建审查' }).click()
  await upload(page, 'SP-005', 'design.docx', { project: 'sp-005' })
  await confirm(page)
  await page.getByText('外部资料和缺件处理', { exact: true }).click()
  await page.getByLabel('外部资料快照').setInputFiles(file('SP-005', 'references.json'))
  await review(page, 'SP-005', 'design')
  await page.getByRole('tab', { name: '补充核查' }).click()
  await expect(page.getByRole('heading', { name: 'LAY-01' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'LAY-02' })).toBeVisible()
  await expect(page.getByText('现场核对 USB 供电条件', { exact: true })).toBeVisible()
})

test('SP-003 and SP-004 review through the selected upstream documents', async ({ page }) => {
  await page.goto('/')
  await upload(page, 'SP-003', 'design.docx', { project: 'sp-003' })
  await page.getByRole('button', { name: '新建审查' }).click()
  await upload(page, 'SP-003', 'prototype-test.docx', { project: 'sp-003' })
  await confirm(page, '集成与测试')
  await page.getByLabel('上游设计文件编号').fill('design')
  await review(page, 'SP-003', 'prototype-test', { chain: true })
  await page.getByRole('tab', { name: '补充核查' }).click()
  const serial = page.locator('.finding').filter({ hasText: '串口监视器波特率' }).first()
  await serial.getByRole('button', { name: /design ·/ }).first().click()
  const dialog = page.getByRole('dialog', { name: '原文证据' })
  await expect(dialog.locator('.original-text')).toContainText('115200')
  await dialog.getByRole('button', { name: /close|关闭/i }).click()

  for (const name of ['initiation.docx', 'design.docx']) {
    await page.getByRole('button', { name: '新建审查' }).click()
    await upload(page, 'SP-004', name, { project: 'sp-004' })
  }
  await page.getByRole('button', { name: '新建审查' }).click()
  await upload(page, 'SP-004', 'test.docx', { project: 'sp-004' })
  await confirm(page, '集成与测试')
  await page.getByLabel('上游设计文件编号').fill('design')
  await review(page, 'SP-004', 'test', { chain: true })

  await page.getByRole('button', { name: '新建审查' }).click()
  await upload(page, 'SP-004', 'closure.docx', { project: 'sp-004' })
  await confirm(page, '验收与结题')
  await page.getByLabel('立项文件编号').fill('initiation')
  await page.getByLabel('样机测试文件编号').fill('test')
  await review(page, 'SP-004', 'closure', { chain: true })
  await page.getByRole('tab', { name: '补充核查' }).click()
  await expect(page.getByText('变更有依据 · 实测支持', { exact: true })).toBeVisible()
  await expect(page.getByText('变更缺依据 · 与实测冲突', { exact: true })).toBeVisible()
})

test('mobile workbench keeps the upload and history controls accessible', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '上传文档' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.getByRole('button', { name: '历史记录', exact: true }).click()
  await expect(page.getByRole('textbox', { name: '搜索历史记录' })).toBeVisible()
})

test('SP-001 人工反馈 stores all five types, reopens history and exports associations', async ({ page }, testInfo) => {
  await page.goto('/')
  await upload(page, 'SP-001', 'test.docx', { project: 'feedback-sp001' })
  await confirm(page)
  await review(page, 'SP-001', 'test')

  const clause = page.locator('[data-rule="CON-002"]')
  for (const [index, kind] of ['评价正确', '误报', '部分正确', '人工修改'].entries()) {
    await clause.getByRole('button', { name: '评价或修改' }).click()
    const form = page.getByRole('dialog', { name: 'CON-002 · 条款反馈' })
    await form.getByLabel('评审人').fill('离线验收员')
    await select(page, '反馈类型', kind)
    if (kind === '人工修改') {
      await select(page, '修改后结论', '证据不足')
      await form.getByLabel('修改后理由').fill('按设计阶段区分计划与实测')
      await form.getByLabel('修改后证据位置').fill('B0105 / R2C4')
    }
    await form.getByRole('button', { name: '保存反馈' }).click()
    await expect(form).toBeHidden()
    await expect(page.getByText(`${index + 1} 条已记录`, { exact: true })).toBeVisible()
  }
  await expect(clause.getByText('按设计阶段区分计划与实测')).toBeVisible()

  await page.getByRole('button', { name: '记录漏检' }).click()
  const missed = page.getByRole('dialog', { name: '记录漏检' })
  const ruleSelector = page.getByRole('combobox', { name: '关联条款' })
  await ruleSelector.press('ArrowDown')
  await page.getByRole('option', { name: /^CON-001 ·/ }).click()
  await missed.getByLabel('漏检说明').fill('离线样本，补查浇水正文与附录')
  await missed.getByLabel('补充证据位置').fill('B0062')
  await missed.getByRole('button', { name: '保存反馈' }).click()
  await expect(page.getByText('5 条已记录', { exact: true })).toBeVisible()

  await page.reload()
  await page.getByRole('button', { name: '历史记录', exact: true }).click()
  const archived = page.getByRole('row').filter({ hasText: 'feedback-sp001 / test' })
  await archived.getByRole('button', { name: '打开' }).click()
  await expect(page.locator('[data-rule="CON-002"]').getByText('按设计阶段区分计划与实测')).toBeVisible()
  await page.getByRole('button', { name: '反馈历史' }).click()
  const history = page.getByRole('dialog', { name: '反馈历史' })
  await expect(history.getByRole('heading', { name: /^CON-001 ·/ })).toBeVisible()
  await expect(history.getByText('离线样本，补查浇水正文与附录')).toBeVisible()
  await expect(history.getByText(/原模型版本未记录/).first()).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('sp-001-feedback-history.png'), animations: 'disabled' })
  const pending = page.waitForEvent('download')
  await history.getByRole('link', { name: '导出本文件反馈 JSON' }).click()
  const exported = JSON.parse(await readFile(await (await pending).path(), 'utf8'))
  expect(exported.items.map(item => item.kind).sort()).toEqual([
    'correct', 'false_positive', 'manual_edit', 'missed', 'partially_correct',
  ])
  const edit = exported.items.find(item => item.kind === 'manual_edit')
  expect(edit.rule).toMatchObject({ source: 'CONSISTENCY', version: '0.1' })
  expect(edit.original_finding.status).toBe('issue')
  expect(edit.correction.evidence[0]).toMatchObject({ block_id: 'B0105', cell_id: 'R2C4', quote: '未测试' })
  expect(edit.report_id).toBe(edit.report.report_id)
  expect(edit.report.report_files['review-report.docx']).toMatch(/^[0-9a-f]{64}$/)
  expect(edit.report.review_binding).toBe('archive')
  expect(edit.report.model_provenance.mode).toBe('offline_replay')
  expect(edit.report.model_provenance.replay_sha256.model_response).toMatch(/^[0-9a-f]{64}$/)
})
