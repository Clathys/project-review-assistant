export function casePath(record) {
  const project = encodeURIComponent(record.project_id)
  const document = encodeURIComponent(record.document_id)
  return `/api/projects/${project}/documents/${document}`
}

export async function request(path, { method = 'GET', body } = {}) {
  const isForm = body instanceof FormData
  const response = await fetch(path, {
    method,
    body: isForm || body === undefined ? body : JSON.stringify(body),
    headers: body !== undefined && !isForm ? { 'Content-Type': 'application/json' } : {},
  })
  const payload = await response.json().catch(() => null)
  if (!response.ok) {
    const error = payload?.error
    const details = error?.fields?.map(field => `${field.location.join('.')} ${field.message}`).join('，')
    throw new Error(details || error?.message || `请求失败（HTTP ${response.status}）`)
  }
  if (payload === null) throw new Error('接口没有返回有效的 JSON。')
  return payload
}

export async function readJson(file, label) {
  if (!file) throw new Error(`请选择${label} JSON 文件。`)
  try {
    return JSON.parse(await file.text())
  } catch {
    throw new Error(`${label}必须是有效的 JSON 文件。`)
  }
}
