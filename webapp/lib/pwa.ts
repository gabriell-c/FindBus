/**
 * P5/PD-1 — regra de registro do service worker (decisão pura, testável
 * em jsdom) + utilitário de registro.
 *
 * "Só produção": o HTML em produção carrega /sw-register.js (via
 * _document.tsx, que omite a tag em dev). Este módulo espelha a mesma
 * decisão para os testes unitários: `env` parametriza NODE_ENV —
 * 'production' ativa; 'development'/'test' não.
 */
export const SERVICE_WORKER_PATH = '/sw.js';

export function shouldRegisterServiceWorker(env: string = process.env.NODE_ENV): boolean {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return false;
  if (!('serviceWorker' in navigator)) return false;
  return env === 'production';
}

export function registerServiceWorker(env: string = process.env.NODE_ENV): void {
  if (!shouldRegisterServiceWorker(env)) return;
  navigator.serviceWorker
    .register(SERVICE_WORKER_PATH)
    .catch((err: unknown) => {
      // Melhor esforço: registro offline não pode derrubar a página;
      // o console documenta a falha (não engolir em silêncio).
      console.warn('FindBus: service worker não registrado', err);
    });
}
