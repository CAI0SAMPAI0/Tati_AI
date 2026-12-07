<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import { RouterLink, useRouter } from 'vue-router';
import { isApkOrStandalone } from '@/router';
import {
  ArrowRight,
  Check,
  Volume2,
  BookOpen,
  MessageSquare,
  Menu,
  X,
  Loader2,
  Sparkles,
  ExternalLink,
  LogIn,
} from 'lucide-vue-next';

const router = useRouter();
const mobileOpen = ref(false);
const isRedirecting = ref(false);
const isScrolled = ref(false);
const selectedAccent = ref<'US' | 'UK'>('US');
const logoError = ref(false);
const teacherPhotoError = ref(false);
const HUB_URL = 'https://tati-hub.vercel.app/';
const INSTAGRAM_URL = 'https://www.instagram.com/tatys_englishclass/';
const SUPPORT_EMAIL = 'tatyhubsystem@gmail.com';

const NAV_LINKS = [
  { label: 'Teste CEFR', href: '#cefr', external: false },
  { label: 'O Método', href: '#metodo', external: false },
  { label: 'Recursos', href: '#recursos', external: false },
  { label: "Taty's Materials", href: HUB_URL, external: true },
  { label: 'Dúvidas', href: '#duvidas', external: false },
];

const STATS = [
  { value: '+2.000', label: 'Mensagens e práticas didáticas' },
  { value: '4 Níveis', label: 'Mapeamento oficial CEFR (A1–B2)' },
  { value: '24/7', label: 'Disponível sem restrições' },
  { value: 'PDF', label: 'Relatório diagnóstico por e-mail' },
];

const CEFR_LEVELS = [
  {
    step: '01',
    code: 'A1',
    name: 'Iniciante',
    accent: '#63c59c',
    desc: 'Expressões básicas do cotidiano e necessidades imediatas.',
    tag: 'Fundamentos & apresentações',
  },
  {
    step: '02',
    code: 'A2',
    name: 'Básico',
    accent: '#7ea6b8',
    desc: 'Comunicação em tarefas simples e rotineiras do dia a dia.',
    tag: 'Rotina & passado simples',
  },
  {
    step: '03',
    code: 'B1',
    name: 'Intermediário',
    accent: '#c39acc',
    desc: 'Pontos principais em situações de viagem e trabalho.',
    tag: 'Experiências & opiniões',
  },
  {
    step: '04',
    code: 'B2',
    name: 'Independente',
    accent: '#e08db8',
    desc: 'Textos complexos e fluência com falantes nativos.',
    tag: 'Argumentação & fluência',
  },
];

const FEATURES = [
  {
    index: '01',
    kind: 'Fala & Compreensão',
    accent: '#7ea6b8',
    icon: Volume2,
    title: 'Áudio & Pronúncia Natural',
    desc: 'Ouça pronúncia britânica ou americana nativa e envie seus próprios áudios. A Teacher Tati avalia ritmo, fluência e clareza da sua fala em tempo real.',
    steps: ['US', 'UK', 'Voz', 'Feedback'],
    bullets: [
      'Sotaque americano (US) e britânico (UK) e muitos outros',
      'Envio de áudio direto pelo microfone',
      'Avaliação imediata de clareza e ritmo',
    ],
    ctaText: 'Testar com áudio agora',
    to: '/cefr-test',
    external: false,
    highlight: false,
  },
  {
    index: '02',
    kind: 'Feedback Pedagógico',
    accent: '#c39acc',
    icon: MessageSquare,
    title: 'Correção Gramatical Gentil',
    desc: 'Errar faz parte do aprendizado. A IA detecta seus desvios e explica o porquê de cada correção de maneira construtiva e didática, sem julgamentos.',
    steps: ['Fala', 'Análise', 'Dica', 'Prática'],
    bullets: [
      'Explicação clara do porquê de cada ajuste',
      'Conversas interativas 24 horas por dia',
      'Ambiente acolhedor e livre de julgamentos',
    ],
    ctaText: 'Criar conta e praticar',
    to: '/login?tab=register',
    external: false,
    highlight: false,
  },
  {
    index: '03',
    kind: 'Acervo Estruturado',
    accent: '#e08db8',
    icon: BookOpen,
    title: 'Hub de Materiais & SRS',
    desc: 'Revise vocabulário com o algoritmo de Repetição Espaçada, acesse exercícios práticos e e-books didáticos organizados por nível CEFR.',
    steps: ['SRS', 'E-books', 'A1–B2', 'Revisão'],
    bullets: [
      'Flashcards com Repetição Espaçada (SRS)',
      'E-books e apostilas organizados por CEFR',
      'Exercícios práticos integrados à rotina',
    ],
    ctaText: 'Acessar Catálogo de Materiais',
    to: HUB_URL,
    external: true,
    highlight: true,
  },
];

const HERO_CHECKS = [
  'Teste sem login prévio',
  'Relatório completo em PDF',
  'Padrão CEFR (A1 a B2)',
];

const FAQS = [
  {
    q: 'O Teste de Nivelamento CEFR é realmente gratuito e sem login?',
    a: 'Sim. Você inicia a avaliação imediatamente com a Teacher Tati AI sem precisar criar conta antes. Ao finalizar, basta informar seu nome e e-mail para receber o relatório completo em PDF.',
  },
  {
    q: 'Posso praticar usando o microfone no computador ou celular?',
    a: 'Sim. Tanto no Teste CEFR quanto dentro da plataforma você pode responder digitando ou gravando sua voz em inglês, além de alternar entre pronúncia americana (US) e britânica (UK).',
  },
  {
    q: 'Quais níveis do padrão CEFR são avaliados?',
    a: 'O mapeamento cobre os quatro níveis fundamentais do Quadro Comum Europeu de Referência: A1 (Iniciante), A2 (Básico), B1 (Intermediário) e B2 (Independente).',
  },
  {
    q: "O que encontro no Taty's Materials?",
    a: 'No Hub de Materiais você encontra e-books didáticos, atividades práticas e conteúdos estruturados por nível CEFR para complementar sua prática com a Teacher Tati AI e a Repetição Espaçada (SRS).',
  },
  {
    q: 'Meus dados estão protegidos conforme a LGPD?',
    a: 'Sim. A TATY’S ENGLISH CLASS segue rigorosamente a Lei Geral de Proteção de Dados (LGPD). Você pode consultar todos os detalhes na nossa Política de Privacidade.',
  },
];

function handleScroll() {
  isScrolled.value = window.scrollY > 12;
}

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('scroll', handleScroll, { passive: true });
    handleScroll();

    // 1. Limpar parâmetro _v da URL imediatamente caso exista
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.has('_v')) {
        url.searchParams.delete('_v');
        window.history.replaceState({}, '', url.pathname + (url.search ? url.search : ''));
      }
    } catch {}

    // 2. Detecta modo PWA ou APK (Standalone, TWA, WebView)
    const isPwaOrApk = isApkOrStandalone();

    if (isPwaOrApk) {
      try {
        document.cookie = 'is_pwa=1; path=/; max-age=31536000; SameSite=Lax';
      } catch {}
    }

    const token = localStorage.getItem('token');

    // No modo PWA ou APK: NUNCA mostrar a landing page
    if (isPwaOrApk) {
      isRedirecting.value = true;
      router.replace(token ? '/chat' : '/login');
      return;
    }

    // Se o usuário estiver logado na web comum, redireciona sempre para o chat
    if (token) {
      isRedirecting.value = true;
      router.replace('/chat');
      return;
    }
  }
});

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('scroll', handleScroll);
  }
});
</script>

