<script setup lang="ts">
import DOMPurify from 'dompurify'
import {
  ArrowUp,
  Boxes,
  CheckCircle2,
  Circle,
  ClipboardList,
  Globe,
  Copy,
  Loader2,
  MessageSquareText,
  Mic,
  RotateCcw,
  Square,
  XCircle,
} from 'lucide-vue-next'
import { marked } from 'marked'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { transcribeAudio } from '@/api'
import type { TaskDef } from '@/api'
import { blobToWav16k } from '@/lib/audio'
import AgentMascot from '@/components/AgentMascot.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
} from '@/components/ui/input-group'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { type ChatMessage, type TaskOption, useChatStore } from '@/stores/chat'
import { useTaskStore } from '@/stores/tasks'

marked.setOptions({ breaks: true, gfm: true })

const chat = useChatStore()
const taskStore = useTaskStore()

const draft = ref('')
const scrollEl = ref<HTMLDivElement | null>(null)

const enabledTasks = computed(() => taskStore.tasks.filter((t) => t.enabled))
const lastAssistantId = computed(() => {
  for (let i = chat.messages.length - 1; i >= 0; i--) {
    if (chat.messages[i].role === 'assistant') return chat.messages[i].id
  }
  return null
})

const latestState = computed(() => {
  for (let i = chat.messages.length - 1; i >= 0; i--) {
    const m = chat.messages[i]
    if (m.role === 'assistant' && m.state) return m.state
  }
  return null
})

const currentTask = computed(() => {
  const st = latestState.value
  return st && st.phase === 'collect' && st.task ? st.task : null
})

const parkedTasks = computed(() => latestState.value?.parked ?? [])

function renderMd(text: string): string {
  try {
    return DOMPurify.sanitize(marked.parse(text || '', { async: false }) as string)
  } catch {
    return text
  }
}

function pretty(data: unknown): string {
  if (typeof data === 'string') return data
  try {
    return JSON.stringify(data, null, 2)
  } catch {
    return String(data)
  }
}

function stateFields(msg: ChatMessage): { name: string; label: string; required: boolean; question?: string }[] {
  const taskId = msg.state?.task?.id
  const def: TaskDef | undefined = taskStore.byId(taskId)
  if (def?.fields?.length) {
    return def.fields.map((f) => ({ name: f.name, label: f.label || f.name, required: !!f.required }))
  }
  const slots = msg.state?.slots ?? {}
  const missing = msg.state?.missing ?? []
  const names = new Set([...Object.keys(slots), ...missing.map((m) => m.name)])
  return [...names].map((n) => ({
    name: n,
    label: missing.find((m) => m.name === n)?.label || n,
    required: true,
  }))
}

function isFilled(msg: ChatMessage, name: string): boolean {
  const v = msg.state?.slots?.[name]
  return v !== undefined && v !== null && String(v).trim() !== ''
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    toast.success('已复制到剪贴板')
  } catch {
    toast.error('复制失败')
  }
}

async function pickOption(option: TaskOption) {
  if (chat.streaming) return
  await chat.send('', option.id, `我要办理：${option.name}`)
}

async function pickTask(task: TaskDef) {
  if (chat.streaming) return
  await chat.send('', task.id, `我要办理：${task.name}`)
}

async function submit() {
  const text = draft.value.trim()
  if (!text || chat.streaming) return
  draft.value = ''
  await chat.send(text)
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    submit()
  }
}

async function newChat() {
  if (chat.streaming) return
  draft.value = ''
  await chat.reset()
}

// ---------------- voice input (browser records -> WAV 16k -> backend /api/asr -> DeepSeek) ----------------
const recording = ref(false)
const transcribing = ref(false)
const speaking = ref(false)
const micLevel = ref(0)
const draftEl = ref<{ $el?: HTMLElement } | null>(null)
let mediaRecorder: MediaRecorder | null = null
let mediaStream: MediaStream | null = null
let chunks: Blob[] = []
let recordMime = ''
let recordTimer: number | null = null
let analyzeCtx: AudioContext | null = null
let analyser: AnalyserNode | null = null
let rafId: number | null = null
let speechDetected = false
let speakingHoldUntil = 0

