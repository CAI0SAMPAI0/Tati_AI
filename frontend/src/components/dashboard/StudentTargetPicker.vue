<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { Users, Search, X, Lock, Globe } from 'lucide-vue-next';
import { apiGet } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';

const props = defineProps<{
  modelValue: string[];
}>();

const emit = defineEmits<{
  (e: 'update:modelValue', v: string[]): void;
}>();

interface StudentOption {
  username: string;
  name: string;
  level: string;
}

const students = ref<StudentOption[]>([]);
const searchQuery = ref('');
const isLoading = ref(false);

const selectedSet = computed(
  () => new Set((props.modelValue || []).map((u) => String(u).trim().toLowerCase()).filter(Boolean)),
);

const isRestricted = computed(() => selectedSet.value.size > 0);

const filteredStudents = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  if (!q) return students.value.slice(0, 12);
  return students.value
    .filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.username.toLowerCase().includes(q) ||
        s.level.toLowerCase().includes(q),
    )
    .slice(0, 18);
});

function toggleStudent(username: string) {
  const clean = username.trim().toLowerCase();
  const next = new Set(selectedSet.value);
  if (next.has(clean)) next.delete(clean);
  else next.add(clean);
  emit('update:modelValue', Array.from(next));
}

function clearAll() {
  emit('update:modelValue', []);
}

async function loadStudents() {
  if (students.value.length > 0) return;
  isLoading.value = true;
  try {
    const res = await apiGet<any[]>(ENDPOINTS.DASHBOARD_STUDENTS);
    const list = Array.isArray(res) ? res : [];
    students.value = list
      .filter((s) => !['teacher', 'professor', 'admin', 'programador', 'programmer'].includes(String(s.role || '').toLowerCase()))
      .map((s) => ({
        username: String(s.username || '').toLowerCase(),
        name: String(s.name || s.username || ''),
        level: String(s.level || 'A1').toUpperCase(),
      }));
  } catch {
    students.value = [];
  } finally {
    isLoading.value = false;
  }
}

onMounted(() => {
  loadStudents();
});
</script>

<template>
  <div class="rounded-xl border border-border bg-bg-secondary/40 p-3.5 space-y-3">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2">
        <Lock v-if="isRestricted" class="w-3.5 h-3.5 text-primary shrink-0" />
        <Globe v-else class="w-3.5 h-3.5 text-emerald-500 shrink-0" />
        <span class="text-xs font-bold text-text">
          {{ isRestricted ? `Exclusivo para ${selectedSet.size} aluno(s)` : 'Visível para todos os alunos do(s) nível(is)' }}
        </span>
      </div>
      <button
        v-if="isRestricted"
        type="button"
        @click="clearAll"
        class="text-[0.68rem] font-bold text-rose-500 hover:underline cursor-pointer"
      >
        Liberar para todos do nível
      </button>
    </div>

    <!-- Selected chips -->
    <div v-if="isRestricted" class="flex flex-wrap gap-1.5">
      <span
        v-for="uname in Array.from(selectedSet)"
        :key="uname"
        class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-primary/15 text-primary border border-primary/30 text-[0.7rem] font-bold"
      >
        @{{ uname }}
        <button
          type="button"
          @click="toggleStudent(uname)"
          class="hover:text-rose-500 cursor-pointer"
          aria-label="Remover aluno"
        >
          <X class="w-3 h-3" />
        </button>
      </span>
    </div>

    <!-- Search & pick -->
    <div class="relative">
      <Search class="w-3.5 h-3.5 text-text-subtle absolute left-2.5 top-1/2 -translate-y-1/2" />
      <input
        v-model="searchQuery"
        type="text"
        placeholder="Filtrar alunos específicos (deixe vazio para todos do nível)..."
        class="w-full pl-8 pr-3 py-1.5 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
      />
    </div>

    <div v-if="isLoading" class="text-[0.7rem] text-text-muted">Carregando alunos...</div>
    <div v-else-if="filteredStudents.length > 0" class="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto custom-scrollbar">
      <button
        v-for="st in filteredStudents"
        :key="st.username"
        type="button"
        @click="toggleStudent(st.username)"
        class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[0.7rem] font-semibold border transition-colors cursor-pointer"
        :class="
          selectedSet.has(st.username)
            ? 'bg-primary text-white border-primary'
            : 'bg-surface border-border text-text-muted hover:border-primary/50 hover:text-text'
        "
      >
        <Users class="w-3 h-3 opacity-75" />
        <span>{{ st.name }}</span>
        <span class="opacity-70 text-[0.65rem]">({{ st.level }})</span>
      </button>
    </div>
  </div>
</template>
