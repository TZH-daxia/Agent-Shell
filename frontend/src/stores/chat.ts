import { defineStore } from 'pinia'
import { ref } from 'vue'
import { resetSession, streamChat, type StepResult } from '@/api'

export interface ChatStep {
  stage: string
  status: 'running' | 'done' | 'error'
  label: string
  step_key?: string
  progress?: unknown
}

export interface ChatState {
  phase: 'idle' | 'collect'
  task: { id: string; name: string; description: string } | null
  slots: Record<string, any>
  missing: { name: string; label: string; question: string }[]
  parked?: {
    task_id: string
    name: string
    slots: Record<string, any>
    missing: { name: string; label: string }[]
  }[]
}

export interface ChatResult {
  ok: boolean
  task_id: string
  task_name: string
  slots: Record<string, any>
  response: unknown
  error: string | null
  status: number | null
  mock: boolean
  steps?: StepResult[]
  failed_step?: string | null
}

export interface TaskOption {
  id: string
  name: string
  description: string
}

export interface SourceItem {
  title: string
  url: string
  site_name?: string | null
  date?: string | null
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  steps?: ChatStep[]
  state?: ChatState | null
  result?: ChatResult | null
  options?: TaskOption[]
  sources?: SourceItem[]
  error?: string
  stopped?: boolean
}

function uid(): string {
  try {
    return crypto.randomUUID()
  } catch {
    return 'id-' + Math.random().toString(36).slice(2) + Date.now()
  }
}

function newSessionId(): string {
  const charset = 'abcdefghijklmnopqrstuvwxyz0123456789'
  const bytes = new Uint8Array(8)
  try {
    crypto.getRandomValues(bytes)
  } catch {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256)
  }
  return 'session-' + Array.from(bytes, (b) => charset[b % charset.length]).join('')
}

export const useChatStore = defineStore('chat', () => {
  const sessionId = ref(newSessionId())
  const messages = ref<ChatMessage[]>([])
  const streaming = ref(false)
  const tick = ref(0)
  let abortCtrl: AbortController | null = null

  function upsertStep(steps: ChatStep[], incoming: ChatStep) {
    const existing = steps.find(
      (s) => s.stage === incoming.stage && (s.step_key || '') === (incoming.step_key || ''),
    )
    if (existing) {
      existing.status = incoming.status
      existing.label = incoming.label
      if (incoming.progress !== undefined) existing.progress = incoming.progress
    } else {
      steps.push({ ...incoming })
    }
  }

  async function send(text: string, taskId?: string, displayText?: string) {
    const content = (text || '').trim()
    if (streaming.value) return
    if (!content && !taskId) return

    messages.value.push({
      id: uid(),
      role: 'user',
      content: displayText || content,
    })

    const assistant: ChatMessage = {
      id: uid(),
      role: 'assistant',
      content: '',
      streaming: true,
      steps: [],
      state: null,
      result: null,
      options: [],
      sources: [],
    }
    messages.value.push(assistant)
    const live = messages.value[messages.value.length - 1]
    streaming.value = true
    tick.value++
    abortCtrl = new AbortController()

    try {
      await streamChat(
        { session_id: sessionId.value, message: content, task_id: taskId || null },
        (event, data) => {
        switch (event) {
          case 'token':
            live.content += data?.text ?? ''
            break
          case 'step':
            upsertStep(live.steps!, data)
            break
          case 'state':
            live.state = data
            break
          case 'result':
            live.result = data
            break
          case 'options':
            live.options = data
            break
          case 'sources':
            live.sources = Array.isArray(data) ? data : []
            break
          case 'error':
            live.error = data?.message || '服务异常'
            break
          case 'done':
            live.streaming = false
            break
        }
          tick.value++
        },
        abortCtrl.signal,
      )
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        live.stopped = true
        live.steps = (live.steps || []).map((st) =>
          st.status === 'running' ? { ...st, status: 'done' as const, label: st.label + '（已打断）' } : st,
        )
      } else {
        live.error = err?.message || '网络异常，请检查后端是否已启动'
      }
    } finally {
      live.streaming = false
      streaming.value = false
      abortCtrl = null
      tick.value++
    }
  }

  function stop() {
    abortCtrl?.abort()
  }

  async function reset() {
    const old = sessionId.value
    messages.value = []
    sessionId.value = newSessionId()
    try {
      await resetSession(old)
    } catch {
      /* ignore */
    }
  }

  return { sessionId, messages, streaming, tick, send, stop, reset }
})