<template>
  <!-- Loading / Redirecting State -->
  <div v-if="isRedirecting" class="min-h-screen bg-[#0f0d17] flex items-center justify-center">
    <Loader2 class="w-8 h-8 text-[#c39acc] animate-spin" />
  </div>

  <!-- Main Landing Page (PycodeBR Design Model) -->
  <div v-else class="lp-root">
    <!-- Top Highlight Bar -->
    <RouterLink class="lp-promo-bar" to="/cefr-test">
      <span class="lp-wrap lp-promo-inner">
        <span class="lp-promo-tag">TESTE CEFR GRATUITO</span>
        <span>
          <b>Descubra seu nível real de inglês (A1 a B2)</b> sem login prévio e receba o relatório em PDF.
        </span>
        <span class="lp-promo-go">
          Iniciar agora
          <ArrowRight :size="15" />
        </span>
      </span>
    </RouterLink>

    <!-- Sticky Header -->
    <header :class="['lp-header', { 'is-scrolled': isScrolled }]">
      <div class="lp-wrap lp-header-inner">
        <RouterLink class="lp-brand" to="/" aria-label="Teacher Tati AI — TATY'S ENGLISH CLASS">
          <div class="lp-brand-logo">
            <img
              v-if="!logoError"
              src="/images/tati_logo.jpg"
              alt="Teacher Tati AI"
              @error="logoError = true"
            />
            <span v-else>T</span>
          </div>
          <span class="lp-brand-text">
            <b>Teacher Tati AI</b>
            <small>TATY'S ENGLISH CLASS</small>
          </span>
        </RouterLink>

        <nav :class="['lp-nav', { 'is-open': mobileOpen }]" aria-label="Navegação principal">
          <template v-for="link in NAV_LINKS" :key="link.label">
            <a
              v-if="link.external"
              :href="link.href"
              target="_blank"
              rel="noopener noreferrer"
              class="lp-nav-link lp-nav-external"
              @click="mobileOpen = false"
            >
              <span>{{ link.label }}</span>
              <ExternalLink :size="13" />
            </a>
            <a
              v-else
              :href="link.href"
              class="lp-nav-link"
              @click="mobileOpen = false"
            >
              {{ link.label }}
            </a>
          </template>

          <div class="lp-nav-actions">
            <RouterLink to="/login" class="lp-btn lp-btn-ghost lp-btn-sm lp-nav-login" @click="mobileOpen = false">
              <LogIn :size="15" />
              <span>Entrar</span>
            </RouterLink>
            <RouterLink to="/login?tab=register" class="lp-btn lp-btn-primary lp-btn-sm lp-nav-cta" @click="mobileOpen = false">
              Criar Conta
            </RouterLink>
          </div>
        </nav>

        <div class="lp-mobile-header-actions">
          <RouterLink to="/login" class="lp-btn lp-btn-ghost lp-btn-sm lp-mobile-login-btn">
            <LogIn :size="15" />
            <span>Entrar</span>
          </RouterLink>
          <button
            type="button"
            class="lp-menu-toggle"
            :aria-expanded="mobileOpen"
            aria-label="Abrir menu de navegação"
            @click="mobileOpen = !mobileOpen"
          >
            <X v-if="mobileOpen" :size="20" />
            <Menu v-else :size="20" />
          </button>
        </div>
      </div>
    </header>

    <main id="conteudo">
      <!-- HERO SECTION -->
      <section class="lp-hero" id="inicio" aria-labelledby="hero-title">
        <div class="lp-hero-grid-bg" aria-hidden="true"></div>
        <div class="lp-wrap lp-hero-inner">
          <div class="lp-hero-copy">
            <p class="lp-eyebrow">
              <Sparkles :size="13" />
              <span>INTELIGÊNCIA ARTIFICIAL HUMANIZADA PARA FLUÊNCIA</span>
            </p>

            <h1 id="hero-title">
              Pratique inglês real com a <span class="lp-accent-text">Teacher Tati&nbsp;AI.</span>
            </h1>

            <p class="lp-hero-lead">
              Destrave sua fala e escrita através de conversas interativas 24 horas por dia.
              Receba correções imediatas de gramática e pronúncia, avalie seu nível CEFR
              oficial e ganhe confiança para falar de verdade.
            </p>

            <div class="lp-hero-actions">
              <RouterLink class="lp-btn lp-btn-primary" to="/cefr-test">
                <span>Fazer Teste CEFR Gratuito</span>
                <ArrowRight :size="17" />
              </RouterLink>
              <RouterLink class="lp-btn lp-btn-ghost" to="/login?tab=register">
                <span>Criar Minha Conta</span>
              </RouterLink>
              <RouterLink class="lp-btn lp-btn-ghost lp-nav-login" to="/login">
                <LogIn :size="16" />
                <span>Entrar</span>
              </RouterLink>
            </div>

            <ul class="lp-hero-checks">
              <li v-for="item in HERO_CHECKS" :key="item">
                <Check :size="14" />
                <span>{{ item }}</span>
              </li>
            </ul>

            <dl class="lp-hero-facts">
              <div v-for="s in STATS" :key="s.value">
                <dt>{{ s.label }}</dt>
                <dd>{{ s.value }}</dd>
              </div>
            </dl>
          </div>

          <!-- Right Column: Interactive PycodeBR-style Session Window -->
          <figure class="lp-hero-window" aria-label="Prévia de sessão interativa com a Teacher Tati AI">
            <div class="lp-code-window">
              <div class="lp-code-bar">
                <div class="lp-dots" aria-hidden="true">
                  <i></i><i></i><i></i>
                </div>
                <span class="lp-window-title">teacher-tati.session</span>
                <div class="lp-accent-switch" role="group" aria-label="Escolher sotaque">
                  <button
                    type="button"
                    :class="{ active: selectedAccent === 'US' }"
                    @click="selectedAccent = 'US'"
                  >
                    US 🇺🇸
                  </button>
                  <button
                    type="button"
                    :class="{ active: selectedAccent === 'UK' }"
                    @click="selectedAccent = 'UK'"
                  >
                    UK 🇬🇧
                  </button>
                </div>
              </div>

              <div class="lp-session-body">
                <div class="lp-session-status">
                  <span class="lp-status-dot"></span>
                  <span>Teacher Tati AI · Online agora para ensinar</span>
                </div>

                <div class="lp-msg lp-msg-tati">
                  <span class="lp-msg-tag">TATI</span>
                  <div>
                    <p class="lp-msg-lead">Hello! Let's practice English!</p>
                    <p>Tell me: what do you usually like to do when you have free time on the weekend?</p>
                  </div>
                </div>

                <div class="lp-msg lp-msg-user">
                  <span class="lp-msg-tag">VOCÊ</span>
                  <p>I usually like reading books and listen music with my friends.</p>
                </div>

                <div class="lp-msg lp-msg-feedback">
                  <span class="lp-msg-tag">DICA</span>
                  <div>
                    <p class="lp-msg-tip-title">Correção gramatical rápida</p>
                    <p>
                      Para manter o paralelismo com <em>reading</em>, use
                      <strong class="lp-highlight-fix">"and listening to music"</strong>.
                      Excelente vocabulário! What kind of books do you enjoy most?
                    </p>
                    <p class="lp-audio-pill">
                      <Volume2 :size="13" />
                      <span>Ouvir pronúncia nativa ({{ selectedAccent === 'US' ? 'en-US' : 'en-GB' }})</span>
                    </p>
                  </div>
                </div>
              </div>

              <div class="lp-terminal">
                <p class="lp-t-cmd">
                  <b>$</b> tati-ai assess --accent {{ selectedAccent === 'US' ? 'en-US' : 'en-GB' }}
                </p>
                <p class="lp-t-row" style="--d: 1">
                  <Check :size="13" />
                  <span>pronúncia</span>
                  <em>áudio nativo {{ selectedAccent }} &amp; microfone em tempo real</em>
                </p>
                <p class="lp-t-row" style="--d: 2">
                  <Check :size="13" />
                  <span>gramática</span>
                  <em>correção gentil com explicação didática</em>
                </p>
                <p class="lp-t-row" style="--d: 3">
                  <Check :size="13" />
                  <span>cefr</span>
                  <em>mapeamento oficial A1, A2, B1 e B2</em>
                </p>
                <RouterLink to="/cefr-test" class="lp-t-row lp-t-done" style="--d: 4">
                  <ArrowRight :size="13" />
                  <span>ao vivo</span>
                  <em>Experimente uma sessão agora →</em>
                </RouterLink>
              </div>
            </div>
          </figure>
        </div>
      </section>

      <!-- CEFR SPOTLIGHT CARD (PycodeBR Dark-Gold Feature Card) -->
      <section class="lp-section lp-spotlight" aria-labelledby="spotlight-title">
        <div class="lp-wrap">
          <article class="lp-spotlight-card">
            <div class="lp-spotlight-copy">
              <p class="lp-spotlight-label">
                <span>DIAGNÓSTICO CEFR GRATUITO</span>
                100% gratuito · sem login prévio
              </p>
              <h2 id="spotlight-title">
                Pronto para saber em qual nível você se encontra?
              </h2>
              <p class="lp-spotlight-desc">
                Nosso teste diagnóstico é conduzido em conversa natural com a Teacher Tati AI.
                Ao finalizar, informe seu nome e e-mail para receber o relatório completo em PDF.
              </p>
              <div class="lp-spotlight-actions">
                <RouterLink class="lp-btn lp-btn-gold" to="/cefr-test">
                  <span>Iniciar Teste CEFR Agora</span>
                  <ArrowRight :size="17" />
                </RouterLink>
              </div>
            </div>

            <div class="lp-spotlight-stack" aria-label="O que está incluído no Teste CEFR">
              <div class="lp-stack-row lp-stack-main">
                <span>01</span>
                <b>Conversa adaptativa com a Teacher Tati AI</b>
                <small>A1–B2</small>
              </div>
              <div class="lp-stack-row lp-stack-main">
                <span>02</span>
                <b>Texto ou Microfone com áudio nativo</b>
                <small>US / UK</small>
              </div>
              <div class="lp-stack-plus" aria-hidden="true">+ incluído gratuitamente</div>
              <div class="lp-stack-row">
                <span>+</span>
                <b>Pontuação detalhada por nível CEFR</b>
              </div>
              <div class="lp-stack-row">
                <span>+</span>
                <b>Relatório diagnóstico completo em PDF por e-mail</b>
              </div>
              <div class="lp-stack-row">
                <span>+</span>
                <b>Criação opcional de conta já configurada no seu nível</b>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- MÉTODO & RECURSOS (PycodeBR 3-Column Formations Cards) -->
      <section class="lp-section" id="metodo" aria-labelledby="metodo-title">
        <div class="lp-wrap" id="recursos">
          <div class="lp-section-head">
            <div>
              <p class="lp-group-title">Metodologia de Alta Performance</p>
              <h2 id="metodo-title">Por que aprender com a Teacher Tati AI?</h2>
            </div>
            <p>
              Combinamos expertise pedagógica com modelos avançados de IA para criar uma
              experiência de aprendizado dinâmica e livre de julgamentos.
            </p>
          </div>

          <div class="lp-formations">
            <article
              v-for="f in FEATURES"
              :key="f.title"
              :class="['lp-formation', { 'lp-formation-elite': f.highlight }]"
              :style="{ '--accent': f.accent }"
            >
              <p class="lp-formation-kind">
                <span>{{ f.index }}</span>
                {{ f.kind }}
              </p>
              <h3>{{ f.title }}</h3>
              <p class="lp-formation-desc">{{ f.desc }}</p>

              <div class="lp-formation-visual" aria-hidden="true">
                <i v-for="step in f.steps" :key="step">{{ step }}</i>
              </div>

              <ul class="lp-formation-list">
                <li v-for="b in f.bullets" :key="b">
                  <Check :size="15" />
                  <span>{{ b }}</span>
                </li>
              </ul>

              <a
                v-if="f.external"
                :href="f.to"
                target="_blank"
                rel="noopener noreferrer"
                :class="['lp-btn', f.highlight ? 'lp-btn-gold' : 'lp-btn-primary']"
              >
                <span>{{ f.ctaText }}</span>
                <ExternalLink :size="16" />
              </a>
              <RouterLink
                v-else
                :to="f.to"
                :class="['lp-btn', f.highlight ? 'lp-btn-gold' : 'lp-btn-primary']"
              >
                <span>{{ f.ctaText }}</span>
                <ArrowRight :size="16" />
              </RouterLink>
            </article>
          </div>
        </div>
      </section>

      <!-- CEFR PROGRESSION PATH (PycodeBR 4-Column Connected Path) -->
      <section class="lp-section lp-path-section" id="cefr" aria-labelledby="cefr-title">
        <div class="lp-wrap">
          <div class="lp-section-head">
            <div>
              <p class="lp-group-title">Quadro Comum Europeu de Referência (CEFR)</p>
              <h2 id="cefr-title">Descubra seu Nível Real de Inglês</h2>
            </div>
            <p>
              Cada nível prepara o seguinte: do vocabulário essencial do cotidiano até a fluência
              independente em viagens, trabalho e conversas com falantes nativos.
            </p>
          </div>

          <ol class="lp-cefr-path">
            <li
              v-for="lvl in CEFR_LEVELS"
              :key="lvl.code"
              class="lp-cefr-card"
              :style="{ '--accent': lvl.accent }"
            >
              <div class="lp-cefr-top">
                <span class="lp-cefr-badge">{{ lvl.code }}</span>
                <span class="lp-cefr-step">{{ lvl.step }}</span>
              </div>
              <h3><span>{{ lvl.code }}</span> · {{ lvl.name }}</h3>
              <p>{{ lvl.desc }}</p>
              <span class="lp-cefr-tag">{{ lvl.tag }}</span>
            </li>
          </ol>

          <div class="lp-path-cta">
            <p>Avaliação adaptativa gratuita do A1 ao B2 com feedback imediato e PDF no e-mail.</p>
            <RouterLink class="lp-btn lp-btn-primary" to="/cefr-test">
              <span>Iniciar Teste CEFR Agora</span>
              <ArrowRight :size="17" />
            </RouterLink>
          </div>
        </div>
      </section>

      <!-- INSTITUCIONAL / A ESCOLA (PycodeBR School & Facts Card with CNPJ) -->
      <section class="lp-section lp-school" id="escola" aria-labelledby="escola-title">
        <div class="lp-wrap lp-school-grid">
          <figure class="lp-school-photo">
            <picture v-if="!teacherPhotoError">
              <source srcset="/images/teacher-tatiana.webp" type="image/webp" />
              <img
                src="/images/teacher-tatiana.jpg"
                alt="Teacher Tatiana Duarte — Fundadora da TATY'S ENGLISH CLASS"
                loading="lazy"
                decoding="async"
                @error="teacherPhotoError = true"
              />
            </picture>
            <img
              v-else-if="!logoError"
              src="/images/tati_logo.jpg"
              alt="TATY'S ENGLISH CLASS — Teacher Tati AI"
              loading="lazy"
              decoding="async"
            />
            <div v-else class="lp-school-fallback">TT</div>
            <figcaption class="lp-school-caption">
              <strong>Teacher Tatiana Duarte</strong>
              <span>Fundadora · @tatys_englishclass</span>
            </figcaption>
          </figure>

          <div class="lp-school-copy">
            <p class="lp-group-title">Institucional</p>
            <h2 id="escola-title">TATY'S ENGLISH CLASS</h2>
            <p>
              Idealizada pela <strong>Teacher Tatiana Duarte</strong>, a TATY'S ENGLISH CLASS une
              ensino de inglês humanizado à inteligência artificial: prática guiada de conversação,
              correção gentil, exercícios de pronúncia e materiais didáticos estruturados pelo padrão
              internacional CEFR.
            </p>

            <dl class="lp-school-stats">
              <div>
                <dt>Práticas didáticas</dt>
                <dd>+2.000</dd>
              </div>
              <div>
                <dt>Níveis CEFR</dt>
                <dd>A1 – B2</dd>
              </div>
              <div>
                <dt>Disponibilidade</dt>
                <dd>24/7</dd>
              </div>
            </dl>

            <dl class="lp-facts-card">
              <div>
                <dt>Instituição</dt>
                <dd>TATY'S ENGLISH CLASS</dd>
              </div>
              <div>
                <dt>CNPJ</dt>
                <dd class="lp-mono">28.748.940/0001-82</dd>
              </div>
              <div>
                <dt>Instagram Oficial</dt>
                <dd>
                  <a :href="INSTAGRAM_URL" target="_blank" rel="noopener noreferrer">
                    @tatys_englishclass
                  </a>
                </dd>
              </div>
              <div>
                <dt>Materiais</dt>
                <dd>
                  <a :href="HUB_URL" target="_blank" rel="noopener noreferrer">
                    Taty's Materials Hub
                  </a>
                </dd>
              </div>
              <div>
                <dt>Suporte</dt>
                <dd>
                  <a :href="`mailto:${SUPPORT_EMAIL}`">{{ SUPPORT_EMAIL }}</a>
                </dd>
              </div>
              <div>
                <dt>Privacidade &amp; LGPD</dt>
                <dd>
                  <RouterLink to="/privacy">Política de Privacidade e Termos de Uso</RouterLink>
                </dd>
              </div>
            </dl>
          </div>
        </div>
      </section>

      <!-- FAQ SECTION (PycodeBR Sticky Accordion) -->
      <section class="lp-section lp-faq" id="duvidas" aria-labelledby="faq-title">
        <div class="lp-wrap lp-faq-grid">
          <div class="lp-section-head lp-faq-head">
            <p class="lp-group-title">Perguntas Frequentes</p>
            <h2 id="faq-title">Dúvidas frequentes</h2>
            <p>
              Comece gratuitamente pelo <RouterLink to="/cefr-test">Teste CEFR</RouterLink> ou acesse
              sua conta em <RouterLink to="/login">Entrar</RouterLink>.
            </p>
          </div>

          <div class="lp-faq-list">
            <details v-for="item in FAQS" :key="item.q">
              <summary>
                <span>{{ item.q }}</span>
                <span class="lp-faq-icon" aria-hidden="true"></span>
              </summary>
              <p>{{ item.a }}</p>
            </details>
          </div>
        </div>
      </section>

      <!-- CLOSING CTA -->
      <section class="lp-section lp-closing" aria-labelledby="closing-title">
        <div class="lp-wrap lp-closing-inner">
          <div class="lp-closing-logo">
            <img v-if="!logoError" src="/images/tati_logo.jpg" alt="Teacher Tati AI" />
            <span v-else>T</span>
          </div>
          <h2 id="closing-title">Pronto para transformar seu aprendizado de inglês?</h2>
          <p>
            Comece pelo teste CEFR gratuito ou crie sua conta para acessar exercícios,
            flashcards e todo o poder da Teacher Tati AI.
          </p>
          <div class="lp-hero-actions lp-closing-actions">
            <RouterLink class="lp-btn lp-btn-primary" to="/cefr-test">
              <span>Fazer Teste CEFR Gratuito</span>
              <ArrowRight :size="17" />
            </RouterLink>
            <RouterLink class="lp-btn lp-btn-ghost" to="/login?tab=register">
              <span>Criar Conta Gratuita</span>
            </RouterLink>
          </div>
        </div>
      </section>
    </main>

    <!-- FOOTER (PycodeBR Structured Footer + Legal CNPJ) -->
    <footer class="lp-footer">
      <div class="lp-wrap lp-footer-grid">
        <div class="lp-footer-brand">
          <RouterLink class="lp-brand" to="/">
            <div class="lp-brand-logo">
              <img v-if="!logoError" src="/images/tati_logo.jpg" alt="Teacher Tati AI" />
              <span v-else>T</span>
            </div>
            <span class="lp-brand-text">
              <b>Teacher Tati AI</b>
              <small>TATY'S ENGLISH CLASS</small>
            </span>
          </RouterLink>
          <p>
            Plataforma de aprendizado de inglês com inteligência artificial humanizada,
            diagnóstico oficial CEFR (A1–B2), prática de áudio e Repetição Espaçada.
          </p>
        </div>

        <nav aria-label="Plataforma">
          <h2>Plataforma</h2>
          <ul>
            <li><RouterLink to="/cefr-test">Teste CEFR Gratuito</RouterLink></li>
            <li><RouterLink to="/login">Entrar</RouterLink></li>
            <li><RouterLink to="/login?tab=register">Criar Conta</RouterLink></li>
          </ul>
        </nav>

        <nav aria-label="Conteúdo">
          <h2>Conteúdo</h2>
          <ul>
            <li><a href="#metodo">O Método</a></li>
            <li><a href="#recursos">Recursos</a></li>
            <li><a href="#cefr">Níveis CEFR (A1–B2)</a></li>
            <li>
              <a :href="HUB_URL" target="_blank" rel="noopener noreferrer">Taty's Materials</a>
            </li>
            <li><RouterLink to="/activities/hub">Catálogo de Atividades</RouterLink></li>
          </ul>
        </nav>

        <nav aria-label="Institucional">
          <h2>Institucional</h2>
          <ul>
            <li><a href="#escola">TATY'S ENGLISH CLASS</a></li>
            <li>
              <a :href="INSTAGRAM_URL" target="_blank" rel="noopener noreferrer">
                Instagram (@tatys_englishclass)
              </a>
            </li>
            <li><a :href="`mailto:${SUPPORT_EMAIL}`">Suporte ({{ SUPPORT_EMAIL }})</a></li>
            <li><a href="#duvidas">Dúvidas Frequentes</a></li>
            <li><RouterLink to="/privacy">Política de Privacidade (LGPD)</RouterLink></li>
          </ul>
        </nav>
      </div>

      <div class="lp-wrap lp-footer-legal">
        <p class="lp-legal-cnpj">TATY'S ENGLISH CLASS · CNPJ 28.748.940/0001-82</p>
        <p>
          © {{ new Date().getFullYear() }} Teacher Tati AI. Todos os direitos reservados.
          Em conformidade com a LGPD.
        </p>
      </div>
    </footer>
  </div>
