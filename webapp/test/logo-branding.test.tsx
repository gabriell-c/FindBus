/**
 * LOGO DA CASA (L1, 2027-01) — branding do FindBus.
 *
 * O header renderiza as 2 variantes de tema da logo (preto no tema claro,
 * branco no tema escuro — a troca é CSS-pura por [data-theme] no
 * globals.css, padrão W-2; o jsdom não carrega o CSS, então o teste
 * assera a ESTRUTURA: as 2 <img> com os srcs/classes corretos).
 * Favicon/PWA (dourada) vivem em _document.tsx/manifest (SSR) — cobertos
 * pelo build + e2e offline, não aqui.
 *
 * 100% hermético: fetch mockado, zero rede.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import Home from '../pages/index';

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

function installFetch() {
  const fetchFn = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
    if (url.includes('/api/prices/calendar')) return Promise.resolve(jsonResponse({ calendar: [] }));
    if (url.includes('/api/search')) return Promise.resolve(jsonResponse({ results: [] }));
    return Promise.resolve(jsonResponse({}));
  });
  vi.stubGlobal('fetch', fetchFn);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Home — logo da casa no header (L1)', () => {
  it('renderiza as 2 variantes de tema com srcs/classes corretos', () => {
    installFetch();
    render(<Home />);

    // Variante clara (preto) — visível por default (tema claro / sem data-theme).
    const light = document.querySelector<HTMLImageElement>('img.logo-brand-light');
    expect(light).not.toBeNull();
    expect(light!.src).toContain('/logo/findbus-logo-preto.png');

    // Variante escura (branco) — visível só com [data-theme="dark"] (CSS no globals).
    const dark = document.querySelector<HTMLImageElement>('img.logo-brand-dark');
    expect(dark).not.toBeNull();
    expect(dark!.src).toContain('/logo/findbus-logo-branco.png');

    // Ambas decorativas (alt=""): o nome da marca vai no wordmark ao lado —
    // sem anúncio duplicado para leitores de tela.
    expect(light!.getAttribute('alt')).toBe('');
    expect(dark!.getAttribute('alt')).toBe('');
    expect(screen.getByText('FindBus')).toBeInTheDocument();
  });
});
