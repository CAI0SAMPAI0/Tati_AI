import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import path from 'path';

const BACKEND_TARGET = process.env.VITE_DEV_PROXY_TARGET || 'http://127.0.0.1:8000';

// Routes owned by Django API / media / WebSockets so a single Cloudflare tunnel on port 3000 serves frontend + backend seamlessly
const API_PROXY_PATHS = [
  '/auth',
  '/profile',
  '/avatar',
  '/activities',
  '/users',
  '/dashboard',
  '/chat',
  '/simulation',
  '/speech',
  '/exams',
  '/payments',
  '/notifications',
  '/catalog',
  '/grammar',
  '/flashcard-assets',
  '/cefr',
  '/tasks',
  '/admin',
  '/media',
  '/app/version',
  '/health',
  '/metrics',
  '/cors-test',
  '/api',
];

const proxyConfig: Record<string, any> = {
  '/ws': {
    target: BACKEND_TARGET.replace(/^http/, 'ws'),
    ws: true,
    changeOrigin: true,
  },
};

const WS_ENABLED_PREFIXES = new Set(['/notifications', '/chat', '/payments']);

for (const prefix of API_PROXY_PATHS) {
  proxyConfig[prefix] = {
    target: BACKEND_TARGET,
    changeOrigin: true,
    ws: WS_ENABLED_PREFIXES.has(prefix),
    bypass(req: any) {
      if (
        prefix !== '/media' &&
        prefix !== '/health' &&
        req.method === 'GET' &&
        typeof req.headers?.accept === 'string' &&
        req.headers.accept.includes('text/html')
      ) {
        return '/index.html';
      }
    },
  };
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 3000,
    host: true,
    allowedHosts: true,
    proxy: proxyConfig,
    watch: {
      usePolling: true,
      interval: 1000,
      ignored: ['**/node_modules/**', '**/.git/**', '**/dist/**'],
    },
  },
  preview: {
    port: 3000,
    host: true,
    allowedHosts: true,
    proxy: proxyConfig,
  },
});