</template>

<style scoped>
/* Scoped PycodeBR layout model harmonized with Taty's English Class logo (#80567a / #7ea6b8) & system dark theme (#0f0d17 / #825e8a / #e08db8) */
.lp-root {
  --bg: #0f0d17;
  --bg-2: #151220;
  --surface: #1c182a;
  --surface-2: #241f35;
  --line: rgba(195, 154, 204, 0.14);
  --line-2: rgba(195, 154, 204, 0.26);
  --text: #f4eff7;
  --muted: #c2b5cc;
  --soft: #9686a4;
  --brand: #825e8a;
  --brand-logo: #80567a;
  --brand-strong: #9b6fa5;
  --brand-soft: #d5b4dd;
  --rose: #e08db8;
  --teal: #7ea6b8;
  --green: #63c59c;
  --sans: 'Geist', ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
  --mono: 'Geist Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  --wrap: 1200px;
  --header: 72px;
  --radius: 14px;

  min-height: 100vh;
  background: var(--bg);
  color: var(--text);
  font: 400 16px/1.65 var(--sans);
  -webkit-font-smoothing: antialiased;
  overflow-x: clip;
}

.lp-root *,
.lp-root *::before,
.lp-root *::after {
  box-sizing: border-box;
}

.lp-root h1,
.lp-root h2,
.lp-root h3,
.lp-root h4 {
  margin: 0;
  font-weight: 500;
  letter-spacing: -0.025em;
  line-height: 1.12;
  color: var(--text);
}

