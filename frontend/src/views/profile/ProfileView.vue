<script setup lang="ts">
import OtpCodeInput from '@/components/auth/OtpCodeInput.vue';
import {
  get2faStatus,
  send2faSetupCode,
  confirm2faSetupCode,
  disable2fa,
} from '@/api/auth';
import { ref, computed, onMounted, onUnmounted, watch } from 'vue';
import { useRouter, useRoute, onBeforeRouteLeave } from 'vue-router';
import {
  ArrowLeft,
  User as UserIcon,
  Trophy,
  MessageSquareHeart,
  Lock,
  Camera,
  TrendingUp,
  Medal,
  Sparkles,
  Flame,
  Award,
  Target,
  CheckCircle2,
  Clock,
  RefreshCw,
  Star,
  Trash2,
  LogOut,
  AlertTriangle,
  ChevronRight,
  Bell,
  Mail,
  SlidersHorizontal,
  X,
  Check,
} from 'lucide-vue-next';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { apiGet, apiPut, apiPost, apiDelete, apiUpload } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { peekActivityCache, setActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';
import { LEVEL_OPTIONS, normalizeLevel } from '@/constants/levels';
import { DEFAULT_AVATAR_URL } from '@/constants/user';
import Button from '@/components/ui/Button.vue';
import Input from '@/components/ui/Input.vue';
import Select from '@/components/ui/Select.vue';

type Tab = 'personal' | 'achievements' | 'feedbacks' | 'security';
const VALID_PROFILE_TABS: Tab[] = ['personal', 'achievements', 'feedbacks', 'security'];
const PROFILE_TAB_STORAGE_KEY = 'tati_last_profile_tab';

const TABS: { id: Tab; label: string; icon: any }[] = [
  { id: 'personal', label: 'Personal Info', icon: UserIcon },
  { id: 'achievements', label: 'Achievements', icon: Trophy },
  { id: 'feedbacks', label: "Tatiana's Replies", icon: MessageSquareHeart },
  { id: 'security', label: 'Security', icon: Lock },
];

const router = useRouter();
const route = useRoute();
const toast = useToast();
const { user, logout, updateUserData } = useAuth();

const visibleTabs = computed(() => TABS);

function resolveInitialProfileTab(): Tab {
  const qTab = String(route.query.tab || '').trim();
  if (VALID_PROFILE_TABS.includes(qTab as Tab)) {
    return qTab as Tab;
  }
  if (typeof window !== 'undefined') {
    const saved = String(localStorage.getItem(PROFILE_TAB_STORAGE_KEY) || '').trim();
    if (VALID_PROFILE_TABS.includes(saved as Tab)) {
      return saved as Tab;
    }
  }
  return 'personal';
}

const tab = ref<Tab>(resolveInitialProfileTab());

function selectProfileTab(nextTab: Tab) {
  if (!VALID_PROFILE_TABS.includes(nextTab)) nextTab = 'personal';
  tab.value = nextTab;
  if (typeof window !== 'undefined') {
    localStorage.setItem(PROFILE_TAB_STORAGE_KEY, nextTab);
  }
  if (route.query.tab !== nextTab) {
    router.replace({ query: { ...route.query, tab: nextTab } });
  }
}

function syncTabFromQuery() {
  const qTab = String(route.query.tab || '').trim();
  if (VALID_PROFILE_TABS.includes(qTab as Tab)) {
    tab.value = qTab as Tab;
    if (typeof window !== 'undefined') {
      localStorage.setItem(PROFILE_TAB_STORAGE_KEY, qTab);
    }
  } else if (qTab === 'plans' || !qTab) {
    const fallback = resolveInitialProfileTab();
    tab.value = fallback;
    if (route.query.tab !== fallback) {
      router.replace({ query: { ...route.query, tab: fallback } });
    }
  }
}

// Verifica os parâmetros da URL para definir a aba ativa
onMounted(() => {
  syncTabFromQuery();
});

watch(
  () => route.query.tab,
  () => {
    syncTabFromQuery();
  }
);

const EMAIL_NOTIFICATION_OPTIONS = [
  {
    key: 'streaks',
    label: 'Daily Study Streaks & Comeback Alerts',
    description: 'Daily streak reminders, broken streak comeback alerts, and study habit nudges.',
  },
  {
    key: 'weekly_reports',
    label: 'Weekly Progress Reports',
    description: 'Weekly summary emails with study minutes, completed exercises, and evolution PDF.',
  },
  {
    key: 'inactivity_nudges',
    label: 'Study Check-ins & Inactivity Reminders',
    description: 'Friendly reminders when you spend a few days without practicing.',
  },
  {
    key: 'new_activities',
    label: 'New Activities & Quizzes',
    description: 'Alerts whenever Teacher Tatiana publishes new lessons or quizzes for your level.',
  },
  {
    key: 'achievements',
    label: 'Trophies & Milestones',
    description: 'Emails celebrating unlocked trophies and 7, 14, or 30-day study milestones.',
  },
  {
    key: 'feedback_replies',
    label: "Teacher Tatiana's Feedback Replies",
    description: 'Email alert whenever Teacher Tatiana replies to feedback you submitted.',
  },
  {
    key: 'learning_trails',
    label: 'Learning Trail Updates',
    description: 'Updates when new phases or steps are unlocked on your Learning Trail.',
  },
] as const;

type EmailCategoryKey = (typeof EMAIL_NOTIFICATION_OPTIONS)[number]['key'];

function normalizeEmailCategories(
  raw: any,
  defaultEnabled = false
): Record<EmailCategoryKey, boolean> {
  const result = {} as Record<EmailCategoryKey, boolean>;
  for (const opt of EMAIL_NOTIFICATION_OPTIONS) {
    if (raw && typeof raw === 'object' && typeof raw[opt.key] === 'boolean') {
      result[opt.key] = raw[opt.key];
    } else {
      result[opt.key] = Boolean(defaultEnabled);
    }
  }
  return result;
}

// Form Data for Personal Tab
const formData = ref({
  name: user.value?.name || '',
  nickname: (user.value as any)?.nickname || '',
  email: user.value?.email || '',
  occupation: (user.value as any)?.occupation || '',
  level: normalizeLevel(user.value?.level),
  focus: (user.value as any)?.focus || 'General Conversation',
  responsible_email: (user.value as any)?.profile?.responsible_email || '',
  whatsapp_number: (user.value as any)?.profile?.whatsapp_number || (user.value as any)?.phone || '',
  allow_whatsapp_notifications: (user.value as any)?.profile?.allow_whatsapp_notifications ?? false,
  allow_email_notifications: (user.value as any)?.profile?.allow_email_notifications ?? false,
  email_notification_categories: normalizeEmailCategories(
    (user.value as any)?.profile?.email_notification_categories,
    (user.value as any)?.profile?.allow_email_notifications ?? false
  ),
});

const isEmailPrefsModalOpen = ref(false);
const isSaving = ref(false);
const savedBaseline = ref('');
const skipUnsavedGuard = ref(false);

const enabledEmailTopicsCount = computed(() => {
  if (!formData.value.allow_email_notifications) return 0;
  return EMAIL_NOTIFICATION_OPTIONS.filter(
    (opt) => formData.value.email_notification_categories[opt.key]
  ).length;
});

const allEmailCategoriesSelected = computed(() =>
  EMAIL_NOTIFICATION_OPTIONS.every(
    (opt) => formData.value.email_notification_categories[opt.key]
  )
);

function setAllEmailCategories(enabled: boolean) {
  const next = {} as Record<EmailCategoryKey, boolean>;
  for (const opt of EMAIL_NOTIFICATION_OPTIONS) {
    next[opt.key] = enabled;
  }
  formData.value = {
    ...formData.value,
    allow_email_notifications: enabled,
    email_notification_categories: next,
  };
}

function toggleEmailCategory(key: EmailCategoryKey) {
  const next = {
    ...formData.value.email_notification_categories,
    [key]: !formData.value.email_notification_categories[key],
  };
  const anyEnabled = EMAIL_NOTIFICATION_OPTIONS.some((opt) => next[opt.key]);
  formData.value = {
    ...formData.value,
    allow_email_notifications: anyEnabled,
    email_notification_categories: next,
  };
}

function handleMasterEmailToggle(checked: boolean) {
  setAllEmailCategories(checked);
}

function buildFormSnapshot(data: typeof formData.value): string {
  const catsSnapshot: Record<string, boolean> = {};
  for (const opt of EMAIL_NOTIFICATION_OPTIONS) {
    catsSnapshot[opt.key] = Boolean(data.email_notification_categories?.[opt.key]);
  }
  return JSON.stringify({
    name: (data.name || '').trim(),
    nickname: (data.nickname || '').trim(),
    email: (data.email || '').trim().toLowerCase(),
    occupation: (data.occupation || '').trim(),
    level: normalizeLevel(data.level),
    focus: data.focus || 'General Conversation',
    responsible_email: (data.responsible_email || '').trim().toLowerCase(),
    whatsapp_number: (data.whatsapp_number || '').replace(/\D/g, ''),
    allow_whatsapp_notifications: Boolean(data.allow_whatsapp_notifications),
    allow_email_notifications: Boolean(data.allow_email_notifications),
    email_notification_categories: catsSnapshot,
  });
}

const hasUnsavedChanges = computed(() => {
  if (!savedBaseline.value) return false;
  return buildFormSnapshot(formData.value) !== savedBaseline.value;
});

// Password Data
const pwData = ref({
  new_pw: '',
  confirm_pw: '',
});

// Delete Account Modal
const isDeleteModalOpen = ref(false);
const deleteConfirmInput = ref('');
const isDeleting = ref(false);

// Two-Factor Authentication (2FA)
const twoFactor = ref({
  enabled: false,
  channel: 'email' as 'email' | 'whatsapp' | 'ask',
  email: user.value?.email || '',
  has_email: Boolean(user.value?.email),
  masked_email: user.value?.email || '',
  whatsapp_number: (user.value as any)?.profile?.whatsapp_number || (user.value as any)?.phone || '',
  has_whatsapp: Boolean((user.value as any)?.profile?.whatsapp_number || (user.value as any)?.phone),
  masked_whatsapp: '',
  whatsapp_verified: false,
});
const tfSetupChannel = ref<'email' | 'whatsapp'>('email');
const tfPreferredChannel = ref<'email' | 'whatsapp' | 'ask'>('ask');
const tfWhatsappInput = ref(
  (user.value as any)?.profile?.whatsapp_number || (user.value as any)?.phone || ''
);
const tfOtpId = ref('');
const tfOtpCode = ref('');
const tfMaskedDest = ref('');
const tfCooldown = ref(30);
const tfDisablePassword = ref('');
const tfLoading = ref(false);

const tfDisplayEmail = computed(
  () => twoFactor.value.email || formData.value.email || user.value?.email || ''
);
const tfDisplayWhatsapp = computed(
  () =>
    twoFactor.value.whatsapp_number ||
    formData.value.whatsapp_number ||
    (user.value as any)?.profile?.whatsapp_number ||
    (user.value as any)?.phone ||
    ''
);

async function load2faStatus() {
  try {
    const data = await get2faStatus();
    twoFactor.value = data;
    tfPreferredChannel.value = data.channel || 'ask';
    if (data.whatsapp_number) {
      tfWhatsappInput.value = data.whatsapp_number;
      if (!formData.value.whatsapp_number) {
        formData.value.whatsapp_number = data.whatsapp_number;
      }
    } else if (formData.value.whatsapp_number && !tfWhatsappInput.value) {
      tfWhatsappInput.value = formData.value.whatsapp_number;
    }
  } catch { }
}

async function handleStart2faSetup() {
  tfLoading.value = true;
  try {
    const targetPhone = tfWhatsappInput.value.trim() || tfDisplayWhatsapp.value.trim();
    const res = await send2faSetupCode({
      channel: tfSetupChannel.value,
      preferred_channel: tfPreferredChannel.value,
      whatsapp_number: tfSetupChannel.value === 'whatsapp' ? targetPhone : undefined,
    });
    tfOtpId.value = res.otp_id;
    tfMaskedDest.value = res.masked_destination;
    tfCooldown.value = res.cooldown_seconds || 30;
    tfOtpCode.value = '';
    toast.success(`Verification code sent to ${res.masked_destination}`);
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Failed to send 2FA code.');
  } finally {
    tfLoading.value = false;
  }
}

async function handleConfirm2faSetup() {
  if (tfOtpCode.value.length !== 6) return;
  tfLoading.value = true;
  try {
    const updated = await confirm2faSetupCode(tfOtpId.value, tfOtpCode.value);
    twoFactor.value = updated;
    if (updated.whatsapp_number) {
      tfWhatsappInput.value = updated.whatsapp_number;
      formData.value.whatsapp_number = updated.whatsapp_number;
      updateUserData({
        phone: updated.whatsapp_number,
        profile: {
          ...(user.value?.profile || {}),
          whatsapp_number: updated.whatsapp_number,
        },
      } as any);
    }
    tfOtpId.value = '';
    tfOtpCode.value = '';
    toast.success('Two-factor authentication enabled successfully!');
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Invalid verification code.');
  } finally {
    tfLoading.value = false;
  }
}

async function handleDisable2fa() {
  if (!tfDisablePassword.value) return toast.error('Please enter your current password.');
  tfLoading.value = true;
  try {
    const updated = await disable2fa(tfDisablePassword.value);
    twoFactor.value = updated;
    tfDisablePassword.value = '';
    toast.success('Two-factor authentication disabled.');
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Incorrect password.');
  } finally {
    tfLoading.value = false;
  }
}

// Ranking & Score Data
const positionData = ref<{ position: number; score: number; total_students: number; is_staff?: boolean } | null>(null);
const streakData = ref<{ current_streak: number; longest_streak: number } | null>(null);
const achievements = ref<any[]>([]);

// Feedbacks Data
const myFeedbacks = ref<any[]>([]);
const loadingFeedbacks = ref(false);

const isStaff = computed(() => {
  return Boolean(
    positionData.value?.is_staff ||
    user.value?.role === 'admin' ||
    user.value?.role === 'programmer' ||
    user.value?.role === 'programador' ||
    user.value?.role === 'teacher' ||
    user.value?.role === 'professor'
  );
});

const userScore = computed(() => {
  if (positionData.value?.score && positionData.value.score > 0) {
    return positionData.value.score;
  }
  return (user.value as any)?.total_xp || (user.value as any)?.xp || 0;
});

const userRank = computed(() => {
  if (isStaff.value) return 'Staff';
  if (positionData.value?.position && positionData.value.position > 0) {
    return `#${positionData.value.position}`;
  }
  return '#-';
});

const currentStreak = computed(() => {
  return streakData.value?.current_streak ?? user.value?.streak ?? 0;
});

const avatarUrl = computed(() => {
  const raw = user.value?.avatar_url || (user.value as any)?.profile?.avatar_url;
  if (!raw || (raw.includes('/avatar/avatar_tati') && (user.value as any)?.role !== 'teacher')) {
    return DEFAULT_AVATAR_URL;
  }
  return raw;
});

const recentAchievements = computed(() => {
  return (achievements.value || [])
    .filter((a: any) => a.is_unlocked || a.unlocked)
    .slice(0, 5);
});

async function fetchStats() {
  const uname = String(user.value?.username || 'me').toLowerCase();
  const cachedPos = peekActivityCache<any>(`profile:pos:${uname}`);
  const cachedStk = peekActivityCache<any>(`profile:stk:${uname}`);
  const cachedAch = peekActivityCache<any[]>(`profile:ach:${uname}`);
  if (cachedPos) positionData.value = cachedPos;
  if (cachedStk) streakData.value = cachedStk;
  if (cachedAch) achievements.value = cachedAch;

  await Promise.all([
    apiGet<any>('/users/progress/ranking/position')
      .then((pos) => {
        positionData.value = pos;
        setActivityCache(`profile:pos:${uname}`, pos, TTL_1_DAY_MS);
      })
      .catch(() => {}),
    apiGet<any>(ENDPOINTS.STREAK)
      .then((stk) => {
        streakData.value = stk;
        setActivityCache(`profile:stk:${uname}`, stk, TTL_1_DAY_MS);
      })
      .catch(() => {}),
    apiGet<any[]>('/activities/achievements/my')
      .then((achs) => {
        const list = Array.isArray(achs) ? achs : [];
        achievements.value = list;
        setActivityCache(`profile:ach:${uname}`, list, TTL_1_DAY_MS);
      })
      .catch(() => {}),
  ]);
}

async function fetchNotificationPrefs() {
  try {
    const wasClean = !hasUnsavedChanges.value;
    const data = await apiGet<any>('/users/notification-preferences');
    if (data && wasClean && !hasUnsavedChanges.value) {
      if (data.whatsapp_number) {
        formData.value.whatsapp_number = data.whatsapp_number;
        if (!tfWhatsappInput.value) {
          tfWhatsappInput.value = data.whatsapp_number;
        }
      }
      if (typeof data.allow_whatsapp_notifications === 'boolean') {
        formData.value.allow_whatsapp_notifications = data.allow_whatsapp_notifications;
      }
      const allowEmail =
        typeof data.allow_email_notifications === 'boolean'
          ? data.allow_email_notifications
          : typeof data.email_enabled === 'boolean'
            ? data.email_enabled
            : formData.value.allow_email_notifications;
      formData.value.allow_email_notifications = allowEmail;
      if (data.email_notification_categories) {
        formData.value.email_notification_categories = normalizeEmailCategories(
          data.email_notification_categories,
          allowEmail
        );
      }
      savedBaseline.value = buildFormSnapshot(formData.value);
    }
  } catch (_) { }
}

async function fetchFeedbacks() {
  loadingFeedbacks.value = true;
  try {
    const res = await apiGet<any[]>('/activities/my-feedbacks');
    myFeedbacks.value = Array.isArray(res) ? res : [];
  } catch (_) {
    myFeedbacks.value = [];
  } finally {
    loadingFeedbacks.value = false;
  }
}

watch(tab, (newTab) => {
  if (newTab === 'feedbacks' && myFeedbacks.value.length === 0) {
    fetchFeedbacks();
  }
});

async function fetchUserProfile() {
  try {
    const fresh = await apiGet<any>(ENDPOINTS.PROFILE);
    if (fresh) {
      updateUserData(fresh);
    }
  } catch (_) { }
}

function handleBeforeUnload(e: BeforeUnloadEvent) {
  if (hasUnsavedChanges.value && !skipUnsavedGuard.value) {
    e.preventDefault();
    e.returnValue = '';
  }
}

onBeforeRouteLeave(() => {
  if (hasUnsavedChanges.value && !skipUnsavedGuard.value) {
    const confirmed = window.confirm(
      'You have unsaved changes in your profile. Do you really want to leave without saving?'
    );
    if (!confirmed) return false;
  }
  return true;
});

onMounted(() => {
  fetchUserProfile();
  load2faStatus();
  fetchStats();
  fetchNotificationPrefs();
  if (tab.value === 'feedbacks') {
    fetchFeedbacks();
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('beforeunload', handleBeforeUnload);
  }
});

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('beforeunload', handleBeforeUnload);
  }
});

