/**
 * DASHBOARD DE PREÇO (D1–D5) — webapp/components/PriceHistory.tsx.
 *
 * GET /api/prices/history (T7, histórico local append-only do cache) →
 * painel SVG PURO (zero dependência de chart) abaixo dos resultados:
 *  - D1: min-preço por dia da janela (30 dias), barras + hover/tooltip,
 *    eixo Y em BRL;
 *  - D2: resumo "menor na janela" (valor + dia + delta vs mediana) e
 *    "viagem mais barata registrada" (travel_date do min global — não é
 *    recomendação de "quando comprar", dado histórico local);
 *  - D3: tendência 7d vs 7d anteriores (coleta, não viagem) — subindo/
 *    caindo/estável, chip OCULTO quando falta uma das metades;
 *  - D4: encadeamento na Home — só renderiza com resultados; SEM dados/
 *    404/endpoint ausente → escondido (fallback silencioso T20);
 *  - D5: a11y (aria-busy no loading, role="img" + aria-label no gráfico,
 *    valores em texto visível, estático sob prefers-reduced-motion),
 *    PWA/CSP intactas (nada novo para cachear/proibir).
 *
 * 100% hermético: fetch mockado (mesmo padrão do date-grid-calendar.test
 *   — `jsonResponse` + `vi.stubGlobal('fetch')`), zero rede.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { useState } from 'react';
import type { ReactElement } from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import {
  PriceHistory,
  parsePriceHistoryPayload,
  perDayMin,
  bestDay,
  medianOf,
  trendOf,
  PRICE_HIST_DAYS,
  type PriceHistoryEntry,
} from '../components/PriceHistory';
import Home from '../pages/index';
import { I18nProvider } from '../i18n';
import type { SearchResponse, Trip } from '../types/trip';

/* ── fixtures ── */
function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

const NOW = Date.now();
const isoAgo = (days: number) => new Date(NOW - days * 86_400_000).toISOString();

/* 3 travel_dates × 2 fontes; ts espalhados nas 3 faixas de 7 dias
   (A = <7d, B = 7–14d, C = >14d) para a tendência:
   A = min(135, 89.5, 95) = 89.5 | B = min(120, 99.9) = 99.9 → -10.4% = "caindo".
   perDayMin: 10/02→120, 11/02→99.9, 12/02→89.5; mediana = 99.9;
   menor da janela = 89.5 em 2027-02-12 (delta vs mediana: -10%). */
const HIST_PAYLOAD = {
  origin: 'São Paulo',
  destination: 'Curitiba',
  days: 30,
  count: 6,
  entries: [
    { source: 'clickbus', travel_date: '2027-02-10', ts: isoAgo(10), min_price_brl: 120, avg_price_brl: 128.4, n_segments: 14 },
    { source: 'flixbus', travel_date: '2027-02-10', ts: isoAgo(3), min_price_brl: 135, avg_price_brl: 141.0, n_segments: 9 },
    { source: 'clickbus', travel_date: '2027-02-11', ts: isoAgo(10), min_price_brl: 99.9, avg_price_brl: 110.2, n_segments: 18 },
    { source: 'buser', travel_date: '2027-02-11', ts: isoAgo(20), min_price_brl: 150, avg_price_brl: 152.0, n_segments: 6 },
    { source: 'flixbus', travel_date: '2027-02-12', ts: isoAgo(3), min_price_brl: 89.5, avg_price_brl: 97.1, n_segments: 11 },
    { source: 'deonibus', travel_date: '2027-02-12', ts: isoAgo(2), min_price_brl: 95, avg_price_brl: 101.5, n_segments: 8 },
  ],
};

function mockFetch(handler: (url: string) => Promise<Response>) {
  const fetchFn = vi.fn((input: RequestInfo | URL) => handler(String(input)));
  vi.stubGlobal('fetch', fetchFn);
  return fetchFn;
}

function mockHistory(payload: unknown, ok = true) {
  return mockFetch((url) =>
    url.includes('/api/prices/history')
      ? Promise.resolve(jsonResponse(payload, ok))
      : Promise.resolve(jsonResponse([])),
  );
}

/* ── T21 — mesmo helper do reduced-motion.test.tsx (matchMedia do setup.ts
      é re-escriturável). A panel de preço NEM TEM movimento JS (só
      transição de cor) — o teste abaixo prova que o render segue íntegro
      com o flag ligado. ── */
function setPrefersReducedMotion(reduced: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: reduced ? query === '(prefers-reduced-motion: reduce)' : false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setPrefersReducedMotion(false);
  localStorage.removeItem('findbus.lang');
});

