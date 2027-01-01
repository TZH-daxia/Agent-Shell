<script setup lang="ts">
import { LayoutGrid, MessageSquareText } from 'lucide-vue-next'
import { onMounted, ref } from 'vue'
import AgentMascot from '@/components/AgentMascot.vue'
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
  <div class="flex h-dvh flex-col overflow-hidden">
    <header class="z-40 shrink-0 border-b bg-background/75 backdrop-blur">
      <div class="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4">
        <div class="flex items-center gap-2.5">
          <AgentMascot :size="38" state="idle" />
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

    <main class="mx-auto flex min-h-0 w-full max-w-6xl flex-1 flex-col px-4 py-5">
      <Tabs v-model="tab" class="min-h-0 flex-1 gap-4">
        <div class="flex shrink-0 items-center justify-between gap-3">
          <TabsList>
            <TabsTrigger value="workbench" class="gap-1.5">
              <LayoutGrid class="size-3.5" /> 工作台
            </TabsTrigger>
            <TabsTrigger value="chat" class="gap-1.5">
              <MessageSquareText class="size-3.5" /> 对话调试
            </TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="workbench" class="flex min-h-0 flex-col">
          <WorkbenchView />
        </TabsContent>
        <TabsContent value="chat" class="flex min-h-0 flex-col">
          <ChatView />
        </TabsContent>
      </Tabs>
    </main>

    <Toaster position="top-center" rich-colors />
  </div>
  </TooltipProvider>
</template>
