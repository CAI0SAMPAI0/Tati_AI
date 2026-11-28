export interface RouteSeoConfig {
  title: string;
  description: string;
  canonicalPath: string;
  robots?: string;
  ogType?: string;
  structuredData?: Record<string, unknown> | null;
}

const SITE_ORIGIN = 'https://tati-ai.vercel.app';
const DEFAULT_OG_IMAGE = `${SITE_ORIGIN}/images/og-tati-ai.png`;

const DEFAULT_PUBLIC_ROBOTS =
  'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1';
const PRIVATE_ROBOTS = 'noindex, nofollow';

export const ROUTE_SEO_MAP: Record<string, RouteSeoConfig> = {
  landing: {
    title: "Teacher Tati AI — Plataforma de Inglês com IA 24/7 e Teste CEFR Grátis | Taty's English Class",
    description:
      'Pratique inglês 24/7 com a Teacher Tati AI: conversação por voz e texto, avaliação de pronúncia (US e UK), correção gramatical gentil, flashcards SRS, teste de nivelamento CEFR gratuito (A1 a B2) com relatório em PDF e materiais didáticos.',
    canonicalPath: '/',
    robots: DEFAULT_PUBLIC_ROBOTS,
  },
  'cefr-test': {
    title: "Teste de Nivelamento de Inglês CEFR Gratuito (A1–B2) com PDF | Teacher Tati AI",
    description:
      'Descubra seu nível real de inglês no padrão internacional CEFR (A1, A2, B1 ou B2) gratuitamente e sem login prévio. Responda por texto ou voz e receba relatório diagnóstico completo em PDF por e-mail.',
    canonicalPath: '/cefr-test',
    robots: DEFAULT_PUBLIC_ROBOTS,
    structuredData: {
      '@context': 'https://schema.org',
      '@type': 'Quiz',
      name: 'Teste de Nivelamento de Inglês CEFR Gratuito (A1 a B2)',
      description:
        'Avaliação adaptativa interativa com a Teacher Tati AI para mapear seu nível real de inglês (A1, A2, B1 ou B2) por texto ou microfone, com emissão de relatório diagnóstico em PDF.',
      url: `${SITE_ORIGIN}/cefr-test`,
      inLanguage: ['pt-BR', 'en'],
      educationalAlignment: {
        '@type': 'AlignmentObject',
        alignmentType: 'educationalLevel',
        educationalFramework: 'CEFR',
        targetName: 'A1-B2',
      },
      isAccessibleForFree: true,
      provider: {
        '@type': 'EducationalOrganization',
        '@id': `${SITE_ORIGIN}/#organization`,
        name: "TATY'S ENGLISH CLASS",
      },
    },
  },
  'hub-catalog': {
    title: "Taty's Materials — Catálogo de E-books e Materiais de Inglês | Teacher Tati AI",
    description:
      "Explore e-books, apostilas, planners e exercícios de inglês organizados por tema e nível CEFR criados pela Teacher Tatiana Duarte (TATY'S ENGLISH CLASS).",
    canonicalPath: '/activities/hub',
    robots: DEFAULT_PUBLIC_ROBOTS,
  },
  privacy: {
    title: "Política de Privacidade e LGPD | Teacher Tati AI — Taty's English Class",
    description:
      "Conheça como a TATY'S ENGLISH CLASS (Teacher Tati AI) protege seus dados pessoais em conformidade com a Lei Geral de Proteção de Dados (LGPD — Lei nº 13.709/2018).",
    canonicalPath: '/privacy',
    robots: DEFAULT_PUBLIC_ROBOTS,
  },
  login: {
    title: "Entrar na Plataforma | Teacher Tati AI",
    description:
      "Acesse sua conta na Teacher Tati AI para praticar conversação em inglês com IA, revisar flashcards SRS e acompanhar seu progresso CEFR.",
    canonicalPath: '/login',
    robots: PRIVATE_ROBOTS,
  },
  register: {
    title: "Criar Conta Gratuita | Teacher Tati AI",
    description:
      "Crie sua conta na Teacher Tati AI e comece a praticar inglês com inteligência artificial 24/7.",
    canonicalPath: '/register',
    robots: PRIVATE_ROBOTS,
  },
  'reset-password': {
    title: "Redefinir Senha | Teacher Tati AI",
    description: "Recupere o acesso à sua conta na plataforma Teacher Tati AI.",
    canonicalPath: '/reset-password',
    robots: PRIVATE_ROBOTS,
  },
};

function upsertMeta(attr: 'name' | 'property', key: string, content: string): void {
  let tag = document.head.querySelector(`meta[${attr}="${key}"]`) as HTMLMetaElement | null;
  if (!tag) {
    tag = document.createElement('meta');
    tag.setAttribute(attr, key);
    document.head.appendChild(tag);
  }
  tag.setAttribute('content', content);
}

function upsertCanonical(href: string): void {
  let link = document.head.querySelector('link[rel="canonical"]') as HTMLLinkElement | null;
  if (!link) {
    link = document.createElement('link');
    link.setAttribute('rel', 'canonical');
    document.head.appendChild(link);
  }
  link.setAttribute('href', href);
}

function upsertDynamicJsonLd(data: Record<string, unknown> | null | undefined): void {
  const existing = document.head.querySelector('script[data-seo-dynamic="route"]');
  if (!data) {
    existing?.remove();
    return;
  }
  const script = existing || document.createElement('script');
  script.setAttribute('type', 'application/ld+json');
  script.setAttribute('data-seo-dynamic', 'route');
  script.textContent = JSON.stringify(data);
  if (!existing) {
    document.head.appendChild(script);
  }
}

export function applyRouteSeo(routeName: string | symbol | null | undefined, path: string, isPublic: boolean): void {
  if (typeof document === 'undefined') return;

  const key = typeof routeName === 'string' ? routeName : '';
  const config: RouteSeoConfig = ROUTE_SEO_MAP[key] || {
    title: "Teacher Tati AI — Plataforma de Inglês com IA",
    description:
      "Pratique inglês 24/7 com Inteligência Artificial humanizada, pronúncia US/UK e flashcards SRS na TATY'S ENGLISH CLASS.",
    canonicalPath: path || '/',
    robots: isPublic ? DEFAULT_PUBLIC_ROBOTS : PRIVATE_ROBOTS,
  };

  const canonicalUrl = `${SITE_ORIGIN}${config.canonicalPath}`;
  const robots = config.robots || (isPublic ? DEFAULT_PUBLIC_ROBOTS : PRIVATE_ROBOTS);

  document.title = config.title;
  upsertMeta('name', 'description', config.description);
  upsertMeta('name', 'robots', robots);
  upsertMeta('name', 'googlebot', robots);
  upsertCanonical(canonicalUrl);

  upsertMeta('property', 'og:type', config.ogType || 'website');
  upsertMeta('property', 'og:url', canonicalUrl);
  upsertMeta('property', 'og:title', config.title);
  upsertMeta('property', 'og:description', config.description);
  upsertMeta('property', 'og:image', DEFAULT_OG_IMAGE);

  upsertMeta('name', 'twitter:title', config.title);
  upsertMeta('name', 'twitter:description', config.description);
  upsertMeta('name', 'twitter:image', DEFAULT_OG_IMAGE);

  upsertDynamicJsonLd(config.structuredData);
}