.lp-wrap {
  width: min(var(--wrap), 100% - 48px);
  margin-inline: auto;
}

/* Promo Bar (Plum-Rose brand gradient matching PycodeBR strip) */
.lp-promo-bar {
  position: relative;
  z-index: 51;
  display: block;
  background: linear-gradient(90deg, #160f1d, #2c1d34 48%, #160f1d);
  border-bottom: 1px solid rgba(213, 180, 221, 0.28);
  color: #e9d7ee;
  text-decoration: none;
  font-size: 13.5px;
}

.lp-promo-inner {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 42px;
  padding: 8px 0;
  text-align: center;
}

.lp-promo-tag {
  flex: none;
  padding: 3px 8px;
  border: 1px solid rgba(224, 141, 184, 0.55);
  border-radius: 6px;
  background: rgba(130, 94, 138, 0.22);
  font: 500 11px/1.2 var(--mono);
  letter-spacing: 0.08em;
  color: var(--rose);
}

.lp-promo-bar b {
  font-weight: 500;
  color: #fff;
}

.lp-promo-go {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--rose);
  white-space: nowrap;
  font-weight: 500;
}

.lp-promo-go svg,
.lp-btn svg {
  transition: transform 0.2s ease;
}

.lp-promo-bar:hover .lp-promo-go svg,
.lp-btn:hover svg {
  transform: translateX(3px);
}

