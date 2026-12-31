/* P5/PD-1 — registro do service worker (arquivo EXTERNO de propósito).
 *
 * A CSP de produção é script-src 'self': um <script> inline no _document
 * seria bloqueado. O _document.tsx só inclui este <script src> quando
 * NODE_ENV=production — em dev (next dev) o service worker não ativa
 * (mesma regra de lib/pwa.ts: shouldRegisterServiceWorker).
 */
(function () {
  if (!('serviceWorker' in navigator)) return;
  window.addEventListener('load', function () {
    navigator.serviceWorker.register('/sw.js').catch(function (err) {
      // melhor esforço: registro offline não pode derrubar a página;
      // o console documenta a falha.
      console.warn('FindBus: service worker não registrado', err);
    });
  });
})();
