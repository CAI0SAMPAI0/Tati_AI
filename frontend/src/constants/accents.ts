import { reactive } from 'vue';
import { apiGet } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';

export interface AccentOption {
  id: string;
  label: string;
  shortLabel: string;
  desc: string;
  flag: string;
}

const BASE_ACCENTS: AccentOption[] = [
  { id: 'en-US', label: 'American', shortLabel: 'US', desc: 'United States (Jenny)', flag: '🇺🇸' },
  { id: 'en-GB', label: 'British', shortLabel: 'UK', desc: 'United Kingdom (Sonia)', flag: '🇬🇧' },
  { id: 'en-AU', label: 'Australian', shortLabel: 'AU', desc: 'Australia (Natasha)', flag: '🇦🇺' },
  { id: 'en-CA', label: 'Canadian', shortLabel: 'CA', desc: 'Canada (Clara)', flag: '🇨🇦' },
  { id: 'en-IE', label: 'Irish', shortLabel: 'IE', desc: 'Ireland (Emily)', flag: '🇮🇪' },
  { id: 'en-IN', label: 'Indian', shortLabel: 'IN', desc: 'India (Neerja)', flag: '🇮🇳' },
  { id: 'en-ZA', label: 'South African', shortLabel: 'ZA', desc: 'South Africa (Leah)', flag: '🇿🇦' },
  { id: 'en-NZ', label: 'New Zealand', shortLabel: 'NZ', desc: 'New Zealand (Molly)', flag: '🇳🇿' },
  { id: 'en-CN', label: 'Chinese Accent', shortLabel: 'CN', desc: 'Chinese English (Xiaoxiao)', flag: '🇨🇳' },
  { id: 'en-KR', label: 'Korean Accent', shortLabel: 'KR', desc: 'Korean English (SunHi)', flag: '🇰🇷' },
];

// Array reativo: quando a Tatiana ativar a voz clonada "Teacher Taty" no painel do agente,
// todos os seletores de sotaque passam a exibir "Teacher Taty" automaticamente.
export const ACCENTS: AccentOption[] = reactive<AccentOption[]>([...BASE_ACCENTS]);

export const DEFAULT_ACCENT = 'en-US';

let _dynamicAccentsLoaded = false;

export async function syncDynamicAccents(force = false): Promise<void> {
  if (_dynamicAccentsLoaded && !force) return;
  try {
    const res = await apiGet<{ teacher_taty_enabled?: boolean; custom_accents?: AccentOption[] }>(
      ENDPOINTS.CHAT_ACCENTS,
    );
    _dynamicAccentsLoaded = true;
    const customList = Array.isArray(res?.custom_accents) ? res.custom_accents : [];
    const next: AccentOption[] = [...customList, ...BASE_ACCENTS];
    ACCENTS.splice(0, ACCENTS.length, ...next);
  } catch {
    // Mantém os accents padrão silenciosamente
  }
}

export function getStoredAccent(fallback?: string): string {
  if (typeof window === 'undefined') return fallback || DEFAULT_ACCENT;
  return localStorage.getItem('tati_voice_accent') || fallback || DEFAULT_ACCENT;
}

export function saveStoredAccent(accentId: string): void {
  if (typeof window === 'undefined') return;
  localStorage.setItem('tati_voice_accent', accentId);
  try {
    window.dispatchEvent(new CustomEvent('tati_accent_changed', { detail: accentId }));
  } catch (_) {}
}