const barWeights = [0.55, 1, 0.75, 0.6]

const micTooltipTitle = computed(() => {
  if (transcribing.value) return '正在识别语音…'
  if (recording.value) return '停止录音'
  return '语音输入'
})
const micTooltipHint = computed(() => {
  if (transcribing.value) return '请稍候，马上把语音转成文字'
  if (recording.value) return speaking.value ? '正在听你说话，说完点一下结束' : '继续说，说完点一下结束'
  return '点击开始说话，自动转为文字填入输入框'
})

function focusDraft() {
  nextTick(() => {
    const el = (draftEl.value as any)?.$el ?? document.querySelector('textarea[data-slot="textarea"]')
    ;(el as HTMLTextAreaElement | null)?.focus?.()
  })
}

function stopAnalyzer() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId)
    rafId = null
  }
  try {
    analyzeCtx?.close()
  } catch {
    /* ignore */
  }
  analyzeCtx = null
  analyser = null
  speaking.value = false
  micLevel.value = 0
  speakingHoldUntil = 0
}

/** Live voice-activity detection: drives the animated bars and marks whether any speech happened. */
function startAnalyzer(stream: MediaStream) {
  const AudioCtx: typeof AudioContext | undefined =
    window.AudioContext || (window as any).webkitAudioContext
  if (!AudioCtx) return
  try {
    analyzeCtx = new AudioCtx()
    analyzeCtx.resume?.().catch(() => {})
    const source = analyzeCtx.createMediaStreamSource(stream)
    analyser = analyzeCtx.createAnalyser()
    analyser.fftSize = 512
    analyser.smoothingTimeConstant = 0.5
    source.connect(analyser)
    const buf = new Float32Array(analyser.fftSize)
    const SPEAK_RMS = 0.02 // above this we consider the user is speaking
    const SPEECH_RMS = 0.015 // lower bar for "there was some voice at all"
    const loop = () => {
      if (!analyser) return
      analyser.getFloatTimeDomainData(buf)
      let sum = 0
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i]
      const rms = Math.sqrt(sum / buf.length)
      const now = performance.now()
      if (rms > SPEAK_RMS) {
        speaking.value = true
        speakingHoldUntil = now + 320
      } else if (now > speakingHoldUntil) {
        speaking.value = false
      }
      if (rms > SPEECH_RMS) speechDetected = true
      const target = Math.min(1, Math.max(0, (rms - 0.008) * 9))
      micLevel.value = micLevel.value * 0.65 + target * 0.35
      rafId = requestAnimationFrame(loop)
    }
    rafId = requestAnimationFrame(loop)
  } catch {
    stopAnalyzer()
  }
}

function cleanupRecorder() {
  if (recordTimer !== null) {
    window.clearTimeout(recordTimer)
    recordTimer = null
  }
  stopAnalyzer()
  mediaStream?.getTracks().forEach((t) => t.stop())
  mediaStream = null
  mediaRecorder = null
  recording.value = false
}

