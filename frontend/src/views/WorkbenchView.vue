<script setup lang="ts">
import {
  Boxes,
  CalendarClock,
  CheckCircle2,
  Loader2,
  Package,
  Pencil,
  Play,
  Plus,
  ReceiptText,
  RefreshCw,
  ShieldCheck,
  Ticket,
  Trash2,
  Wrench,
  XCircle,
} from 'lucide-vue-next'
import { reactive, ref } from 'vue'
import { toast } from 'vue-sonner'
import type { TaskDef, TestResult } from '@/api'
import TaskEditorDialog from '@/components/TaskEditorDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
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
import { Switch } from '@/components/ui/switch'
import { useTaskStore } from '@/stores/tasks'

const store = useTaskStore()

const icons = [Package, ReceiptText, CalendarClock, Wrench, Ticket, ShieldCheck, Boxes]
const iconFor = (i: number) => icons[i % icons.length]

// ---------- editor ----------
const editorOpen = ref(false)
const editing = ref<TaskDef | null>(null)

function openCreate() {
  editing.value = null
  editorOpen.value = true
}

function openEdit(task: TaskDef) {
  editing.value = task
  editorOpen.value = true
}

async function onToggle(task: TaskDef, value: boolean) {
  try {
    await store.toggleEnabled(task, value)
  } catch (err: any) {
    toast.error(err?.message || '更新失败')
  }
}

// ---------- delete ----------
const deleting = ref<TaskDef | null>(null)

function askDelete(task: TaskDef) {
  deleting.value = task
}

async function confirmDelete() {
  if (!deleting.value) return
  const target = deleting.value
  deleting.value = null
  try {
    await store.remove(target.id)
    toast.success(`已删除「${target.name}」`)
  } catch (err: any) {
    toast.error(err?.message || '删除失败')
  }
}

function primaryBadge(t: TaskDef): string {
  const steps = t.steps || []
  if (steps.length > 1) return `多接口 · ${steps.length} 步`
  const s = steps[0]
  if (!s) return '未配置步骤'
  return s.mock ? 'Mock 演示' : `${s.method} 真实接口`
}

function hasRealStep(t: TaskDef): boolean {
  return (t.steps || []).some((s) => !s.mock)
}

function stepChain(t: TaskDef): string {
  return (t.steps || [])
    .map((s, i) => `${i + 1}. ${s.name || s.key}${s.type === 'poll' ? '（轮询）' : ''}`)
    .join(' → ')
}

function prettyValue(v: unknown): string {
  if (typeof v === 'string') return v
  try {
    return JSON.stringify(v, null, 2)
  } catch {
    return String(v)
  }
}

// ---------- test run ----------
const testOpen = ref(false)
const testTask = ref<TaskDef | null>(null)
const testSlots = reactive<Record<string, string>>({})
const testing = ref(false)
const testResult = ref<TestResult | null>(null)
const testError = ref('')

function openTest(task: TaskDef) {
  testTask.value = task
  testResult.value = null
  testError.value = ''
  for (const key of Object.keys(testSlots)) delete testSlots[key]
  for (const f of task.fields) testSlots[f.name] = f.example || ''
  testOpen.value = true
}

