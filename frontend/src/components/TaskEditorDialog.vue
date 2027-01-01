<script setup lang="ts">
import { ArrowDown, ArrowUp, ChevronDown, Loader2, Plus, Trash2 } from 'lucide-vue-next'
import { computed, reactive, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import type {
  ConditionOp,
  StepCondition,
  StepType,
  TaskDef,
  TaskField,
  TaskMethod,
  TaskStep,
} from '@/api'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { useTaskStore } from '@/stores/tasks'

const props = defineProps<{
  open: boolean
  task: TaskDef | null
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'saved', task: TaskDef): void
}>()

interface FieldDraft {
  name: string
  label: string
  type: 'string' | 'number'
  required: boolean
  question: string
  example: string
}

interface ConditionDraft {
  path: string
  op: ConditionOp
  valueText: string
}

interface StepDraft {
  key: string
  name: string
  type: StepType
  mock: boolean
  method: TaskMethod
  contentType: 'json' | 'form'
  url: string
  headersText: string
  mockText: string
  fields: string[]
  paramsText: string
  intervalMs: number
  timeoutS: number
  progressPath: string
  until: ConditionDraft
  failWhen: ConditionDraft
}

interface TaskDraft {
  id: string
  name: string
  description: string
  keywordsText: string
  enabled: boolean
  fields: FieldDraft[]
  steps: StepDraft[]
}

const store = useTaskStore()
const saving = ref(false)
const advOpen = reactive<Record<number, boolean>>({})

const paramsPlaceholder = '{"job_id": "{{steps.create_job.response.job_id}}"}'

const conditionOps: { value: ConditionOp; label: string }[] = [
  { value: 'eq', label: '等于' },
  { value: 'neq', label: '不等于' },
  { value: 'in', label: '在列表中' },
  { value: 'contains', label: '包含' },
  { value: 'exists', label: '存在' },
]

function emptyField(): FieldDraft {
  return { name: '', label: '', type: 'string', required: true, question: '', example: '' }
}

function emptyCondition(path = ''): ConditionDraft {
  return { path, op: 'eq', valueText: '' }
}

function emptyStep(key = 'step1'): StepDraft {
  return {
    key,
    name: '',
    type: 'request',
    mock: false,
    method: 'GET',
    contentType: 'json',
    url: '',
    headersText: '{}',
    mockText: '{\n  "status": "ok"\n}',
    fields: [],
    paramsText: '{}',
    intervalMs: 2000,
    timeoutS: 120,
    progressPath: '',
    until: { path: 'status', op: 'eq', valueText: 'done' },
    failWhen: emptyCondition(),
  }
}

function stepToDraft(s: TaskStep): StepDraft {
  return {
    key: s.key || '',
    name: s.name || '',
    type: s.type === 'poll' ? 'poll' : 'request',
    mock: s.mock !== false,
    method: s.method || 'GET',
    contentType: s.content_type === 'form' ? 'form' : 'json',
    url: s.url || '',
    headersText: JSON.stringify(s.headers ?? {}, null, 2),
    mockText: JSON.stringify(s.mock_response ?? {}, null, 2),
    fields: Array.isArray(s.fields) ? [...s.fields] : [],
    paramsText: JSON.stringify(s.params ?? {}, null, 2),
    intervalMs: Number(s.interval_ms ?? 2000) || 2000,
    timeoutS: Number(s.timeout_s ?? 120) || 120,
    progressPath: s.progress_path || '',
    until: s.until
      ? { path: s.until.path || '', op: s.until.op || 'eq', valueText: condValueText(s.until) }
      : emptyCondition(),
    failWhen: s.fail_when
      ? { path: s.fail_when.path || '', op: s.fail_when.op || 'eq', valueText: condValueText(s.fail_when) }
      : emptyCondition(),
  }
}

