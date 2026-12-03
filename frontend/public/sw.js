const CACHE_NAME = 'tati-ai-v2.5.2';
const STATIC_ASSETS = ['/manifest.json', '/icons/icon-192x192.png', '/icons/icon-512x512.png', '/icons/badge-96x96.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => {
        const promises = STATIC_ASSETS.map((asset) => {
          return cache.add(asset).catch((err) => {
            console.warn(`[Service Worker] Failed to cache static asset: ${asset}`, err);
          });
        });
        return Promise.all(promises);
      })
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) return caches.delete(key);
          return Promise.resolve(true);
        }),
      ),
    ),
  );
  self.clients.claim();
});

self.addEventListener('message', (event) => {
  if (event.data === 'SKIP_WAITING') {
    self.skipWaiting();
  }
  if (event.data === 'PURGE_CACHES') {
    caches.keys().then((keys) => Promise.all(keys.map((k) => caches.delete(k))));
  }
});

self.addEventListener('fetch', (event) => {
  const request = event.request;

  // Ignora esquemas não-HTTP (ex: ws://, wss://, capacitor://, chrome-extension://, etc.)
  if (!request.url.startsWith('http:') && !request.url.startsWith('https:')) {
    return;
  }

  const url = new URL(request.url);

  // Nunca interceptar requisições cross-origin (API na VPS, fontes externas, CDNs)
  if (url.origin !== self.location.origin) return;

  // Nunca cachear requests autenticadas/sensíveis.
  if (request.headers.has('authorization')) return;
  if (request.method !== 'GET') return;

  // Ignora chamadas de API, auth, chat, HMR/Vite dev server, túneis temporários e requisições dinâmicas
  const isLocalDev =
    url.hostname === 'localhost' ||
    url.hostname === '127.0.0.1' ||
    url.hostname.endsWith('.trycloudflare.com');
  if (
    isLocalDev ||
    url.pathname.startsWith('/src/') ||
    url.pathname.startsWith('/@vite') ||
    url.pathname.startsWith('/@fs/') ||
    url.pathname.startsWith('/@id/') ||
    url.pathname.startsWith('/node_modules/') ||
    url.pathname.startsWith('/api') ||
    url.pathname.startsWith('/auth') ||
    url.pathname.startsWith('/reset-password') ||
    url.pathname.startsWith('/profile') ||
    url.pathname.startsWith('/avatar') ||
    url.pathname.startsWith('/chat') ||
    url.pathname.startsWith('/users') ||
    url.pathname.startsWith('/activities') ||
    url.pathname.startsWith('/dashboard') ||
    url.pathname.startsWith('/notifications') ||
    url.pathname.startsWith('/realtime') ||
    url.pathname.startsWith('/speech') ||
    url.pathname.startsWith('/simulation') ||
    url.pathname.startsWith('/exams') ||
    url.pathname.startsWith('/payments') ||
    url.pathname.startsWith('/cefr') ||
    url.pathname.startsWith('/catalog') ||
    url.pathname.startsWith('/grammar') ||
    url.pathname.startsWith('/flashcard-assets') ||
    url.pathname.startsWith('/tasks') ||
    url.pathname === '/robots.txt' ||
    url.pathname === '/sitemap.xml' ||
    url.pathname === '/llms.txt' ||
    url.pathname === '/llms-full.txt' ||
    url.pathname.startsWith('/_next/webpack-hmr') ||
    url.pathname.includes('.hot-update.') ||
    url.searchParams.has('_rsc') ||
    request.headers.get('RSC') === '1' ||
    request.headers.get('Next-Router-State-Tree') ||
    request.headers.get('Next-Url')
  ) {
    return;
  }

  // 1. REQUISIÇÕES DE NAVEGAÇÃO (PÁGINAS HTML): Network-First
  // Garante que páginas como /login, /dashboard e home nunca fiquem presas em cache antigo se houver internet
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.status === 200) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => {
          // Se estiver offline, tenta servir do cache. Se não estiver cacheado, serve uma página offline amigável.
          return caches.match(request).then((cachedResponse) => {
            if (cachedResponse) return cachedResponse;
            return new Response(
              `<!DOCTYPE html>
              <html lang="en">
              <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Offline - Taty's Hub AI</title>
                <style>
                  body {
                    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                    background-color: #0a0b0d;
                    color: #f3f4f6;
                    display: flex;
                    flex-direction: column;
                    align-items: center;
                    justify-content: center;
                    height: 100vh;
                    margin: 0;
                    text-align: center;
                    padding: 20px;
                    box-sizing: border-box;
                  }
                  .card {
                    background-color: #121318;
                    border: 1px solid #222530;
                    border-radius: 20px;
                    padding: 40px;
                    max-width: 440px;
                    box-shadow: 0 10px 30px rgba(0,0,0,0.6);
                  }
                  h1 {
                    color: #6366f1;
                    font-size: 24px;
                    margin-top: 0;
                    font-weight: 800;
                  }
                  p {
                    font-size: 15px;
                    line-height: 1.6;
                    color: #9ca3af;
                    margin-bottom: 24px;
                  }
                  .btn {
                    display: inline-block;
                    background: linear-gradient(135deg, #4f46e5 0%, #6366f1 100%);
                    color: #ffffff;
                    text-decoration: none;
                    padding: 12px 28px;
                    border-radius: 12px;
                    font-weight: 700;
                    font-size: 14px;
                    transition: transform 0.2s, opacity 0.2s;
                    border: none;
                    box-shadow: 0 4px 12px rgba(99, 102, 241, 0.3);
                  }
                  .btn:hover {
                    transform: translateY(-1px);
                    opacity: 0.95;
                  }
                  .icon {
                    font-size: 56px;
                    margin-bottom: 20px;
                  }
                </style>
              </head>
              <body>
                <div class="card">
                  <div class="icon">📶</div>
                  <h1>Connection Lost</h1>
                  <p>You are currently offline. Please check your internet connection and try reloading the page.</p>
                  <a href="javascript:window.location.reload(true)" class="btn">Try to Reconnect</a>
                </div>
              </body>
              </html>`,
              {
                headers: { 'Content-Type': 'text/html; charset=utf-8' }
              }
            );
          });
        })
    );
    return;
  }

  // 2. OUTROS RECURSOS ESTÁTICOS (css, js, chunks, imagens, fontes): Cache-First
  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        if (!response || response.status !== 200 || response.type !== 'basic') return response;

        // Evita cachear respostas HTML ou RSC do Next.js que possam vir como fetch
        const contentType = response.headers.get('content-type') || '';
        if (
          contentType.includes('text/html') ||
          contentType.includes('text/x-component') ||
          contentType.includes('application/json')
        ) {
          return response;
        }

        const copy = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
        return response;
      }).catch(() => {
        return new Response('', { status: 204, statusText: 'Offline' });
      });
    }).catch(() => {
      return new Response('', { status: 204, statusText: 'Offline' });
    })
  );
});