async function runTest() {
  if (!testTask.value) return
  testing.value = true
  testError.value = ''
  testResult.value = null
  try {
    const slots: Record<string, string> = {}
    for (const [k, v] of Object.entries(testSlots)) if (v.trim() !== '') slots[k] = v.trim()
    const res = await store.runTest(testTask.value.id, slots)
    testResult.value = res
  } catch (err: any) {
    testError.value = err?.message || '测试失败'
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col gap-4">
    <div class="flex shrink-0 flex-wrap items-end justify-between gap-3">
      <div>
        <h2 class="text-xl font-semibold tracking-tight">任务接口工作台</h2>
        <p class="mt-1 text-sm text-muted-foreground">
          定义客服任务接口与必填字段。Agent 会自动扫描这里的任务，按用户意图路由并逐项收集必填信息。
        </p>
      </div>
      <div class="flex items-center gap-2">
        <Button variant="ghost" size="sm" :disabled="store.loading" @click="store.load()">
          <RefreshCw class="size-4" :class="{ 'animate-spin': store.loading }" /> 刷新
        </Button>
        <Button size="sm" @click="openCreate">
          <Plus class="size-4" /> 新建任务接口
        </Button>
      </div>
    </div>

    <!-- scrollable task cards -->
    <div class="scroll-thin -mr-2.5 min-h-0 flex-1 overflow-y-auto">
      <!-- empty -->
      <Card v-if="!store.loading && store.tasks.length === 0" class="border-dashed">
        <CardContent class="flex flex-col items-center justify-center gap-3 py-16 text-center">
          <div class="flex size-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
            <Boxes class="size-6" />
          </div>
          <div>
            <p class="font-medium">还没有任务接口</p>
            <p class="mt-1 text-sm text-muted-foreground">新建第一个任务接口，定义它需要的必填字段，就可以在对话中试用了</p>
          </div>
          <Button size="sm" @click="openCreate"><Plus class="size-4" /> 新建任务接口</Button>
        </CardContent>
      </Card>

      <!-- grid -->
      <div v-else class="grid gap-4 pb-1 md:grid-cols-2">
        <Card
          v-for="(t, i) in store.tasks"
          :key="t.id"
        class="flex flex-col transition-shadow hover:shadow-md"
        :class="{ 'opacity-70': !t.enabled }"
      >
        <CardHeader class="pb-3">
          <div class="flex items-start justify-between gap-3">
            <div class="flex min-w-0 items-center gap-3">
              <div class="flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                <component :is="iconFor(i)" class="size-5" />
              </div>
              <div class="min-w-0">
                <CardTitle class="truncate text-base">{{ t.name }}</CardTitle>
                <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <Badge :variant="hasRealStep(t) ? 'default' : 'secondary'" class="text-[11px]">
                    {{ primaryBadge(t) }}
                  </Badge>
                  <Badge v-if="!t.enabled" variant="outline" class="text-[11px]">已停用</Badge>
                  <span class="font-mono text-[11px] text-muted-foreground/70">{{ t.id }}</span>
                </div>
              </div>
            </div>
            <Switch :model-value="t.enabled" @update:model-value="(v: boolean) => onToggle(t, v)" />
          </div>
        </CardHeader>

        <CardContent class="flex flex-1 flex-col gap-3 pb-4">
          <p class="min-h-10 text-sm leading-5 text-muted-foreground line-clamp-2">
            {{ t.description || '暂无描述' }}
          </p>

          <div
            v-if="t.steps?.length"
            class="truncate rounded-md bg-muted/40 px-2 py-1 text-[11px] text-muted-foreground"
            :title="stepChain(t)"
          >
            {{ stepChain(t) }}
          </div>

          <div v-if="t.keywords.length" class="flex flex-wrap gap-1.5">
            <Badge
              v-for="k in t.keywords.slice(0, 5)"
              :key="k"
              variant="outline"
              class="text-[11px] font-normal text-muted-foreground"
            >
              # {{ k }}
            </Badge>
          </div>

          <div class="rounded-lg border bg-muted/30 p-2.5">
            <div class="mb-1.5 text-xs font-medium text-muted-foreground">
              字段 {{ t.fields.length }} 个 · 必填 {{ t.fields.filter((f) => f.required).length }} 个
            </div>
            <div class="flex flex-wrap gap-1.5">
              <Badge
                v-for="f in t.fields.filter((x) => x.required)"
                :key="f.name"
                variant="secondary"
                class="text-[11px] font-normal"
              >
                {{ f.label || f.name }}
              </Badge>
              <span v-if="!t.fields.some((f) => f.required)" class="text-xs text-muted-foreground">
                无需必填字段
              </span>
            </div>
          </div>
        </CardContent>

        <CardFooter class="gap-2 border-t pt-4">
          <Button size="sm" variant="outline" class="flex-1" @click="openEdit(t)">
            <Pencil class="size-3.5" /> 编辑
          </Button>
          <Button size="sm" variant="ghost" @click="openTest(t)">
            <Play class="size-3.5" /> 测试
          </Button>
          <Button
            size="sm"
            variant="ghost"
            class="text-muted-foreground hover:text-destructive"
            title="删除任务"
            @click="askDelete(t)"
          >
            <Trash2 class="size-3.5" />
          </Button>
        </CardFooter>
      </Card>
    </div>
    </div>

    <!-- editor dialog -->
    <TaskEditorDialog v-model:open="editorOpen" :task="editing" />

    <!-- delete confirm -->
    <Dialog :open="!!deleting" @update:open="(v: boolean) => (deleting = v ? deleting : null)">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>删除任务接口</DialogTitle>
          <DialogDescription>
            确定要删除「{{ deleting?.name }}」吗？删除后 Agent 将不再识别该任务，此操作不可撤销。
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" @click="deleting = null">取消</Button>
          <Button variant="destructive" @click="confirmDelete">删除</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>

    <!-- test dialog -->
    <Dialog v-model:open="testOpen">
      <DialogContent class="max-h-[88vh] overflow-y-auto scroll-thin sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>测试调用 · {{ testTask?.name }}</DialogTitle>
          <DialogDescription>
            填入字段值模拟 Agent 收集完必填信息后的接口调用（{{ testTask?.steps?.length || 1 }} 个步骤，
            {{ testTask?.steps?.some((s) => !s.mock) ? '含真实接口' : 'Mock 演示模式' }}）。
          </DialogDescription>
        </DialogHeader>

        <div class="space-y-3">
          <div v-for="f in testTask?.fields ?? []" :key="f.name" class="space-y-1.5">
            <Label class="text-xs text-muted-foreground">
              {{ f.label || f.name }}
              <span v-if="f.required" class="text-destructive">*</span>
              <span class="ml-1 font-mono opacity-60">{{ f.name }}</span>
            </Label>
            <Input v-model="testSlots[f.name]" :placeholder="f.example || f.question" />
          </div>
        </div>

        <div v-if="testError" class="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          <XCircle class="mt-0.5 size-4 shrink-0" />
          <span>{{ testError }}</span>
        </div>

        <div v-if="testResult" class="space-y-2">
          <div class="flex flex-wrap items-center gap-2 text-sm">
            <CheckCircle2 v-if="testResult.ok" class="size-4 text-emerald-600" />
            <XCircle v-else class="size-4 text-destructive" />
            <span :class="testResult.ok ? 'text-emerald-700' : 'text-destructive'">
              {{ testResult.ok ? '调用成功' : '调用失败' }}
            </span>
            <Badge v-if="testResult.steps.length > 1" variant="outline" class="text-[11px]">
              {{ testResult.steps.length }} 个接口
            </Badge>
            <Badge v-if="testResult.mock" variant="outline" class="text-[11px]">Mock 演示</Badge>
            <Badge v-if="testResult.status" variant="outline" class="text-[11px]">HTTP {{ testResult.status }}</Badge>
          </div>
          <div v-if="!testResult.ok && testResult.error" class="text-xs text-destructive">{{ testResult.error }}</div>
          <div class="space-y-2">
            <div
              v-for="(st, idx) in testResult.steps"
              :key="st.key"
              class="overflow-hidden rounded-lg border"
              :class="st.ok ? 'border-border' : 'border-destructive/30'"
            >
              <div class="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-2.5 py-1.5 text-xs">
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
                  <Badge v-if="st.status" variant="outline" class="text-[10px]">HTTP {{ st.status }}</Badge>
                </div>
              </div>
              <pre class="max-h-44 overflow-auto scroll-thin bg-zinc-950 p-3 text-xs leading-5 text-zinc-100">{{ prettyValue(st.ok ? st.data : st.error) }}</pre>
            </div>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" @click="testOpen = false">关闭</Button>
          <Button :disabled="testing" @click="runTest">
            <Loader2 v-if="testing" class="size-4 animate-spin" />
            <Play v-else class="size-4" />
            {{ testing ? '调用中…' : '发起测试调用' }}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
