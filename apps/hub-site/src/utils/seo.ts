import type { CatalogMaterial } from '@/lib/catalog';
import { categoryLabel, normalizeCategory, resolvePrice } from '@/lib/catalog';

const HUB_ORIGIN = 'https://tati-hub.vercel.app';
const DEFAULT_OG_IMAGE = `${HUB_ORIGIN}/images/og-tati-hub.png`;
const PUBLIC_ROBOTS =
  'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1';
const PRIVATE_ROBOTS = 'noindex, nofollow';

interface HubRouteSeo {
  title: string;
  description: string;
  canonicalPath: string;
  robots: string;
}

const HUB_ROUTE_SEO: Record<string, HubRouteSeo> = {
  materiais: {
    title: "Taty's Materials — E-books, Apostilas e Materiais de Inglês CEFR | Taty's English Class",
    description:
      "Catálogo oficial Taty's Materials da TATY'S ENGLISH CLASS: e-books, apostilas, planners e exercícios de Grammar, Speaking, Travel, Business, Vocabulary e Writing criados pela Teacher Tatiana Duarte.",
    canonicalPath: '/materiais',
    robots: PUBLIC_ROBOTS,
  },
  'meus-materiais': {
    title: "Meus Materiais | Taty's Materials",
    description: "Acesse sua biblioteca pessoal de e-books e materiais adquiridos no Taty's Materials.",
    canonicalPath: '/meus-materiais',
    robots: PRIVATE_ROBOTS,
  },
  pedidos: {
    title: "Meus Pedidos | Taty's Materials",
    description: "Consulte o histórico de compras e status de liberação dos seus materiais de inglês.",
    canonicalPath: '/pedidos',
    robots: PRIVATE_ROBOTS,
  },
  'ler-material': {
    title: "Leitor Protegido | Taty's Materials",
    description: "Leitura online protegida de material didático exclusivo da TATY'S ENGLISH CLASS.",
    canonicalPath: '/materiais',
    robots: PRIVATE_ROBOTS,
  },
  login: {
    title: "Entrar | Taty's Materials",
    description: "Faça login para acessar sua biblioteca e descontos de aluno no Taty's Materials.",
    canonicalPath: '/login',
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

export function applyHubRouteSeo(routeName: string | symbol | null | undefined): void {
  if (typeof document === 'undefined') return;
  const key = typeof routeName === 'string' ? routeName : 'materiais';
  const cfg = HUB_ROUTE_SEO[key] || HUB_ROUTE_SEO.materiais;
  const canonicalUrl = `${HUB_ORIGIN}${cfg.canonicalPath}`;

  document.title = cfg.title;
  upsertMeta('name', 'description', cfg.description);
  upsertMeta('name', 'robots', cfg.robots);
  upsertMeta('name', 'googlebot', cfg.robots);
  upsertCanonical(canonicalUrl);

  upsertMeta('property', 'og:url', canonicalUrl);
  upsertMeta('property', 'og:title', cfg.title);
  upsertMeta('property', 'og:description', cfg.description);
  upsertMeta('property', 'og:image', DEFAULT_OG_IMAGE);

  upsertMeta('name', 'twitter:title', cfg.title);
  upsertMeta('name', 'twitter:description', cfg.description);
  upsertMeta('name', 'twitter:image', DEFAULT_OG_IMAGE);

  if (key !== 'materiais') {
    document.head.querySelector('script[data-seo-dynamic="catalog"]')?.remove();
  }
}

export function syncCatalogStructuredData(items: CatalogMaterial[]): void {
  if (typeof document === 'undefined') return;
  const existing = document.head.querySelector('script[data-seo-dynamic="catalog"]');
  if (!items || !items.length) {
    existing?.remove();
    return;
  }

  const itemListElement = items.slice(0, 40).map((item, idx) => {
    const price = resolvePrice(item, null);
    const cat = categoryLabel(normalizeCategory(item.category));
    return {
      '@type': 'ListItem',
      position: idx + 1,
      item: {
        '@type': 'Product',
        name: item.title,
        description:
          (item.description || '').trim() ||
          `Material didático de inglês (${cat}) desenvolvido pela Teacher Tatiana Duarte na TATY'S ENGLISH CLASS.`,
        category: `Inglês — ${cat}`,
        image: item.thumbnail_url || DEFAULT_OG_IMAGE,
        brand: {
          '@type': 'Brand',
          name: "Taty's Materials",
        },
        offers: {
          '@type': 'Offer',
          price: Number(price || 0).toFixed(2),
          priceCurrency: 'BRL',
          availability: 'https://schema.org/InStock',
          url: `${HUB_ORIGIN}/materiais`,
        },
      },
    };
  });

  const schema = {
    '@context': 'https://schema.org',
    '@type': 'ItemList',
    name: "Catálogo Taty's Materials — Materiais Didáticos de Inglês",
    url: `${HUB_ORIGIN}/materiais`,
    numberOfItems: items.length,
    itemListElement,
  };

  const script = existing || document.createElement('script');
  script.setAttribute('type', 'application/ld+json');
  script.setAttribute('data-seo-dynamic', 'catalog');
  script.textContent = JSON.stringify(schema);
  if (!existing) {
    document.head.appendChild(script);
  }
}