// Sincroniza os dados do usuário no formulário apenas quando não há edições pendentes
watch(
  user,
  (u) => {
    if (u) {
      const savedPhone = (u?.profile as any)?.whatsapp_number || (u as any)?.phone || '';
      if (savedPhone && !tfWhatsappInput.value) {
        tfWhatsappInput.value = savedPhone;
      }
      if (u.email !== undefined && u.email !== twoFactor.value.email) {
        twoFactor.value.email = u.email || '';
        twoFactor.value.has_email = Boolean(u.email);
        twoFactor.value.masked_email = u.email || '';
      }
      if (!hasUnsavedChanges.value) {
        formData.value = {
          ...formData.value,
          name: u.name || formData.value.name,
          nickname: (u as any).nickname || formData.value.nickname,
          email: u.email || formData.value.email,
          occupation: (u as any).occupation || formData.value.occupation,
          level: normalizeLevel(u.level || formData.value.level),
          focus: (u as any).focus || formData.value.focus,
          responsible_email: (u?.profile as any)?.responsible_email || formData.value.responsible_email,
          whatsapp_number: savedPhone || formData.value.whatsapp_number,
          allow_whatsapp_notifications:
            (u?.profile as any)?.allow_whatsapp_notifications ??
            formData.value.allow_whatsapp_notifications ??
            false,
          allow_email_notifications:
            (u?.profile as any)?.allow_email_notifications ??
            formData.value.allow_email_notifications ??
            false,
          email_notification_categories: normalizeEmailCategories(
            (u?.profile as any)?.email_notification_categories ??
              formData.value.email_notification_categories,
            (u?.profile as any)?.allow_email_notifications ?? false
          ),
        };
        savedBaseline.value = buildFormSnapshot(formData.value);
      }
    }
  },
  { immediate: true }
);