/* ══════════════════ D1 — componente: render com dados ══════════════════ */

describe('PriceHistory — render com dados (D1)', () => {
  it('busca /api/prices/history (origin/destination/days=30 + AbortSignal) e desenha barras SVG + chips exatos', async () => {
    const fetchFn = mockHistory(HIST_PAYLOAD);
    render(<PriceHistory origin="São Paulo" destination="Curitiba" />);

    expect(await screen.findByText('Preços da rota (últimos 30 dias)')).toBeInTheDocument();

    // 1º arg: a URL exata; 2º arg: options com signal (guard de 30s).
    expect(fetchFn).toHaveBeenCalledWith(
      expect.stringContaining('/api/prices/history?'),
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    const call = fetchFn.mock.calls.find((c) => String(c[0]).includes('/api/prices/history'));
    expect(call).toBeDefined();
    const qs = new URLSearchParams(String(call![0]).split('?')[1]);
    expect(qs.get('origin')).toBe('São Paulo');
    expect(qs.get('destination')).toBe('Curitiba');
    expect(qs.get('days')).toBe(String(PRICE_HIST_DAYS));

    // Gráfico SVG puro: container role="img", 3 barras (1 por travel_date).
    const chart = screen.getByRole('img');
    const svg = chart.querySelector('svg')!;
    expect(svg).not.toBeNull();
    const bars = Array.from(svg.querySelectorAll('rect')).filter((r) => !r.hasAttribute('data-hit'));
    expect(bars).toHaveLength(3);
    // Eixo Y em BRL ("R$ …").
    expect(svg.querySelector('text')!.textContent).toMatch(/R\$/);

    // Chips com valores exatos (BRL pt-BR não traduzido; dd/mm).
    expect(screen.getByText('Menor na janela: R$ 89,50 (12/02)')).toBeInTheDocument();
    expect(screen.getByText('vs mediana: -10%')).toBeInTheDocument();
    expect(screen.getByText('caindo')).toBeInTheDocument();
    expect(screen.getByText('Viagem mais barata registrada: 12/02')).toBeInTheDocument();
    // Postura honesta (dado local, não cotação de mercado).
    expect(screen.getByText('dados locais das suas buscas')).toBeInTheDocument();

    // Hover/tooltip: a coluna de 10/02 (min 120) alimenta o readout.
    const hits = Array.from(svg.querySelectorAll<SVGRectElement>('rect[data-hit]'));
    expect(hits).toHaveLength(3);
    fireEvent.mouseEnter(hits[0]);
    expect(screen.getByText('R$ 120,00 · 10/02')).toBeInTheDocument();
    fireEvent.mouseLeave(hits[0]);
    expect(screen.queryByText('R$ 120,00 · 10/02')).toBeNull();
  });
});

/* ══════════════════ D4 — fallbacks silenciosos ══════════════════ */

describe('PriceHistory — oculto quando não há dados (D4)', () => {
  it('404 (build antigo do backend / rewrite ausente) → oculto, sem erro na UI', async () => {
    mockHistory({ detail: 'Not Found' }, false);
    render(<PriceHistory origin="São Paulo" destination="Curitiba" />);
    // O loading shell pode aparecer antes do reject; depois, nada.
    await waitFor(() => expect(screen.queryByText('Preços da rota (últimos 30 dias)')).toBeNull());
    expect(screen.queryByText(/erro|falha|não foi possível/i)).toBeNull();
  });

  it('janela vazia (rota inédita local / findbus wipe) → oculto (T20)', async () => {
    mockHistory({ origin: 'A', destination: 'B', days: 30, count: 0, entries: [] });
    render(<PriceHistory origin="A" destination="B" />);
    await waitFor(() => expect(screen.queryByText('Preços da rota (últimos 30 dias)')).toBeNull());
    expect(screen.queryByText(/Carregando/i)).toBeNull();
  });

  it('cidades vazias → zero fetch (o componente nem monta busca)', async () => {
    const fetchFn = mockFetch(() => Promise.resolve(jsonResponse([])));
    render(<PriceHistory origin="" destination="Curitiba" />);
    await new Promise((r) => setTimeout(r, 0));
    expect(
      fetchFn.mock.calls.filter((c) => String(c[0]).includes('/api/prices/history'))
    ).toHaveLength(0);
    expect(screen.queryByText('Preços da rota (últimos 30 dias)')).toBeNull();
  });
});

/* ══════════════════ parse defensivo ══════════════════ */

describe('parsePriceHistoryPayload — defensivo (padrão parsePriceCalendar)', () => {
  it('extrai as linhas válidas (ts vira ms; campos extras opcionais)', () => {
    const rows = parsePriceHistoryPayload(HIST_PAYLOAD);
    expect(rows).toHaveLength(6);
    expect(rows![0]).toMatchObject({ source: 'clickbus', travel_date: '2027-02-10', min_price_brl: 120 });
    expect(Number.isFinite(rows![0].ts)).toBe(true);
    expect(rows![0].avg_price_brl).toBe(128.4);
  });

  it('sem entries / entries não-array / payload não-objeto → null (oculto)', () => {
    expect(parsePriceHistoryPayload({})).toBeNull();
    expect(parsePriceHistoryPayload({ entries: 'não é array' })).toBeNull();
    expect(parsePriceHistoryPayload({ entries: [] })).toBeNull();
    expect(parsePriceHistoryPayload(null)).toBeNull();
    expect(parsePriceHistoryPayload('x')).toBeNull();
  });

  it('linhas quebradas são descartadas; todas quebradas → null', () => {
    // min_price_brl string ("R$ 99" → não é number) → linha fora.
    expect(parsePriceHistoryPayload({ entries: [{ min_price_brl: 'R$ 99', ts: isoAgo(1), travel_date: '2027-02-10' }] })).toBeNull();
    // ts não parseável → linha fora.
    expect(parsePriceHistoryPayload({ entries: [{ min_price_brl: 10, ts: 'not-a-date', travel_date: '2027-02-10' }] })).toBeNull();
    // ts ausente / travel_date ausente → linha fora.
    expect(parsePriceHistoryPayload({ entries: [{ min_price_brl: 10, ts: isoAgo(1) }] })).toBeNull();
    expect(parsePriceHistoryPayload({ entries: [{ min_price_brl: 10, travel_date: '2027-02-10' }] })).toBeNull();
    // Linha íntegra entre lixo → só a boa sobrevive.
    const rows = parsePriceHistoryPayload({
      entries: [null, 'x', { min_price_brl: 5, ts: isoAgo(1), travel_date: '2027-02-10' }],
    });
    expect(rows).toHaveLength(1);
    expect(rows![0].min_price_brl).toBe(5);
  });
});

/* ══════════════════ D2/D3 — funções puras ══════════════════ */

describe('perDayMin / bestDay / medianOf / trendOf (D2/D3)', () => {
  const mk = (
    min: number,
    daysAgo: number,
    travelDate = '2027-02-10',
    source = 'clickbus',
  ): PriceHistoryEntry => ({
    source,
    travel_date: travelDate,
    ts: NOW - daysAgo * 86_400_000,
    min_price_brl: min,
    avg_price_brl: null,
    n_segments: null,
  });

  it('perDayMin: agrupa por travel_date entre fontes, min + contagem, ordem cronológica', () => {
    const rows = [
      mk(120, 10, '2027-02-12'),
      mk(90, 3, '2027-02-10', 'flixbus'),
      mk(110, 10, '2027-02-12'),
      mk(95, 2, '2027-02-10'),
    ];
    expect(perDayMin(rows)).toEqual([
      { date: '2027-02-10', min: 90, count: 2 },
      { date: '2027-02-12', min: 110, count: 2 },
    ]);
  });

  it('bestDay: o travel_date do min global; empate → data mais ANTECIDA', () => {
    const rows = [mk(80, 2, '2027-02-15'), mk(80, 10, '2027-02-08'), mk(90, 1, '2027-02-16')];
    expect(bestDay(rows)).toEqual({ date: '2027-02-08', price: 80 });
    expect(bestDay([])).toBeNull();
  });

  it('medianOf: vetor par e ímpar; vazio → null', () => {
    expect(medianOf([4, 1, 3, 2])).toBe(2.5);
    expect(medianOf([5, 1, 9])).toBe(5);
    expect(medianOf([42])).toBe(42);
    expect(medianOf([])).toBeNull();
  });

  it('trendOf: A<B-5% → "caindo"; A>B+5% → "subindo"; |Δ|<5% → "estável"; metade faltando → null', () => {
    const tNow = NOW;
    // A = min dos ts em [now-7d, now); B = min dos ts em [now-14d, now-7d).
    expect(trendOf([mk(90, 3), mk(100, 10)], tNow)).toBe('down');
    expect(trendOf([mk(110, 3), mk(100, 10)], tNow)).toBe('up');
    expect(trendOf([mk(103, 3), mk(100, 10)], tNow)).toBe('flat');
    // Limite exato: ±5% NÃO é "estável" (|Δ| < 0.05, estrito).
    expect(trendOf([mk(105, 3), mk(100, 10)], tNow)).toBe('up');
    expect(trendOf([mk(95, 3), mk(100, 10)], tNow)).toBe('down');
    // Só B preenchido / só A / vazio → null (chip oculto, sem "dados insuficientes").
    expect(trendOf([mk(100, 10)], tNow)).toBeNull();
    expect(trendOf([mk(100, 3)], tNow)).toBeNull();
    expect(trendOf([], tNow)).toBeNull();
  });

  it('trendOf: "7d" = 7 dias de COLETA (ts) — travel_date no futuro não afeta', () => {
    const tNow = NOW;
    // Linhas coletadas HÁ 3 dias com viagem em março (fora de qualquer
    // janela de viagem "recente"): contam para A pelo ts, e nada mais.
    expect(trendOf([mk(50, 3, '2027-03-30'), mk(100, 10, '2027-03-01')], tNow)).toBe('down');
  });
});

/* ══════════════════ D5 — a11y ══════════════════ */

describe('PriceHistory — a11y (D5)', () => {
  it('loading: região com aria-busy + spinner (padrão exato da DateGrid)', async () => {
    mockFetch(() => new Promise<Response>(() => {})); // nunca resolve
    render(<PriceHistory origin="A" destination="B" />);
    const loading = await screen.findByText('Carregando histórico de preços…');
    // O texto é filho direto do span aria-busy (padrão exato da DateGrid).
    expect(loading).toHaveAttribute('aria-busy', 'true');
    expect(loading.querySelector('[aria-hidden="true"]')).not.toBeNull();
  });

  it('gráfico: container role="img" com aria-label (valores no texto); SVG decorativo', async () => {
    mockHistory(HIST_PAYLOAD);
    render(<PriceHistory origin="São Paulo" destination="Curitiba" />);
    await screen.findByText('Menor na janela: R$ 89,50 (12/02)');
    const chart = screen.getByRole('img');
    expect(chart).toHaveAttribute(
      'aria-label',
      expect.stringContaining('R$ 89,50'),
    );
    expect(chart.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  it('prefers-reduced-motion: render segue estático e íntegro (não há transform JS para gatear)', async () => {
    setPrefersReducedMotion(true);
    mockHistory(HIST_PAYLOAD);
    render(<PriceHistory origin="São Paulo" destination="Curitiba" />);
    await screen.findByText('Menor na janela: R$ 89,50 (12/02)');
    const region = screen.getByRole('region', { name: 'Preços da rota (últimos 30 dias)' });
    // Íntegro: chips + 3 barras + hit-areas presentes.
    expect(region.querySelectorAll('rect[data-hit]')).toHaveLength(3);
    // Estático: nenhum elemento do painel com transform inline.
    expect(region.querySelectorAll('[style*="transform"]')).toHaveLength(0);
  });
});

/* ══════════════════ D3/i18n — EN completo, BRL intocado ══════════════════ */

describe('PriceHistory — i18n EN (D3)', () => {
  it('labels em inglês; PREÇOS e datas permanecem BRL/pt-BR (dados não são traduzidos)', async () => {
    localStorage.setItem('findbus.lang', 'en');
    mockHistory(HIST_PAYLOAD);
    render(
      <I18nProvider>
        <PriceHistory origin="São Paulo" destination="Curitiba" />
      </I18nProvider>,
    );
    expect(await screen.findByText('Route prices (last 30 days)')).toBeInTheDocument();
    expect(screen.getByText('Lowest in window: R$ 89,50 (12/02)')).toBeInTheDocument();
    expect(screen.getByText('vs median: -10%')).toBeInTheDocument();
    expect(screen.getByText('falling')).toBeInTheDocument();
    expect(screen.getByText('Lowest recorded price: trip on 12/02')).toBeInTheDocument();
    expect(screen.getByText('local data from your searches')).toBeInTheDocument();
    // O chip em pt (a fonte da verdade) desapareceu com a troca de idioma.
    expect(screen.queryByText('Viagem mais barata registrada: 12/02')).toBeNull();
  });
});

/* ══════════════════ D4 — integração na Home ══════════════════ */

describe('Home — painel de preço no fluxo de busca (D4)', () => {
  const TRIP: Trip = {
    type: 'direct',
    is_direct: true,
    bus_company: 'Guaíra',
    departure: '2027-02-10T08:00:00',
    arrival: '2027-02-10T14:00:00',
    price_brl: 159.9,
    source: 'clickbus',
  };

  function installFetch(searchPayload: SearchResponse) {
    const fetchFn = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
      if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
      if (url.includes('/api/prices/history')) return Promise.resolve(jsonResponse(HIST_PAYLOAD));
      if (url.includes('/api/prices/calendar')) return Promise.resolve(jsonResponse({ calendar: [] }));
      if (url.includes('/api/search')) return Promise.resolve(jsonResponse(searchPayload));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal('fetch', fetchFn);
    return fetchFn;
  }

  async function searchOnHome() {
    render(<Home />);
    fireEvent.change(screen.getByLabelText('Origem'), { target: { value: 'São Paulo' } });
    fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Curitiba' } });
    fireEvent.click(screen.getByRole('button', { name: /Buscar passagens/ }));
  }

  it('busca com rotas → painel aparece (fetch do /api/prices/history) abaixo dos resultados', async () => {
    const fn = installFetch({ routes: [TRIP], total: 1, return_routes: [], return_total: 0 });
    await searchOnHome();
    expect(await screen.findByText('Menor na janela: R$ 89,50 (12/02)')).toBeInTheDocument();
    // O fetch do dashboard aconteceu EXATAMENTE 1× (chave estável de refetch).
    const historyCalls = fn.mock.calls.filter((c) => String(c[0]).includes('/api/prices/history'));
    expect(historyCalls).toHaveLength(1);
  });

  it('busca SEM rotas → zero fetch do /api/prices/history (gated em hasResults)', async () => {
    const fn = installFetch({ routes: [], total: 0, return_routes: [], return_total: 0 });
    await searchOnHome();
    expect(await screen.findByText('Sem resultados')).toBeInTheDocument();
    // Deixa os assentamentos assíncronos da página completarem.
    await new Promise((r) => setTimeout(r, 0));
    const historyCalls = fn.mock.calls.filter((c) => String(c[0]).includes('/api/prices/history'));
    expect(historyCalls).toHaveLength(0);
  });
});

/* ══════════════════ memo — o painel não re-renderiza a cada lote SSE ═══════ */

describe('PriceHistory — memo (revisão adversarial)', () => {
  type InnerFn = (props: { origin: string; destination: string }) => ReactElement;
  const wrapper = PriceHistory as unknown as { $$typeof: symbol; type: InnerFn };
  const originalInner = wrapper.type;
  let innerSpy: ReturnType<typeof vi.fn<InnerFn>>;

  // Pai que re-renderiza SEM mudar as cidades (lote SSE/tecla) e um controle
  // que TROCA as cidades (re-render legítimo).
  function Harness({ origin, destination }: { origin: string; destination: string }) {
    const [tick, setTick] = useState(0);
    const [dest, setDest] = useState(destination);
    return (
      <div>
        <PriceHistory origin={origin} destination={dest} />
        <button type="button" onClick={() => setTick((v) => v + 1)}>
          pai re-renderiza {tick}
        </button>
        <button type="button" onClick={() => setDest('Belo Horizonte')}>
          cidade nova
        </button>
      </div>
    );
  }

  beforeEach(() => {
    innerSpy = vi.fn(originalInner) as ReturnType<typeof vi.fn<InnerFn>>;
    wrapper.type = innerSpy;
    mockHistory(HIST_PAYLOAD);
  });
  afterEach(() => {
    wrapper.type = originalInner;
  });

  it('o wrapper é React.memo', () => {
    expect(wrapper.$$typeof).toBe(Symbol.for('react.memo'));
    expect(typeof wrapper.type).toBe('function');
  });

  it('re-render do pai com a MESMA perna não reexecuta o componente', async () => {
    render(<Harness origin="São Paulo" destination="Curitiba" />);
    await screen.findByText('Preços da rota (últimos 30 dias)');
    const afterMount = innerSpy.mock.calls.length;
    expect(afterMount).toBeGreaterThan(0);

    // Mesma perna (só o pai re-renderiza) → o memo salta a execução interna.
    fireEvent.click(screen.getByText('pai re-renderiza 0'));
    await waitFor(() => expect(screen.getByText('pai re-renderiza 1')).toBeInTheDocument());
    expect(innerSpy.mock.calls.length).toBe(afterMount);
  });

  it('perna NOVA executa o componente (controle — o memo não trava refetch)', async () => {
    render(<Harness origin="São Paulo" destination="Curitiba" />);
    await screen.findByText('Preços da rota (últimos 30 dias)');
    const afterMount = innerSpy.mock.calls.length;

    fireEvent.click(screen.getByText('cidade nova'));
    await waitFor(() =>
      expect(innerSpy.mock.calls.length).toBeGreaterThan(afterMount),
    );
  });
});
