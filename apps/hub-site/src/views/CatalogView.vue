<script setup lang="ts">
import { ref, computed, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useQuery } from '@tanstack/vue-query';
import { Search, RefreshCw, WifiOff, PackageOpen, AlertCircle } from 'lucide-vue-next';
import { apiGet, HUB_ENDPOINTS, type PremiumCatalogItem } from '@tati/hub-core';
import { useAuthStore } from '@/stores/auth';
import HeroBanner from '@/components/catalog/HeroBanner.vue';
import FilterChips from '@/components/catalog/FilterChips.vue';
import ProductCard from '@/components/catalog/ProductCard.vue';
import CatalogSkeleton from '@/components/catalog/CatalogSkeleton.vue';
import {
  type CatalogMaterial,
  type FilterId,
  filterMaterials,
  searchMaterials,
} from '@/lib/catalog';
import { syncCatalogStructuredData } from '@/utils/seo';

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const filter = ref<FilterId>('all');
const searchQuery = ref('');
const accessOverrides = ref<Record<string, boolean>>({});
const purchaseError = ref(route.query.error === 'need_purchase');

watch(
  () => route.query.error,
  (err) => {
    purchaseError.value = err === 'need_purchase';
  }
);

function dismissPurchaseError() {
  purchaseError.value = false;
  router.replace({ path: '/materiais', query: {} });
}

const {
  data: catalogData,
  isLoading: isCatalogLoading,
  isError: isCatalogError,
  refetch: refetchCatalog,
} = useQuery({
  queryKey: ['hub-catalog'],
  queryFn: () => apiGet<CatalogMaterial[]>('/catalog'),
  staleTime: 5 * 60 * 1000,
});

const { data: authenticatedCatalog } = useQuery({
  queryKey: computed(() => ['hub-public-catalog', authStore.user?.id || authStore.user?.username]),
  queryFn: () => apiGet<PremiumCatalogItem[]>(HUB_ENDPOINTS.HUB_PUBLIC),
  enabled: computed(() => Boolean(authStore.token) && Boolean(authStore.user)),
  staleTime: 5 * 60 * 1000,
});

function mergeAccess(
  base: CatalogMaterial[] | null,
  authenticated: PremiumCatalogItem[] | null,
): CatalogMaterial[] {
  const safeBase = base || [];
  if (!authenticated) return safeBase;
  const accessMap = new Map(authenticated.map((item) => [item.id, item.has_access]));
  return safeBase.map((item) => ({
    ...item,
    has_access: accessMap.get(item.id) ?? item.has_access,
  }));
}

const items = computed(() => {
  const merged = mergeAccess(catalogData.value ?? [], authenticatedCatalog.value ?? null) || [];
  return merged.map((item) =>
    accessOverrides.value[item.id] ? { ...item, has_access: true } : item
  );
});

function handleAccessGranted(id: string) {
  accessOverrides.value = { ...accessOverrides.value, [id]: true };
}

const categoryFiltered = computed(() => filterMaterials(items.value, filter.value));
const searchFiltered = computed(() => searchMaterials(categoryFiltered.value, searchQuery.value));

const featured = computed(() =>
  searchFiltered.value.filter(
    (item) => item.is_featured && filter.value === 'all' && !searchQuery.value.trim()
  )
);

const owned = computed(() =>
  searchFiltered.value.filter((item) => item.has_access)
);

const remaining = computed(() => {
  if (filter.value === 'all' && !searchQuery.value.trim()) {
    const featuredIds = new Set(featured.value.map((f) => f.id));
    return searchFiltered.value.filter((item) => !featuredIds.has(item.id));
  }
  return searchFiltered.value;
});

watch(
  items,
  (list) => {
    syncCatalogStructuredData(list);
  },
  { immediate: true },
);
</script>

