/* P5/PD-1 — service worker do FindBus (webapp/public/sw.js).
 *
 * Estratégia:
 *   * estáticos (build /_next/*, /icons/*, /manifest.webmanifest, ...) —
 *     CACHE-FIRST: cacheia no caminho de rede e serve do cache depois;
 *   * /api/* — NETWORK-FIRST com fallback de cache e, offline, resposta
 *     de erro JSON honesto (o front trata como estado de erro normal);
 *     exceto o stream SSE `/api/search/stream` (SW-SSE), que segue
 *     network-first mas NUNCA é cacheado — um replay offline exibiria um
 *     stream velho;
 *   * teto por cache (SW-4): máx 50 entradas em API_CACHE / 200 em
 *     STATIC_CACHE; excedendo, evicta as mais antigas (a cada put e no
 *     activate);
 *   * SW-QUOTA: a gravação de cache (put/trim) tem try/catch PRÓPRIO —
 *     estouro de quota não derruba a resposta online (antes: cache.put
 *     falhando escapava para o catch de rede e virava 503);
 *   * navegação de página offline — página "você está offline" em pt-BR.
 *
 * Registro: apenas em produção (lib/pwa.ts + _document). Em dev não ativa.
 * O cache de estáticos é versionado (v1): ao publicar um build novo, o
 * activate() limpa versões antigas.
 */
const STATIC_CACHE = 'findbus-static-v1';
const API_CACHE = 'findbus-api-v1';
const CACHE_NAMES = [STATIC_CACHE, API_CACHE];

/* Teto por cache (SW-4): ao exceder, evicta as entradas mais antigas
   (Cache.keys() devolve em ordem de inserção). Executado no fetch
   (a cada put) e no activate (limpeza de uma vez); o install não
   cacheia nada (precache desligado — cache on-the-fly). */
const API_CACHE_MAX = 50;
const STATIC_CACHE_MAX = 200;

/* SW-SSE: o stream SSE da busca NUNCA é cacheado — um replay offline
   exibiria um stream de 5 minutos atrás. O caminho segue network-first
   (offline ⇒ cache miss ⇒ JSON de erro honesto, como a API em geral). */
const SSE_STREAM_PATH = '/api/search/stream';

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return;
  const oldestFirst = keys.slice(0, keys.length - maxEntries);
  await Promise.all(oldestFirst.map((k) => cache.delete(k)));
}

/* SW-QUOTA: grava no cache SEM DERRUBAR a resposta online.
   Estouro de quota (teto 50/200 itens, quota do disco do SO) faz o
   cache.put/trimCache lançar QuotaExceededError; antes do SW-QUOTA essa
   exceção escapava para o catch de rede do fetch e transformava uma
   resposta 200 fresca em 503/fallback de cache. Aqui o try/catch é
   PRÓPRIO do cache: falha de gravação é logada (auditoria, não silêncio)
   e a resposta de rede segue valendo. */
async function putAndTrim(cacheName, maxEntries, req, res) {
  try {
    const cache = await caches.open(cacheName);
    await cache.put(req, res);
    await trimCache(cacheName, maxEntries);
  } catch (err) {
    console.warn('[findbus-sw] falha de gravação no cache (quota?):', err);
  }
}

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
      /* SW-4: aplica o teto aos caches sobreviventes (evicta as mais antigas). */
      await trimCache(API_CACHE, API_CACHE_MAX);
      await trimCache(STATIC_CACHE, STATIC_CACHE_MAX);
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
          /* SW-SSE: o stream SSE segue network-first, mas NUNCA entra no
             cache (um replay offline mostraria um stream velho). */
          if (net.ok && url.pathname !== SSE_STREAM_PATH) {
            /* SW-QUOTA: put/trim isolados — estouro de quota nunca vira
               503 para uma resposta online válida. */
            await putAndTrim(API_CACHE, API_CACHE_MAX, req, net.clone());
          }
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
          /* SW-QUOTA: put/trim isolados (idem branch de API). */
          await putAndTrim(STATIC_CACHE, STATIC_CACHE_MAX, req, net.clone());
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
        /* SW-QUOTA: put/trim isolados; falha de cache não rejeita a resposta. */
        await putAndTrim(STATIC_CACHE, STATIC_CACHE_MAX, req, net.clone());
      }
      return net;
    })()
  );
});