async function toggleMic() {
  if (transcribing.value) return
  if (recording.value) {
    try {
      mediaRecorder?.stop()
    } catch {
      cleanupRecorder()
    }
    return
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    toast.error('当前浏览器不支持录音，请使用新版 Chrome / Edge')
    return
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
  } catch (err: any) {
    const name = err?.name || ''
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      toast.error('麦克风权限被拒绝，请在浏览器地址栏允许使用麦克风后重试')
    } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      toast.error('未检测到可用的麦克风')
    } else {
      toast.error(`无法访问麦克风：${err?.message || name || '未知错误'}`)
    }
    return
  }

  const candidates = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/webm', 'audio/mp4']
  recordMime = candidates.find((t) => MediaRecorder.isTypeSupported(t)) || ''
  try {
    mediaRecorder = recordMime
      ? new MediaRecorder(mediaStream, { mimeType: recordMime })
      : new MediaRecorder(mediaStream)
  } catch {
    cleanupRecorder()
    toast.error('当前浏览器无法初始化录音')
    return
  }
  chunks = []
  speechDetected = false
  mediaRecorder.ondataavailable = (e) => {
    if (e.data && e.data.size > 0) chunks.push(e.data)
  }
  mediaRecorder.onerror = () => {
    cleanupRecorder()
    transcribing.value = false
    toast.error('录音过程中出现错误，请重试')
  }
  mediaRecorder.onstop = async () => {
    const blob = new Blob(chunks, { type: recordMime || 'audio/webm' })
    const hadSpeech = speechDetected
    chunks = []
    cleanupRecorder()
    if (!blob.size || !hadSpeech) {
      toast.error('没有检测到您的语音，请靠近麦克风再试一次')
      return
    }
    transcribing.value = true
    const loadingId = toast.loading('正在识别语音…')
    let watchdog: number | null = null
    let done = false
    const finish = () => {
      if (done) return
      done = true
      if (watchdog !== null) {
        window.clearTimeout(watchdog)
        watchdog = null
      }
      transcribing.value = false
    }
    // failsafe: never leave the mic button spinning forever
    watchdog = window.setTimeout(() => {
      if (done) return
      finish()
      toast.error('语音识别失败', {
        id: loadingId,
        description: '识别超时，请重试',
        duration: 8000,
      })
    }, 75000)
    try {
      const wav = await blobToWav16k(blob)
      const res = await transcribeAudio(wav)
      const text = (res.text || '').trim()
      if (!text) {
        toast.error('没有识别到内容，请靠近麦克风再试一次', { id: loadingId, duration: 6000 })
      } else {
        const cur = draft.value
        const sep = cur && !/[，。,.!?！？\s]$/.test(cur) ? '，' : ''
        draft.value = cur ? `${cur}${sep}${text}` : text
        toast.success('语音已转为文字', { id: loadingId })
        focusDraft()
      }
    } catch (err: any) {
      const message = err?.message || '语音识别失败，请重试'
      toast.error('语音识别失败', { id: loadingId, description: message, duration: 8000 })
    } finally {
      finish()
    }
  }
  startAnalyzer(mediaStream!)
  mediaRecorder.start()
  recording.value = true
  recordTimer = window.setTimeout(() => {
    if (recording.value) {
      try {
        mediaRecorder?.stop()
      } catch {
        cleanupRecorder()
      }
    }
  }, 60000)
}

onBeforeUnmount(() => {
  try {
    if (mediaRecorder && mediaRecorder.state !== 'inactive') mediaRecorder.stop()
  } catch {
    /* ignore */
  }
  cleanupRecorder()
})

function scrollToBottom() {
  if (!scrollEl.value) return
  scrollEl.value.scrollTop = chat.messages.length ? scrollEl.value.scrollHeight : 0
}

onMounted(async () => {
  await nextTick()
  scrollToBottom()
  requestAnimationFrame(scrollToBottom)
})

watch(
  () => chat.tick,
  async () => {
    await nextTick()
    scrollToBottom()
  },
)
</script>