<template>
  <div class="space-y-8 px-4 pt-6 md:px-8">
    <!-- Aviso de Acesso Restrito (Quando redirecionado de link de material não comprado) -->
    <div
      v-if="purchaseError"
      class="flex items-center justify-between rounded-hub border border-danger/30 bg-danger/10 p-4 text-danger animate-fade-in shadow-sm"
    >
      <div class="flex items-center gap-3">
        <AlertCircle :size="20" class="flex-shrink-0 text-danger" />
        <div>
          <p class="text-sm font-bold text-danger">Acesso restrito: você precisa adquirir este material para poder acessá-lo.</p>
          <p class="text-xs text-text-muted mt-0.5">Escolha o material desejado abaixo no catálogo para concluir sua compra com segurança.</p>
        </div>
      </div>
      <button
        type="button"
        class="rounded-lg px-2.5 py-1 text-xs font-bold text-danger hover:bg-danger/10 transition"
        aria-label="Fechar aviso"
        @click="dismissPurchaseError"
      >
        ✕ Fechar
      </button>
    </div>

    <!-- Banner de Destaque -->
    <HeroBanner />

    <!-- Busca e Filtros -->
    <div class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <FilterChips :active="filter" @change="filter = $event" />

      <div class="relative w-full sm:w-64">
        <Search
          class="absolute left-3 top-1/2 -translate-y-1/2 text-subtle"
          :size="16"
          aria-hidden="true"
        />
        <input
          v-model="searchQuery"
          placeholder="Buscar no catálogo..."
          class="input-hub w-full pl-9 pr-3 text-xs"
          aria-label="Buscar materiais"
        />
      </div>
    </div>

    <!-- Estado de Carregamento -->
    <CatalogSkeleton v-if="isCatalogLoading" />

    <!-- Estado de Erro -->
    <div
      v-else-if="isCatalogError"
      class="flex flex-col items-center justify-center rounded-2xl border-2 border-dashed border-line py-16 text-center"
    >
      <WifiOff :size="40" class="mb-4 text-subtle" :stroke-width="1.5" />
      <p class="text-base font-semibold text-ink">Não foi possível carregar os materiais.</p>
      <p class="mt-1 text-sm text-muted">Verifique sua conexão e tente novamente.</p>
      <button
        type="button"
        class="btn-primary mt-5 flex items-center gap-2"
        @click="refetchCatalog()"
      >
        <RefreshCw :size="14" />
        Tentar novamente
      </button>
    </div>

    <!-- Catálogo Carregado -->
    <div v-else-if="searchFiltered.length" class="space-y-10">
      <!-- Seção: Meus Materiais Disponíveis (se logado e tiver acesso) -->
      <section v-if="owned.length && authStore.user" class="space-y-4">
        <div class="flex items-center justify-between">
          <h2 class="section-title">Liberados para Você</h2>
          <router-link to="/meus-materiais" class="text-xs font-semibold text-primary hover:underline">
            Ver todos
          </router-link>
        </div>
        <div class="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-3">
          <ProductCard
            v-for="item in owned.slice(0, 3)"
            :key="item.id"
            :item="item"
            :show-owned="true"
            @access-granted="handleAccessGranted(item.id)"
          />
        </div>
      </section>

      <!-- Seção: Destaques -->
      <section v-if="featured.length" class="space-y-4">
        <h2 class="section-title">Destaques da Tati</h2>
        <div class="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-3">
          <ProductCard
            v-for="item in featured"
            :key="item.id"
            :item="item"
            :show-owned="Boolean(item.has_access)"
            @access-granted="handleAccessGranted(item.id)"
          />
        </div>
      </section>

      <!-- Seção: Todos os Materiais -->
      <section class="space-y-4">
        <h2 class="section-title">
          {{ filter === 'all' && !searchQuery.trim() ? 'Todos os Materiais' : 'Resultados' }}
        </h2>
        <div class="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-3">
          <ProductCard
            v-for="item in remaining"
            :key="item.id"
            :item="item"
            :show-owned="Boolean(item.has_access)"
            @access-granted="handleAccessGranted(item.id)"
          />
        </div>
      </section>
    </div>

    <!-- Estado Vazio -->
    <div
      v-else
      class="flex flex-col items-center justify-center rounded-2xl border-2 border-dashed border-line py-16 text-center"
    >
      <PackageOpen :size="40" class="mb-4 text-subtle" :stroke-width="1.5" />
      <p class="text-base font-semibold text-ink">Nenhum material encontrado com esses filtros.</p>
      <p class="mt-1 text-sm text-muted">Tente buscar por outro termo ou categoria.</p>
    </div>

    <!-- Seção Institucional + GEO/FAQ (ecossistema Taty's English Class) -->
    <section
      aria-labelledby="about-materials-heading"
      class="card-surface mt-10 space-y-6 p-6 md:p-8"
    >
      <div class="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div class="max-w-2xl space-y-2">
          <p class="text-[11px] font-bold uppercase tracking-[0.18em] text-primary">
            Ecossistema TATY'S ENGLISH CLASS
          </p>
          <h2 id="about-materials-heading" class="font-display text-xl font-bold text-ink md:text-2xl">
            Materiais de inglês por nível CEFR integrados à Teacher Tati AI
          </h2>
          <p class="text-sm leading-relaxed text-muted">
            Os e-books, apostilas e planners do <strong>Taty's Materials</strong> são produzidos pela
            <strong>Teacher Tatiana Duarte</strong> para estudantes brasileiros que buscam inglês prático em
            Grammar, Speaking, Travel, Business, Vocabulary e Writing (níveis A1 a B2).
          </p>
        </div>
        <div class="flex flex-wrap gap-2.5">
          <a
            href="https://tati-ai.vercel.app/cefr-test"
            target="_blank"
            rel="noopener"
            class="btn-primary inline-flex items-center justify-center px-4 py-2.5 text-xs font-semibold"
          >
            Fazer Teste CEFR Grátis
          </a>
          <a
            href="https://tati-ai.vercel.app/"
            target="_blank"
            rel="noopener"
            class="inline-flex items-center justify-center rounded-hub border border-line bg-surface px-4 py-2.5 text-xs font-semibold text-ink transition hover:border-primary/40 hover:text-primary"
          >
            Conhecer Teacher Tati AI
          </a>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-4 border-t border-line pt-5 md:grid-cols-3">
        <article class="space-y-1">
          <h3 class="text-sm font-bold text-ink">Como escolher o nível ideal?</h3>
          <p class="text-xs leading-relaxed text-muted">
            Faça gratuitamente o teste de nivelamento CEFR (A1, A2, B1 e B2) sem login prévio na Teacher Tati AI e receba seu relatório em PDF.
          </p>
        </article>
        <article class="space-y-1">
          <h3 class="text-sm font-bold text-ink">Acesso imediato e seguro</h3>
          <p class="text-xs leading-relaxed text-muted">
            Após a confirmação do pagamento, seus materiais são liberados automaticamente em Meus Materiais com leitor digital protegido.
          </p>
        </article>
        <article class="space-y-1">
          <h3 class="text-sm font-bold text-ink">Aberto ao público e alunos</h3>
          <p class="text-xs leading-relaxed text-muted">
            Qualquer estudante pode adquirir os materiais. Alunos ativos da plataforma Teacher Tati AI contam com condições especiais.
          </p>
        </article>
      </div>
    </section>
  </div>
</template>