/* Header */
.lp-header {
  position: sticky;
  top: 0;
  z-index: 50;
  height: var(--header);
  background: rgba(15, 13, 23, 0.86);
  border-bottom: 1px solid transparent;
  backdrop-filter: saturate(140%) blur(12px);
  transition: border-color 0.2s, background-color 0.2s;
}

.lp-header.is-scrolled {
  border-bottom-color: var(--line);
  background: rgba(15, 13, 23, 0.94);
}

.lp-header-inner {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}

.lp-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  text-decoration: none;
  color: var(--text);
}

.lp-brand-logo {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid rgba(213, 180, 221, 0.32);
  background: var(--brand-logo);
  display: grid;
  place-items: center;
  flex: none;
  font-weight: 700;
  color: #fff;
}

.lp-brand-logo img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.lp-brand-text {
  display: grid;
  line-height: 1.15;
}

.lp-brand-text b {
  font-weight: 600;
  font-size: 16px;
  letter-spacing: -0.01em;
}

.lp-brand-text small {
  font: 400 10.5px/1.4 var(--mono);
  letter-spacing: 0.05em;
  color: var(--soft);
}

.lp-nav {
  display: flex;
  align-items: center;
  gap: 26px;
}

.lp-nav-link {
  font-size: 14.5px;
  color: var(--muted);
  text-decoration: none;
  transition: color 0.15s;
}

.lp-nav-link:hover {
  color: var(--text);
}

.lp-nav-external {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.lp-nav-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: 6px;
}

.lp-nav-login {
  border-color: rgba(213, 180, 221, 0.45);
  background: rgba(195, 154, 204, 0.14);
  color: #fff;
  font-weight: 600;
}

.lp-nav-login:hover {
  border-color: rgba(224, 141, 184, 0.72);
  background: rgba(195, 154, 204, 0.24);
}

.lp-mobile-header-actions {
  display: none;
  align-items: center;
  gap: 8px;
}

.lp-mobile-login-btn {
  min-height: 38px;
  padding: 0 14px;
  border-color: rgba(213, 180, 221, 0.5);
  background: rgba(195, 154, 204, 0.16);
  color: #fff;
  font-weight: 600;
}

.lp-menu-toggle {
  display: none;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  border-radius: 10px;
  border: 1px solid var(--line-2);
  background: transparent;
  color: var(--text);
  cursor: pointer;
}

/* Buttons */
.lp-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 48px;
  padding: 0 22px;
  border-radius: 10px;
  font: 500 15px/1 var(--sans);
  text-decoration: none;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s, border-color 0.15s, color 0.15s, transform 0.15s, filter 0.15s;
}

.lp-btn-sm {
  min-height: 40px;
  padding: 0 16px;
  font-size: 14px;
}

