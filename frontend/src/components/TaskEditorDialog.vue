<script setup lang="ts">
import { ChevronDown, FlaskConical, Globe, Loader2, Plus, Trash2 } from 'lucide-vue-next'
import { computed, reactive, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import type { FieldLocation, TaskDef, TaskField } from '@/api'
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
  location: FieldLocation
}

interface TaskDraft {
  id: string
  name: string
  description: string
  keywordsText: string
  enabled: boolean
  mock: boolean
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  contentType: 'json' | 'form'
  url: string
  headersText: string
  mockText: string
  fields: FieldDraft[]
}

const store = useTaskStore()
const saving = ref(false)
const showAdvanced = ref(false)

// methods that carry parameters in the request body; GET / DELETE put them in the query string
const needsBody = computed(() => ['POST', 'PUT', 'PATCH'].includes(form.method))

function emptyField(): FieldDraft {
  return { name: '', label: '', type: 'string', required: true, question: '', example: '', location: 'auto' }
}

const form = reactive<TaskDraft>({
  id: '',
  name: '',
  description: '',
  keywordsText: '',
  enabled: true,
  mock: false,
  method: 'GET',
  contentType: 'json',
  url: '',
  headersText: '{}',
  mockText: '{\n  "status": "ok"\n}',
  fields: [emptyField()],
})

