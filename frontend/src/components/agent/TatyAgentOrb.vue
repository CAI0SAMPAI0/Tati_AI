<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';

const props = withDefaults(
  defineProps<{
    size?: number;
    mood?: 'idle' | 'thinking' | 'happy';
    trackPointer?: boolean;
  }>(),
  {
    size: 72,
    mood: 'idle',
    trackPointer: true,
  },
);

const FRAMES = {
  normal: '/images/avatar/avatar_tati_normal.webp',
  blink: '/images/avatar/tati_piscando.webp',
  thinking: '/images/avatar/avatar_tati_ouvindo.webp',
  happy: '/images/avatar/avatar_tati_aberta.webp',
} as const;

const orbEl = ref<HTMLElement | null>(null);
const gazeX = ref(0);
const gazeY = ref(0);
const isBlinking = ref(false);

let blinkScheduleTimer: ReturnType<typeof setTimeout> | null = null;
let blinkCloseTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleNextBlink() {
  if (typeof window === 'undefined') return;
  const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  if (reducedMotion) return;

  // Natural human blink cadence between 2.8s and 5.6s
  const nextDelay = 2800 + Math.random() * 2800;
  blinkScheduleTimer = setTimeout(() => {
    isBlinking.value = true;
    blinkCloseTimer = setTimeout(() => {
      isBlinking.value = false;
      // Occasional natural double-blink (~18% chance)
      if (Math.random() < 0.18) {
        blinkScheduleTimer = setTimeout(() => {
          isBlinking.value = true;
          blinkCloseTimer = setTimeout(() => {
            isBlinking.value = false;
            scheduleNextBlink();
          }, 145);
        }, 160);
      } else {
        scheduleNextBlink();
      }
    }, 155);
  }, nextDelay);
}

function handlePointerMove(e: PointerEvent) {
  if (!props.trackPointer || !orbEl.value) return;
  const rect = orbEl.value.getBoundingClientRect();
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  const dx = (e.clientX - cx) / 280;
  const dy = (e.clientY - cy) / 280;
  gazeX.value = Math.max(-1, Math.min(1, dx));
  gazeY.value = Math.max(-1, Math.min(1, dy));
}

onMounted(() => {
  scheduleNextBlink();
  if (props.trackPointer && typeof window !== 'undefined') {
    window.addEventListener('pointermove', handlePointerMove, { passive: true });
  }
});

onUnmounted(() => {
  if (blinkScheduleTimer) clearTimeout(blinkScheduleTimer);
  if (blinkCloseTimer) clearTimeout(blinkCloseTimer);
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', handlePointerMove);
  }
});

const activeFrameKey = computed<keyof typeof FRAMES>(() => {
  if (isBlinking.value && props.mood !== 'thinking') return 'blink';
  if (props.mood === 'thinking') return 'thinking';
  if (props.mood === 'happy') return 'happy';
  return 'normal';
});

const portraitTransform = computed(() => {
  if (!props.trackPointer || props.mood === 'thinking') {
    return 'translate3d(0px, 0px, 0px) scale(1.16)';
  }
  const tx = (gazeX.value * 3.2).toFixed(2);
  const ty = (gazeY.value * 2.4).toFixed(2);
  const rotY = (gazeX.value * 8).toFixed(2);
  const rotX = (-gazeY.value * 6).toFixed(2);
  return `perspective(260px) rotateX(${rotX}deg) rotateY(${rotY}deg) translate3d(${tx}px, ${ty}px, 0px) scale(1.18)`;
});
</script>

<template>
  <div
    ref="orbEl"
    class="taty-orb-root relative inline-flex items-center justify-center select-none"
    :class="[`taty-orb--${mood}`]"
    :style="{ width: `${size}px`, height: `${size}px` }"
    aria-hidden="true"
  >
    <!-- Ambient Plum/Violet Glow Halo -->
    <span class="taty-orb-halo absolute inset-[-10%] rounded-full pointer-events-none" />

    <!-- Thinking Orbital Spinner Ring -->
    <span
      v-if="mood === 'thinking'"
      class="taty-orb-spinner absolute inset-[-4px] rounded-full pointer-events-none"
    />

    <!-- Character Portrait Container -->
    <div
      class="taty-orb-float relative w-full h-full rounded-full overflow-hidden ring-2 shadow-lg bg-[#1a0d26]"
      :class="
        mood === 'happy'
          ? 'ring-emerald-400/90'
          : mood === 'thinking'
            ? 'ring-fuchsia-400/90'
            : 'ring-primary/70'
      "
    >
      <!-- Pre-mounted stacked frames for zero-flicker instant blinking & mood transitions -->
      <img
        v-for="(src, key) in FRAMES"
        :key="key"
        :src="src"
        alt="Taty's Agent"
        draggable="false"
        class="taty-avatar-img absolute inset-0 w-full h-full object-cover object-[50%_20%] pointer-events-none"
        :class="activeFrameKey === key ? 'opacity-100 z-[2]' : 'opacity-0 z-[1]'"
        :style="{ transform: portraitTransform }"
      />

      <!-- Subtle glass rim sheen -->
      <span
        class="absolute inset-0 z-[3] rounded-full pointer-events-none"
        style="box-shadow: inset 0 1px 6px rgba(255, 255, 255, 0.28), inset 0 -6px 12px rgba(18, 6, 32, 0.35)"
      />
    </div>
  </div>
</template>

<style scoped>
.taty-orb-halo {
  background: radial-gradient(
    circle,
    rgba(168, 85, 247, 0.42) 0%,
    rgba(130, 94, 138, 0.2) 55%,
    rgba(130, 94, 138, 0) 75%
  );
  filter: blur(6px);
}

.taty-orb-float {
  animation: tatyOrbFloat 3.8s ease-in-out infinite;
}

.taty-orb--thinking .taty-orb-float {
  animation: tatyOrbThink 1.6s ease-in-out infinite;
}

.taty-orb--happy .taty-orb-float {
  animation: tatyOrbHappy 1.1s ease-in-out 2;
}

.taty-avatar-img {
  transition: transform 200ms cubic-bezier(0.2, 0.8, 0.2, 1), opacity 45ms linear;
  will-change: transform, opacity;
}

.taty-orb-spinner {
  border: 2.5px solid transparent;
  border-top-color: #a855f7;
  border-right-color: #f472b6;
  animation: tatyOrbSpin 0.95s linear infinite;
}

@keyframes tatyOrbFloat {
  0%,
  100% {
    transform: translateY(0px) scale(1);
  }
  50% {
    transform: translateY(-2.5px) scale(1.015);
  }
}

@keyframes tatyOrbThink {
  0%,
  100% {
    transform: translateY(0px) rotate(-1.5deg) scale(1);
  }
  50% {
    transform: translateY(-3px) rotate(1.5deg) scale(1.03);
  }
}

@keyframes tatyOrbHappy {
  0%,
  100% {
    transform: translateY(0px) scale(1);
  }
  45% {
    transform: translateY(-4px) scale(1.06);
  }
}

@keyframes tatyOrbSpin {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .taty-orb-float,
  .taty-orb-spinner {
    animation: none !important;
  }
}
</style>
