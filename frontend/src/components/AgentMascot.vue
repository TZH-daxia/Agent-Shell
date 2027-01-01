<script setup lang="ts">
/**
 * 慕斯 · Agent Shell 物流客服形象
 * 蓝鲸耳麦客服女孩头像（公司蓝 + 黄配色），透明底 WebP。
 */
import { computed } from 'vue'
import mascotUrl from '@/assets/mascot-avatar.webp'

const props = withDefaults(
  defineProps<{
    size?: number | string
    state?: 'idle' | 'thinking' | 'talking'
  }>(),
  { size: 40, state: 'idle' },
)

const px = computed(() => (typeof props.size === 'number' ? `${props.size}px` : props.size))
</script>

<template>
  <span
    class="mascot"
    :class="`mascot--${state}`"
    :style="{ width: px, height: px }"
    aria-hidden="true"
  >
    <span class="mascot__frame">
      <img :src="mascotUrl" alt="" class="mascot__img" draggable="false" />
    </span>
    <span v-if="state === 'thinking'" class="mascot__dots">
      <i />
      <i />
      <i />
    </span>
  </span>
</template>

<style scoped>
.mascot {
  position: relative;
  display: inline-block;
  flex-shrink: 0;
  user-select: none;
}

.mascot__frame {
  display: block;
  width: 100%;
  height: 100%;
  overflow: visible;
  filter: drop-shadow(0 2px 3px rgb(29 78 216 / 0.16))
    drop-shadow(0 8px 14px rgb(37 99 235 / 0.22));
  transform-origin: 50% 85%;
  animation: mascot-float 4.6s ease-in-out infinite;
}

.mascot__img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  object-position: 50% 50%;
}

.mascot__dots {
  position: absolute;
  top: -4px;
  right: -2px;
  display: flex;
  gap: 2px;
  padding: 2px 4px;
  border-radius: 999px;
  background: rgb(255 255 255 / 0.95);
  box-shadow: 0 1px 4px rgb(29 78 216 / 0.25);
}
.mascot__dots i {
  width: 3px;
  height: 3px;
  border-radius: 999px;
  background: #f5b301;
  animation: mascot-dot 0.9s ease-in-out infinite;
}
.mascot__dots i:nth-child(2) {
  animation-delay: 0.15s;
}
.mascot__dots i:nth-child(3) {
  animation-delay: 0.3s;
}

.mascot--thinking .mascot__frame {
  animation: mascot-think 1.2s ease-in-out infinite;
}

.mascot--talking .mascot__frame {
  animation: mascot-talk 1.6s ease-in-out infinite;
}

@keyframes mascot-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-4%);
  }
}

@keyframes mascot-think {
  0%,
  100% {
    transform: rotate(-1.6deg) scale(1);
  }
  50% {
    transform: rotate(1.6deg) scale(0.97);
  }
}

@keyframes mascot-talk {
  0%,
  100% {
    transform: scale(1);
  }
  50% {
    transform: scale(1.035);
  }
}

@keyframes mascot-dot {
  0%,
  100% {
    transform: translateY(0);
    opacity: 0.4;
  }
  50% {
    transform: translateY(-2px);
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .mascot * {
    animation: none !important;
  }
}
</style>