function handleFieldChange(field: keyof typeof formData.value, val: any) {
  formData.value = { ...formData.value, [field]: val };
}

async function handleManualSave() {
  if (isSaving.value) return;
  isSaving.value = true;
  try {
    const dataToSave = formData.value;
    const prevEmail = (user.value?.email || '').trim().toLowerCase();
    const nextEmail = (dataToSave.email || '').trim().toLowerCase();

    const payload: Record<string, any> = {
      name: dataToSave.name,
      nickname: dataToSave.nickname,
      email: nextEmail,
      occupation: dataToSave.occupation,
      level: dataToSave.level,
      focus: dataToSave.focus,
      responsible_email: dataToSave.responsible_email,
      allow_whatsapp_notifications: dataToSave.allow_whatsapp_notifications,
      allow_email_notifications: dataToSave.allow_email_notifications,
      email_notification_categories: dataToSave.email_notification_categories,
    };

    if (dataToSave.whatsapp_number !== undefined) {
      const clean = (dataToSave.whatsapp_number || '').replace(/\D/g, '');
      const formatted =
        (clean.length === 10 || clean.length === 11) && !clean.startsWith('55')
          ? `55${clean}`
          : clean;
      payload.whatsapp_number = formatted || '';
    }

    const res = await apiPut<any>('/profile/', payload, { timeoutMs: 45000 });
    if (res) {
      updateUserData({
        ...res,
        level: dataToSave.level,
        profile: {
          ...(user.value?.profile || {}),
          ...(res.profile || {}),
          whatsapp_number: payload.whatsapp_number,
          allow_whatsapp_notifications: dataToSave.allow_whatsapp_notifications,
          allow_email_notifications: dataToSave.allow_email_notifications,
          email_notification_categories: dataToSave.email_notification_categories,
        },
      });

      // Sincroniza imediatamente os dados de 2FA quando o e-mail muda sem bloquear o salvamento
      if (nextEmail !== prevEmail || res.email !== twoFactor.value.email) {
        twoFactor.value.email = res.email || nextEmail;
        twoFactor.value.has_email = Boolean(res.email || nextEmail);
        load2faStatus().catch(() => {});
      }

      savedBaseline.value = buildFormSnapshot(formData.value);
      toast.success('Profile saved successfully!');
    }
  } catch (err: any) {
    console.error('Failed to save profile:', err);
    toast.error(err?.data?.detail || err?.message || 'Failed to save profile.');
  } finally {
    isSaving.value = false;
  }
}

