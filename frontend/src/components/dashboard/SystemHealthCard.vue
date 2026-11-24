<script setup lang="ts">
import { ref, onMounted, computed } from 'vue';
import {
  Activity,
  Database,
  Server,
  Cpu,
  HardDrive,
  MessageCircle,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Sparkles,
} from 'lucide-vue-next';
import { apiGet, apiPost } from '@/api/client';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { isProgramadorOnly } from '@/utils';

const toast = useToast();
const { user } = useAuth();
const canViewSystemHealth = computed(() => isProgramadorOnly(user.value));
const loading = ref(false);
const testingColab = ref(false);
const health = ref<any>(null);

async function fetchHealth(forceColab = false) {
  if (!canViewSystemHealth.value) return;
  loading.value = true;
  try {
    health.value = await apiGet<any>(
      `/dashboard/system/health${forceColab ? '?force_colab=true' : ''}`
    );
  } catch {
    // silencioso
  } finally {
    loading.value = false;
  }
}

async function handleTestColab() {
  if (!canViewSystemHealth.value) return;
  testingColab.value = true;
  try {
    const res = await apiPost<any>('/dashboard/system/colab-test', {});
    if (health.value) {
      health.value = { ...health.value, colab: res };
    }
    if (res?.authenticated) {
      toast.success(`Colab Pro OK (${res.email || 'authenticated'})`);
    } else {
      toast.error(res?.error || 'Colab CLI is not authenticated.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Failed to test Colab connection.');
  } finally {
    testingColab.value = false;
  }
}

function formatBytes(bytes?: number) {
  if (!bytes || bytes <= 0) return '0 B';
  const mb = bytes / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(2)} MB`;
  return `${(bytes / 1024).toFixed(0)} KB`;
}

function formatRelativeIso(iso?: string) {
  if (!iso) return 'Never';
  try {
    const d = new Date(iso);
    return d.toLocaleString();
  } catch {
    return iso;
  }
}

const wahaConnected = computed(() => {
  const st = String(health.value?.waha?.status || '').toUpperCase();
  return st === 'WORKING' || st === 'CONNECTED';
});

const backupHealthy = computed(() => {
  const st = String(health.value?.backup?.status || '');
  return st === 'ok' || st === 'local_ok_drive_pending';
});

onMounted(() => {
  if (canViewSystemHealth.value) {
    fetchHealth(false);
  }
});
</script>

<template>
  <section v-if="canViewSystemHealth" class="bg-surface border border-border rounded-3xl p-5 md:p-6 shadow-xs space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-2.5">
        <div class="w-9 h-9 rounded-xl bg-primary/10 text-primary flex items-center justify-center">
          <Activity class="w-5 h-5" />
        </div>
        <div>
          <h2 class="text-sm font-bold text-text">System & Infrastructure Health</h2>
          <p class="text-[0.7rem] text-text-muted">
            Live status of VPS services, Google Colab Pro, WhatsApp WAHA, Google Drive backups & AI usage
          </p>
        </div>
      </div>

      <div class="flex items-center gap-2">
        <button
          type="button"
          @click="handleTestColab"
          :disabled="testingColab"
          class="px-3 py-1.5 rounded-xl bg-primary/10 hover:bg-primary/20 text-primary border border-primary/25 text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer disabled:opacity-50"
        >
          <Sparkles class="w-3.5 h-3.5" :class="testingColab ? 'animate-spin' : ''" />
          <span>{{ testingColab ? 'Testing Colab...' : 'Test Colab Pro' }}</span>
        </button>

        <button
          type="button"
          @click="fetchHealth(false)"
          :disabled="loading"
          class="px-3 py-1.5 rounded-xl bg-bg hover:bg-surface-hover text-text border border-border text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer disabled:opacity-50"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="loading ? 'animate-spin' : ''" />
          <span>Refresh</span>
        </button>
      </div>
    </div>

    <div v-if="!health && loading" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
      <div v-for="i in 6" :key="i" class="h-24 rounded-2xl bg-bg/70 animate-pulse border border-border/60" />
    </div>

    <div v-else-if="health" class="space-y-4">
      <!-- 6 Live Infrastructure Tiles -->
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        <!-- PostgreSQL + pgvector -->
        <div class="p-3.5 rounded-2xl bg-bg/60 border border-border flex items-start justify-between gap-2">
          <div class="space-y-1 min-w-0">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <Database class="w-3.5 h-3.5 text-primary shrink-0" />
              <span>PostgreSQL 18 + pgvector</span>
            </div>
            <div class="text-[0.7rem] text-text-muted">
              Ping: <strong class="text-text">{{ health.database?.latency_ms ?? '—' }} ms</strong>
            </div>
            <div class="text-[0.68rem] text-text-muted">
              CEFR vectors: {{ health.database?.pgvector_with_embedding ?? 0 }}/{{ health.database?.pgvector_chunks ?? 0 }}
            </div>
          </div>
          <CheckCircle2 v-if="health.database?.status === 'ok'" class="w-4.5 h-4.5 text-success shrink-0" />
          <XCircle v-else class="w-4.5 h-4.5 text-danger shrink-0" />
        </div>

        <!-- Redis & Celery -->
        <div class="p-3.5 rounded-2xl bg-bg/60 border border-border flex items-start justify-between gap-2">
          <div class="space-y-1 min-w-0">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <Server class="w-3.5 h-3.5 text-primary shrink-0" />
              <span>Celery Worker & Redis</span>
            </div>
            <div class="text-[0.7rem] text-text-muted">
              Workers: <strong class="text-text">{{ health.celery?.workers?.length ?? 0 }} online</strong>
              · Redis {{ health.redis?.latency_ms ?? '—' }} ms
            </div>
            <div class="text-[0.68rem] text-text-muted truncate">
              Status: {{ health.celery?.status || 'unknown' }}
            </div>
          </div>
          <CheckCircle2
            v-if="health.celery?.status === 'healthy' && health.redis?.status === 'ok'"
            class="w-4.5 h-4.5 text-success shrink-0"
          />
          <AlertTriangle v-else class="w-4.5 h-4.5 text-amber-500 shrink-0" />
        </div>

        <!-- Google Colab Pro -->
        <div class="p-3.5 rounded-2xl bg-bg/60 border border-border flex items-start justify-between gap-2">
          <div class="space-y-1 min-w-0">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <Cpu class="w-3.5 h-3.5 text-primary shrink-0" />
              <span>Google Colab Pro CLI</span>
            </div>
            <div class="text-[0.7rem] text-text-muted truncate">
              <strong class="text-text">{{ health.colab?.email || (health.colab?.enabled ? 'Enabled' : 'Disabled') }}</strong>
            </div>
            <div class="text-[0.68rem] text-text-muted">
              Mode: {{ health.colab?.auth_mode || 'adc' }} · VM lock: {{ health.colab?.lock_active ? 'BUSY' : 'Idle' }}
            </div>
          </div>
          <CheckCircle2
            v-if="health.colab?.available && health.colab?.authenticated"
            class="w-4.5 h-4.5 text-success shrink-0"
          />
          <AlertTriangle v-else-if="health.colab?.enabled" class="w-4.5 h-4.5 text-amber-500 shrink-0" />
          <XCircle v-else class="w-4.5 h-4.5 text-text-muted shrink-0" />
        </div>

        <!-- WAHA WhatsApp -->
        <div class="p-3.5 rounded-2xl bg-bg/60 border border-border flex items-start justify-between gap-2">
          <div class="space-y-1 min-w-0">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <MessageCircle class="w-3.5 h-3.5 text-primary shrink-0" />
              <span>WhatsApp (WAHA)</span>
            </div>
            <div class="text-[0.7rem] text-text-muted">
              Session: <strong class="text-text">{{ health.waha?.status || 'STOPPED' }}</strong>
            </div>
            <div class="text-[0.68rem] text-text-muted">
              {{ wahaConnected ? 'Ready for 2FA & reminders' : 'Sleeping / reconnect in WhatsApp tab' }}
            </div>
          </div>
          <CheckCircle2 v-if="wahaConnected" class="w-4.5 h-4.5 text-success shrink-0" />
          <AlertTriangle v-else class="w-4.5 h-4.5 text-amber-500 shrink-0" />
        </div>

        <!-- Offsite Daily Backup (Google Drive) -->
        <div class="p-3.5 rounded-2xl bg-bg/60 border border-border flex items-start justify-between gap-2 sm:col-span-2">
          <div class="space-y-1 min-w-0">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <HardDrive class="w-3.5 h-3.5 text-primary shrink-0" />
              <span>Daily Offsite Backup (PostgreSQL + Media → Google Drive)</span>
            </div>
            <div class="text-[0.7rem] text-text-muted">
              Last run: <strong class="text-text">{{ formatRelativeIso(health.backup?.completed_at) }}</strong>
              <span v-if="health.backup?.db_size_bytes">
                · DB {{ formatBytes(health.backup.db_size_bytes) }} + Media {{ formatBytes(health.backup.media_size_bytes) }}
              </span>
            </div>
            <div class="text-[0.68rem] text-text-muted truncate" :title="health.backup?.message">
              {{ health.backup?.message || 'Daily cron at 03:00 BRT' }}
            </div>
          </div>
          <CheckCircle2 v-if="health.backup?.drive_uploaded" class="w-4.5 h-4.5 text-success shrink-0" />
          <AlertTriangle v-else-if="backupHealthy" class="w-4.5 h-4.5 text-amber-500 shrink-0" />
          <XCircle v-else class="w-4.5 h-4.5 text-text-muted shrink-0" />
        </div>
      </div>

      <!-- AI Observability Summary -->
      <div
        v-if="health.ai_metrics"
        class="p-3.5 rounded-2xl bg-bg/40 border border-border/80 flex flex-wrap items-center justify-between gap-3 text-xs"
      >
        <div class="flex flex-wrap items-center gap-4">
          <span class="font-bold text-text">AI & Colab Telemetry (48h):</span>
          <span class="text-text-muted">
            Calls: <strong class="text-text">{{ health.ai_metrics.total_calls }}</strong>
          </span>
          <span class="text-text-muted">
            Errors: <strong :class="health.ai_metrics.total_errors > 0 ? 'text-danger' : 'text-success'">{{ health.ai_metrics.total_errors }}</strong>
          </span>
          <span class="text-text-muted">
            Tokens: <strong class="text-text">{{ (health.ai_metrics.total_tokens || 0).toLocaleString() }}</strong>
          </span>
          <span class="text-text-muted">
            Avg latency: <strong class="text-text">{{ health.ai_metrics.avg_latency_ms }} ms</strong>
          </span>
        </div>
        <span class="text-[0.65rem] text-text-muted">
          Exported to Prometheus at <code>/metrics/prometheus</code>
        </span>
      </div>
    </div>
  </section>
</template>
