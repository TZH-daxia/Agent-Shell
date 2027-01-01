import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  createTask,
  deleteTask,
  getHealth,
  listTasks,
  testTask,
  updateTask,
  type Health,
  type TaskDef,
} from '@/api'

export const useTaskStore = defineStore('tasks', () => {
  const tasks = ref<TaskDef[]>([])
  const health = ref<Health | null>(null)
  const loading = ref(false)

  async function load() {
    loading.value = true
    try {
      const [list, h] = await Promise.all([listTasks(), getHealth()])
      tasks.value = list
      health.value = h
    } finally {
      loading.value = false
    }
  }

  async function save(task: TaskDef): Promise<TaskDef> {
    let saved: TaskDef
    if (task.id) {
      saved = await updateTask(task.id, task)
      const idx = tasks.value.findIndex((t) => t.id === saved.id)
      if (idx >= 0) tasks.value.splice(idx, 1, saved)
      else tasks.value.push(saved)
    } else {
      saved = await createTask(task)
      tasks.value.push(saved)
    }
    health.value = await getHealth()
    return saved
  }

  async function remove(id: string) {
    await deleteTask(id)
    tasks.value = tasks.value.filter((t) => t.id !== id)
    health.value = await getHealth()
  }

  async function toggleEnabled(task: TaskDef, enabled: boolean) {
    const updated = await updateTask(task.id, { ...task, enabled })
    const idx = tasks.value.findIndex((t) => t.id === updated.id)
    if (idx >= 0) tasks.value.splice(idx, 1, { ...task, ...updated })
  }

  function byId(id: string | null | undefined): TaskDef | undefined {
    return tasks.value.find((t) => t.id === id)
  }

  async function runTest(id: string, slots: Record<string, unknown>) {
    return testTask(id, slots)
  }

  return { tasks, health, loading, load, save, remove, toggleEnabled, byId, runTest }
})