<template>
  <div class="flex min-h-0 w-full flex-1 flex-col">
    <div
      class="flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border bg-card/90 shadow-sm backdrop-blur"
    >
      <!-- top bar -->
      <div class="flex shrink-0 items-center justify-between gap-3 border-b px-4 py-3">
        <div class="flex min-w-0 items-center gap-2.5">
          <div class="min-w-0">
            <div class="text-sm font-medium">对话调试</div>
            <div class="flex items-center gap-1.5 text-xs text-muted-foreground">
              <template v-if="currentTask">
                <span class="relative flex size-1.5">
                  <span class="absolute inline-flex size-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                  <span class="relative inline-flex size-1.5 rounded-full bg-emerald-500" />
                </span>
                正在办理：{{ currentTask.name }}
              </template>
              <template v-else-if="parkedTasks.length">
                <span class="size-1.5 rounded-full bg-amber-500" />
                已暂存：{{ parkedTasks.map((p) => p.name).join('、') }}
              </template>
              <template v-else>待命中，等待用户提问</template>
            </div>
          </div>
        </div>
        <div class="flex items-center gap-2">
          <Button
            v-if="chat.messages.length"
            variant="ghost"
            size="sm"
            :disabled="chat.streaming"
            @click="newChat"
          >
            <RotateCcw class="size-3.5" /> 新对话
          </Button>
        </div>
      </div>

      <!-- messages -->
      <div ref="scrollEl" class="scroll-thin min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        <!-- welcome / empty -->
        <div v-if="chat.messages.length === 0" class="flex min-h-full flex-col items-center justify-center py-2">
          <AgentMascot :size="128" state="idle" />
          <h2 class="mt-4 text-lg font-semibold tracking-tight">您好，我是智能客服</h2>
          <p class="mt-1.5 max-w-md text-center text-sm text-muted-foreground">
            我是 Agent Shell 的物流智能客服～无论查订单、办退款还是预约门店，都可以放心交给我，我来帮您搞定！
          </p>

          <div v-if="enabledTasks.length" class="mt-6 grid w-full max-w-2xl gap-3 sm:grid-cols-2">
            <button
              v-for="t in enabledTasks"
              :key="t.id"
              type="button"
              class="group flex flex-col gap-1.5 rounded-xl border bg-background/70 p-3.5 text-left transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md"
              @click="pickTask(t)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-sm font-medium">{{ t.name }}</span>
                <MessageSquareText class="size-4 text-muted-foreground transition-colors group-hover:text-primary" />
              </div>
              <span class="line-clamp-2 text-xs leading-5 text-muted-foreground">{{ t.description || '点击办理' }}</span>
              <div class="mt-1 flex flex-wrap gap-1">
                <Badge
                  v-for="f in t.fields.filter((x) => x.required)"
                  :key="f.name"
                  variant="secondary"
                  class="text-[10px] font-normal"
                >
                  {{ f.label || f.name }}
                </Badge>
              </div>
            </button>
          </div>
          <div v-else class="mt-6 rounded-xl border border-dashed px-6 py-5 text-center text-sm text-muted-foreground">
            还没有启用的任务接口，请先到「工作台」新建一个任务。
          </div>
        </div>

        <!-- message list -->
        <div v-else class="space-y-6">
          <template v-for="msg in chat.messages" :key="msg.id">
            <!-- user -->
            <div v-if="msg.role === 'user'" class="flex justify-end">
              <div
                class="max-w-[82%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-sm leading-6 text-primary-foreground shadow-sm sm:max-w-[70%]"
              >
                {{ msg.content }}
              </div>
            </div>

            <!-- assistant -->
            <div v-else class="flex gap-3">
              <AgentMascot
                :size="32"
                :state="msg.streaming ? (msg.content ? 'talking' : 'thinking') : 'idle'"
                class="mt-0.5"
              />
              <div class="min-w-0 flex-1 space-y-2.5">
                <!-- steps -->
                <div v-if="msg.steps?.length" class="space-y-1 pt-0.5">
                  <div v-for="s in msg.steps" :key="s.stage + '-' + (s.step_key || '')" class="flex items-center gap-1.5">
                    <Loader2 v-if="s.status === 'running'" class="size-3.5 shrink-0 animate-spin text-primary" />
                    <CheckCircle2 v-else-if="s.status === 'done'" class="size-3.5 shrink-0 text-emerald-600" />
                    <XCircle v-else class="size-3.5 shrink-0 text-destructive" />
                    <span class="text-xs text-muted-foreground">{{ s.label }}</span>
                  </div>
                </div>

                <!-- bubble -->
                <div
                  v-if="msg.content || msg.streaming"
                  class="inline-block max-w-full rounded-2xl rounded-tl-md border bg-background px-4 py-3 shadow-xs"
                >
                  <div v-if="msg.content" class="md" v-html="renderMd(msg.content)" />
                  <div v-else class="flex items-center gap-1 py-1.5">
                    <span class="typing-dot" />
                    <span class="typing-dot" />
                    <span class="typing-dot" />
                  </div>
                </div>

                <!-- slot collection card -->
                <div
                  v-if="msg.id === lastAssistantId && msg.state?.task && msg.state.phase === 'collect'"
                  class="overflow-hidden rounded-xl border bg-muted/20"
                >
                  <div class="flex items-center justify-between gap-2 border-b bg-muted/40 px-3.5 py-2">
                    <div class="flex items-center gap-2 text-xs font-medium">
                      <ClipboardList class="size-3.5 text-primary" />
                      正在收集办理信息 · {{ msg.state.task.name }}
                    </div>
                    <Badge variant="secondary" class="text-[10px]">
                      已完成 {{ stateFields(msg).filter((f) => isFilled(msg, f.name)).length }} / 必填
                      {{ stateFields(msg).filter((f) => f.required).length }}
                    </Badge>
                  </div>
                  <div class="grid gap-1.5 p-3 sm:grid-cols-2">
                    <div
                      v-for="f in stateFields(msg)"
                      :key="f.name"
                      class="flex items-center justify-between gap-2 rounded-lg border bg-background px-2.5 py-1.5"
                    >
                      <span class="flex min-w-0 items-center gap-1 text-xs text-muted-foreground">
                        {{ f.label }}
                        <span v-if="f.required" class="text-destructive">*</span>
                      </span>
                      <span
                        v-if="isFilled(msg, f.name)"
                        class="truncate text-xs font-medium text-emerald-700"
                        :title="String(msg.state?.slots[f.name])"
                      >
                        {{ msg.state?.slots[f.name] }}
                      </span>
                      <span v-else class="flex shrink-0 items-center gap-1 text-xs text-muted-foreground/70">
                        <Circle class="size-2.5" /> 待补充
                      </span>
                    </div>
                  </div>
                </div>

                <!-- result card -->
                <div
                  v-if="msg.result"
                  class="overflow-hidden rounded-xl border shadow-xs"
                  :class="msg.result.ok ? 'border-emerald-200' : 'border-destructive/30'"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-3.5 py-2">
                    <div class="flex items-center gap-2 text-xs font-medium">
                      <CheckCircle2 v-if="msg.result.ok" class="size-4 text-emerald-600" />
                      <XCircle v-else class="size-4 text-destructive" />
                      任务接口返回 · {{ msg.result.task_name }}
                    </div>
                    <div class="flex items-center gap-1.5">
                      <Badge v-if="(msg.result.steps?.length || 0) > 1" variant="outline" class="text-[10px]">
                        {{ msg.result.steps?.length }} 个接口
                      </Badge>
                      <Badge v-if="msg.result.mock" variant="outline" class="text-[10px]">Mock 演示</Badge>
                      <Badge v-if="msg.result.status" variant="outline" class="text-[10px]">
                        HTTP {{ msg.result.status }}
                      </Badge>
                      <Badge :variant="msg.result.ok ? 'secondary' : 'destructive'" class="text-[10px]">
                        {{ msg.result.ok ? '调用成功' : '调用失败' }}
                      </Badge>
                    </div>
                  </div>
                  <div v-if="msg.result.steps?.length" class="divide-y">
                    <div v-for="(st, idx) in msg.result.steps" :key="st.key">
                      <div class="flex flex-wrap items-center justify-between gap-2 bg-muted/20 px-3.5 py-1.5 text-xs">
                        <div class="flex items-center gap-1.5 font-medium">
                          <CheckCircle2 v-if="st.ok" class="size-3.5 text-emerald-600" />
                          <XCircle v-else class="size-3.5 text-destructive" />
                          {{ idx + 1 }}. {{ st.name }}
                        </div>
                        <div class="flex items-center gap-1.5">
                          <Badge v-if="st.type === 'poll'" variant="outline" class="text-[10px]">
                            轮询 {{ st.attempts }} 次
                          </Badge>
                          <Badge v-if="st.mock" variant="outline" class="text-[10px]">Mock</Badge>
                          <Badge v-if="st.status" variant="outline" class="text-[10px]">
                            HTTP {{ st.status }}
                          </Badge>
                        </div>
                      </div>
                      <div class="relative">
                        <pre class="scroll-thin max-h-56 overflow-auto bg-zinc-950 p-3.5 pr-12 text-xs leading-5 text-zinc-100">{{ pretty(st.ok ? st.data : st.error) }}</pre>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          class="absolute right-2 top-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
                          title="复制该步骤结果"
                          @click="copyText(pretty(st.ok ? st.data : st.error))"
                        >
                          <Copy class="size-3.5" />
                        </Button>
                      </div>
                    </div>
                  </div>
                  <div v-else class="relative">
                    <pre class="scroll-thin max-h-64 overflow-auto bg-zinc-950 p-3.5 pr-12 text-xs leading-5 text-zinc-100">{{ pretty(msg.result.ok ? msg.result.response : msg.result.error) }}</pre>
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      class="absolute right-2 top-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
                      title="复制结果"
                      @click="copyText(pretty(msg.result.ok ? msg.result.response : msg.result.error))"
                    >
                      <Copy class="size-3.5" />
                    </Button>
                  </div>
                </div>

                <!-- quick task options -->
                <div
                  v-if="msg.id === lastAssistantId && msg.options?.length"
                  class="flex flex-wrap gap-2 pt-0.5"
                >
                  <Button
                    v-for="o in msg.options"
                    :key="o.id"
                    variant="outline"
                    size="sm"
                    class="h-auto rounded-full py-1.5"
                    :disabled="chat.streaming"
                    @click="pickOption(o)"
                  >
                    <Boxes class="size-3.5 text-primary" />
                    <span class="font-medium">{{ o.name }}</span>
                  </Button>
                </div>

                <!-- web search sources -->
                <div v-if="msg.sources?.length" class="rounded-xl border bg-muted/20 p-3">
                  <div class="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                    <Globe class="size-3.5 text-primary" /> 参考来源 · {{ msg.sources.length }} 条
                  </div>
                  <ol class="space-y-1.5">
                    <li v-for="(s, i) in msg.sources" :key="s.url || i" class="flex items-baseline gap-1.5 text-xs leading-5">
                      <span class="w-4 shrink-0 text-right text-muted-foreground">{{ i + 1 }}.</span>
                      <a
                        :href="s.url"
                        target="_blank"
                        rel="noopener noreferrer"
                        :title="s.url"
                        class="min-w-0 flex-1 truncate text-primary underline-offset-2 hover:underline"
                      >
                        {{ s.title || s.url }}
                      </a>
                      <span v-if="s.site_name" class="hidden shrink-0 text-muted-foreground sm:inline">{{ s.site_name }}</span>
                    </li>
                  </ol>
                </div>

                <!-- interrupted -->
                <div v-if="msg.stopped" class="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Square class="size-2.5 fill-current" /> 已停止生成
                </div>

                <!-- error -->
                <div
                  v-if="msg.error"
                  class="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive"
                >
                  <XCircle class="mt-0.5 size-3.5 shrink-0" />
                  <span>{{ msg.error }}</span>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- composer -->
      <div class="shrink-0 border-t bg-muted/20 px-3 pb-3 pt-3 sm:px-4">
        <form @submit.prevent="submit">
          <InputGroup class="rounded-2xl border-border/80 bg-background shadow-xs">
            <InputGroupTextarea
              ref="draftEl"
              v-model="draft"
              rows="2"
              class="scroll-thin max-h-44 min-h-[76px] px-4 py-3 text-[15px] leading-6"
              placeholder="请输入您的问题"
              @keydown="onKeydown"
            />
            <InputGroupAddon align="block-end" class="justify-end gap-1.5 px-3 pb-2.5 pt-0">
              <!-- voice input -->
              <Tooltip>
                <TooltipTrigger asChild>
                  <InputGroupButton
                    type="button"
                    size="icon-sm"
                    variant="outline"
                    class="size-9 rounded-full transition-all active:scale-95"
                    :class="
                      recording
                        ? 'border-primary/50 bg-primary/10 text-primary ring-2 ring-primary/15 hover:bg-primary/15 hover:text-primary'
                        : 'border-border/70 bg-background text-muted-foreground hover:border-primary/40 hover:text-primary'
                    "
                    :disabled="transcribing"
                    :aria-label="recording ? '停止录音' : '语音输入'"
                    @click="toggleMic"
                  >
                    <Loader2 v-if="transcribing" class="size-4 animate-spin" />
                    <span v-else-if="recording" class="flex h-[18px] w-[18px] items-center justify-center gap-[2.5px]" aria-hidden="true">
                      <span
                        v-for="(w, i) in barWeights"
                        :key="i"
                        class="w-[2.5px] rounded-full bg-current transition-[height] duration-100 ease-out"
                        :style="{ height: `${3 + micLevel * 14 * w}px` }"
                      />
                    </span>
                    <Mic v-else class="size-4" />
                  </InputGroupButton>
                </TooltipTrigger>
                <TooltipContent
                  side="top"
                  :side-offset="8"
                  class="rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-2 text-xs text-zinc-50 shadow-xl"
                >
                  <div class="flex flex-col gap-0.5">
                    <span class="font-medium">{{ micTooltipTitle }}</span>
                    <span class="text-[11px] text-zinc-400">{{ micTooltipHint }}</span>
                  </div>
                </TooltipContent>
              </Tooltip>

              <!-- stop button while streaming -->
              <Tooltip v-if="chat.streaming">
                <TooltipTrigger asChild>
                  <InputGroupButton
                    type="button"
                    size="icon-sm"
                    variant="outline"
                    class="size-9 rounded-full border-primary/30 bg-background text-primary transition-all hover:border-destructive hover:bg-destructive hover:text-white active:scale-95"
                    aria-label="停止生成"
                    @click="chat.stop()"
                  >
                    <Square class="size-3.5 fill-current" />
                  </InputGroupButton>
                </TooltipTrigger>
                <TooltipContent
                  side="top"
                  :side-offset="8"
                  class="rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-2 text-xs text-zinc-50 shadow-xl"
                >
                  <div class="flex flex-col gap-0.5">
                    <span class="font-medium">停止生成</span>
                    <span class="text-[11px] text-zinc-400">立即中断当前回复，已输出的内容会保留</span>
                  </div>
                </TooltipContent>
              </Tooltip>

              <!-- send button (shadcn-vue Prompt Input style: InputGroupButton + ArrowUp) -->
              <Tooltip v-else>
                <TooltipTrigger asChild>
                  <InputGroupButton
                    type="submit"
                    size="icon-sm"
                    variant="default"
                    class="size-9 rounded-full bg-blue-600 text-white shadow-sm shadow-blue-500/30 transition-all duration-200 hover:bg-blue-700 hover:shadow-md hover:shadow-blue-500/30 active:scale-95 disabled:bg-blue-600 disabled:opacity-35 disabled:shadow-none"
                    :disabled="!draft.trim() || transcribing"
                    aria-label="发送"
                  >
                    <ArrowUp class="size-4" :stroke-width="2.5" />
                  </InputGroupButton>
                </TooltipTrigger>
                <TooltipContent
                  side="top"
                  :side-offset="8"
                  class="rounded-xl border border-zinc-800 bg-zinc-900 px-3 py-2 text-xs text-zinc-50 shadow-xl"
                >
                  <div class="flex flex-col gap-0.5">
                    <span class="flex items-center gap-1.5 font-medium">
                      发送消息
                      <kbd class="rounded border border-zinc-700 bg-zinc-800 px-1.5 py-0.5 font-mono text-[10px] leading-none text-zinc-300">Enter</kbd>
                    </span>
                    <span class="text-[11px] text-zinc-400">Shift + Enter 换行</span>
                  </div>
                </TooltipContent>
              </Tooltip>
            </InputGroupAddon>
          </InputGroup>
        </form>
      </div>
    </div>
  </div>
</template>
