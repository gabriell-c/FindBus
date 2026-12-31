/**
 * P5/PD-2 — i18n pt/en: troca de idioma troca os labels (seletor no topo)
 * e a escolha persiste em localStorage('findbus.lang').
 *
 * A página real (pages/index.tsx) roda dentro do I18nProvider; o fetch é
 * fakeado para os endpoints de sondagem (health/sources/cities).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import Home from '../pages/index';
import { I18nProvider } from '../i18n';

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 500,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

function installFetch() {
  const fn = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(jsonResponse({ routes: [], total: 0, return_routes: [], return_total: 0 }));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('PD-2 — i18n pt/en', () => {
  it('troca de idioma troca os labels (seletor no topo)', async () => {
    installFetch();
    render(
      <I18nProvider>
        <Home />
      </I18nProvider>
    );

    // Default pt-BR.
    expect(await screen.findByText('Buscar passagens')).toBeInTheDocument();
    expect(document.documentElement.getAttribute('lang')).toBe('pt-BR');

    // Troca para EN pelo seletor.
    fireEvent.click(screen.getByRole('button', { name: 'EN' }));
    expect(await screen.findByText('Search tickets')).toBeInTheDocument();
    expect(screen.getByText('Plan your trip')).toBeInTheDocument();
    expect(screen.queryByText('Buscar passagens')).not.toBeInTheDocument();
    expect(document.documentElement.getAttribute('lang')).toBe('en');
    expect(localStorage.getItem('findbus.lang')).toBe('en');

    // De volta para PT.
    fireEvent.click(screen.getByRole('button', { name: 'PT' }));
    expect(await screen.findByText('Buscar passagens')).toBeInTheDocument();
    expect(document.documentElement.getAttribute('lang')).toBe('pt-BR');
  });

  it('persiste o idioma em localStorage (render novo aplica o EN salvo)', async () => {
    installFetch();
    localStorage.setItem('findbus.lang', 'en');

    render(
      <I18nProvider>
        <Home />
      </I18nProvider>
    );

    // SSR/hidratação começa em pt; effect pós-mount aplica o EN persistido.
    await screen.findByText('Search tickets');
    expect(document.documentElement.getAttribute('lang')).toBe('en');

    // O selector reflete o estado persistido (EN pressionado).
    expect(screen.getByRole('button', { name: 'EN' })).toHaveAttribute('aria-pressed', 'true');
  });
});
