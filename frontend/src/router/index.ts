import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router';
import { useAuthStore } from '../stores/auth';
import { canAccessDashboard, canAccessPlans } from '../utils';
import { applyRouteSeo } from '../utils/seo';
import { API_BASE } from '../api/client';

const routes: RouteRecordRaw[] = [
  // Landing page pública e teste de nivelamento CEFR
  {
    path: '/',
    name: 'landing',
    component: () => import('../views/public/LandingView.vue'),
    meta: { public: true },
  },
  {
    path: '/cefr-test',
    name: 'cefr-test',
    component: () => import('../views/public/CefrTestView.vue'),
    meta: { public: true },
  },
  {
    path: '/teste-cefr',
    redirect: '/cefr-test',
  },

  // Rotas de autenticação
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/auth/LoginView.vue'),
    meta: { public: true },
  },
  {
    path: '/register',
    name: 'register',
    component: () => import('../views/auth/LoginView.vue'),
    meta: { public: true },
  },
  {
    path: '/reset-password',
    name: 'reset-password',
    component: () => import('../views/auth/ResetPasswordView.vue'),
    meta: { public: true },
  },
  {
    path: '/privacy',
    name: 'privacy',
    component: () => import('../views/public/PrivacyView.vue'),
    meta: { public: true },
  },
  {
    path: '/politica-de-privacidade',
    redirect: '/privacy',
  },
  {
    path: '/auth/callback',
    name: 'auth-callback',
    component: () => import('../views/auth/LoginView.vue'),
    meta: { public: true },
  },
  {
    path: '/auth/google/callback',
    name: 'auth-google-callback',
    component: () => import('../views/auth/LoginView.vue'),
    meta: { public: true },
  },

  // Catálogo público de materiais e atividades
  {
    path: '/activities/hub',
    name: 'hub-catalog',
    component: () => import('../views/hub/HubCatalogView.vue'),
    meta: { public: true },
  },

  // Rotas Autenticadas em Tela Cheia (SEM Sidebar e SEM Topbar de troféus)
  {
    path: '/pronunciation',
    name: 'pronunciation',
    component: () => import('../views/pronunciation/PronunciationView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/pronunciation-reader',
    name: 'pronunciation-reader',
    component: () => import('../views/pronunciation/PronunciationView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/voice',
    name: 'voice',
    component: () => import('../views/voice/VoiceView.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/voice-only',
    name: 'voice-only',
    component: () => import('../views/voice/VoiceOnlyView.vue'),
    meta: { requiresAuth: true },
  },

  // Rotas autenticadas da aplicação (com sidebar e cabeçalho)
  {
    path: '/',
    component: () => import('../components/layout/AuthenticatedLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: 'chat',
        name: 'chat',
        component: () => import('../views/chat/ChatView.vue'),
      },
      {
        path: 'competitions',
        name: 'competitions',
        component: () => import('../views/competitions/CompetitionsView.vue'),
      },
      {
        path: 'exams',
        name: 'exams',
        component: () => import('../views/exams/ExamsDashboardView.vue'),
      },
      {
        path: 'exams/doing',
        name: 'exams-doing',
        component: () => import('../views/exams/ExamsDoingView.vue'),
      },
      {
        path: 'activities',
        name: 'activities',
        component: () => import('../views/activities/ActivitiesView.vue'),
      },
      {
        path: 'activities/hub/:id/ler',
        alias: ['reader/:id', 'hub/:id/ler'],
        name: 'hub-reader',
        component: () => import('../views/hub/ProtectedReaderView.vue'),
      },
      {
        path: 'activities/hub/meus-materiais',
        alias: ['meus-materiais', 'my-materials'],
        name: 'hub-my-materials',
        component: () => import('../views/hub/MyMaterialsView.vue'),
      },
      {
        path: 'activities/hub/pedidos',
        alias: ['pedidos', 'orders'],
        name: 'hub-orders',
        component: () => import('../views/hub/OrdersView.vue'),
      },
      {
        path: 'dashboard',
        name: 'dashboard',
        component: () => import('../views/dashboard/DashboardView.vue'),
      },
      {
        path: 'profile',
        name: 'profile',
        component: () => import('../views/profile/ProfileView.vue'),
      },
      {
        path: 'history',
        name: 'history',
        component: () => import('../views/history/HistoryView.vue'),
      },
      {
        path: 'progress',
        name: 'progress',
        component: () => import('../views/progress/ProgressView.vue'),
      },
      {
        path: 'goals',
        name: 'goals',
        component: () => import('../views/goals/GoalsView.vue'),
      },
      {
        path: 'flashcards/:id',
        name: 'flashcards-player',
        component: () => import('../views/flashcards/FlashcardsPlayerView.vue'),
      },
      {
        path: 'listenings',
        name: 'listenings',
        component: () => import('../views/listenings/ListeningsView.vue'),
      },
      {
        path: 'listenings/:id',
        name: 'listening-detail',
        component: () => import('../views/listenings/ListeningDetailView.vue'),
      },
      {
        path: 'vocab',
        name: 'vocab',
        component: () => import('../views/vocab/VocabView.vue'),
      },
      {
        path: 'vocab/review',
        name: 'vocab-review',
        component: () => import('../views/vocab/VocabReviewView.vue'),
      },
      {
        path: 'achievements',
        name: 'achievements',
        component: () => import('../views/achievements/AchievementsView.vue'),
      },
      {
        path: 'activities/achievements/my',
        redirect: '/achievements',
      },
      {
        path: 'settings',
        name: 'settings',
        component: () => import('../views/settings/SettingsView.vue'),
      },
      {
        path: 'payment',
        name: 'payment',
        redirect: '/profile?tab=plans',
      },
      {
        path: 'plans',
        alias: ['planos'],
        name: 'plans',
        redirect: '/profile?tab=plans',
      },
      {
        path: 'receipt',
        name: 'receipt',
        component: () => import('../views/payment/ReceiptView.vue'),
      },
      {
        path: 'shop',
        name: 'shop',
        component: () => import('../views/shop/ShopView.vue'),
      },
      {
        path: ':pathMatch(.*)*',
        name: 'not-found',
        component: () => import('../views/NotFoundView.vue'),
      },
    ],
  },
];

export function isApkOrStandalone(): boolean {
  if (typeof window === 'undefined') return false;

  // 1. Ponte Flutter InAppWebView nativa do APK
  const w = window as any;
  if (w.flutter_inappwebview || w.isFlutterApp || w.FlutterBridge) {
    try {
      localStorage.setItem('is_apk', '1');
    } catch {}
    return true;
  }

  // 2. Assinatura real de WebView Android (apenas '; wv)') ou App nativo TatiAI/Flutter
  // Evita falso positivo em navegadores móveis comuns (Samsung Internet, Opera, Xiaomi, Edge)
  const ua = navigator.userAgent || '';
  if (
    /;\s*wv\)/i.test(ua) ||
    /TatiAI|Flutter|InAppWebView|TatiApp/i.test(ua)
  ) {
    try {
      localStorage.setItem('is_apk', '1');
    } catch {}
    return true;
  }

  // 3. Parâmetros explícitos de URL (?apk, ?apk=1, ?source=apk, ?source=pwa, ?mode=standalone)
  if (window.location.search) {
    try {
      const params = new URLSearchParams(window.location.search);
      if (
        params.has('apk') ||
        params.get('source') === 'apk' ||
        params.get('source') === 'pwa' ||
        params.get('mode') === 'standalone' ||
        params.get('mode') === 'pwa'
      ) {
        try {
          localStorage.setItem('is_apk', '1');
        } catch {}
        return true;
      }
    } catch {}
  }

  // 4. Standalone PWA / TWA instalada de fato
  const isStandaloneDisplay =
    (typeof window.matchMedia === 'function' && window.matchMedia('(display-mode: standalone)').matches) ||
    Boolean((navigator as any).standalone) ||
    Boolean(document.referrer && document.referrer.includes('android-app://'));
  if (isStandaloneDisplay) {
    try {
      localStorage.setItem('is_pwa', '1');
    } catch {}
    return true;
  }

  // 5. Se está em aba normal de navegador (não-standalone e não-WebView), limpa flags antigas
  // que possam ter sido gravadas por falso positivo anterior de User-Agent em celulares Android
  try {
    localStorage.removeItem('is_apk');
    localStorage.removeItem('is_pwa');
    localStorage.removeItem('app_source');
  } catch {}

  return false;
}

