export type FieldLocation = 'auto' | 'query' | 'path' | 'body'
export type TaskMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
export type StepType = 'request' | 'poll'
export type ConditionOp = 'eq' | 'neq' | 'in' | 'contains' | 'exists'

export interface StepCondition {
  path: string
  op: ConditionOp
  value?: unknown
}

export interface TaskField {
  name: string
  label: string
  type: 'string' | 'number'
  required: boolean
  question: string
  example: string
  location: FieldLocation
}

export interface TaskStep {
  key: string
  name: string
  type: StepType
  mock: boolean
  method: TaskMethod
  url: string
  headers: Record<string, string>
  content_type: 'json' | 'form'
  mock_response: unknown
  /** 该步骤使用的任务级字段标识；为空表示使用任务的全部字段 */
  fields: string[]
  /** 额外参数（可含 `{{steps.<key>.response.<path>}}` 引用） */
  params: Record<string, unknown>
  interval_ms: number
  timeout_s: number
  progress_path: string
  until: StepCondition | null
  fail_when: StepCondition | null
}

export interface TaskDef {
  id: string
  name: string
  description: string
  keywords: string[]
  steps: TaskStep[]
  fields: TaskField[]
  enabled: boolean
  // 旧版单接口字段（保留兼容，前端不再使用）
  mock?: boolean
  method?: TaskMethod
  url?: string
  headers?: Record<string, string>
  content_type?: 'json' | 'form'
  mock_response?: unknown
}

export interface Health {
  ok: boolean
  llm_configured: boolean
  model: string | null
  task_count: number
}

export interface StepResult {
  key: string
  name: string
  type: StepType
  ok: boolean
  status: number | null
  mock: boolean
  data: unknown
  error: string | null
  attempts: number
  progress?: unknown
}

export interface TestResult {
  slots: Record<string, unknown>
  ok: boolean
  status: number | null
  error: string | null
  mock: boolean
  response: unknown
  steps: StepResult[]
  failed_step: string | null
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`
    try {
      const body = await res.json()
      if (typeof body?.detail === 'string') detail = body.detail
      else if (body?.detail) detail = JSON.stringify(body.detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const getHealth = () => request<Health>('/api/health')
export const listTasks = () => request<TaskDef[]>('/api/tasks')
export const createTask = (task: TaskDef) =>
  request<TaskDef>('/api/tasks', { method: 'POST', body: JSON.stringify(task) })
export const updateTask = (id: string, task: TaskDef) =>
  request<TaskDef>(`/api/tasks/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(task) })
export const deleteTask = (id: string) =>
  request<{ ok: boolean }>(`/api/tasks/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const testTask = (id: string, slots: Record<string, unknown>) =>
  request<TestResult>(`/api/tasks/${encodeURIComponent(id)}/test`, {
    method: 'POST',
    body: JSON.stringify({ slots }),
  })
export const resetSession = (sessionId: string) =>
  request<{ ok: boolean }>('/api/session/reset', {
    method: 'POST',
    body: JSON.stringify({ session_id: sessionId, message: '' }),
  })

/** Upload a WAV/Opus recording and let the backend call DeepSeek ASR. */
export async function transcribeAudio(blob: Blob): Promise<{ text: string; duration_ms?: number }> {
  const fd = new FormData()
  fd.append('file', blob, 'speech.wav')
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), 60_000)
  let res: Response
  try {
    res = await fetch('/api/asr', { method: 'POST', body: fd, signal: ctrl.signal })
  } catch (err: any) {
    if (err?.name === 'AbortError') throw new Error('语音识别超时，请稍后重试')
    throw new Error('无法连接语音识别服务，请检查网络或后端是否已启动')
  } finally {
    clearTimeout(timer)
  }
  if (!res.ok) {
    let detail = ''
    const raw = await res.text().catch(() => '')
    if (raw) {
      try {
        const body = JSON.parse(raw)
        if (typeof body?.detail === 'string') detail = body.detail
        else if (typeof body?.message === 'string') detail = body.message
      } catch {
        detail = raw.trim().slice(0, 200)
      }
    }
    const prefix =
      res.status === 502 || res.status === 503 || res.status === 504
        ? `语音识别服务暂时不可用（HTTP ${res.status}）`
        : `语音识别失败（HTTP ${res.status}）`
    throw new Error(detail ? `${prefix}：${detail}` : prefix)
  }
  return res.json()
}

export interface ChatBody {
  session_id: string
  message: string
  task_id?: string | null
}

/** POST /api/chat and parse the SSE stream; calls onEvent(event, data) per event. */
export async function streamChat(
  body: ChatBody,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    let detail = `请求失败 (${res.status})`
    try {
      const text = await res.text()
      if (text) detail = text.slice(0, 200)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  const flush = (block: string) => {
    let event = 'message'
    const dataLines: string[] = []
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
    }
    if (!dataLines.length) return
    try {
      onEvent(event, JSON.parse(dataLines.join('\n')))
    } catch {
      /* ignore malformed chunk */
    }
  }

  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx = buffer.indexOf('\n\n')
    while (idx >= 0) {
      const block = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      if (block.trim()) flush(block)
      idx = buffer.indexOf('\n\n')
    }
  }
  if (buffer.trim()) flush(buffer)
}
