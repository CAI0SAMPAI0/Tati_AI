export function getLocalCalendarDate(timeZone = 'America/Sao_Paulo'): string {
  try {
    return new Intl.DateTimeFormat('en-CA', { timeZone }).format(new Date());
  } catch {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }
}

export function sanitizeEffectiveStreak<T extends Record<string, any> | null | undefined>(
  streakData: T,
  timeZone = 'America/Sao_Paulo'
): T {
  if (!streakData || typeof streakData !== 'object') return streakData;
  const raw = Number(streakData.current_streak ?? 0);
  if (!Number.isFinite(raw) || raw <= 0) return streakData;

  const rawDate = String(
    streakData.last_activity_date || streakData.last_study_date || ''
  ).trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(rawDate)) return streakData;

  const todayStr = getLocalCalendarDate(timeZone);
  const [ty, tm, td] = todayStr.split('-').map(Number);
  const [ly, lm, ld] = rawDate.split('-').map(Number);
  if (!ty || !tm || !td || !ly || !lm || !ld) return streakData;

  const todayUtc = Date.UTC(ty, tm - 1, td);
  const lastUtc = Date.UTC(ly, lm - 1, ld);
  const diffDays = Math.round((todayUtc - lastUtc) / 86_400_000);
  const freezeCount = Number(
    streakData.freeze_count ?? streakData.streak_freeze_count ?? 0
  );

  if (diffDays <= 1 || (diffDays === 2 && freezeCount > 0)) {
    return streakData;
  }

  return {
    ...streakData,
    current_streak: 0,
  };
}
