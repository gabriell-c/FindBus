/* P5/PD-1 — service worker do FindBus (webapp/public/sw.js).
 *
 * Estratégia:
 *   * estáticos (build /_next/*, /icons/*, /manifest.webmanifest, ...) —
 *     CACHE-FIRST: cacheia no caminho de rede e serve do cache depois;
 *   * /api/* — NETWORK-FIRST com fallback de cache e, offline, resposta
 *     de erro JSON honesto (o front trata como estado de erro normal);
 *   * navegação de página offline — página "você está offline" em pt-BR.
 *
 * Registro: apenas em produção (lib/pwa.ts + _document). Em dev não ativa.
 * O cache de estáticos é versionado (v1): ao publicar um build novo, o
 * activate() limpa versões antigas.
 */
const STATIC_CACHE = 'findbus-static-v1';
const API_CACHE = 'findbus-api-v1';
const CACHE_NAMES = [STATIC_CACHE, API_CACHE];

const OFFLINE_HTML = `<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>FindBus — você está offline</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
    background: #08090d; color: #f5efe4;
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
  .card { max-width: 26rem; text-align: center; padding: 2.5rem;
    background: #0f1219; border: 1px solid rgba(250, 246, 239, .08);
    border-radius: 1.5rem; }
  .icon { font-size: 2.4rem; }
  h1 { font-size: 1.4rem; margin: .8rem 0 .4rem; font-weight: 600; }
  p { color: #a8a29a; font-size: .95rem; line-height: 1.5; }
  button { margin-top: 1.4rem; padding: .7rem 1.4rem; border-radius: .8rem;
    border: 1px solid #d4af7a; background: #d4af7a; color: #0c0f14;
    font-weight: 600; cursor: pointer; }
</style>
</head>
<body>
  <div class="card" role="alert">
    <div class="icon" aria-hidden="true">🚌</div>
    <h1>Você está offline</h1>
    <p>Sem conexão, o FindBus não consegue buscar passagens agora.
       Verifique a rede e tente de novo.</p>
    <button onclick="location.reload()">Tentar novamente</button>
  </div>
</body>
</html>`;

self.addEventListener('install', () => {
  // Não bloqueia a ativação por precache: os estáticos entram no cache
  // on-the-fly (cache-first) e as navegações ficam network-first.
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys.filter((k) => !CACHE_NAMES.includes(k)).map((k) => caches.delete(k))
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  const isApi = url.pathname.startsWith('/api/');

  if (isApi) {
    // NETWORK-FIRST + fallback de cache; offline ⇒ resposta JSON de erro.
    event.respondWith(
      (async () => {
        const cache = await caches.open(API_CACHE);
        try {
          const net = await fetch(req);
          if (net.ok) cache.put(req, net.clone());
          return net;
        } catch (err) {
          const hit = await cache.match(req);
          if (hit) return hit;
          return new Response(
            JSON.stringify({ error: 'Você está offline. Tente novamente quando houver conexão.' }),
            { status: 503, headers: { 'Content-Type': 'application/json' } }
          );
        }
      })()
    );
    return;
  }

  if (req.mode === 'navigate') {
    // Navegação: NETWORK-FIRST; offline ⇒ cache da página, senão a página
    // de "você está offline".
    event.respondWith(
      (async () => {
        const cache = await caches.open(STATIC_CACHE);
        try {
          const net = await fetch(req);
          cache.put(req, net.clone());
          return net;
        } catch (err) {
          const hit = await cache.match(req);
          if (hit) return hit;
          return new Response(OFFLINE_HTML, {
            status: 503,
            headers: { 'Content-Type': 'text/html' },
          });
        }
      })()
    );
    return;
  }

  // Estáticos do build: CACHE-FIRST (o build muda o hash dos assets).
  event.respondWith(
    (async () => {
      const cache = await caches.open(STATIC_CACHE);
      const hit = await cache.match(req);
      if (hit) return hit;
      const net = await fetch(req);
      if (net.ok && url.origin === self.location.origin) {
        cache.put(req, net.clone());
      }
      return net;
    })()
  );
});