async function handlePhotoUpload(e: Event) {
  const target = e.target as HTMLInputElement;
  const file = target.files?.[0];
  if (!file) return;

  if (file.size > 5 * 1024 * 1024) {
    return toast.error('File too large (max 5MB)');
  }

  const uploadFormData = new FormData();
  uploadFormData.append('file', file);

  try {
    const result = await apiUpload<{ ok: boolean; avatar_url: string }>('/profile/avatar', uploadFormData);
    if (result && result.avatar_url) {
      updateUserData({ avatar_url: result.avatar_url });
      toast.success('Photo updated! ✔');
    } else {
      toast.error('Error uploading photo');
    }
  } catch (err: any) {
    console.error('Upload error:', err);
    toast.error(err?.message || 'Connection error');
  }
}

async function handleChangePassword() {
  if (!pwData.value.new_pw || pwData.value.new_pw.length < 6) {
    return toast.error('Password must be at least 6 characters.');
  }
  if (pwData.value.new_pw !== pwData.value.confirm_pw) {
    return toast.error('Passwords do not match.');
  }
  try {
    await apiPost<{ detail?: string }>('/auth/password-reset-profile', {
      new_password: pwData.value.new_pw,
    });
    toast.success('Password updated successfully!');
    pwData.value = { new_pw: '', confirm_pw: '' };
  } catch (err: any) {
    toast.error(err?.message || 'Error saving password.');
  }
}

function handleSignOut() {
  skipUnsavedGuard.value = true;
  logout();
  router.replace('/login');
}

async function handleDeleteAccount() {
  isDeleting.value = true;
  try {
    await apiDelete('/profile/');
    skipUnsavedGuard.value = true;
    toast.success('Your account has been deleted.');
    isDeleteModalOpen.value = false;
    handleSignOut();
  } catch (e) {
    toast.error('Could not delete account. Please try again.');
  } finally {
    isDeleting.value = false;
  }
}
</script>

