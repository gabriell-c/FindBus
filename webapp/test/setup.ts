import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

// Sem globals no Vitest, o auto-cleanup do RTL não se registra: limpa o DOM
// entre testes para que queries (getBy*) não vejam renders acumulados.
afterEach(() => {
  cleanup();
});

// jsdom não implementa matchMedia; a página lê prefers-color-scheme
// (readInitialTheme em pages/index.tsx). Stub mínimo determinístico (light).
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }),
});

// jsdom não implementa scrollIntoView; pages/index.tsx o chama ao iniciar
// a busca (resultsRef.scrollIntoView).
Element.prototype.scrollIntoView = vi.fn();

// AnimatedNumber usa requestAnimationFrame; garante o polyfill mesmo que o
// ambiente jsdom não exponha (vitest costuma ligar pretendToBeVisual,
// mas o polyfill mantém os testes independentes da configuração).
if (typeof window.requestAnimationFrame !== 'function') {
  window.requestAnimationFrame = (cb: (t: number) => void) =>
    window.setTimeout(() => cb(performance.now()), 16);
  window.cancelAnimationFrame = (id: number) => window.clearTimeout(id);
}
