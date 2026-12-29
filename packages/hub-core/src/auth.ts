import { apiGet, apiPost, resolveApiBase } from './client';
import { HUB_ENDPOINTS } from './endpoints';
import type {
  AuthLoginResponse,
  AuthLoginResult,
  RegisterPayload,
  RegisterResponse,
  TwoFactorChannel,
  TwoFactorSendResponse,
  User,
} from './types';

export async function loginWithCredentials(
  identifier: string,
  password: string,
): Promise<{ ok: boolean; status: number; data: AuthLoginResult }> {
  const form = new URLSearchParams();
  form.append('username', identifier);
  form.append('password', password);
  return apiPost<AuthLoginResult>(HUB_ENDPOINTS.AUTH_LOGIN, form, { auth: false });
}

export async function loginWithGoogle(
  credential: string,
  isHubOnly: boolean = false,
): Promise<{ ok: boolean; status: number; data: AuthLoginResult }> {
  return apiPost<AuthLoginResult>(
    HUB_ENDPOINTS.AUTH_GOOGLE,
    { credential, is_hub_only: isHubOnly },
    { auth: false },
  );
}

export async function send2faLoginCode(
  challengeToken: string,
  channel: TwoFactorChannel,
): Promise<{ ok: boolean; status: number; data: TwoFactorSendResponse }> {
  return apiPost<TwoFactorSendResponse>(
    HUB_ENDPOINTS.AUTH_2FA_LOGIN_SEND,
    { challenge_token: challengeToken, channel },
    { auth: false },
  );
}

export async function verify2faLoginCode(
  otpId: string,
  code: string,
): Promise<{ ok: boolean; status: number; data: AuthLoginResponse }> {
  return apiPost<AuthLoginResponse>(
    HUB_ENDPOINTS.AUTH_2FA_LOGIN_VERIFY,
    { otp_id: otpId, code },
    { auth: false },
  );
}

export function getGoogleLoginRedirectUrl(origin: string, isHub: boolean = true): string {
  const base = resolveApiBase().replace(/\/+$/, '');
  const params = new URLSearchParams();
  if (origin) params.set('origin', origin);
  if (isHub) params.set('access', 'hub');
  return `${base}${HUB_ENDPOINTS.AUTH_GOOGLE_LOGIN}?${params.toString()}`;
}

export async function registerUser(
  payload: RegisterPayload,
): Promise<{ ok: boolean; status: number; data: RegisterResponse }> {
  return apiPost<RegisterResponse>(HUB_ENDPOINTS.AUTH_REGISTER, payload, { auth: false });
}

export async function fetchProfile(): Promise<User> {
  return apiGet<User>(HUB_ENDPOINTS.PROFILE);
}

export async function recordConsent(payload: {
  accepted_terms: boolean;
  parental_consent: boolean;
}): Promise<User> {
  const res = await apiPost<User>('/auth/consent', payload);
  return res.data;
}