<template>
  <div class="min-h-screen bg-bg text-text">
    <div class="max-w-4xl mx-auto px-4 py-8 md:py-12 space-y-6 tati-page-enter">
      <!-- Top header with back button -->
      <div class="flex items-center gap-3">
        <button type="button" @click="router.push('/chat')"
          class="w-10 h-10 rounded-xl bg-surface hover:bg-surface-hover border border-border flex items-center justify-center text-text-muted hover:text-text transition-colors shrink-0 cursor-pointer"
          aria-label="Back to chat">
          <ArrowLeft class="w-4 h-4" />
        </button>
        <div>
          <h1 class="text-xl md:text-2xl font-display font-bold text-text">My Profile</h1>
          <p class="text-xs text-text-muted">
            <span v-if="tab === 'personal'">Personal Information</span>
            <span v-else-if="tab === 'achievements'">Competition Score & Achievements</span>
            <span v-else-if="tab === 'feedbacks'">Teacher Tatiana's Replies</span>
            <span v-else-if="tab === 'security'">Security & Account Management</span>
          </p>
        </div>
      </div>

      <!-- Profile Hero Card -->
      <div
        class="bg-surface border border-border rounded-3xl p-6 flex flex-col md:flex-row items-center gap-6 shadow-sm hover:border-primary/35 transition-all">
        <div class="relative group shrink-0">
          <div
            class="w-20 h-20 rounded-full bg-gradient-to-tr from-primary to-accent p-0.5 overflow-hidden flex items-center justify-center shadow-md">
            <img :src="avatarUrl" alt="Profile avatar" class="w-full h-full rounded-full object-cover"
              referrerpolicy="no-referrer" />
          </div>
          <label
            class="absolute bottom-0 right-0 w-7 h-7 bg-primary text-white rounded-full flex items-center justify-center cursor-pointer shadow-md hover:bg-primary-hover transition-colors border-2 border-surface">
            <Camera class="w-3.5 h-3.5" />
            <input type="file" class="hidden" accept="image/*" @change="handlePhotoUpload" />
          </label>
        </div>

        <div class="flex-1 text-center md:text-left min-w-0 space-y-1">
          <div class="flex flex-wrap items-center justify-center md:justify-start gap-2">
            <h2 class="text-xl font-bold text-text truncate">
              {{ user?.name || (user as any)?.nickname || user?.username || 'Student' }}
            </h2>
            <span
              class="px-2.5 py-0.5 rounded-full bg-primary/10 text-primary text-[0.7rem] font-bold tracking-wider uppercase border border-primary/20">
              {{ formData.level || 'A1' }} · INTERMEDIATE
            </span>
          </div>
          <p class="text-xs text-text-muted truncate">
            {{ (user as any)?.occupation ? `${(user as any).occupation} · ` : '' }}{{ user?.email }}
          </p>
        </div>

        <!-- Competition Stats Badges or Staff Badge -->
        <div v-if="isStaff"
          class="flex items-center gap-2.5 px-4 py-3 bg-primary/10 border border-primary/20 rounded-2xl shrink-0">
          <Sparkles class="w-4 h-4 text-primary" />
          <div class="flex flex-col">
            <span class="text-xs font-black uppercase tracking-wider text-primary">
              {{ user?.role ? user.role.toUpperCase() : 'STAFF' }}
            </span>
            <span class="text-[0.65rem] text-text-muted">Educational Team</span>
          </div>
        </div>

        <div v-else class="flex items-center gap-3 shrink-0">
          <div
            class="flex flex-col items-center px-4 py-2.5 bg-primary/5 border-l-4 border-primary rounded-xl border border-primary/10">
            <div
              class="flex items-center gap-1.5 text-primary text-[0.65rem] font-bold uppercase tracking-wider mb-0.5">
              <TrendingUp class="w-3 h-3" />
              <span>Score</span>
            </div>
            <span class="text-xl font-black text-text leading-tight tabular-nums">
              {{ userScore.toLocaleString('pt-BR') }}
            </span>
            <span class="text-[0.6rem] text-text-muted">competition pts</span>
          </div>

          <div
            class="flex flex-col items-center px-4 py-2.5 bg-orange-500/5 border-l-4 border-orange-500 rounded-xl border border-orange-500/10">
            <div
              class="flex items-center gap-1.5 text-orange-500 text-[0.65rem] font-bold uppercase tracking-wider mb-0.5">
              <Medal class="w-3 h-3" />
              <span>Rank</span>
            </div>
            <span class="text-xl font-black text-text leading-tight tabular-nums">
              {{ userRank }}
            </span>
            <span class="text-[0.6rem] text-text-muted">global position</span>
          </div>
        </div>
      </div>

      <!-- Navigation Tabs -->
      <div class="flex gap-2 p-1.5 bg-surface border border-border rounded-2xl overflow-x-auto scrollbar-none">
        <button v-for="t in visibleTabs" :key="t.id" type="button" @click="selectProfileTab(t.id)"
          class="flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-bold whitespace-nowrap transition-all cursor-pointer border"
          :class="tab === t.id
              ? 'bg-primary text-white border-primary shadow-glow'
              : 'bg-bg-secondary/50 text-text-muted border-border/60 hover:text-text hover:bg-surface-hover'
            ">
          <component :is="t.icon" class="w-4 h-4" />
          <span>{{ t.label }}</span>
        </button>
      </div>

      <!-- TAB 1: PERSONAL INFO -->
      <div v-if="tab === 'personal'" class="space-y-6">
        <!-- Personal Information Section -->
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-6">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-primary font-bold text-base">
              <UserIcon class="w-4 h-4" />
              <h2>Personal Information</h2>
            </div>
            <span
              v-if="hasUnsavedChanges"
              class="text-[0.65rem] font-bold px-2.5 py-0.5 rounded-full bg-amber-500/15 text-amber-600 dark:text-amber-400"
            >
              Unsaved changes
            </span>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Full Name</label>
              <Input :model-value="formData.name" @update:model-value="(val) => handleFieldChange('name', val)" />
            </div>
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Nickname</label>
              <Input :model-value="formData.nickname" @update:model-value="(val) => handleFieldChange('nickname', val)" />
            </div>
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Email</label>
              <Input :model-value="formData.email" @update:model-value="(val) => handleFieldChange('email', val)" />
            </div>
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Occupation</label>
              <Input :model-value="formData.occupation"
                @update:model-value="(val) => handleFieldChange('occupation', val)" />
            </div>
          </div>
        </section>

        <!-- Study Preferences Section -->
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-6">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-primary font-bold text-base">
              <Target class="w-4 h-4" />
              <h2>Study Preferences</h2>
            </div>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">English Level</label>
              <Select :model-value="formData.level"
                @update:model-value="(val) => handleFieldChange('level', normalizeLevel(val))"
                :options="LEVEL_OPTIONS" />
            </div>

            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Learning Focus</label>
              <Select :model-value="formData.focus" @update:model-value="(val) => handleFieldChange('focus', val)"
                :options="[
                  { value: 'General Conversation', label: 'General Conversation' },
                  { value: 'Business English', label: 'Business English' },
                  { value: 'Job Interviews', label: 'Job Interviews' },
                  { value: 'Travel English', label: 'Travel English' },
                  { value: 'Academic English', label: 'Academic English' },
                ]" />
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">
                Guardian / Supervisor Email (Weekly Reports)
              </label>
              <Input type="email" placeholder="guardian@example.com" :model-value="formData.responsible_email"
                @update:model-value="(val) => handleFieldChange('responsible_email', val)" />
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <div class="flex items-center justify-between">
                <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">
                  WhatsApp Number
                </label>
              </div>
              <Input type="tel" placeholder="5511999999999" :model-value="formData.whatsapp_number"
                @update:model-value="(val) => handleFieldChange('whatsapp_number', val)" />
            </div>

            <div
              class="md:col-span-2 flex items-start gap-3 bg-bg-secondary/40 p-4 rounded-2xl border border-border/50">
              <input type="checkbox" id="allow_whatsapp_notifications" v-model="formData.allow_whatsapp_notifications"
                class="mt-0.5 accent-primary w-4 h-4 rounded shrink-0 cursor-pointer" />
              <label for="allow_whatsapp_notifications" class="space-y-0.5 cursor-pointer">
                <div class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Bell class="w-3.5 h-3.5 text-primary" />
                  <span>Allow notifications via WhatsApp</span>
                </div>
                <div class="text-[0.7rem] text-text-muted leading-normal">
                  Receive study materials, quiz alerts and reminders directly on WhatsApp.
                </div>
              </label>
            </div>

            <div
              class="md:col-span-2 flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-bg-secondary/40 p-4 rounded-2xl border border-border/50">
              <div class="flex items-start gap-3">
                <input
                  type="checkbox"
                  id="allow_email_notifications"
                  :checked="formData.allow_email_notifications"
                  @change="handleMasterEmailToggle(($event.target as HTMLInputElement).checked)"
                  class="mt-0.5 accent-primary w-4 h-4 rounded shrink-0 cursor-pointer"
                />
                <label for="allow_email_notifications" class="space-y-0.5 cursor-pointer">
                  <div class="text-xs font-bold text-text flex items-center gap-1.5">
                    <Mail class="w-3.5 h-3.5 text-primary" />
                    <span>Receive system notifications by email</span>
                  </div>
                  <div class="text-[0.7rem] text-text-muted leading-normal">
                    <span v-if="!formData.allow_email_notifications">
                      System email notifications are disabled. Click "Choose Topics" to customize exceptions (security/2FA emails stay active).
                    </span>
                    <span v-else>
                      {{ enabledEmailTopicsCount }} of {{ EMAIL_NOTIFICATION_OPTIONS.length }} email notification types enabled (security &amp; 2FA emails always active).
                    </span>
                  </div>
                </label>
              </div>
              <button
                type="button"
                @click="isEmailPrefsModalOpen = true"
                class="px-3.5 py-2 rounded-xl border border-border bg-surface hover:border-primary/50 hover:text-primary text-xs font-bold text-text inline-flex items-center gap-1.5 shrink-0 cursor-pointer transition-colors"
              >
                <SlidersHorizontal class="w-3.5 h-3.5 text-primary" />
                <span>Choose Topics</span>
              </button>
            </div>
          </div>

          <div class="flex flex-col sm:flex-row items-center justify-between gap-3 pt-4 border-t border-border">
            <div
              v-if="hasUnsavedChanges"
              class="text-xs font-semibold text-amber-600 dark:text-amber-400 flex items-center gap-1.5"
            >
              <AlertTriangle class="w-4 h-4" />
              <span>You have unsaved changes. Click "Save Changes" to apply.</span>
            </div>
            <div
              v-else
              class="text-xs font-semibold text-emerald-500 flex items-center gap-1.5"
            >
              <CheckCircle2 class="w-4 h-4" />
              <span>Profile is up to date</span>
            </div>
            <Button
              class="px-6 font-bold"
              @click="handleManualSave"
              :loading="isSaving"
              :disabled="!hasUnsavedChanges || isSaving"
            >
              Save Changes
            </Button>
          </div>
        </section>
      </div>

      <!-- TAB 2: ACHIEVEMENTS -->
      <div v-if="tab === 'achievements'" class="space-y-6">
        <!-- 3 Metric Cards -->
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div class="bg-surface border border-border rounded-2xl p-5 flex items-center gap-4">
            <div class="w-12 h-12 rounded-xl bg-primary/10 flex items-center justify-center shrink-0">
              <TrendingUp class="w-5 h-5 text-primary" />
            </div>
            <div>
              <div class="text-2xl font-black text-text tabular-nums">
                {{ userScore.toLocaleString('pt-BR') }}
              </div>
              <div class="text-[0.7rem] text-text-muted uppercase tracking-wider font-semibold">
                Competition pts
              </div>
            </div>
          </div>

          <div class="bg-surface border border-border rounded-2xl p-5 flex items-center gap-4">
            <div class="w-12 h-12 rounded-xl bg-orange-500/10 flex items-center justify-center shrink-0">
              <Medal class="w-5 h-5 text-orange-500" />
            </div>
            <div>
              <div class="text-2xl font-black text-text tabular-nums">{{ userRank }}</div>
              <div class="text-[0.7rem] text-text-muted uppercase tracking-wider font-semibold">
                Global position
              </div>
            </div>
          </div>

          <div class="bg-surface border border-border rounded-2xl p-5 flex items-center gap-4">
            <div class="w-12 h-12 rounded-xl flex items-center justify-center shrink-0"
              :class="currentStreak > 0 ? 'bg-orange-500/10' : 'bg-muted/10'">
              <img :src="currentStreak > 0 ? '/images/streak-active.svg' : '/images/streak-inactive.svg'"
                referrerpolicy="no-referrer" alt="Streak"
                class="w-6 h-6 object-contain transition-transform hover:scale-110"
                :class="{ 'opacity-40 grayscale': currentStreak === 0 }" />
            </div>
            <div>
              <div class="text-2xl font-black text-text tabular-nums">{{ currentStreak }} days</div>
              <div class="text-[0.7rem] text-text-muted uppercase tracking-wider font-semibold">
                Current streak
              </div>
            </div>
          </div>
        </div>

        <!-- Recent Achievements List -->
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-4">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-primary font-bold text-base">
              <Trophy class="w-4 h-4" />
              <h2>Recent Achievements</h2>
            </div>
            <button type="button" @click="router.push('/achievements')"
              class="text-xs font-bold text-primary hover:underline flex items-center gap-1 cursor-pointer">
              <span>View all</span>
              <ChevronRight class="w-3.5 h-3.5" />
            </button>
          </div>

          <div class="space-y-3 pt-2">
            <template v-if="recentAchievements.length > 0">
              <div v-for="ach in recentAchievements" :key="ach.id"
                class="p-4 rounded-2xl bg-bg-secondary/40 border border-border flex items-center gap-4 hover:border-primary/30 transition-all">
                <div
                  class="w-11 h-11 rounded-xl bg-surface border border-border flex items-center justify-center text-xl shrink-0">
                  <Flame v-if="ach.category === 'streak'" class="w-5 h-5 text-orange-500" />
                  <Sparkles v-else-if="ach.category === 'messages'" class="w-5 h-5 text-yellow-500" />
                  <Target v-else-if="ach.category === 'activities'" class="w-5 h-5 text-primary" />
                  <Award v-else-if="ach.category === 'simulations'" class="w-5 h-5 text-purple-500" />
                  <Trophy v-else class="w-5 h-5 text-yellow-500" />
                </div>
                <div class="flex-1 min-w-0">
                  <p class="text-sm font-bold text-text truncate">{{ ach.name || ach.title }}</p>
                  <p class="text-xs text-text-muted truncate">{{ ach.description }}</p>
                </div>
                <div class="text-right shrink-0">
                  <span class="inline-block px-2.5 py-1 rounded-full bg-primary/10 text-primary text-xs font-bold">
                    +{{ ach.target || 10 }} pts
                  </span>
                </div>
              </div>
            </template>

            <div v-else class="text-center py-10 border border-dashed border-border rounded-2xl space-y-3">
              <Trophy class="w-8 h-8 mx-auto text-text-subtle" />
              <p class="text-xs text-text-muted">No unlocked achievements yet.</p>
              <Button variant="secondary" size="sm" @click="router.push('/achievements')">
                Explore Achievements
              </Button>
            </div>
          </div>
        </section>
      </div>

      <!-- TAB 3: RESPOSTAS DA TATIANA (FEEDBACKS) -->
      <div v-if="tab === 'feedbacks'" class="space-y-6">
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-6">
          <div class="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div class="flex items-center gap-3">
              <div class="w-10 h-10 rounded-2xl bg-primary/10 text-primary flex items-center justify-center shrink-0">
                <MessageSquareHeart class="w-5 h-5" />
              </div>
              <div>
                <h2 class="text-xl font-bold text-text">Teacher Tatiana's Replies</h2>
                <p class="text-xs text-text-muted">
                  Track the feedback you submitted and the teacher's pedagogical response.
                </p>
              </div>
            </div>

            <Button variant="secondary" size="sm" @click="fetchFeedbacks" class="gap-2 shrink-0 self-end sm:self-auto">
              <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': loadingFeedbacks }" />
              <span>Refresh</span>
            </Button>
          </div>

          <div v-if="loadingFeedbacks" class="h-48 flex items-center justify-center">
            <div class="w-8 h-8 border-3 border-primary/20 border-t-primary rounded-full animate-spin"></div>
          </div>

          <div v-else-if="myFeedbacks.length === 0"
            class="bg-bg border border-border rounded-2xl p-8 text-center space-y-3">
            <MessageSquareHeart class="w-9 h-9 mx-auto text-text-muted/40" />
            <h3 class="text-sm font-bold text-text">No feedback submitted yet</h3>
            <p class="text-xs text-text-muted max-w-sm mx-auto">
              When practicing activities or simulations, click the feedback icon to send comments and questions directly
              to
              Tatiana.
            </p>
          </div>

          <div v-else class="space-y-4">
            <div v-for="item in myFeedbacks" :key="item.id"
              class="bg-bg border rounded-2xl p-5 space-y-4 transition-all" :class="item.teacher_reply && item.teacher_reply.trim()
                  ? 'border-primary/40 ring-1 ring-primary/10 shadow-xs'
                  : 'border-border/80'
                ">
              <!-- Top: Badges & Status -->
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="px-2.5 py-1 rounded-xl text-xs font-semibold bg-surface border border-border text-text">
                    {{ item.area ? item.area.toUpperCase() : 'GENERAL' }}
                  </span>
                  <span v-if="item.activity_title"
                    class="px-2.5 py-1 rounded-xl text-xs bg-surface border border-border text-text-muted truncate max-w-[220px]">
                    {{ item.activity_title }}
                  </span>
                  <span
                    class="px-2 py-0.5 rounded-lg text-xs font-black bg-primary/10 text-primary border border-primary/20">
                    {{ item.cefr_level || 'A1' }}
                  </span>
                </div>

                <div class="flex items-center gap-3">
                  <div class="flex items-center gap-0.5">
                    <Star v-for="star in 5" :key="star" class="w-3.5 h-3.5" :class="star <= item.rating
                        ? 'fill-amber-400 text-amber-400'
                        : 'text-border fill-transparent'
                      " />
                  </div>
                  <span class="flex items-center gap-1 px-2.5 py-1 rounded-xl text-xs font-bold border" :class="item.teacher_reply && item.teacher_reply.trim()
                      ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                      : 'bg-amber-500/10 text-amber-400 border-amber-500/20'
                    ">
                    <CheckCircle2 v-if="item.teacher_reply && item.teacher_reply.trim()" class="w-3 h-3" />
                    <Clock v-else class="w-3 h-3" />
                    <span>{{ item.teacher_reply && item.teacher_reply.trim() ? 'Replied' : 'Pending' }}</span>
                  </span>
                </div>
              </div>

              <!-- Student Comment -->
              <div
                class="text-sm text-text leading-relaxed bg-surface/50 border border-border/60 rounded-xl p-3.5 italic">
                &ldquo;{{ item.comment }}&rdquo;
              </div>

              <!-- Teacher Reply -->
              <div v-if="item.teacher_reply && item.teacher_reply.trim()"
                class="bg-primary/5 border border-primary/25 rounded-2xl p-4 space-y-2">
                <div class="flex items-center gap-2.5">
                  <div
                    class="w-8 h-8 rounded-xl bg-gradient-to-tr from-primary to-accent text-white font-bold flex items-center justify-center text-xs shadow-xs">
                    T
                  </div>
                  <div>
                    <span class="text-xs font-bold text-primary block leading-tight">Teacher Tatiana</span>
                    <span class="text-[10px] text-text-muted">Teacher & Pedagogical Team</span>
                  </div>
                </div>
                <p class="text-xs md:text-sm text-text leading-relaxed whitespace-pre-wrap pl-10">
                  {{ item.teacher_reply }}
                </p>
              </div>
              <div v-else class="text-xs text-text-muted italic flex items-center gap-1.5 pt-1">
                <Clock class="w-3 h-3 text-amber-400" />
                <span>Teacher Tatiana will review your message soon!</span>
              </div>

              <!-- Date -->
              <div v-if="item.created_at" class="text-[11px] text-text-muted/60 text-right pt-1">
                Submitted on {{ new Date(item.created_at).toLocaleDateString('en-US', {
                  day: '2-digit',
                  month: 'short',
                  year: 'numeric',
                  hour: '2-digit',
                  minute: '2-digit',
                }) }}
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- TAB 4: SECURITY -->
      <div v-if="tab === 'security'" class="space-y-6">
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-6">
          <div class="flex items-center gap-2 text-primary font-bold text-base">
            <Lock class="w-4 h-4" />
            <h2>Security</h2>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">New Password</label>
              <Input type="password" auto-complete="new-password" v-model="pwData.new_pw" />
            </div>

            <div class="space-y-1.5">
              <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Confirm New
                Password</label>
              <Input type="password" auto-complete="new-password" v-model="pwData.confirm_pw" />
            </div>
          </div>

          <Button class="w-full font-bold" @click="handleChangePassword">
            Update password
          </Button>
        </section>

        <!-- Two-Factor Authentication (2FA) -->
        <section class="bg-surface border border-border rounded-3xl p-6 md:p-8 space-y-5">
          <div class="flex items-center justify-between gap-3">
            <div>
              <h2 class="font-bold text-base text-text">Two-Factor Authentication (2FA)</h2>
              <p class="text-xs text-text-muted mt-0.5">
                Require a 6-digit verification code via Email or WhatsApp in addition to your password when signing in.
              </p>
            </div>
            <span class="px-3 py-1 rounded-full text-xs font-bold shrink-0"
              :class="twoFactor.enabled ? 'bg-success/15 text-success' : 'bg-bg-secondary text-text-muted'">
              {{ twoFactor.enabled ? 'Enabled' : 'Disabled' }}
            </span>
          </div>

          <!-- Enable 2FA -->
          <div v-if="!twoFactor.enabled" class="space-y-4">
            <div v-if="!tfOtpId" class="space-y-3">
              <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div class="space-y-1">
                  <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Verify now via</label>
                  <select v-model="tfSetupChannel"
                    class="w-full p-2.5 rounded-xl border border-border bg-input text-sm text-text">
                    <option value="email">
                      Email {{ tfDisplayEmail ? `(${twoFactor.masked_email || tfDisplayEmail})` : '' }}
                    </option>
                    <option value="whatsapp">
                      WhatsApp {{ tfDisplayWhatsapp ? `(${twoFactor.masked_whatsapp || tfDisplayWhatsapp})` : '(add number)' }}
                    </option>
                  </select>
                </div>
                <div class="space-y-1">
                  <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">On sign-in, send via</label>
                  <select v-model="tfPreferredChannel"
                    class="w-full p-2.5 rounded-xl border border-border bg-input text-sm text-text">
                    <option value="ask">Ask every time (Email or WhatsApp)</option>
                    <option value="email">Always Email</option>
                    <option value="whatsapp">Always WhatsApp</option>
                  </select>
                </div>
              </div>

              <!-- Pre-filled destination preview / input -->
              <div v-if="tfSetupChannel === 'email'" class="space-y-1">
                <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">Account Email</label>
                <Input :model-value="tfDisplayEmail" disabled placeholder="No email on file" />
              </div>

              <div v-if="tfSetupChannel === 'whatsapp'" class="space-y-1">
                <label class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">WhatsApp Number (with area code)</label>
                <Input v-model="tfWhatsappInput" placeholder="e.g. 5511999998888" />
                <p class="text-[11px] text-text-muted">
                  {{ tfDisplayWhatsapp
                    ? 'Pre-filled from your profile. You can keep it or update it before verifying.'
                    : 'No WhatsApp number saved yet. Enter your number to verify and save it to your profile.' }}
                </p>
              </div>

              <Button :loading="tfLoading" @click="handleStart2faSetup" class="w-full font-bold">
                Send Verification Code & Enable 2FA
              </Button>
            </div>

            <div v-else class="space-y-4 p-4 rounded-2xl bg-bg-secondary/50 border border-border">
              <p class="text-xs text-text-muted text-center">
                Enter the 6-digit verification code sent to <strong>{{ tfMaskedDest }}</strong>:
              </p>
              <OtpCodeInput v-model="tfOtpCode" :cooldown="tfCooldown" :disabled="tfLoading" @complete="handleConfirm2faSetup"
                @resend="handleStart2faSetup" />
              <div class="flex gap-2">
                <Button variant="secondary" class="flex-1" @click="tfOtpId = ''">Cancel</Button>
                <Button class="flex-1 font-bold" :loading="tfLoading" :disabled="tfOtpCode.length !== 6"
                  @click="handleConfirm2faSetup">
                  Confirm & Enable
                </Button>
              </div>
            </div>
          </div>

          <!-- Active 2FA summary + Disable -->
          <div v-else class="space-y-4 pt-2 border-t border-border">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div class="p-3 rounded-xl bg-bg-secondary/50 border border-border">
                <span class="text-[0.65rem] font-bold text-text-muted uppercase block">Email</span>
                <span class="font-semibold text-text">{{ tfDisplayEmail || twoFactor.masked_email || '—' }}</span>
              </div>
              <div class="p-3 rounded-xl bg-bg-secondary/50 border border-border">
                <span class="text-[0.65rem] font-bold text-text-muted uppercase block">WhatsApp</span>
                <span class="font-semibold text-text">{{ tfDisplayWhatsapp || twoFactor.masked_whatsapp || 'Not configured' }}</span>
              </div>
            </div>
            <p class="text-xs text-text-muted">
              Delivery mode: <strong class="text-text capitalize">{{ twoFactor.channel === 'ask' ? 'Ask every time' : twoFactor.channel }}</strong>. To disable 2FA, confirm your current password:
            </p>
            <div class="flex flex-col sm:flex-row gap-2">
              <Input type="password" v-model="tfDisablePassword" placeholder="Current password" class="flex-1" />
              <Button variant="danger" :loading="tfLoading" @click="handleDisable2fa">
                Disable 2FA
              </Button>
            </div>
          </div>
        </section>

        <!-- Danger Zone -->
        <section class="bg-danger/5 border border-danger/20 rounded-3xl p-6 md:p-8 space-y-4">
          <div class="flex items-center gap-2 text-danger font-bold text-base">
            <Trash2 class="w-4 h-4" />
            <h2>Danger Zone</h2>
          </div>
          <p class="text-xs text-text-muted">
            These actions are irreversible. Proceed with care.
          </p>
          <div class="flex flex-col sm:flex-row gap-3 pt-2">
            <Button variant="secondary" class="flex-1 font-bold gap-2" @click="handleSignOut">
              <LogOut class="w-4 h-4" />
              Sign out
            </Button>
            <Button variant="danger" class="flex-1 font-bold gap-2"
              @click="() => { deleteConfirmInput = ''; isDeleteModalOpen = true; }">
              <Trash2 class="w-4 h-4" />
              Delete Account
            </Button>
          </div>
        </section>
      </div>
    </div>

    <!-- Email System Notifications Preferences Modal -->
    <Teleport to="body">
      <div
        v-if="isEmailPrefsModalOpen"
        class="fixed inset-0 z-[99999] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs animate-in fade-in duration-200"
        @click.self="isEmailPrefsModalOpen = false"
      >
        <div
          class="w-full max-w-lg bg-surface border border-border rounded-3xl shadow-2xl p-6 space-y-5 animate-in zoom-in-95 duration-200 max-h-[90vh] flex flex-col"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="space-y-1">
              <div class="flex items-center gap-2 text-primary font-bold text-base">
                <Mail class="w-4 h-4" />
                <h3>System Email Notifications</h3>
              </div>
              <p class="text-xs text-text-muted leading-relaxed">
                Select which automated system notifications you want to receive at your email address. Unchecked types will not be sent.
              </p>
            </div>
            <button
              type="button"
              @click="isEmailPrefsModalOpen = false"
              class="p-1.5 rounded-xl border border-border text-text-muted hover:text-text hover:bg-surface-hover cursor-pointer transition-colors"
              aria-label="Close modal"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <div class="flex items-center justify-between gap-2 pb-3 border-b border-border">
            <span class="text-xs font-bold text-text-muted">
              {{ enabledEmailTopicsCount }} / {{ EMAIL_NOTIFICATION_OPTIONS.length }} enabled
            </span>
            <div class="flex items-center gap-2">
              <button
                type="button"
                @click="setAllEmailCategories(true)"
                :disabled="allEmailCategoriesSelected && formData.allow_email_notifications"
                class="px-3 py-1.5 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary/50 hover:text-primary disabled:opacity-45 transition-colors cursor-pointer inline-flex items-center gap-1"
              >
                <Check class="w-3.5 h-3.5 text-emerald-500" />
                Select All
              </button>
              <button
                type="button"
                @click="setAllEmailCategories(false)"
                :disabled="enabledEmailTopicsCount === 0"
                class="px-3 py-1.5 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-danger/50 hover:text-danger disabled:opacity-45 transition-colors cursor-pointer"
              >
                Deselect All
              </button>
            </div>
          </div>

          <div class="space-y-2.5 overflow-y-auto pr-1">
            <label
              v-for="opt in EMAIL_NOTIFICATION_OPTIONS"
              :key="opt.key"
              class="flex items-start gap-3 p-3.5 rounded-2xl border transition-all cursor-pointer"
              :class="
                formData.email_notification_categories[opt.key]
                  ? 'bg-primary/5 border-primary/30'
                  : 'bg-bg-secondary/40 border-border/50 opacity-80'
              "
            >
              <input
                type="checkbox"
                :checked="formData.email_notification_categories[opt.key]"
                @change="toggleEmailCategory(opt.key)"
                class="mt-0.5 accent-primary w-4 h-4 rounded shrink-0 cursor-pointer"
              />
              <div class="space-y-0.5">
                <div class="text-xs font-bold text-text">{{ opt.label }}</div>
                <div class="text-[0.7rem] text-text-muted leading-normal">
                  {{ opt.description }}
                </div>
              </div>
            </label>
          </div>

          <div class="flex items-center justify-between gap-3 pt-3 border-t border-border">
            <span class="text-[0.7rem] text-text-muted">
              Remember to click <strong>Save Changes</strong> to persist your choices.
            </span>
            <Button class="font-bold px-5" @click="isEmailPrefsModalOpen = false">
              Done
            </Button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Delete Account Confirmation Modal -->
    <Teleport to="body">
      <div v-if="isDeleteModalOpen"
        class="fixed inset-0 z-[99999] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs animate-in fade-in duration-200">
        <div
          class="w-full max-w-md bg-surface border border-border rounded-3xl shadow-2xl p-6 space-y-5 animate-in zoom-in-95 duration-200">
          <div class="flex items-start gap-3.5 p-4 rounded-2xl bg-danger/10 border border-danger/20 text-danger">
            <AlertTriangle class="shrink-0 mt-0.5 w-5 h-5" />
            <div class="text-xs space-y-1">
              <p class="font-bold text-sm">Warning: This action is permanent!</p>
              <p class="text-text-muted leading-relaxed">
                By deleting your account, all your study history, chat conversations, CEFR assessments, trophies, and XP
                points will be permanently purged. This action cannot be undone.
              </p>
            </div>
          </div>

          <div class="space-y-2">
            <label class="text-xs font-bold text-text">
              To confirm, type <span class="font-black text-danger underline">{{ user?.username || 'DELETE' }}</span>
              below:
            </label>
            <input type="text" v-model="deleteConfirmInput" :placeholder="user?.username || 'DELETE'"
              class="w-full px-4 py-2.5 rounded-xl border border-border bg-input text-text text-sm font-mono focus:outline-none focus:border-danger focus:ring-2 focus:ring-danger/20 transition-all"
              autofocus />
          </div>

          <div class="flex items-center justify-end gap-3 pt-3 border-t border-border">
            <Button variant="secondary" @click="isDeleteModalOpen = false" :disabled="isDeleting">
              Cancel
            </Button>
            <Button variant="danger"
              :disabled="deleteConfirmInput.trim() !== (user?.username || 'DELETE') || isDeleting" :loading="isDeleting"
              @click="handleDeleteAccount" class="gap-2 font-bold">
              <Trash2 class="w-4 h-4" />
              Permanently Delete Account
            </Button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