.lp-btn-primary {
  background: linear-gradient(180deg, #966ea0, #795482);
  color: #fff;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.22),
    0 12px 32px -14px rgba(130, 94, 138, 0.95);
}

.lp-btn-primary:hover {
  background: linear-gradient(180deg, #a67bb1, #845d8e);
}

.lp-btn-ghost {
  border: 1px solid var(--line-2);
  color: var(--text);
  background: rgba(195, 154, 204, 0.04);
}

.lp-btn-ghost:hover {
  border-color: rgba(213, 180, 221, 0.48);
  background: rgba(195, 154, 204, 0.1);
}

.lp-btn-gold {
  background: linear-gradient(180deg, #ec9fc6, #cc73a4);
  color: #1a0d19;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.42),
    0 12px 32px -14px rgba(224, 141, 184, 0.85);
}

.lp-btn-gold:hover {
  background: linear-gradient(180deg, #f3b0d2, #d681b0);
}

/* Hero (Exact PycodeBR grid + radial plum-mauve glow) */
.lp-hero {
  position: relative;
  overflow: hidden;
  padding: 76px 0 96px;
  border-bottom: 1px solid var(--line);
}

.lp-hero-grid-bg {
  position: absolute;
  inset: 0;
  pointer-events: none;
  background-image:
    linear-gradient(rgba(195, 154, 204, 0.07) 1px, transparent 1px),
    linear-gradient(90deg, rgba(195, 154, 204, 0.07) 1px, transparent 1px);
  background-size: 56px 56px;
  -webkit-mask-image: radial-gradient(ellipse 80% 70% at 70% 40%, #000 20%, transparent 75%);
  mask-image: radial-gradient(ellipse 80% 70% at 70% 40%, #000 20%, transparent 75%);
}

.lp-hero::after {
  content: "";
  position: absolute;
  pointer-events: none;
  right: -12%;
  top: -30%;
  width: 72%;
  height: 122%;
  background:
    radial-gradient(closest-side, rgba(130, 94, 138, 0.34), rgba(128, 86, 122, 0.12) 45%, transparent 72%);
}

.lp-hero-inner {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  gap: 56px;
  align-items: center;
}

.lp-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 20px;
  padding: 5px 11px;
  border: 1px solid rgba(195, 154, 204, 0.38);
  border-radius: 8px;
  background: rgba(130, 94, 138, 0.16);
  font: 500 11.5px/1.2 var(--mono);
  letter-spacing: 0.06em;
  color: var(--brand-soft);
}

.lp-hero h1 {
  font-size: clamp(38px, 4.4vw, 58px);
  line-height: 1.05;
  letter-spacing: -0.035em;
  max-width: 14ch;
}

.lp-accent-text {
  background: linear-gradient(95deg, #d5b4dd 0%, #e08db8 55%, #8cb8cb 100%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}

.lp-hero-lead {
  margin-top: 22px;
  max-width: 54ch;
  font-size: 18px;
  line-height: 1.6;
  color: var(--muted);
}

.lp-hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 32px;
}

.lp-hero-checks {
  list-style: none;
  margin: 22px 0 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 10px 22px;
  font: 400 13px/1.4 var(--mono);
  color: var(--soft);
}

.lp-hero-checks li {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.lp-hero-checks svg {
  color: var(--green);
}

.lp-hero-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
  margin: 40px 0 0;
  padding-top: 26px;
  border-top: 1px solid var(--line);
}

.lp-hero-facts div {
  padding-right: 16px;
  border-right: 1px solid var(--line);
}

.lp-hero-facts div:last-child {
  border-right: 0;
  padding-right: 0;
}

.lp-hero-facts dt {
  font: 400 11px/1.35 var(--mono);
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--soft);
}

.lp-hero-facts dd {
  margin: 6px 0 0;
  font-size: 26px;
  font-weight: 500;
  letter-spacing: -0.03em;
  color: var(--text);
}

/* Interactive Session Window (PycodeBR code-window DNA in System Plum) */
.lp-hero-window {
  margin: 0;
  min-width: 0;
}

.lp-code-window {
  position: relative;
  border: 1px solid var(--line-2);
  border-radius: 16px;
  background: linear-gradient(180deg, #1f1a2f, #141020);
  box-shadow:
    0 0 0 6px rgba(195, 154, 204, 0.04),
    0 50px 100px -40px rgba(0, 0, 0, 0.92);
  overflow: hidden;
}

.lp-code-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
  font: 400 12px/1 var(--mono);
  color: var(--soft);
}

.lp-dots {
  display: flex;
  align-items: center;
  gap: 7px;
}

.lp-dots i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #362c47;
}

.lp-dots i:first-child {
  background: var(--rose);
  opacity: 0.9;
}

.lp-dots i:nth-child(2) {
  background: var(--teal);
  opacity: 0.9;
}

.lp-window-title {
  margin-right: auto;
  margin-left: 8px;
}

.lp-accent-switch {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #0d0a15;
}

.lp-accent-switch button {
  padding: 4px 9px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--soft);
  font: 500 11px/1 var(--mono);
  cursor: pointer;
  transition: background-color 0.15s, color 0.15s;
}

.lp-accent-switch button.active {
  background: var(--brand);
  color: #fff;
}

.lp-session-body {
  padding: 18px 20px;
  display: grid;
  gap: 12px;
}

.lp-session-status {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font: 400 11.5px/1.3 var(--mono);
  color: var(--green);
}

.lp-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--green);
  box-shadow: 0 0 8px var(--green);
}

.lp-msg {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  gap: 12px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--line);
  background: rgba(15, 13, 23, 0.5);
  font-size: 13.5px;
  line-height: 1.55;
  color: var(--muted);
}

.lp-msg p {
  margin: 0;
}

.lp-msg-tag {
  font: 500 10.5px/1.6 var(--mono);
  letter-spacing: 0.06em;
  color: var(--brand-soft);
}

.lp-msg-lead {
  color: var(--text);
  font-weight: 500;
  margin-bottom: 3px !important;
}

.lp-msg-user {
  border-color: rgba(126, 166, 184, 0.28);
  background: rgba(36, 31, 53, 0.65);
  color: var(--text);
}

.lp-msg-user .lp-msg-tag {
  color: var(--teal);
}

.lp-msg-feedback {
  border-color: rgba(224, 141, 184, 0.3);
  background: rgba(130, 94, 138, 0.12);
}

.lp-msg-feedback .lp-msg-tag {
  color: var(--rose);
}

.lp-msg-tip-title {
  font: 500 12px/1.3 var(--mono);
  color: var(--rose);
  margin-bottom: 4px !important;
}

.lp-highlight-fix {
  color: var(--green);
  font-weight: 500;
}

.lp-audio-pill {
  margin-top: 8px !important;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font: 500 11.5px/1.3 var(--mono);
  color: var(--teal);
}

.lp-terminal {
  padding: 15px 20px 18px;
  border-top: 1px solid var(--line);
  background: #0b0913;
  font: 400 12.5px/1.7 var(--mono);
  color: var(--muted);
  display: grid;
  gap: 4px;
}

.lp-t-cmd {
  margin: 0 0 4px;
  color: var(--text);
}

.lp-t-cmd b {
  color: var(--green);
  font-weight: 400;
}

.lp-t-row {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  text-decoration: none;
  color: inherit;
}

.lp-t-row svg {
  flex: none;
  color: var(--green);
}

.lp-t-row span {
  flex: none;
  width: 92px;
  color: var(--text);
}

.lp-t-row em {
  font-style: normal;
  color: var(--soft);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lp-t-done svg,
.lp-t-done em {
  color: var(--rose);
}

.lp-t-done:hover em {
  text-decoration: underline;
}

/* Sections */
.lp-section {
  padding: 96px 0;
  border-bottom: 1px solid var(--line);
}

.lp-section-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 18px 64px;
  align-items: end;
  margin-bottom: 48px;
}

.lp-section-head h2 {
  font-size: clamp(30px, 3.3vw, 44px);
  letter-spacing: -0.03em;
}

.lp-section-head p {
  max-width: 56ch;
  font-size: 17px;
  color: var(--muted);
  margin: 0;
}

.lp-section-head a {
  color: var(--brand-soft);
}

.lp-group-title {
  display: flex;
  align-items: center;
  gap: 14px;
  margin: 0 0 14px;
  font: 400 12.5px/1 var(--mono);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--soft);
}

.lp-group-title::after {
  content: "";
  flex: 1;
  max-width: 80px;
  height: 1px;
  background: var(--line-2);
}

/* Spotlight Card (PycodeBR Featured Card in Logo Plum-Rose Gradient) */
.lp-spotlight {
  padding: 68px 0;
  background:
    radial-gradient(70% 120% at 85% 0%, rgba(224, 141, 184, 0.1), transparent 60%),
    var(--bg);
}

