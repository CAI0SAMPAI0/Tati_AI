export type CEFRLevel = 'A1' | 'A2' | 'B1' | 'B2' | 'C1' | 'C2';

export const CEFR_LEVELS: CEFRLevel[] = ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

export const LEVEL_OPTIONS: { value: CEFRLevel; label: string }[] = [
  { value: 'A1', label: 'A1 – Beginner' },
  { value: 'A2', label: 'A2 – Pre-Intermediate' },
  { value: 'B1', label: 'B1 – Intermediate' },
  { value: 'B2', label: 'B2 – Upper-Intermediate' },
  { value: 'C1', label: 'C1 – Advanced' },
  { value: 'C2', label: 'C2 – Mastery / Proficiency' },
];

export const LEVEL_FILTER_OPTIONS: { value: string; label: string }[] = [
  { value: 'all', label: 'All Levels' },
  ...LEVEL_OPTIONS,
];

export const CEFR_LABEL_MAP: Record<CEFRLevel, string> = {
  A1: 'A1 – Beginner',
  A2: 'A2 – Pre-Intermediate',
  B1: 'B1 – Intermediate',
  B2: 'B2 – Upper-Intermediate',
  C1: 'C1 – Advanced',
  C2: 'C2 – Mastery / Proficiency',
};

const LEVEL_ALIAS_MAP: Record<string, CEFRLevel> = {
  a1: 'A1', beginner: 'A1', iniciante: 'A1',
  a2: 'A2', elementary: 'A2', 'pre-intermediate': 'A2', 'pre intermediate': 'A2',
  b1: 'B1', intermediate: 'B1', intermediario: 'B1', 'b1+': 'B1', 'b1-b2': 'B1',
  b2: 'B2', 'upper-intermediate': 'B2', 'upper intermediate': 'B2',
  c1: 'C1', advanced: 'C1', avancado: 'C1',
  'business english': 'C1', business: 'C1',
  c2: 'C2', mastery: 'C2', proficiency: 'C2',
};

const UNIVERSAL_LEVEL_TOKENS = new Set(['ALL', 'ALL LEVELS', 'ANY', 'GENERAL', 'TODOS']);

export type LevelCarrier =
  | string[]
  | {
      level?: string | null;
      difficulty?: string | null;
      levels?: string[] | null;
    }
  | null
  | undefined;

export function extractRawLevelTokens(carrier: LevelCarrier): string[] {
  if (!carrier) return [];
  const rawSources: string[] = [];
  const pushSplit = (val: unknown) => {
    if (typeof val !== 'string') return;
    val.split(',').forEach((part) => {
      const cleaned = part.trim().toUpperCase();
      if (cleaned) rawSources.push(cleaned);
    });
  };
  if (Array.isArray(carrier)) {
    carrier.forEach(pushSplit);
  } else {
    pushSplit(carrier.level);
    pushSplit(carrier.difficulty);
    if (Array.isArray(carrier.levels)) {
      carrier.levels.forEach(pushSplit);
    }
  }
  return Array.from(new Set(rawSources));
}

export function extractNormalizedCefrLevels(carrier: LevelCarrier): CEFRLevel[] {
  const result: CEFRLevel[] = [];
  for (const token of extractRawLevelTokens(carrier)) {
    if (UNIVERSAL_LEVEL_TOKENS.has(token)) continue;
    const lower = token.toLowerCase();
    const mapped = LEVEL_ALIAS_MAP[lower] || (CEFR_LEVELS.includes(token as CEFRLevel) ? (token as CEFRLevel) : null);
    if (mapped && !result.includes(mapped)) {
      result.push(mapped);
    }
  }
  return result;
}

/**
 * Returns true if the activity/levels explicitly include a universal tag ('ALL', 'ANY', 'TODOS', etc.)
 * OR cover all 6 CEFR levels (A1..C2).
 */
export function isUniversalLevelItem(carrier: LevelCarrier): boolean {
  const tokens = extractRawLevelTokens(carrier);
  if (tokens.some((t) => UNIVERSAL_LEVEL_TOKENS.has(t))) {
    return true;
  }
  const cefrLevels = extractNormalizedCefrLevels(carrier);
  return cefrLevels.length >= CEFR_LEVELS.length;
}

export function matchesTargetLevelFilter(
  carrier: LevelCarrier,
  targetFilter: string | null | undefined,
  allowEmptyAsUniversal = true
): boolean {
  const rawFilter = (targetFilter || '').trim();
  if (!rawFilter || UNIVERSAL_LEVEL_TOKENS.has(rawFilter.toUpperCase())) {
    return true;
  }
  if (isUniversalLevelItem(carrier)) {
    return true;
  }
  const tokens = extractRawLevelTokens(carrier);
  if (tokens.length === 0) {
    return allowEmptyAsUniversal;
  }
  const targetCefr = normalizeLevel(rawFilter);
  return extractNormalizedCefrLevels(carrier).includes(targetCefr);
}

export function hasLevelSelected(levels: string[] | undefined, levelCode: string): boolean {
  if (!Array.isArray(levels)) return false;
  const target = levelCode.trim().toUpperCase();
  return levels.some((l) => (l || '').trim().toUpperCase() === target);
}

export function toggleMultiSelectLevel(currentLevels: string[], clickedLevel: string): string[] {
  const target = clickedLevel.trim().toUpperCase();
  const existing = (currentLevels || []).map((l) => (l || '').trim()).filter(Boolean);
  if (target === 'ALL') {
    const alreadyAll = existing.some((l) => l.toUpperCase() === 'ALL');
    return alreadyAll ? [] : ['all'];
  }
  const withoutAll = existing.filter((l) => l.toUpperCase() !== 'ALL');
  if (withoutAll.some((l) => l.toUpperCase() === target)) {
    return withoutAll.filter((l) => l.toUpperCase() !== target);
  }
  return [...withoutAll, target];
}

export function normalizeLevel(raw: string | null | undefined): CEFRLevel {
  if (!raw) return 'A1';
  const lower = raw.trim().toLowerCase();
  const mapped = LEVEL_ALIAS_MAP[lower];
  if (mapped) return mapped;
  const upper = raw.trim().toUpperCase() as CEFRLevel;
  return CEFR_LEVELS.includes(upper) ? upper : 'A1';
}

export function levelLabel(raw: string | null | undefined): string {
  const code = normalizeLevel(raw);
  return CEFR_LABEL_MAP[code] ?? code;
}