function condValueText(c: StepCondition): string {
  if (c.value === null || c.value === undefined) return ''
  if (Array.isArray(c.value)) return c.value.map((v) => String(v)).join(',')
  return String(c.value)
}

const form = reactive<TaskDraft>({
  id: '',
  name: '',
  description: '',
  keywordsText: '',
  enabled: true,
  fields: [emptyField()],
  steps: [emptyStep()],
})

const availableFields = computed(() =>
  form.fields.map((f) => f.name.trim()).filter((n) => n.length > 0),
)

function stepNeedsBody(s: StepDraft): boolean {
  return ['POST', 'PUT', 'PATCH'].includes(s.method)
}

function nextStepKey(): string {
  const used = new Set(form.steps.map((s) => s.key.trim()))
  let i = form.steps.length + 1
  while (used.has(`step${i}`)) i++
  return `step${i}`
}

function resetForm(task: TaskDef | null) {
  const t = task
  form.id = t?.id ?? ''
  form.name = t?.name ?? ''
  form.description = t?.description ?? ''
  form.keywordsText = (t?.keywords ?? []).join('，')
  form.enabled = t?.enabled ?? true
  form.fields = t?.fields?.length ? t.fields.map((f) => ({ ...emptyField(), ...f })) : [emptyField()]
  if (t?.steps?.length) {
    form.steps = t.steps.map((s) => stepToDraft(s))
  } else if (t) {
    // 旧版单接口任务兜底：用顶层字段拼出一个默认步骤
    const legacy = emptyStep('main')
    legacy.name = t.name || '默认步骤'
    legacy.mock = t.mock ?? true
    legacy.method = t.method ?? 'GET'
    legacy.contentType = t.content_type ?? 'json'
    legacy.url = t.url ?? ''
    legacy.headersText = JSON.stringify(t.headers ?? {}, null, 2)
    legacy.mockText = JSON.stringify(t.mock_response ?? { status: 'ok' }, null, 2)
    form.steps = [legacy]
  } else {
    form.steps = [emptyStep()]
  }
  for (const key of Object.keys(advOpen)) delete advOpen[Number(key)]
}

watch(
  () => [props.open, props.task] as const,
  ([open]) => {
    if (open) resetForm(props.task)
  },
  { immediate: true },
)

function addField() {
  form.fields.push(emptyField())
}

function removeField(index: number) {
  if (form.fields.length <= 1) {
    form.fields[0] = emptyField()
    return
  }
  form.fields.splice(index, 1)
}

function addStep() {
  form.steps.push(emptyStep(nextStepKey()))
}

function removeStep(index: number) {
  if (form.steps.length <= 1) {
    form.steps[0] = emptyStep(form.steps[0].key || 'step1')
    return
  }
  form.steps.splice(index, 1)
}

function moveStep(index: number, delta: -1 | 1) {
  const target = index + delta
  if (target < 0 || target >= form.steps.length) return
  const [item] = form.steps.splice(index, 1)
  form.steps.splice(target, 0, item)
}

function toggleStepField(step: StepDraft, name: string) {
  const idx = step.fields.indexOf(name)
  if (idx >= 0) step.fields.splice(idx, 1)
  else step.fields.push(name)
}

function parseConditionValue(op: ConditionOp, text: string): unknown {
  if (op === 'exists') return null
  const parseOne = (raw: string): unknown => {
    const s = raw.trim()
    if (/^-?\d+(\.\d+)?$/.test(s)) return Number(s)
    if (s === 'true') return true
    if (s === 'false') return false
    return s
  }
  if (op === 'in') {
    const items = text
      .split(/[,，、]/)
      .map((x) => x.trim())
      .filter((x) => x.length > 0)
    return items.map(parseOne)
  }
  return text.trim() === '' ? '' : parseOne(text)
}

function buildCondition(c: ConditionDraft): StepCondition | null {
  const path = c.path.trim()
  if (!path) return null
  return { path, op: c.op, value: parseConditionValue(c.op, c.valueText) }
}

