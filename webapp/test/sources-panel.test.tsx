/**
 * P5/SRC-PAINEL — painel de saúde das 7 fontes (GET /api/sources).
 *  - endpoint presente (shape do P4) → chips das fontes aparecem;
 *  - endpoint ausente/falho (404, backend antigo) → painel se OCULTA
 *    silenciosamente (fallback sem regressão).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { SourcesPanel, parseSourcesPayload } from '../components/SourcesPanel';

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

const P4_SOURCES = {
  summary: { total: 7, enabled: 7 },
  sources: [
    { name: 'clickbus', enabled: true, last_success: '2026-12-31T00:00:00Z' },
    { name: 'buser', enabled: true, last_success: null },
    { name: 'flixbus', enabled: false, last_success: null },
    { name: 'queropassagem', enabled: true, last_success: '2026-12-30T00:00:00Z' },
    { name: 'deonibus', enabled: true, last_success: null },
    { name: 'buson', enabled: true, last_success: '2026-12-29T00:00:00Z' },
    { name: 'blablacar', enabled: true, last_success: null },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SRC-PAINEL — saúde das fontes', () => {
  it('lista as 7 fontes quando o /api/sources responde (shape do P4)', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse(P4_SOURCES))));
    render(<SourcesPanel />);

    for (const name of ['clickbus', 'buser', 'flixbus', 'queropassagem', 'deonibus', 'buson', 'blablacar']) {
      expect(await screen.findByText(name, { exact: true })).toBeInTheDocument();
    }
    // Fonte desativada aparece com o status correspondente (title do chip).
    expect(screen.getByTitle('desativada')).toBeInTheDocument();
  });

  it('oculta o painel silenciosamente quando o endpoint é 404 (backend antigo)', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(jsonResponse({ detail: 'Not Found' }, false))));
    const { container } = render(<SourcesPanel />);
    // 404 → catch → rows null → nada renderiza.
    expect(container.querySelector('[role="status"]')).toBeNull();
  });

  it('aceita o shape alternativo em mapa { fonte: {...} } e descarta payloads inválidos', () => {
    expect(parseSourcesPayload(P4_SOURCES)?.map((r) => r.name)).toHaveLength(7);
    expect(parseSourcesPayload({ clickbus: { enabled: true, last_success: '2026-12-31T00:00:00Z' } })?.[0].name).toBe('clickbus');
    expect(parseSourcesPayload({ summary: {}, sources: [] })).toBeNull();
    expect(parseSourcesPayload(null)).toBeNull();
    expect(parseSourcesPayload('x')).toBeNull();
  });
});