export const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 };
  },
});

router.beforeEach((to, from, next) => {
  if (
    (to.path === '/auth/google/callback' || to.path === '/auth/callback') &&
    (to.query.code || to.query.error) &&
    !to.query.token
  ) {
    const apiBase = API_BASE.replace(/\/+$/, '');
    if (apiBase && typeof window !== 'undefined') {
      window.location.replace(`${apiBase}/auth/google/callback${window.location.search}`);
      return;
    }
  }
  const authStore = useAuthStore();

  if (!authStore.isLoaded) {
    authStore.init();
  }

  // Intercepta tokens de autenticação Google OAuth apenas nas rotas de login/callback OAuth.
  // NUNCA interceptar /reset-password?token=... pois ali o parâmetro token é o token de redefinição de senha!
  const isOAuthRoute =
    to.path === '/login' ||
    to.path === '/auth/callback' ||
    to.path === '/auth/google/callback';
  let token = isOAuthRoute ? (to.query.token as string | undefined) : undefined;
  let refreshToken = isOAuthRoute ? (to.query.refresh_token as string | undefined) : undefined;
  let userParam = isOAuthRoute ? (to.query.user as string | undefined) : undefined;

  if (isOAuthRoute && !token && typeof window !== 'undefined' && window.location.search) {
    try {
      const searchParams = new URLSearchParams(window.location.search);
      token = searchParams.get('token') || undefined;
      refreshToken = searchParams.get('refresh_token') || undefined;
      userParam = searchParams.get('user') || undefined;
    } catch (_) {}
  }

  if (token && isOAuthRoute) {
    let userObj: any = null;
    try {
      if (userParam) {
        try {
          userObj = JSON.parse(userParam);
        } catch {
          userObj = JSON.parse(decodeURIComponent(userParam));
        }
      }
    } catch (_) {}

    authStore.setSession(token, userObj || { username: 'student' }, refreshToken);

    if (typeof window !== 'undefined') {
      window.history.replaceState({}, '', to.path);
    }

    const isHub = to.query.access === 'hub' || (typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('access') === 'hub');
    if (isHub || userObj?.is_hub_only) {
      window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
      return;
    }

    return next('/chat');
  }

  // Proteção APK e PWA Standalone:
  // Se o usuário estiver usando pelo APK (Android WebView, Flutter InAppWebView, etc.),
  // NUNCA exibe a landing page (/). Redireciona sempre para /chat se autenticado, ou /login se não.
  if (to.path === '/' && isApkOrStandalone()) {
    return next(authStore.isAuthenticated ? '/chat' : '/login');
  }

  // Usuário autenticado na web comum acessando a raiz (/) também vai direto para /chat
  if (to.path === '/' && authStore.isAuthenticated) {
    return next('/chat');
  }

  const isPublic = to.matched.some((record) => record.meta.public);

  if (to.path === '/login' && authStore.isAuthenticated) {
    return next('/chat');
  }

  if (!isPublic && !authStore.isAuthenticated) {
    return next('/login');
  }

  // Proteção estrita da área de Planos/Pagamentos (somente caio.sampaio e programador)
  if (
    to.path === '/plans' ||
    to.path === '/planos' ||
    to.path === '/payment' ||
    (to.path === '/profile' && to.query.tab === 'plans')
  ) {
    if (!authStore.isAuthenticated || !canAccessPlans(authStore.user)) {
      return next(to.path === '/profile' ? '/profile' : '/chat');
    }
  }

  // Proteção estrita do Dashboard para professores/administradores
  if (to.path === '/dashboard' || to.path.startsWith('/dashboard/') || to.name === 'dashboard') {
    if (!authStore.isAuthenticated || !canAccessDashboard(authStore.user)) {
      return next('/chat');
    }
  }


  next();
});

router.afterEach((to) => {
  const isPublic = to.matched.some((record) => record.meta.public);
  applyRouteSeo(to.name, to.path, isPublic);
});


// Recuperação automática contra falhas de carregamento de chunks dinâmicos (ex: novos deploys no Vercel)
router.onError((error: any, to) => {
  const errorMessage = String(error?.message || error || '');
  const errorName = String(error?.name || '');

  const isChunkError =
    errorMessage.includes('Failed to fetch dynamically imported module') ||
    errorMessage.includes('Loading chunk') ||
    errorMessage.includes('Importing a module script failed') ||
    errorName === 'ChunkLoadError';

  if (isChunkError && typeof window !== 'undefined') {
    console.warn('[Router] Falha no carregamento dinâmico de rota. Recarregando destino:', to?.fullPath);
    const targetUrl = to?.fullPath || window.location.href;
    const reloadKey = 'chunk_reload_' + targetUrl;
    const lastReload = sessionStorage.getItem(reloadKey);
    const now = Date.now();
    if (!lastReload || now - Number(lastReload) > 5000) {
      sessionStorage.setItem(reloadKey, String(now));
      window.location.assign(targetUrl);
    }
  }
});

export default router;