.lp-spotlight-card {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 48px;
  padding: 44px;
  border: 1px solid rgba(213, 180, 221, 0.34);
  border-radius: 20px;
  background: linear-gradient(135deg, #25172a 0%, #171221 55%, #161c26 100%);
  overflow: hidden;
}

.lp-spotlight-card::before {
  content: "";
  position: absolute;
  inset: 0;
  pointer-events: none;
  background-image:
    linear-gradient(rgba(224, 141, 184, 0.06) 1px, transparent 1px),
    linear-gradient(90deg, rgba(224, 141, 184, 0.06) 1px, transparent 1px);
  background-size: 44px 44px;
  -webkit-mask-image: linear-gradient(90deg, #000, transparent 60%);
  mask-image: linear-gradient(90deg, #000, transparent 60%);
}

.lp-spotlight-copy,
.lp-spotlight-stack {
  position: relative;
}

.lp-spotlight-label {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 0;
  font: 400 12.5px/1.4 var(--mono);
  color: #dfc3d8;
}

.lp-spotlight-label span {
  padding: 4px 9px;
  border: 1px solid rgba(224, 141, 184, 0.55);
  border-radius: 6px;
  background: rgba(130, 94, 138, 0.22);
  color: var(--rose);
  letter-spacing: 0.08em;
}

.lp-spotlight-copy h2 {
  margin-top: 20px;
  font-size: clamp(28px, 3vw, 40px);
  letter-spacing: -0.03em;
  max-width: 20ch;
}

.lp-spotlight-desc {
  margin-top: 16px;
  color: var(--muted);
  max-width: 52ch;
}

.lp-spotlight-actions {
  margin-top: 28px;
}

.lp-spotlight-stack {
  display: grid;
  gap: 10px;
  align-content: center;
}

.lp-stack-row {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 13px 16px;
  border: 1px solid rgba(213, 180, 221, 0.2);
  border-radius: 12px;
  background: rgba(15, 13, 23, 0.62);
  font-size: 14.5px;
}

.lp-stack-row span {
  font: 400 12px/1 var(--mono);
  color: var(--rose);
}

.lp-stack-row b {
  font-weight: 500;
  color: var(--text);
}

.lp-stack-row small {
  font: 400 12px/1 var(--mono);
  color: var(--brand-soft);
}

.lp-stack-main {
  padding: 17px 16px;
  border-color: rgba(224, 141, 184, 0.42);
  background: linear-gradient(90deg, rgba(130, 94, 138, 0.24), rgba(15, 13, 23, 0.62));
}

.lp-stack-plus {
  margin: 4px 0 0;
  font: 400 12px/1.4 var(--mono);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--brand-soft);
}

/* Formations / Features Grid */
.lp-formations {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 20px;
}

.lp-formation {
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 30px 28px 28px;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: linear-gradient(180deg, var(--surface), #14111f);
  transition: border-color 0.2s, transform 0.2s;
}

.lp-formation:hover {
  border-color: var(--line-2);
  transform: translateY(-2px);
}

.lp-formation::before {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  height: 3px;
  border-radius: 18px 18px 0 0;
  background: var(--accent);
  opacity: 0.88;
}

.lp-formation-elite {
  border-color: rgba(224, 141, 184, 0.34);
  background:
    radial-gradient(90% 60% at 100% 0%, rgba(224, 141, 184, 0.12), transparent 60%),
    linear-gradient(180deg, var(--surface), #14111f);
}

.lp-formation-kind {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  font: 400 12px/1.4 var(--mono);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent);
}

.lp-formation-kind span {
  color: var(--soft);
}

.lp-formation h3 {
  margin-top: 14px;
  font-size: 24px;
  letter-spacing: -0.025em;
}

.lp-formation-desc {
  margin-top: 12px;
  font-size: 15px;
  color: var(--muted);
}

.lp-formation-visual {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  margin-top: 20px;
}

.lp-formation-visual i {
  display: grid;
  place-items: center;
  height: 40px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #120f1c;
  position: relative;
  font: 400 11.5px/1 var(--mono);
  font-style: normal;
  color: var(--accent);
}

.lp-formation-visual i + i::before {
  content: "";
  position: absolute;
  left: -7px;
  top: 50%;
  width: 6px;
  height: 1px;
  background: var(--accent);
  opacity: 0.6;
}

.lp-formation-list {
  list-style: none;
  margin: 22px 0 26px;
  padding: 18px 0 0;
  border-top: 1px solid var(--line);
  display: grid;
  gap: 10px;
}

.lp-formation-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14.5px;
  color: var(--text);
}

.lp-formation-list svg {
  flex: none;
  color: var(--accent);
}

.lp-formation .lp-btn {
  margin-top: auto;
  width: 100%;
  justify-content: space-between;
}

/* CEFR Connected Path (PycodeBR ppm-section) */
.lp-path-section {
  background: var(--bg-2);
}

.lp-cefr-path {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}

.lp-cefr-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 28px 24px;
  border-right: 1px solid var(--line);
  background: linear-gradient(180deg, rgba(195, 154, 204, 0.03), transparent);
}

.lp-cefr-card:last-child {
  border-right: 0;
}

.lp-cefr-card::after {
  content: "";
  position: absolute;
  right: -7px;
  top: 48px;
  width: 12px;
  height: 12px;
  border-top: 1px solid var(--line-2);
  border-right: 1px solid var(--line-2);
  background: var(--bg-2);
  transform: rotate(45deg);
  z-index: 1;
}

.lp-cefr-card:last-child::after {
  display: none;
}

.lp-cefr-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.lp-cefr-badge {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: 11px;
  border: 1px solid var(--line-2);
  background: #120f1c;
  font: 600 15px/1 var(--mono);
  color: var(--accent);
}

.lp-cefr-step {
  font: 400 12px/1 var(--mono);
  color: var(--soft);
}

.lp-cefr-card h3 {
  font-size: 21px;
}

.lp-cefr-card h3 span {
  color: var(--accent);
}

.lp-cefr-card p {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.6;
  color: var(--muted);
}

.lp-cefr-tag {
  margin-top: auto;
  padding-top: 8px;
  font: 400 12px/1.3 var(--mono);
  color: var(--soft);
}

.lp-path-cta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  margin-top: 28px;
  padding: 22px 26px;
  border-radius: var(--radius);
  border: 1px solid rgba(195, 154, 204, 0.36);
  background: linear-gradient(90deg, rgba(130, 94, 138, 0.16), rgba(126, 166, 184, 0.08));
}

.lp-path-cta p {
  margin: 0;
  color: var(--muted);
}

/* School / Institutional Section (CNPJ & TATY'S ENGLISH CLASS) */
.lp-school-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.78fr) minmax(0, 1.22fr);
  gap: 64px;
  align-items: center;
}

.lp-school-photo {
  margin: 0;
  position: relative;
  border-radius: 18px;
  overflow: hidden;
  border: 1px solid rgba(213, 180, 221, 0.34);
  background: var(--brand-logo);
  aspect-ratio: 1;
  box-shadow: 0 24px 60px -30px rgba(128, 86, 122, 0.55);
}

.lp-school-photo img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: center top;
  display: block;
}

.lp-school-photo::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, transparent 54%, rgba(15, 13, 23, 0.82) 100%);
  pointer-events: none;
}

.lp-school-caption {
  position: absolute;
  left: 16px;
  right: 16px;
  bottom: 16px;
  z-index: 2;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 14px;
  border-radius: 12px;
  border: 1px solid rgba(213, 180, 221, 0.28);
  background: rgba(15, 13, 23, 0.72);
  backdrop-filter: blur(8px);
}

.lp-school-caption strong {
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  line-height: 1.25;
}

.lp-school-caption span {
  font: 400 11.5px/1.3 var(--mono);
  color: var(--brand-soft);
}

.lp-school-fallback {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  font: 700 64px/1 var(--mono);
  color: var(--brand-soft);
}

.lp-school-copy h2 {
  font-size: clamp(28px, 3vw, 40px);
  letter-spacing: -0.03em;
}

.lp-school-copy > p {
  margin-top: 16px;
  color: var(--muted);
  font-size: 16.5px;
}

.lp-school-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 26px 0 0;
}

.lp-school-stats div {
  padding: 15px 18px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.lp-school-stats dt {
  font: 400 11px/1.4 var(--mono);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--soft);
}

.lp-school-stats dd {
  margin: 6px 0 0;
  font-size: 26px;
  font-weight: 500;
  letter-spacing: -0.03em;
}

.lp-facts-card {
  margin: 28px 0 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  background: #141020;
}

.lp-facts-card div {
  padding: 16px 20px;
  border-bottom: 1px solid var(--line);
}

.lp-facts-card div:nth-child(odd) {
  border-right: 1px solid var(--line);
}

.lp-facts-card div:nth-last-child(-n + 2) {
  border-bottom: 0;
}

.lp-facts-card dt {
  font: 400 11.5px/1.4 var(--mono);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--soft);
}

