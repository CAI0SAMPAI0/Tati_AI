import { apiPost, apiPostForm, apiGet } from './client';
import type { AuthLoginResponse, User } from './types';
import { invalidateActivityCache } from '../utils/activityCache';
import { clearLocalMessagesDb } from './indexedDB';

export async function loginWithCredentials(
  identifier: string,
  password: string
): Promise<AuthLoginResponse | TwoFactorChallengeResponse> {
  const form = new URLSearchParams();
  form.append('username', identifier);
  form.append('password', password);
  return apiPostForm<AuthLoginResponse | TwoFactorChallengeResponse>('/auth/login', form);
}

export async function loginWithGoogle(
  credential: string
): Promise<AuthLoginResponse> {
  return apiPost<AuthLoginResponse>('/auth/google', { credential });
}

export async function registerUser(payload: {
  name: string;
  email: string;
  username: string;
  password: string;
  level: string;
  is_hub_only?: boolean;
  accepted_terms?: boolean;
  parental_consent?: boolean;
}): Promise<User> {
  return apiPost<User>('/auth/register', payload);
}

export async function requestPasswordReset(
  identifier: string
): Promise<{ message?: string; detail?: string; reset_token?: string }> {
  const base_url = typeof window !== 'undefined' ? window.location.origin : '';
  return apiPost('/auth/forgot-password', { identifier, base_url });
}

export interface ResetPasswordResponse {
  ok?: boolean;
  message?: string;
  detail?: string;
  access_token?: string;
  token_type?: string;
  refresh_token?: string | null;
  user?: User;
}

export async function resetPasswordWithToken(
  token: string,
  newPassword: string
): Promise<ResetPasswordResponse> {
  return apiPost<ResetPasswordResponse>('/auth/reset-password', { token, new_password: newPassword });
}

const TOKEN_KEY = 'token';
const USER_KEY = 'user';
const REFRESH_TOKEN_KEY = 'refresh_token';

export interface StoredSession {
  token: string;
  user: User;
  refreshToken?: string | null;
}

export function getStoredSession(): StoredSession | null {
  if (typeof window === 'undefined') return null;
  try {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) return null;
    const rawUser = localStorage.getItem(USER_KEY);
    let user: User;
    try {
      user = rawUser ? (JSON.parse(rawUser) as User) : ({ username: 'student' } as User);
    } catch {
      user = { username: 'student' } as User;
    }
    const refreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
    return { token, user, refreshToken };
  } catch {
    return null;
  }
}

export function saveStoredSession(session: StoredSession): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.setItem(TOKEN_KEY, session.token);
    localStorage.setItem(USER_KEY, JSON.stringify(session.user));
    if (session.refreshToken) {
      localStorage.setItem(REFRESH_TOKEN_KEY, session.refreshToken);
    }
    // Define cookie para renderização no servidor (SSR) e interoperabilidade
    document.cookie = `auth_token=${session.token}; path=/; max-age=2592000; SameSite=Lax`;
  } catch {}
}

export function clearUserScopedClientCaches(): void {
  if (typeof window === 'undefined') return;
  try {
    const staticKeys = [
      'tati_conversations_cache',
      'tati_last_active_conv_id',
      'tati_last_pronunciation_state',
      'tati_pronunciation_history_cache',
      'tati_last_dashboard_tab',
    ];
    staticKeys.forEach((k) => localStorage.removeItem(k));

    const dynamicKeys: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith('tati_conversations_cache:')) {
        dynamicKeys.push(k);
      }
    }
    dynamicKeys.forEach((k) => localStorage.removeItem(k));
  } catch {}

  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const k = sessionStorage.key(i);
      if (k && k.startsWith('tati_seen_notif_ids')) {
        sessionStorage.removeItem(k);
      }
    }
  } catch {}

  try {
    invalidateActivityCache('');
  } catch {}

  clearLocalMessagesDb().catch(() => {});
}

export function clearStoredSession(): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
    localStorage.removeItem('tati_last_route');
    document.cookie = 'auth_token=; path=/; max-age=0; SameSite=Lax';
  } catch {}
  clearUserScopedClientCaches();
}

export interface TwoFactorChallengeResponse {
  requires_2fa: true;
  challenge_token: string;
  preferred_channel: 'email' | 'whatsapp' | 'ask';
  has_email: boolean;
  masked_email: string;
  has_whatsapp: boolean;
  masked_whatsapp: string;
}

export interface TwoFactorStatusResponse {
  enabled: boolean;
  channel: 'email' | 'whatsapp' | 'ask';
  email: string;
  has_email: boolean;
  masked_email: string;
  whatsapp_number: string;
  has_whatsapp: boolean;
  masked_whatsapp: string;
  whatsapp_verified: boolean;
}

export async function get2faStatus(): Promise<TwoFactorStatusResponse> {
  return apiGet<TwoFactorStatusResponse>('/auth/2fa/status');
}

export async function send2faSetupCode(payload: {
  channel: 'email' | 'whatsapp';
  preferred_channel: 'email' | 'whatsapp' | 'ask';
  whatsapp_number?: string;
}) {
  return apiPost<{ ok: boolean; otp_id: string; masked_destination: string; cooldown_seconds: number }>(
    '/auth/2fa/setup/send',
    payload
  );
}

export async function confirm2faSetupCode(otp_id: string, code: string): Promise<TwoFactorStatusResponse> {
  return apiPost<TwoFactorStatusResponse>('/auth/2fa/setup/confirm', { otp_id, code });
}

export async function disable2fa(current_password: string): Promise<TwoFactorStatusResponse> {
  return apiPost<TwoFactorStatusResponse>('/auth/2fa/disable', { current_password });
}

export async function send2faLoginCode(challenge_token: string, channel: 'email' | 'whatsapp') {
  return apiPost<{ ok: boolean; otp_id: string; masked_destination: string; cooldown_seconds: number }>(
    '/auth/2fa/login/send',
    { challenge_token, channel }
  );
}

export async function verify2faLoginCode(otp_id: string, code: string): Promise<AuthLoginResponse> {
  return apiPost<AuthLoginResponse>('/auth/2fa/login/verify', { otp_id, code });
}