// --- PUSH NOTIFICATIONS ---
self.addEventListener('push', (event) => {
  let data = {};
  if (event.data) {
    try {
      data = event.data.json();
    } catch (_) {
      data = { body: event.data.text() };
    }
  }

  const origin = self.location.origin;
  const rawIcon = data.icon || '/icons/icon-192x192.png';
  const iconUrl = rawIcon.startsWith('http') ? rawIcon : `${origin}${rawIcon.startsWith('/') ? '' : '/'}${rawIcon}`;
  const badgeUrl = `${origin}/icons/badge-96x96.png`;

  const title = data.title || "Taty's Hub";
  const options = {
    body: data.body || data.message || 'You have a new study notification!',
    icon: iconUrl,
    badge: badgeUrl,
    image: data.image || undefined,
    vibrate: [200, 100, 200],
    tag: data.tag || 'tati-notification',
    renotify: true,
    data: {
      url: data.url || data.link || '/activities',
      ...data,
    },
    actions: [
      { action: 'open', title: 'Open' },
      { action: 'close', title: 'Dismiss' }
    ]
  };

  event.waitUntil(
    self.registration.showNotification(title, options)
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  if (event.action === 'close') return;

  const targetPath = event.notification.data?.url || '/dashboard';
  const urlToOpen = new URL(targetPath, self.location.origin).href;

  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        if (client.url === urlToOpen && 'focus' in client) {
          return client.focus();
        }
      }
      for (const client of windowClients) {
        if ('focus' in client && 'navigate' in client) {
          client.focus();
          return client.navigate(urlToOpen);
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(urlToOpen);
      }
    })
  );
});