.lp-facts-card dd {
  margin: 4px 0 0;
  font-size: 15px;
  color: var(--text);
}

.lp-facts-card a {
  color: var(--brand-soft);
  text-decoration: none;
}

.lp-facts-card a:hover {
  text-decoration: underline;
}

.lp-mono {
  font-family: var(--mono);
}

/* FAQ */
.lp-faq-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.3fr);
  gap: 64px;
  align-items: start;
}

.lp-faq-head {
  position: sticky;
  top: calc(var(--header) + 32px);
  margin-bottom: 0;
  grid-template-columns: minmax(0, 1fr);
}

.lp-faq-list {
  border-top: 1px solid var(--line);
}

.lp-faq-list details {
  border-bottom: 1px solid var(--line);
}

.lp-faq-list summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 20px 0;
  font-size: 17px;
  font-weight: 500;
  letter-spacing: -0.01em;
  cursor: pointer;
  list-style: none;
  color: var(--text);
}

.lp-faq-list summary::-webkit-details-marker {
  display: none;
}

.lp-faq-list summary:hover {
  color: #fff;
}

.lp-faq-icon {
  position: relative;
  flex: none;
  width: 30px;
  height: 30px;
  border: 1px solid var(--line-2);
  border-radius: 50%;
  color: var(--brand-soft);
  transition: transform 0.2s;
}

.lp-faq-icon::before,
.lp-faq-icon::after {
  content: "";
  position: absolute;
  top: 50%;
  left: 50%;
  background: currentColor;
  transform: translate(-50%, -50%);
}

.lp-faq-icon::before {
  width: 11px;
  height: 1.5px;
}

.lp-faq-icon::after {
  width: 1.5px;
  height: 11px;
}

.lp-faq-list details[open] .lp-faq-icon {
  transform: rotate(45deg);
}

.lp-faq-list details p {
  margin: 0;
  padding: 0 48px 22px 0;
  color: var(--muted);
  font-size: 15.5px;
}

/* Closing CTA */
.lp-closing {
  position: relative;
  overflow: hidden;
  border-bottom: 0;
  text-align: center;
}

.lp-closing::before {
  content: "";
  position: absolute;
  inset: 0;
  pointer-events: none;
  background: radial-gradient(60% 80% at 50% 100%, rgba(130, 94, 138, 0.32), transparent 70%);
}

.lp-closing-inner {
  position: relative;
  display: grid;
  justify-items: center;
}

.lp-closing-logo {
  width: 56px;
  height: 56px;
  border-radius: 14px;
  overflow: hidden;
  border: 1px solid rgba(213, 180, 221, 0.34);
  background: var(--brand-logo);
  margin-bottom: 20px;
  display: grid;
  place-items: center;
  font-weight: 700;
  color: #fff;
}

.lp-closing-logo img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.lp-closing h2 {
  font-size: clamp(30px, 3.5vw, 46px);
  letter-spacing: -0.035em;
  max-width: 22ch;
}

.lp-closing p {
  margin-top: 16px;
  max-width: 54ch;
  font-size: 17px;
  color: var(--muted);
}

.lp-closing-actions {
  justify-content: center;
}

/* Footer */
.lp-footer {
  padding: 68px 0 32px;
  border-top: 1px solid var(--line);
  background: #0a0810;
}

.lp-footer-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) repeat(3, minmax(0, 1fr));
  gap: 40px;
}

.lp-footer-brand p {
  margin-top: 16px;
  max-width: 36ch;
  font-size: 14.5px;
  color: var(--soft);
}

.lp-footer h2 {
  font: 400 12px/1.4 var(--mono);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--soft);
}

.lp-footer ul {
  list-style: none;
  margin: 16px 0 0;
  padding: 0;
  display: grid;
  gap: 10px;
}

.lp-footer nav a {
  font-size: 14.5px;
  color: var(--muted);
  text-decoration: none;
  transition: color 0.15s;
}

.lp-footer nav a:hover {
  color: var(--text);
}

.lp-footer-legal {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 24px;
  margin-top: 52px;
  padding-top: 24px;
  border-top: 1px solid var(--line);
}

.lp-footer-legal p {
  margin: 0;
  font: 400 12.5px/1.5 var(--mono);
  color: var(--soft);
}

.lp-legal-cnpj {
  color: var(--muted) !important;
}

/* Responsive Breakpoints */
@media (max-width: 1080px) {
  .lp-hero-inner {
    grid-template-columns: minmax(0, 1fr);
    gap: 48px;
  }

  .lp-hero h1 {
    max-width: 18ch;
  }

  .lp-formations {
    grid-template-columns: 1fr;
    max-width: 640px;
  }

  .lp-cefr-path {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .lp-cefr-card:nth-child(2) {
    border-right: 0;
  }

  .lp-cefr-card:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }

  .lp-cefr-card:nth-child(2)::after {
    display: none;
  }

  .lp-spotlight-card {
    grid-template-columns: 1fr;
    gap: 32px;
  }

  .lp-footer-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .lp-footer-brand {
    grid-column: 1 / -1;
  }
}

@media (max-width: 900px) {
  .lp-mobile-header-actions {
    display: inline-flex;
  }

  .lp-menu-toggle {
    display: inline-flex;
  }

  .lp-nav {
    position: absolute;
    left: 0;
    right: 0;
    top: var(--header);
    display: none;
    flex-direction: column;
    align-items: stretch;
    gap: 0;
    padding: 8px 24px 24px;
    background: #120f1c;
    border-bottom: 1px solid var(--line);
  }

  .lp-nav.is-open {
    display: flex;
  }

  .lp-nav-link {
    padding: 14px 0;
    font-size: 16px;
    border-bottom: 1px solid var(--line);
  }

  .lp-nav-actions {
    margin: 16px 0 0;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }

  .lp-section {
    padding: 76px 0;
  }

  .lp-section-head,
  .lp-school-grid,
  .lp-faq-grid {
    grid-template-columns: 1fr;
    gap: 32px;
  }

  .lp-faq-head {
    position: static;
  }

  .lp-school-photo {
    max-width: 400px;
  }
}

@media (max-width: 640px) {
  .lp-wrap {
    width: min(var(--wrap), 100% - 36px);
  }

  .lp-root {
    --header: 64px;
  }

  .lp-promo-tag {
    display: none;
  }

  .lp-promo-inner {
    justify-content: space-between;
    text-align: left;
    gap: 10px;
    font-size: 12.5px;
  }

  .lp-hero {
    padding: 48px 0 68px;
  }

  .lp-hero-actions {
    flex-direction: column;
  }

  .lp-hero-actions .lp-btn {
    width: 100%;
  }

  .lp-hero-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }

  .lp-hero-facts div:nth-child(2n) {
    border-right: 0;
    padding-right: 0;
  }

  .lp-spotlight-card {
    padding: 26px 20px;
  }

  .lp-cefr-path {
    grid-template-columns: 1fr;
  }

  .lp-cefr-card,
  .lp-cefr-card:nth-child(2) {
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .lp-cefr-card:last-child {
    border-bottom: 0;
  }

  .lp-cefr-card::after {
    display: none;
  }

  .lp-facts-card {
    grid-template-columns: 1fr;
  }

  .lp-facts-card div:nth-child(odd) {
    border-right: 0;
  }

  .lp-school-stats dd {
    font-size: 21px;
  }

  .lp-footer-grid {
    grid-template-columns: 1fr 1fr;
    gap: 28px;
  }

  .lp-footer-legal {
    flex-direction: column;
    align-items: flex-start;
  }

  .lp-t-row em {
    display: none;
  }
}
</style>
