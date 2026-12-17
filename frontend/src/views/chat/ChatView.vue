<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import {
  getMessages,
  createConversation,
  sendChatMessage,
  streamChatMessage,
  editMessage,
  startLeveling,
} from '@/api/chat';
import type { Message, Conversation } from '@/api/types';
import {
  getMessagesLocal,
  saveMessagesLocal,
  deleteConversationMessagesLocal,
} from '@/api/indexedDB';
import Sidebar from '@/components/chat/Sidebar.vue';
import ChatTopbar from '@/components/chat/ChatTopbar.vue';
import MessageList from '@/components/chat/MessageList.vue';
import ChatInput from '@/components/chat/ChatInput.vue';
import LevelingModal from '@/components/chat/LevelingModal.vue';
import TatiLogo from '@/components/ui/TatiLogo.vue';

const route = useRoute();
const router = useRouter();
const toast = useToast();
const { user, accent } = useAuth();

function getLocalDateStamp(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function getLogoIntroStorageKey(username?: string | null): string {
  const clean = String(username || '').trim().toLowerCase() || 'guest';
  return `tati_logo_intro_seen_day:${clean}`;
}

function shouldShowLogoIntroToday(username?: string | null): boolean {
  if (typeof window === 'undefined') return false;
  if (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  ) {
    return false;
  }
  try {
    const key = getLogoIntroStorageKey(username);
    const today = getLocalDateStamp();
    if (localStorage.getItem(key) === today) {
      return false;
    }
    localStorage.setItem(key, today);
    return true;
  } catch {
    return false;
  }
}

const isSidebarOpen = ref(typeof window !== 'undefined' ? window.innerWidth >= 1024 : false);
const isLevelingModalOpen = ref(false);
const isStartingLeveling = ref(false);
const showLogoIntro = ref(shouldShowLogoIntroToday(user.value?.username));
let logoIntroTimer: ReturnType<typeof setTimeout> | null = null;
const sidebarRef = ref<InstanceType<typeof Sidebar> | null>(null);

const messages = ref<Message[]>([]);
const convTitle = ref("Taty's Hub");
const isSending = ref(false);
const isCreatingConv = ref(false);

const currentConvId = computed(() => {
  return ((route.query.conv_id || route.query.id) as string) || null;
});

const activeConvId = ref<string | null>(currentConvId.value);
const memoryMessagesCache = new Map<string, Message[]>();

watch(
  () => user.value?.username,
  (nextU, prevU) => {
    if (String(nextU || '').toLowerCase() !== String(prevU || '').toLowerCase()) {
      memoryMessagesCache.clear();
      messages.value = [];
      convTitle.value = "Taty's Hub";
    }
  }
);

watch(
  currentConvId,
  (newId) => {
    activeConvId.value = newId;
    if (isCreatingConv.value) return;
    if (newId) {
      loadConversationMessages(newId);
    } else {
      messages.value = [];
      convTitle.value = "Taty's Hub";
      try {
        localStorage.removeItem('tati_last_active_conv_id');
      } catch (_) {}
    }
  },
  { immediate: true }
);

async function loadConversationMessages(id: string) {
  const ownerUsername = String(user.value?.username || '').trim().toLowerCase();
  if (!ownerUsername) {
    messages.value = [];
    return;
  }

  // 1. Carregamento instantâneo a partir do cache em memória (latência zero)
  const memCached = memoryMessagesCache.get(`${ownerUsername}:${id}`);
  if (memCached && memCached.length > 0) {
    messages.value = memCached;
  } else {
    // 2. Carregamento rápido via IndexedDB local isolado por usuário
    getMessagesLocal(id, ownerUsername).then((localMsgs) => {
      const currentOwner = String(user.value?.username || '').trim().toLowerCase();
      if (localMsgs && localMsgs.length > 0 && activeConvId.value === id && currentOwner === ownerUsername) {
        messages.value = localMsgs;
        memoryMessagesCache.set(`${ownerUsername}:${id}`, localMsgs);
      }
    }).catch(() => {});
  }

  // 3. Network revalidation in background
  try {
    const list = await getMessages(id);
    const currentOwner = String(user.value?.username || '').trim().toLowerCase();
    if (currentOwner !== ownerUsername) return;
    if (activeConvId.value === id) {
      if (list && list.length > 0) {
        messages.value = list;
        memoryMessagesCache.set(`${ownerUsername}:${id}`, list);
        saveMessagesLocal(id, list, ownerUsername).catch(() => {});
      } else if (!isSending.value && !isCreatingConv.value) {
        messages.value = [];
        memoryMessagesCache.set(`${ownerUsername}:${id}`, []);
      }
    }
  } catch (err: any) {
    console.error('Error loading messages for conv:', id, err);
    if (err?.status === 401 || err?.status === 403 || err?.status === 404) {
      messages.value = [];
      memoryMessagesCache.delete(`${ownerUsername}:${id}`);
      deleteConversationMessagesLocal(id).catch(() => {});
      convTitle.value = "Taty's Hub";
      router.replace('/chat');
    }
  }
}

function handleSelectConv(id: string, title: string) {
  convTitle.value = title || "Taty's Hub";
  if (window.innerWidth < 768) {
    isSidebarOpen.value = false;
  }
  router.push({ path: '/chat', query: { conv_id: id } });
}

function handleNewChat() {
  messages.value = [];
  convTitle.value = "Taty's Hub";
  try {
    localStorage.removeItem('tati_last_active_conv_id');
  } catch (_) {}
  if (window.innerWidth < 768) {
    isSidebarOpen.value = false;
  }
  router.push('/chat');
}

async function handleSend(text: string) {
  let convId = currentConvId.value;

  if (!convId) {
    try {
      isCreatingConv.value = true;
      const newConv = await createConversation('Nova Conversa com a Teacher Tati');
      convId = newConv.id;
      activeConvId.value = newConv.id;
      convTitle.value = newConv.title;
      sidebarRef.value?.addConversation(newConv);
      await router.replace({ path: '/chat', query: { conv_id: convId } });
    } catch (err) {
      isCreatingConv.value = false;
      console.error('Error creating conversation:', err);
      toast.error('Could not start conversation.');
      return;
    }
  }

  // Push optimistic user message
  const userMsg: Message = {
    id: `user-temp-${Date.now()}`,
    conversation_id: convId,
    role: 'user',
    content: text,
    created_at: new Date().toISOString(),
  };
  messages.value.push(userMsg);

  const assistantMsg: Message = {
    id: `assistant-temp-${Date.now()}`,
    conversation_id: convId,
    role: 'assistant',
    content: '',
    created_at: new Date().toISOString(),
  };
  messages.value.push(assistantMsg);
  const assistantIndex = messages.value.length - 1;
  const userIndex = messages.value.length - 2;

  isSending.value = true;
  try {
    const res = await streamChatMessage(
      convId,
      text,
      (token) => {
        if (messages.value[assistantIndex]) {
          messages.value[assistantIndex].content += token;
        }
      },
      undefined,
      accent.value || 'en-US'
    );
    if (res && res.reply) {
      if (messages.value[assistantIndex]) {
        messages.value[assistantIndex].content = res.reply;
        messages.value[assistantIndex].audio_b64 = res.audio_b64 || res.audio;
        if (res.id) {
          messages.value[assistantIndex].id = res.id;
        }
      }
      if (res.user_message_id && messages.value[userIndex]) {
        messages.value[userIndex].id = res.user_message_id;
      }
      const ownerU = String(user.value?.username || '').trim().toLowerCase();
      if (ownerU) {
        memoryMessagesCache.set(`${ownerU}:${convId}`, [...messages.value]);
        saveMessagesLocal(convId, messages.value, ownerU).catch(() => {});
      }
    } else if (!messages.value[assistantIndex]?.content) {
      messages.value.splice(assistantIndex, 1);
    }
    // Só recarrega do banco se os IDs UUID não vieram no evento final do SSE
    if (!res?.id || !res?.user_message_id) {
      loadConversationMessages(convId);
    }
  } catch (err: any) {
    if (messages.value[assistantIndex] && !messages.value[assistantIndex].content) {
      messages.value.splice(assistantIndex, 1);
    }
    console.error('Error sending message:', err);
    toast.error('Failed to send message. Please try again.');
  } finally {
    isSending.value = false;
    isCreatingConv.value = false;
  }
}

async function handleSendAudio(base64: string) {
  let convId = currentConvId.value;

  if (!convId) {
    try {
      isCreatingConv.value = true;
      const newConv = await createConversation('Conversa de Áudio com a Teacher Tati');
      convId = newConv.id;
      activeConvId.value = newConv.id;
      convTitle.value = newConv.title;
      sidebarRef.value?.addConversation(newConv);
      await router.replace({ path: '/chat', query: { conv_id: convId } });
    } catch (err) {
      isCreatingConv.value = false;
      console.error('Error creating conversation for audio:', err);
      toast.error('Could not start conversation for audio.');
      return;
    }
  }

  const userMsg: Message = {
    id: `user-audio-temp-${Date.now()}`,
    conversation_id: convId,
    role: 'user',
    content: '🎤 Audio message',
    audio_b64: base64,
    created_at: new Date().toISOString(),
  };
  messages.value.push(userMsg);

  isSending.value = true;
  try {
    const res = await sendChatMessage(convId, '', base64, accent.value || 'en-US');
    if (res && res.reply) {
      const assistantMsg: Message = {
        id: `assistant-${Date.now()}`,
        conversation_id: convId,
        role: 'assistant',
        content: res.reply,
        audio_b64: res.audio_b64 || res.audio,
        created_at: new Date().toISOString(),
      };
      messages.value.push(assistantMsg);
      const ownerU = String(user.value?.username || '').trim().toLowerCase();
      if (ownerU) {
        memoryMessagesCache.set(`${ownerU}:${convId}`, [...messages.value]);
        saveMessagesLocal(convId, messages.value, ownerU).catch(() => {});
      }
    }
    // Sincroniza os identificadores UUID do banco de dados para todas as mensagens
    loadConversationMessages(convId);
  } catch (err: any) {
    console.error('Error sending audio message:', err);
    toast.error('Failed to send audio message.');
  } finally {
    isSending.value = false;
    isCreatingConv.value = false;
  }
}

async function handleEditMessage(messageId: string, newContent: string) {
  const convId = activeConvId.value || currentConvId.value;
  if (!convId) return;

  let targetId = messageId;
  const uuidRegex = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const isUuid = uuidRegex.test(targetId);

  // Optimistically update local message content immediately
  const localMsg = messages.value.find((m) => m.id === targetId || m.id === messageId);
  const prevContent = localMsg?.content;
  if (localMsg) {
    localMsg.content = newContent;
  }

  // Se o ID for temporário ou não for um UUID válido do banco, sincroniza do backend
  if (!isUuid) {
    try {
      const fresh = await getMessages(convId);
      if (fresh && fresh.length > 0) {
        messages.value = fresh;
        const userMsgs = fresh.filter((m) => m.role === 'user');
        const found = (prevContent ? userMsgs.find((m) => m.content === prevContent) : null) || userMsgs[userMsgs.length - 1];
        if (found && uuidRegex.test(found.id)) {
          targetId = found.id;
        }
      }
    } catch (_) {}
  }

  try {
    const res = await editMessage(convId, targetId, newContent, accent.value || 'en-US');
    toast.success('Message updated.');

    // Se a API retornou nova resposta da IA, atualiza diretamente a lista de mensagens
    if (res && res.reply) {
      const userIdx = messages.value.findIndex((m) => m.id === targetId || m.id === messageId);
      if (userIdx !== -1) {
        messages.value = messages.value.slice(0, userIdx + 1);
        messages.value.push({
          id: res.assistant_message_id || `assistant-${Date.now()}`,
          conversation_id: convId,
          role: 'assistant',
          content: res.reply,
          audio_b64: res.audio_b64,
          created_at: new Date().toISOString(),
        });
      }
    }

    // Sincroniza do banco em segundo plano para persistência final
    await loadConversationMessages(convId);
  } catch (err: any) {
    console.error('Error editing message:', err);
    toast.error(err?.message || 'Failed to update message.');
  }
}

async function handleExecuteStartLeveling(totalQuestions: number, mode: 'chat' | 'voice') {
  isStartingLeveling.value = true;
  try {
    const res = await startLeveling(totalQuestions, accent.value || 'en-US');
    if (res && res.conversation_id) {
      toast.success(`Leveling challenge started! Answer in English.`);
      const newConvId = res.conversation_id;
      isLevelingModalOpen.value = false;
      if (mode === 'voice') {
        await router.push({ path: '/voice', query: { conv_id: newConvId } });
      } else {
        await router.push({ path: '/chat', query: { conv_id: newConvId } });
      }

      const initialMsg: Message = {
        id: `leveling-init-${Date.now()}`,
        conversation_id: newConvId,
        role: 'assistant',
        content: res.reply || res.message || '',
        audio_b64: res.audio_b64 || res.audio,
        created_at: new Date().toISOString(),
      };
      messages.value = [initialMsg];
      convTitle.value = res.title || 'CEFR Leveling Challenge';
      sidebarRef.value?.reloadConversations();
    }
  } catch (err) {
    console.error('Error starting leveling:', err);
    toast.error('Could not start leveling challenge.');
  } finally {
    isStartingLeveling.value = false;
  }
}

function handleSwitchToVoice() {
  if (currentConvId.value) {
    router.push({ path: '/voice', query: { conv_id: currentConvId.value } });
  } else {
    router.push('/voice');
  }
}

onMounted(() => {
  if (window.innerWidth < 1024) {
    isSidebarOpen.value = false;
  }
  if (showLogoIntro.value) {
    logoIntroTimer = setTimeout(() => {
      showLogoIntro.value = false;
    }, 860);
  }
});

onUnmounted(() => {
  if (logoIntroTimer) {
    clearTimeout(logoIntroTimer);
    logoIntroTimer = null;
  }
});
</script>

<template>
  <div class="flex h-screen bg-bg overflow-hidden relative">
    <!-- Tatiana Logo Signature Entrance (once per day, 60fps GPU-composited) -->
    <div
      v-if="showLogoIntro"
      class="pointer-events-none fixed inset-0 z-50 flex flex-col items-center justify-center bg-bg/95 tati-logo-splash-overlay"
      aria-hidden="true"
    >
      <div class="relative flex items-center justify-center tati-logo-entrance">
        <div
          class="absolute -inset-6 rounded-full"
          style="background: radial-gradient(circle, var(--primary-dim) 0%, transparent 70%);"
        />
        <div
          class="absolute -inset-1.5 rounded-full p-[2.5px] tati-logo-halo-spin"
          style="background: conic-gradient(from 0deg, var(--primary), #e08db8, transparent 60%, var(--primary));"
        >
          <div class="w-full h-full rounded-full bg-bg" />
        </div>
        <div class="relative w-24 h-24 rounded-full border-2 border-primary/50 overflow-hidden bg-surface flex items-center justify-center">
          <TatiLogo :size="96" class="w-full h-full object-cover rounded-full" />
        </div>
      </div>
      <p class="mt-4 font-display text-sm font-bold tracking-wide text-primary">
        Teacher Tati AI
      </p>
    </div>
    <!-- Chat Sidebar -->
    <Sidebar
      ref="sidebarRef"
      :current-conv-id="currentConvId"
      :is-open="isSidebarOpen"
      @close="isSidebarOpen = false"
      @new-chat="handleNewChat"
      @select-conv="handleSelectConv"
      @start-leveling="isLevelingModalOpen = true"
    />

    <!-- Main Chat Column -->
    <div
      class="flex-1 flex flex-col min-w-0 relative bg-bg transition-all duration-300"
      :class="isSidebarOpen ? 'md:pl-[280px]' : 'md:pl-0'"
    >
      <!-- Chat Topbar -->
      <ChatTopbar
        :title="convTitle"
        :has-chat-started="messages.length > 0"
        @toggle-sidebar="isSidebarOpen = !isSidebarOpen"
        @switch-to-voice="handleSwitchToVoice"
      />

      <!-- Message List -->
      <MessageList
        :messages="messages"
        :is-streaming="isSending"
        @start-leveling="isLevelingModalOpen = true"
        @switch-to-voice="handleSwitchToVoice"
        @edit-message="handleEditMessage"
      />

      <!-- Chat Input -->
      <ChatInput
        :disabled="isSending"
        :is-streaming="isSending"
        @send="handleSend"
        @send-audio="handleSendAudio"
      />
    </div>

    <!-- Leveling Modal -->
    <LevelingModal
      :is-open="isLevelingModalOpen"
      :loading="isStartingLeveling"
      @close="isLevelingModalOpen = false"
      @start="handleExecuteStartLeveling"
    />
  </div>
</template>

