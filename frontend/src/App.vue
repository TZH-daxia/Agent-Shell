<script setup lang="ts">
import { LayoutGrid, MessageSquareText, Sparkles } from 'lucide-vue-next'
import { onMounted, ref } from 'vue'
import { Badge } from '@/components/ui/badge'
import { Toaster } from '@/components/ui/sonner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { TooltipProvider } from '@/components/ui/tooltip'
import { useTaskStore } from '@/stores/tasks'
import ChatView from '@/views/ChatView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const store = useTaskStore()
const tab = ref<'workbench' | 'chat'>('chat')

onMounted(() => {
  store.load().catch(() => {})
})
</script>

<template>
  <TooltipProvider :delay-duration="200">
  <div class="min-h-full">
    <header class="sticky top-0 z-40 border-b bg-background/75 backdrop-blur">
      <div class="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4">
        <div class="flex items-center gap-2.5">
          <div class="flex size-8 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-primary/55 text-primary-foreground shadow-sm">
            <Sparkles class="size-4" />
          </div>
          <div class="leading-tight">
            <div class="text-sm font-semibold tracking-tight">Agent Shell</div>
            <div class="text-[11px] text-muted-foreground">可配置 AI 客服壳</div>
          </div>
        </div>
        <Badge
          v-if="store.health"
          :variant="store.health.llm_configured ? 'secondary' : 'outline'"
          class="text-[11px] font-normal"
        >
          <span
            class="size-1.5 rounded-full"
            :class="store.health.llm_configured ? 'bg-emerald-500' : 'bg-amber-500'"
          />
          {{ store.health.llm_configured ? `LLM 已接入 · ${store.health.model}` : '规则回退模式' }}
        </Badge>
      </div>
    </header>

    <main class="mx-auto w-full max-w-6xl px-4 py-5">
      <Tabs v-model="tab" class="space-y-4">
        <div class="flex items-center justify-between gap-3">
          <TabsList>
            <TabsTrigger value="workbench" class="gap-1.5">
              <LayoutGrid class="size-3.5" /> 工作台
            </TabsTrigger>
            <TabsTrigger value="chat" class="gap-1.5">
              <MessageSquareText class="size-3.5" /> 对话调试
            </TabsTrigger>
          </TabsList>
          <span class="hidden text-xs text-muted-foreground md:block">
            工作台定义任务与必填字段 → Agent 自动路由、追问、调用接口、流式输出
          </span>
        </div>
        <TabsContent value="workbench">
          <WorkbenchView />
        </TabsContent>
        <TabsContent value="chat">
          <ChatView />
        </TabsContent>
      </Tabs>
    </main>

    <Toaster position="top-center" rich-colors />
  </div>
  </TooltipProvider>
</template>
