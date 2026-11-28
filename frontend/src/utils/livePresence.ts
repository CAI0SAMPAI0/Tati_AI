const liveOnlineUsers = new Set<string>();
const liveLastActive = new Map<string, string>();
let hasSyncedOnce = false;

export function applyPresenceSync(usernames: unknown): void {
  liveOnlineUsers.clear();
  if (Array.isArray(usernames)) {
    for (const u of usernames) {
      if (typeof u === 'string' && u) {
        liveOnlineUsers.add(u);
      }
    }
  }
  hasSyncedOnce = true;
}

export function applyPresenceChange(
  username: string,
  isOnline: boolean,
  lastActive?: string
): void {
  if (!username) return;
  if (isOnline) {
    liveOnlineUsers.add(username);
  } else {
    liveOnlineUsers.delete(username);
  }
  if (lastActive) {
    liveLastActive.set(username, lastActive);
  }
  hasSyncedOnce = true;
}

export function getLivePresenceSnapshot(): {
  hasSynced: boolean;
  onlineUsers: Set<string>;
  lastActiveByUser: Map<string, string>;
} {
  return {
    hasSynced: hasSyncedOnce,
    onlineUsers: new Set(liveOnlineUsers),
    lastActiveByUser: new Map(liveLastActive),
  };
}

export function resetLivePresence(): void {
  liveOnlineUsers.clear();
  liveLastActive.clear();
  hasSyncedOnce = false;
}
