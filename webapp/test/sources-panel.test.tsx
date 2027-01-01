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

/* ── T25 — métricas por fonte (T2, aditivo): só aparecem quando o
   /api/sources traz as chaves (build novo + auditoria com
   path/duration_s); ausentes → nada (oculto, como builds antigos). */
describe('SourcesPanel — T25: path_bff_ratio + p50_latency_s', () => {
  it('exibe as métricas quando o endpoint as traz (fração → %, p50 em s)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            summary: { total: 7, enabled: 7 },
            sources: [
              {
                name: 'clickbus',
                enabled: true,
                last_success: '2026-12-31T00:00:00Z',
                path_bff_ratio: 0.85,
                p50_latency_s: 3.2,
              },
              { name: 'buser', enabled: true, last_success: null },
            ],
          })
        )
      )
    );
    render(<SourcesPanel />);

    // As duas métricas da fonte saem juntas (um text node: "BFF 85% · p50 3.2s").
    expect(await screen.findByText(/BFF 85%/)).toBeInTheDocument();
    expect(screen.getByText(/p50 3\.2s/)).toBeInTheDocument();
    // Fonte sem as métricas (null/ausente) segue sem anexo — só nome+status.
    const buser = screen.getByText('buser', { exact: true }).closest('span.inline-flex')!;
    expect(buser.textContent).not.toContain('BFF');
  });

  it('métricas null (backend novo sem estado da fonte) → nada renderiza de métrica', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            summary: { total: 2, enabled: 2 },
            sources: [
              { name: 'buson', enabled: true, last_success: null, path_bff_ratio: null, p50_latency_s: null },
            ],
          })
        )
      )
    );
    render(<SourcesPanel />);
    expect(await screen.findByText('buson', { exact: true })).toBeInTheDocument();
    expect(screen.queryByText(/BFF \d+%$/)).not.toBeInTheDocument();
    expect(screen.queryByText(/p50 \d+(\.\d+)?s/)).not.toBeInTheDocument();
  });

  it('parse: chaves ausentes (build antigo) → campos undefined (ocultos); inválidos → undefined', () => {
    const rows = parseSourcesPayload({
      summary: {},
      sources: [
        { name: 'clickbus', enabled: true, path_bff_ratio: 0.75, p50_latency_s: 1.5 },
        { name: 'buser', enabled: true, path_bff_ratio: 'alto' },
      ],
    });
    expect(rows?.[0].path_bff_ratio).toBe(0.75);
    expect(rows?.[0].p50_latency_s).toBe(1.5);
    expect(rows?.[1].path_bff_ratio).toBeUndefined();
    expect(rows?.[1].p50_latency_s).toBeUndefined();
  });
});