function close() {
  emit('update:open', false)
}

async function submit() {
  if (!form.name.trim()) {
    toast.error('请填写任务名称')
    return
  }
  const names = form.fields.map((f) => f.name.trim()).filter(Boolean)
  if (names.length !== form.fields.length) {
    toast.error('存在未填写「字段标识」的字段')
    return
  }
  if (names.length === 0) {
    toast.error('至少需要定义一个字段')
    return
  }
  if (new Set(names).size !== names.length) {
    toast.error('字段标识不能重复')
    return
  }

  if (form.steps.length === 0) {
    toast.error('至少需要配置一个步骤接口')
    return
  }
  const fieldNames = new Set(names)
  const stepKeys = new Set<string>()
  for (let i = 0; i < form.steps.length; i++) {
    const s = form.steps[i]
    const tag = `步骤 ${i + 1}${s.name.trim() ? `「${s.name.trim()}」` : ''}`
    const key = s.key.trim()
    if (!key) {
      toast.error(`第 ${i + 1} 个步骤缺少步骤标识`)
      return
    }
    if (!/^[A-Za-z0-9_]+$/.test(key)) {
      toast.error(`${tag} 的步骤标识只能包含字母、数字、下划线`)
      return
    }
    if (stepKeys.has(key)) {
      toast.error(`步骤标识「${key}」重复`)
      return
    }
    stepKeys.add(key)
    if (s.type === 'poll' && !s.until.path.trim()) {
      toast.error(`${tag} 是轮询步骤，需要填写完成条件的字段路径`)
      return
    }
    const url = s.url.trim()
    if (!s.mock) {
      if (!url) {
        toast.error(`${tag} 是真实接口，需要填写接口地址`)
        return
      }
      if (!/^https?:\/\//i.test(url)) {
        toast.error(`${tag} 的接口地址必须以 http:// 或 https:// 开头`)
        return
      }
      for (const f of form.fields) {
        if ((f as FieldDraft & { location?: string }).location === 'path' && !url.includes(`{${f.name.trim()}}`)) {
          toast.error(`字段「${f.label || f.name}」设为路径参数，接口地址中需要包含 {${f.name}} 占位符`)
          return
        }
      }
    }
  }

  const steps: TaskStep[] = []
  for (let i = 0; i < form.steps.length; i++) {
    const s = form.steps[i]
    const tag = `步骤 ${i + 1}${s.name.trim() ? `「${s.name.trim()}」` : ''}`
    let headers: Record<string, string> = {}
    let mockResponse: unknown = {}
    let params: Record<string, unknown> = {}
    try {
      headers = s.headersText.trim() ? JSON.parse(s.headersText) : {}
      if (s.mock) mockResponse = s.mockText.trim() ? JSON.parse(s.mockText) : {}
      params = s.paramsText.trim() ? JSON.parse(s.paramsText) : {}
    } catch {
      toast.error(`${tag} 的 JSON 配置格式不正确（请求头 / 模拟数据 / 额外参数）`)
      return
    }
    if (typeof headers !== 'object' || headers === null || Array.isArray(headers)) {
      toast.error(`${tag} 的请求头必须是 JSON 对象`)
      return
    }
    if (typeof params !== 'object' || params === null || Array.isArray(params)) {
      toast.error(`${tag} 的额外参数必须是 JSON 对象`)
      return
    }
    const key = s.key.trim()
    steps.push({
      key,
      name: s.name.trim() || key,
      type: s.type,
      mock: s.mock,
      method: s.method,
      content_type: s.contentType,
      url: s.mock ? '' : s.url.trim(),
      headers: headers as Record<string, string>,
      mock_response: s.mock ? mockResponse : {},
      fields: s.fields.filter((n) => fieldNames.has(n)),
      params,
      interval_ms: Number(s.intervalMs) || 2000,
      timeout_s: Number(s.timeoutS) || 120,
      progress_path: s.progressPath.trim(),
      until: s.type === 'poll' ? buildCondition(s.until) : null,
      fail_when: buildCondition(s.failWhen),
    })
  }

  const payload: TaskDef = {
    id: form.id,
    name: form.name.trim(),
    description: form.description.trim(),
    keywords: form.keywordsText
      .split(/[,，、\s]+/)
      .map((k) => k.trim())
      .filter(Boolean),
    fields: form.fields.map((f) => ({
      name: f.name.trim(),
      label: f.label.trim(),
      type: f.type,
      required: f.required,
      question: f.question.trim(),
      example: String(f.example ?? '').trim(),
      location: 'auto' as const,
    })) as TaskField[],
    steps,
    enabled: form.enabled,
  }

  saving.value = true
  try {
    const saved = await store.save(payload)
    toast.success(
      form.id
        ? '任务已更新'
        : steps.some((s) => s.mock)
          ? '演示接口已创建，Agent 已可路由到该任务'
          : '真实接口已创建，可在卡片上点「测试」验证调用',
    )
    emit('saved', saved)
    close()
  } catch (err: any) {
    toast.error(err?.message || '保存失败')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Dialog :open="open" @update:open="(v: boolean) => emit('update:open', v)">
    <DialogContent class="max-h-[88vh] overflow-y-auto scroll-thin sm:max-w-3xl">
      <DialogHeader>
        <DialogTitle>{{ form.id ? '编辑任务接口' : '新建任务接口' }}</DialogTitle>
        <DialogDescription>
          定义一个客服任务和它需要的步骤接口，保存后 Agent 会自动扫描、通过意图识别路由并依次执行这些步骤。
        </DialogDescription>
      </DialogHeader>

      <div class="space-y-6 py-1">
        <!-- 基本信息 -->
        <section class="space-y-3">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">基本信息</h3>
          <div class="grid gap-3 sm:grid-cols-2">
            <div class="space-y-1.5">
              <Label for="task-name">任务名称 <span class="text-destructive">*</span></Label>
              <Input id="task-name" v-model="form.name" placeholder="如：订单查询" />
            </div>
            <div class="space-y-1.5">
              <Label>触发关键词</Label>
              <Input v-model="form.keywordsText" placeholder="逗号分隔，如：订单，快递，物流" />
            </div>
          </div>
          <div class="space-y-1.5">
            <Label for="task-desc">任务描述</Label>
            <Textarea
              id="task-desc"
              v-model="form.description"
              class="min-h-16"
              placeholder="用一句话描述这个任务能帮用户做什么（会提供给模型做意图路由）"
            />
            <p class="text-xs leading-5 text-muted-foreground">
              这里只写业务说明，不要写接口调用顺序：调用顺序由下方步骤的排列顺序决定。
            </p>
          </div>
          <div class="flex items-center gap-2">
            <Switch v-model="form.enabled" id="task-enabled" />
            <Label for="task-enabled" class="text-muted-foreground">启用该任务（停用后 Agent 不会路由到它）</Label>
          </div>
        </section>

        <!-- 执行步骤 -->
        <section class="space-y-3 border-t pt-4">
          <div class="flex items-center justify-between gap-3">
            <div>
              <h3 class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">执行步骤（按从上到下依次执行）</h3>
              <p class="mt-0.5 text-xs leading-5 text-muted-foreground">
                每个步骤是一个接口，支持「单次请求」和「轮询等待」。后面的步骤可以用
                <code class="rounded bg-muted px-1 font-mono">&#123;&#123;steps.步骤标识.response.字段路径&#125;&#125;</code>
                引用前面步骤的返回值（如轮询/取结果时带上创建接口返回的 job_id）。
              </p>
            </div>
            <Button type="button" variant="outline" size="sm" class="shrink-0" @click="addStep">
              <Plus class="size-3.5" /> 添加步骤
            </Button>
          </div>

          <div
            v-for="(s, index) in form.steps"
            :key="index"
            class="space-y-3 rounded-lg border bg-card p-3 shadow-xs"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-medium text-muted-foreground">
                步骤 {{ index + 1 }}<template v-if="s.name.trim()"> · {{ s.name }}</template>
                <span v-if="s.type === 'poll'" class="ml-1.5 rounded bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary">轮询</span>
              </span>
              <div class="flex items-center gap-0.5">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  class="text-muted-foreground"
                  title="上移"
                  :disabled="index === 0"
                  @click="moveStep(index, -1)"
                >
                  <ArrowUp class="size-3.5" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  class="text-muted-foreground"
                  title="下移"
                  :disabled="index === form.steps.length - 1"
                  @click="moveStep(index, 1)"
                >
                  <ArrowDown class="size-3.5" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  class="text-muted-foreground hover:text-destructive"
                  title="删除步骤"
                  @click="removeStep(index)"
                >
                  <Trash2 class="size-3.5" />
                </Button>
              </div>
            </div>

            <div class="grid gap-2.5 sm:grid-cols-[1fr_1fr_150px]">
              <div class="space-y-1">
                <Label class="text-xs text-muted-foreground">步骤标识 <span class="text-destructive">*</span></Label>
                <Input v-model="s.key" class="font-mono text-xs" placeholder="如 create_job" />
              </div>
              <div class="space-y-1">
                <Label class="text-xs text-muted-foreground">步骤名称</Label>
                <Input v-model="s.name" placeholder="如 创建任务" />
              </div>
              <div class="space-y-1">
                <Label class="text-xs text-muted-foreground">步骤类型</Label>
                <Select v-model="s.type">
                  <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="request">单次请求</SelectItem>
                    <SelectItem value="poll">轮询等待</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
              <div class="flex items-center gap-2">
                <Switch :id="`step-mock-${index}`" v-model="s.mock" />
                <Label :for="`step-mock-${index}`" class="text-xs text-muted-foreground">
                  演示接口（Mock，不发起真实请求）
                </Label>
              </div>
            </div>

            <div v-if="availableFields.length" class="flex flex-wrap items-center gap-1.5">
              <span class="text-xs text-muted-foreground">使用的字段：</span>
              <button
                v-for="name in availableFields"
                :key="name"
                type="button"
                class="rounded-full border px-2 py-0.5 font-mono text-[11px] transition-colors"
                :class="
                  s.fields.includes(name)
                    ? 'border-primary bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:border-border hover:text-foreground'
                "
                @click="toggleStepField(s, name)"
              >
                {{ name }}
              </button>
              <span class="text-[11px] text-muted-foreground/70">不选 = 使用任务的全部字段</span>
            </div>

            <template v-if="s.mock">
              <div class="space-y-1.5">
                <Label class="text-xs text-muted-foreground">
                  模拟返回数据（JSON，可用
                  <code class="rounded bg-muted px-1 font-mono">&#123;&#123;字段&#125;&#125;</code>
                  或
                  <code class="rounded bg-muted px-1 font-mono">&#123;&#123;steps.步骤标识.response.字段路径&#125;&#125;</code>
                  占位符）
                </Label>
                <Textarea v-model="s.mockText" class="min-h-24 font-mono text-xs" spellcheck="false" />
              </div>
            </template>

            <template v-else>
              <div class="grid gap-2.5 sm:grid-cols-[130px_1fr]">
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">请求方式</Label>
                  <Select v-model="s.method">
                    <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="GET">GET</SelectItem>
                      <SelectItem value="POST">POST</SelectItem>
                      <SelectItem value="PUT">PUT</SelectItem>
                      <SelectItem value="PATCH">PATCH</SelectItem>
                      <SelectItem value="DELETE">DELETE</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">接口地址 <span class="text-destructive">*</span></Label>
                  <Input
                    v-model="s.url"
                    class="font-mono text-xs"
                    placeholder="https://api.example.com/jobs/{order_no}"
                  />
                </div>
              </div>

              <div v-if="stepNeedsBody(s)" class="grid gap-2.5 sm:grid-cols-[130px_1fr]">
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">请求体格式</Label>
                  <Select v-model="s.contentType">
                    <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="json">JSON</SelectItem>
                      <SelectItem value="form">表单</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div class="flex items-end pb-1.5">
                  <p class="text-xs leading-5 text-muted-foreground">
                    {{
                      s.contentType === 'json'
                        ? '字段与额外参数以 JSON 提交'
                        : '字段与额外参数以表单提交'
                    }}
                  </p>
                </div>
              </div>

              <div class="space-y-1.5">
                <p class="text-xs leading-5 text-muted-foreground">
                  <span class="font-medium text-foreground">参数怎么带：</span>
                  {{
                    stepNeedsBody(s)
                      ? `${s.method} 的字段自动放入请求体；`
                      : `${s.method} 的字段自动拼到 URL 作为查询参数；`
                  }}接口地址里写 <code class="rounded bg-muted px-1 font-mono">&#123;字段标识&#125;</code>
                  会自动替换成路径参数。
                </p>
                <button
                  type="button"
                  class="inline-flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
                  @click="advOpen[index] = !advOpen[index]"
                >
                  <ChevronDown class="size-3.5 transition-transform" :class="{ 'rotate-180': advOpen[index] }" />
                  高级设置：请求头（可选，如鉴权 Token）
                </button>
                <div v-if="advOpen[index]" class="pt-1">
                  <Textarea
                    v-model="s.headersText"
                    class="min-h-16 font-mono text-xs"
                    spellcheck="false"
                    placeholder='{"Authorization": "Bearer xxx"}'
                  />
                </div>
              </div>
            </template>

            <div class="space-y-1.5">
              <Label class="text-xs text-muted-foreground">
                额外参数 / 跨步骤引用（JSON 对象，可选）
              </Label>
              <Textarea
                v-model="s.paramsText"
                class="min-h-14 font-mono text-xs"
                spellcheck="false"
                :placeholder="paramsPlaceholder"
              />
              <p class="text-[11px] leading-5 text-muted-foreground">
                写在这里的参数和字段一样按请求方式自动分配位置（GET 进查询参数，POST 进请求体，URL 里有
                <code class="rounded bg-muted px-1 font-mono">&#123;name&#125;</code>
                则进路径）；值可以用
                <code class="rounded bg-muted px-1 font-mono">&#123;&#123;steps.步骤标识.response.字段路径&#125;&#125;</code>
                引用前面步骤的返回值。
              </p>
            </div>

            <div v-if="s.type === 'poll'" class="space-y-2.5 rounded-md bg-muted/30 p-3">
              <div class="grid gap-2.5 sm:grid-cols-3">
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">轮询间隔（毫秒）</Label>
                  <Input v-model.number="s.intervalMs" type="number" min="50" />
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">超时时间（秒）</Label>
                  <Input v-model.number="s.timeoutS" type="number" min="1" />
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">进度字段路径（可选）</Label>
                  <Input v-model="s.progressPath" class="font-mono text-xs" placeholder="如 data.percent" />
                </div>
              </div>
              <div class="grid gap-2.5 sm:grid-cols-[1fr_120px_1fr]">
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">完成条件 · 字段路径 <span class="text-destructive">*</span></Label>
                  <Input v-model="s.until.path" class="font-mono text-xs" placeholder="如 data.status" />
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">判断方式</Label>
                  <Select v-model="s.until.op">
                    <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem v-for="op in conditionOps" :key="op.value" :value="op.value">
                        {{ op.label }}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">目标值</Label>
                  <Input
                    v-model="s.until.valueText"
                    :disabled="s.until.op === 'exists'"
                    placeholder="如 done；in 时多个值用逗号分隔"
                  />
                </div>
              </div>
              <div class="grid gap-2.5 sm:grid-cols-[1fr_120px_1fr]">
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">失败条件 · 字段路径（可选）</Label>
                  <Input v-model="s.failWhen.path" class="font-mono text-xs" placeholder="留空表示不设置" />
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">判断方式</Label>
                  <Select v-model="s.failWhen.op">
                    <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem v-for="op in conditionOps" :key="op.value" :value="op.value">
                        {{ op.label }}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div class="space-y-1">
                  <Label class="text-xs text-muted-foreground">目标值</Label>
                  <Input
                    v-model="s.failWhen.valueText"
                    :disabled="s.failWhen.op === 'exists'"
                    placeholder="如 failed；多个值用逗号分隔"
                  />
                </div>
              </div>
              <p class="text-[11px] leading-5 text-muted-foreground">
                字段路径相对于该接口返回的 JSON（例如返回 {"data":{"status":"done","percent":45}}，路径写 data.status、data.percent）。
                满足完成条件后继续下一步；命中失败条件或超时会中止流程。
              </p>
            </div>
          </div>
        </section>

        <!-- 字段定义 -->
        <section class="space-y-3 border-t pt-4">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">字段定义</h3>
              <p class="mt-0.5 text-xs text-muted-foreground">
                所有步骤共用的用户输入字段；缺失必填项时，模型会参考「追问话术」自然地向用户收集
              </p>
            </div>
            <Button type="button" variant="outline" size="sm" @click="addField">
              <Plus class="size-3.5" /> 添加字段
            </Button>
          </div>

          <div
            v-for="(f, index) in form.fields"
            :key="index"
            class="rounded-lg border bg-card p-3 shadow-xs"
          >
            <div class="mb-2 flex items-center justify-between">
              <span class="text-xs font-medium text-muted-foreground">字段 {{ index + 1 }}</span>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                class="text-muted-foreground hover:text-destructive"
                title="删除字段"
                @click="removeField(index)"
              >
                <Trash2 class="size-3.5" />
              </Button>
            </div>
            <div class="grid grid-cols-12 gap-2.5">
              <div class="col-span-6 space-y-1 sm:col-span-4">
                <Label class="text-xs text-muted-foreground">字段标识</Label>
                <Input v-model="f.name" class="font-mono text-xs" placeholder="order_no" />
              </div>
              <div class="col-span-6 space-y-1 sm:col-span-3">
                <Label class="text-xs text-muted-foreground">显示名称</Label>
                <Input v-model="f.label" placeholder="订单号" />
              </div>
              <div class="col-span-4 space-y-1 sm:col-span-2">
                <Label class="text-xs text-muted-foreground">类型</Label>
                <Select v-model="f.type">
                  <SelectTrigger class="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="string">文本</SelectItem>
                    <SelectItem value="number">数字</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div class="col-span-4 flex items-end gap-2 pb-2 sm:col-span-3">
                <Switch v-model="f.required" />
                <span class="text-xs text-muted-foreground">必填</span>
              </div>

              <div class="col-span-7 space-y-1 sm:col-span-7">
                <Label class="text-xs text-muted-foreground">追问话术</Label>
                <Input v-model="f.question" placeholder="请提供您的订单号（例如 SF12345678）。" />
              </div>
              <div class="col-span-5 space-y-1 sm:col-span-5">
                <Label class="text-xs text-muted-foreground">示例值</Label>
                <Input v-model="f.example" placeholder="SF12345678" />
              </div>
            </div>
          </div>
        </section>
      </div>

      <DialogFooter>
        <Button type="button" variant="outline" @click="close">取消</Button>
        <Button type="button" :disabled="saving" @click="submit">
          <Loader2 v-if="saving" class="size-4 animate-spin" />
          {{ saving ? '保存中…' : '保存任务' }}
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