function resetForm(task: TaskDef | null) {
  const t = task
  form.id = t?.id ?? ''
  form.name = t?.name ?? ''
  form.description = t?.description ?? ''
  form.keywordsText = (t?.keywords ?? []).join('，')
  form.enabled = t?.enabled ?? true
  form.mock = t?.mock ?? false
  form.method = t?.method ?? 'GET'
  form.contentType = t?.content_type ?? 'json'
  form.url = t?.url ?? ''
  form.headersText = JSON.stringify(t?.headers ?? {}, null, 2)
  form.mockText = JSON.stringify(t?.mock_response ?? { status: 'ok' }, null, 2)
  showAdvanced.value = false
  form.fields = t?.fields?.length
    ? t.fields.map((f) => ({ ...emptyField(), ...f }))
    : [emptyField()]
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

  const url = form.url.trim()
  if (!form.mock) {
    if (!url) {
      toast.error('真实接口需要填写接口地址')
      return
    }
    if (!/^https?:\/\//i.test(url)) {
      toast.error('接口地址必须以 http:// 或 https:// 开头')
      return
    }
    for (const f of form.fields) {
      if (f.location === 'path' && !url.includes(`{${f.name.trim()}}`)) {
        toast.error(`字段「${f.label || f.name}」设为路径参数，接口地址中需要包含 {${f.name}} 占位符`)
        return
      }
    }
  }

  let headers: Record<string, string> = {}
  let mockResponse: unknown = {}
  try {
    headers = form.headersText.trim() ? JSON.parse(form.headersText) : {}
    if (form.mock) mockResponse = form.mockText.trim() ? JSON.parse(form.mockText) : {}
  } catch {
    toast.error('接口配置中的 JSON 格式不正确')
    return
  }

  const payload: TaskDef = {
    id: form.id,
    name: form.name.trim(),
    description: form.description.trim(),
    keywords: form.keywordsText
      .split(/[,，、\s]+/)
      .map((k) => k.trim())
      .filter(Boolean),
    mock: form.mock,
    method: form.method,
    content_type: form.contentType,
    url,
    headers,
    mock_response: mockResponse,
    fields: form.fields.map((f) => ({
      name: f.name.trim(),
      label: f.label.trim(),
      type: f.type,
      required: f.required,
      question: f.question.trim(),
      example: String(f.example ?? '').trim(),
      location: 'auto' as const,
    })) as TaskField[],
    enabled: form.enabled,
  }

  saving.value = true
  try {
    const saved = await store.save(payload)
    toast.success(
      form.id
        ? '任务已更新'
        : form.mock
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
    <DialogContent class="max-h-[88vh] overflow-y-auto scroll-thin sm:max-w-2xl">
      <DialogHeader>
        <DialogTitle>{{ form.id ? '编辑任务接口' : '新建任务接口' }}</DialogTitle>
        <DialogDescription>
          定义一个客服任务接口和它需要的必填字段。保存后 Agent 会自动扫描并通过意图识别路由到这里。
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
          </div>
          <div class="flex items-center gap-2">
            <Switch v-model="form.enabled" id="task-enabled" />
            <Label for="task-enabled" class="text-muted-foreground">启用该任务（停用后 Agent 不会路由到它）</Label>
          </div>
        </section>

        <!-- 接口配置 -->
        <section class="space-y-3 border-t pt-4">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">接口配置</h3>

          <div class="grid grid-cols-2 gap-2">
            <button
              type="button"
              class="flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all"
              :class="
                !form.mock
                  ? 'border-primary bg-primary/5 ring-1 ring-primary/30'
                  : 'hover:border-border hover:bg-muted/40'
              "
              @click="form.mock = false"
            >
              <Globe class="mt-0.5 size-4 shrink-0" :class="!form.mock ? 'text-primary' : 'text-muted-foreground'" />
              <span class="space-y-0.5">
                <span class="block text-sm font-medium">真实接口</span>
                <span class="block text-xs text-muted-foreground">HTTP / HTTPS，按配置发起真实请求</span>
              </span>
            </button>
            <button
              type="button"
              class="flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all"
              :class="
                form.mock
                  ? 'border-primary bg-primary/5 ring-1 ring-primary/30'
                  : 'hover:border-border hover:bg-muted/40'
              "
              @click="form.mock = true"
            >
              <FlaskConical class="mt-0.5 size-4 shrink-0" :class="form.mock ? 'text-primary' : 'text-muted-foreground'" />
              <span class="space-y-0.5">
                <span class="block text-sm font-medium">演示接口（Mock）</span>
                <span class="block text-xs text-muted-foreground">不发起请求，直接返回模拟数据</span>
              </span>
            </button>
          </div>

          <template v-if="form.mock">
            <div class="space-y-1.5">
              <Label for="task-mock-json">
                模拟返回数据（JSON，可用 <code class="rounded bg-muted px-1 font-mono">&#123;field&#125;</code> 占位符）
              </Label>
              <Textarea
                id="task-mock-json"
                v-model="form.mockText"
                class="min-h-28 font-mono text-xs"
                spellcheck="false"
              />
            </div>
          </template>

          <template v-else>
            <div class="grid gap-3 sm:grid-cols-[130px_1fr]">
              <div class="space-y-1.5">
                <Label>请求方式</Label>
                <Select v-model="form.method">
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
              <div class="space-y-1.5">
                <Label for="task-url">接口地址 <span class="text-destructive">*</span></Label>
                <Input
                  id="task-url"
                  v-model="form.url"
                  class="font-mono text-xs"
                  placeholder="https://api.example.com/orders/{order_no}"
                />
              </div>
            </div>

            <div v-if="needsBody" class="grid gap-3 sm:grid-cols-[130px_1fr]">
              <div class="space-y-1.5">
                <Label>请求体格式</Label>
                <Select v-model="form.contentType">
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
                    form.contentType === 'json'
                      ? 'Body 字段以 JSON 提交，如 {"order_no": "SF123", "reason": "质量问题"}'
                      : 'Body 字段以表单提交，如 order_no=SF123&reason=质量问题'
                  }}
                </p>
              </div>
            </div>

            <div class="space-y-1 rounded-lg border bg-muted/30 px-3 py-2.5 text-xs leading-5 text-muted-foreground">
              <p>
                <span class="font-medium text-foreground">参数怎么带</span>（下面「字段定义」里的字段会按请求方式自动处理，
                <span class="text-foreground">无需手动再写参数</span>）：
              </p>
              <template v-if="needsBody">
                <p>
                  · {{ form.method }}：字段自动放入请求体（{{
                    form.contentType === 'json' ? 'JSON，如 {"order_no":"SF123"}' : '表单，如 order_no=SF123'
                  }}）
                </p>
                <p>
                  · 路径参数：接口地址里写 <code class="rounded bg-background px-1 font-mono">&#123;字段标识&#125;</code>，该字段会自动替换进路径
                </p>
                <p>· 查询参数：需要固定拼在 URL 后的参数（如版本号、语言）可直接写进接口地址，如 <code class="rounded bg-background px-1 font-mono">https://api.x.com/orders?v=2</code></p>
              </template>
              <template v-else>
                <p>· {{ form.method }}：字段自动拼接到接口地址后作为查询参数，如 <code class="rounded bg-background px-1 font-mono">/api/orders?order_no=SF123&amp;phone=138…</code></p>
                <p>
                  · 路径参数：接口地址里写 <code class="rounded bg-background px-1 font-mono">&#123;字段标识&#125;</code>，该字段会自动替换进路径，如 <code class="rounded bg-background px-1 font-mono">/api/orders/&#123;order_no&#125;</code>
                </p>
              </template>
            </div>

            <div>
              <button
                type="button"
                class="inline-flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
                @click="showAdvanced = !showAdvanced"
              >
                <ChevronDown class="size-3.5 transition-transform" :class="{ 'rotate-180': showAdvanced }" />
                高级设置：请求头（可选，如鉴权 Token）
              </button>
              <div v-if="showAdvanced" class="mt-2 space-y-1.5">
                <Textarea
                  id="task-headers"
                  v-model="form.headersText"
                  class="min-h-16 font-mono text-xs"
                  spellcheck="false"
                  placeholder='{"Authorization": "Bearer xxx"}'
                />
              </div>
            </div>
          </template>
        </section>

        <!-- 字段定义 -->
        <section class="space-y-3 border-t pt-4">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">字段定义</h3>
              <p class="mt-0.5 text-xs text-muted-foreground">
                必填字段缺失时，模型会参考「追问话术」自然地向用户收集；无 LLM 时直接按该话术追问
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
