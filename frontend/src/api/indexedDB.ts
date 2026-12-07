import type { Message } from './types';

const DB_NAME = 'tati_ai_local_db';
const DB_VERSION = 1;
const STORE_NAME = 'messages';

let dbInstance: IDBDatabase | null = null;

function getDB(): Promise<IDBDatabase> {
  if (dbInstance) return Promise.resolve(dbInstance);

  return new Promise((resolve, reject) => {
    if (typeof window === 'undefined' || typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB is only available in browser environment'));
      return;
    }

    try {
      const request = indexedDB.open(DB_NAME, DB_VERSION);

      request.onerror = () => {
        console.error('IndexedDB open error:', request.error);
        reject(request.error);
      };

      request.onsuccess = () => {
        dbInstance = request.result;
        resolve(request.result);
      };

      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          const store = db.createObjectStore(STORE_NAME, { keyPath: 'id' });
          store.createIndex('conversation_id', 'conversation_id', { unique: false });
          store.createIndex('created_at', 'created_at', { unique: false });
        }
      };
    } catch (err) {
      console.error('IndexedDB open threw error:', err);
      reject(err);
    }
  });
}

export async function saveMessagesLocal(
  conversationId: string,
  messages: Message[],
  ownerUsername?: string | null
): Promise<void> {
  const cleanOwner = String(ownerUsername || '').trim().toLowerCase();
  if (!conversationId || !cleanOwner) return;
  try {
    const db = await getDB();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const store = tx.objectStore(STORE_NAME);
      const index = store.index('conversation_id');
      const req = index.getAllKeys(conversationId);

      req.onsuccess = () => {
        const existingKeys = req.result;
        for (const key of existingKeys) {
          store.delete(key);
        }
        const persistable = messages.filter((msg) => {
          const idStr = String(msg.id || '');
          if (
            idStr.startsWith('voice-temp-') ||
            idStr.startsWith('live-temp-') ||
            idStr.startsWith('user-audio-temp') ||
            idStr.startsWith('temp-')
          ) {
            return false;
          }
          if (msg.role === 'user' && msg.content && msg.content.includes('Transcribing')) {
            return false;
          }
          return true;
        });

        persistable.forEach((msg) => {
          const item = {
            ...msg,
            conversation_id: conversationId,
            owner_username: cleanOwner,
          };
          store.put(item);
        });
      };

      req.onerror = () => reject(req.error);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch (err) {
    console.error('Error saving messages locally:', err);
  }
}

export async function getMessagesLocal(
  conversationId: string,
  ownerUsername?: string | null
): Promise<Message[]> {
  const cleanOwner = String(ownerUsername || '').trim().toLowerCase();
  if (!conversationId || !cleanOwner) return [];
  try {
    const db = await getDB();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const store = tx.objectStore(STORE_NAME);
      const index = store.index('conversation_id');
      const request = index.getAll(conversationId);

      request.onsuccess = () => {
        let msgs = (request.result as Array<Message & { owner_username?: string }>).filter(
          (msg) => String(msg.owner_username || '').trim().toLowerCase() === cleanOwner
        );
        msgs = msgs.filter((msg) => {
          const idStr = String(msg.id || '');
          if (
            idStr.startsWith('voice-temp-') ||
            idStr.startsWith('live-temp-') ||
            idStr.startsWith('user-audio-temp') ||
            idStr.startsWith('temp-')
          ) {
            return false;
          }
          if (msg.role === 'user' && msg.content && msg.content.includes('Transcribing')) {
            return false;
          }
          return true;
        });

        msgs.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());

        const seen = new Map<string, Message>();
        for (const m of msgs) {
          const cleanContent = (m.content || '').trim();
          const key = `${m.role}:${cleanContent}`;
          const existing = seen.get(key);
          if (!existing) {
            seen.set(key, m);
          } else {
            const isExistingTemp = String(existing.id).startsWith('user-') || String(existing.id).startsWith('assistant-') || String(existing.id).startsWith('temp-');
            const isCurrentTemp = String(m.id).startsWith('user-') || String(m.id).startsWith('assistant-') || String(m.id).startsWith('temp-');
            if (isExistingTemp && !isCurrentTemp) {
              seen.set(key, m);
            }
          }
        }
        const result = Array.from(seen.values()).sort(
          (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
        );
        resolve(result);
      };

      request.onerror = () => reject(request.error);
    });
  } catch (err) {
    console.error('Error getting local messages:', err);
    return [];
  }
}

export async function deleteConversationMessagesLocal(conversationId: string): Promise<void> {
  if (!conversationId) return;
  try {
    const db = await getDB();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const store = tx.objectStore(STORE_NAME);
      const index = store.index('conversation_id');
      const req = index.getAllKeys(conversationId);
      req.onsuccess = () => {
        for (const key of req.result) {
          store.delete(key);
        }
      };
      req.onerror = () => reject(req.error);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch (_) {}
}

export async function clearLocalMessagesDb(): Promise<void> {
  try {
    const db = await getDB();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      tx.objectStore(STORE_NAME).clear();
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch (_) {}
}
