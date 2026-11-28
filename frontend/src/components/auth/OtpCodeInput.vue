<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue';

const props = defineProps<{
    modelValue: string;
    cooldown?: number;
    disabled?: boolean;
}>();

const emit = defineEmits<{
    (e: 'update:modelValue', value: string): void;
    (e: 'complete', value: string): void;
    (e: 'resend'): void;
}>();

const DEFAULT_COOLDOWN_SECONDS = 30;
const digits = ref<string[]>(['', '', '', '', '', '']);
const inputs = ref<HTMLInputElement[]>([]);
const secondsLeft = ref(props.cooldown ?? DEFAULT_COOLDOWN_SECONDS);
let timer: ReturnType<typeof setInterval> | null = null;

function startCooldown(secs = props.cooldown ?? DEFAULT_COOLDOWN_SECONDS) {
    secondsLeft.value = secs;
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
        if (secondsLeft.value > 0) secondsLeft.value--;
        else if (timer) clearInterval(timer);
    }, 1000);
}

watch(
    () => props.modelValue,
    (val) => {
        const clean = (val || '').replace(/\D/g, '').slice(0, 6);
        for (let i = 0; i < 6; i++) digits.value[i] = clean[i] || '';
    },
    { immediate: true }
);

function syncAndEmit() {
    const joined = digits.value.join('');
    emit('update:modelValue', joined);
    if (joined.length === 6) emit('complete', joined);
}

function handleInput(idx: number, e: Event) {
    const target = e.target as HTMLInputElement;
    const val = target.value.replace(/\D/g, '');
    if (!val) {
        digits.value[idx] = '';
        syncAndEmit();
        return;
    }
    // Suporte a colar / autofill de 6 dígitos
    if (val.length > 1) {
        val.slice(0, 6).split('').forEach((ch, i) => {
            digits.value[i] = ch;
        });
        inputs.value[Math.min(val.length, 5)]?.focus();
        syncAndEmit();
        return;
    }
    digits.value[idx] = val;
    if (idx < 5) inputs.value[idx + 1]?.focus();
    syncAndEmit();
}

function handleKeydown(idx: number, e: KeyboardEvent) {
    if (e.key === 'Backspace' && !digits.value[idx] && idx > 0) {
        inputs.value[idx - 1]?.focus();
    }
}

function handleResend() {
    if (secondsLeft.value > 0 || props.disabled) return;
    emit('resend');
    startCooldown(props.cooldown ?? DEFAULT_COOLDOWN_SECONDS);
}

onMounted(() => startCooldown(props.cooldown ?? DEFAULT_COOLDOWN_SECONDS));
onUnmounted(() => {
    if (timer) clearInterval(timer);
});
</script>

<template>
    <div class="space-y-4">
        <div class="flex items-center justify-center gap-2 sm:gap-2.5">
            <input v-for="(_, idx) in 6" :key="idx" :ref="(el) => { if (el) inputs[idx] = el as HTMLInputElement; }"
                type="text" inputmode="numeric" :autocomplete="idx === 0 ? 'one-time-code' : 'off'" maxlength="6"
                :disabled="disabled" :value="digits[idx]" @input="handleInput(idx, $event)"
                @keydown="handleKeydown(idx, $event)"
                class="w-11 h-12 sm:w-12 sm:h-13 text-center text-xl font-extrabold rounded-xl border border-border bg-input text-text focus:outline-none focus:border-primary focus:ring-2 focus:ring-primary/25 transition-all" />
        </div>

        <div class="text-center">
            <button type="button" @click="handleResend" :disabled="secondsLeft > 0 || disabled"
                class="text-xs font-semibold text-primary disabled:text-text-muted disabled:cursor-not-allowed hover:underline">
                {{ secondsLeft > 0 ? `Resend code in ${secondsLeft}s` : 'Resend code' }}
            </button>
        </div>
    </div>
</template>