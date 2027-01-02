/**
 * M1 — página /monitor: 3 painéis ao vivo (PROVEDORES, BUSCAS RECENTES e
 * EVENTOS) + link "Monitor" no header da home.
 *
 *  - (a) GET /api/sources (endpoint EXISTENTE do P4) — 8 linhas com
 *    status por texto, tempo relativo e métricas T2/M1; auto-refresh 15s;
 *  - (b) GET /api/searches (M2, ring buffer em memória) — linha
 *    EXPANDÍVEL por fonte (chips ok/zero/erro/timeout/pulada + n_rotas +
 *    duracao_s): a resposta visual a "achei 1 resultado, os outros
 *    falharam?"; auto-refresh 10s + refresh manual;
 *  - (c) GET /api/events (M3, cauda do JSONL do stealth) — resumo curto
 *    por linha; auto-refresh 30s; `[]` → vazio honesto;
 *  - fallback SILENCIOSO por painel (T20/SourcesPanel): 404/endpoint
 *    ausente/shape quebrado → o painel some, o chrome da página segue;
 *  - a11y: status por TEXTO (colorblind-safe), aria-expanded no expand.
 *
 * 100% hermético: fetch mockado (`jsonResponse` + `vi.stubGlobal` —
 *  padrão price-history/sources-panel), zero rede; contadores de
 *  auto-refresh com fake timers (padrão progressive-search).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, render, screen, fireEvent } from '@testing-library/react';
import { MonitorProviderBoard, PROVIDERS_REFRESH_MS } from '../components/MonitorProviderBoard';
import {
  MonitorRecentSearches,
  SEARCHES_REFRESH_MS,
  parseSearchesPayload,
} from '../components/MonitorRecentSearches';
import { MonitorLiveEvents, EVENTS_REFRESH_MS, parseEventsPayload, eventSummary } from '../components/MonitorLiveEvents';
import Monitor from '../pages/monitor';
import Home from '../pages/index';

/* ── infra de fetch fakeado (mesmo padrão da casa) ── */
function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

function mockFetch(handler: (url: string) => Promise<Response>) {
  const fetchFn = vi.fn((input: RequestInfo | URL) => handler(String(input)));
  vi.stubGlobal('fetch', fetchFn);
  return fetchFn;
}

function mockAll(
  sources: unknown,
  searches: unknown,
  events: unknown,
  options: { sourcesOk?: boolean; searchesOk?: boolean; eventsOk?: boolean } = {},
) {
  const { sourcesOk = true, searchesOk = true, eventsOk = true } = options;
  return mockFetch((url) => {
    if (url.includes('/api/sources')) return Promise.resolve(jsonResponse(sources, sourcesOk));
    if (url.includes('/api/searches')) return Promise.resolve(jsonResponse(searches, searchesOk));
    if (url.includes('/api/events')) return Promise.resolve(jsonResponse(events, eventsOk));
    /* Home (teste do link do header): os demais endpoints da casa. */
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(jsonResponse({ routes: [], total: 0, return_routes: [], return_total: 0 }));
  });
}

/* ── fixtures (referências de tempo relativas ao NOW real — 1s de
      imprecisão do clock não muda o bucket em nenhum dos valores). */
const NOW_MS = Date.now();
const NOW_S = NOW_MS / 1000;
const isoAgoMin = (min: number) => new Date(NOW_MS - min * 60_000).toISOString();

const PROVIDERS_A = {
  summary: { total: 8, enabled: 8 },
  sources: [
    { name: 'clickbus', enabled: true, last_success: isoAgoMin(40), success_rate: 0.9, path_bff_ratio: 0.85, p50_latency_s: 3.2 },
    { name: 'buser', enabled: true, last_success: null, success_rate: null, path_bff_ratio: null, p50_latency_s: null },
    { name: 'flixbus', enabled: true, last_success: isoAgoMin(60 * 30), success_rate: 0.7, path_bff_ratio: 0.6, p50_latency_s: 5.5 },
    { name: 'queropassagem', enabled: true, last_success: null, success_rate: null },
    { name: 'deonibus', enabled: true, last_success: isoAgoMin(5), success_rate: 1.0, path_bff_ratio: 1.0, p50_latency_s: 1.2 },
    { name: 'buson', enabled: true, last_success: isoAgoMin(60 * 50), success_rate: 0.5, path_bff_ratio: 0.4, p50_latency_s: 7.7 },
    { name: 'busbud', enabled: true, last_success: null, success_rate: null },
    { name: 'blablacar', enabled: false, last_success: null, success_rate: null },
  ],
};

/* Busca da dúvida do usuário: 1 provedor ok, os demais zero/erro/
   timeout/pulada — é o caso que o painel (b) existe para responder. */
const SEARCHES_A = [
  {
    ts: NOW_S - 120,
    origin: 'são paulo',
    destination: 'curitiba',
    date: '2027-01-05',
    por_fonte: [
      { nome: 'clickbus', status: 'ok', n_rotas: 3, duracao_s: 12.4 },
      { nome: 'flixbus', status: 'zero', n_rotas: 0, duracao_s: 9.1 },
      { nome: 'buser', status: 'erro', n_rotas: 0, duracao_s: 7.2 },
      { nome: 'buson', status: 'timeout', n_rotas: 0, duracao_s: 45.0 },
      { nome: 'busbud', status: 'pulada', n_rotas: 0, duracao_s: null },
    ],
    n_total: 7,
    erro: null,
    cache_hit: false,
    return_date: '2027-01-08',
    return_total: 2,
  },
  {
    ts: NOW_S - 3600,
    origin: 'rio de janeiro',
    destination: 'fortaleza',
    date: '2027-02-01',
    por_fonte: [],
    n_total: 0,
    erro: 'Cidade não encontrada: Foo',
    cache_hit: false,
    return_date: null,
    return_total: 0,
  },
  {
    ts: NOW_S - 7200,
    origin: 'belo horizonte',
    destination: 'porto alegre',
    date: '2027-03-01',
    por_fonte: [],
    n_total: 5,
    erro: null,
    cache_hit: true,
    return_date: null,
    return_total: 0,
  },
];

const EVENTS_A = [
  { ts: NOW_S - 2, event: 'success', source: 'clickbus', exit: 'direct', identity: 7, path: 'bff', duration_s: 8.3 },
  { ts: NOW_S - 60, event: 'failure', source: 'buser', exit: '1.2.3.4:8080', identity: 12, signals: { challenge: true }, path: 'browser', duration_s: 31.0 },
  { ts: NOW_S - 300, event: 'bff_drift', source: 'queropassagem', exit: 'direct', identity: 3, shape_hash: '9f2ab1cd', missing_keys: ['data'] },
];

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/* ═══════════════════════════ PAINEL (a) ═══════════════════════════ */

describe('MonitorProviderBoard — PROVEDORES ao vivo (GET /api/sources)', () => {
  it('lista as 8 fontes com status por TEXTO, tempo relativo e métricas quando presentes', async () => {
    mockAll(PROVIDERS_A, [], []);
    const { container } = render(<MonitorProviderBoard />);

    expect(await screen.findByText('Provedores ao vivo')).toBeInTheDocument();
    const table = container.querySelector('table');
    expect(table).not.toBeNull();

    /* 8 linhas (th scope=row = nome da fonte). */
    const rowNames = Array.from(container.querySelectorAll('th[scope="row"]')).map((el) => el.textContent);
    expect(rowNames).toEqual([
      'clickbus', 'buser', 'flixbus', 'queropassagem', 'deonibus', 'buson', 'busbud', 'blablacar',
    ]);

    /* Status por texto (cor é reforço, nunca o único canal). */
    expect(screen.getAllByText('ativo').length).toBeGreaterThanOrEqual(1); // clickbus/deonibus tem última coleta
    expect(screen.getByText('desativada')).toBeInTheDocument(); // blablacar
    expect(screen.getAllByText('sem coleta recente').length).toBeGreaterThanOrEqual(1); // buser/queropassagem

    /* Tempo relativo (40min → 'min'; 30h → 'day', arredondado p/ dias). */
    expect(screen.getByText('há 40 min')).toBeInTheDocument();
    expect(screen.getByText('há 1 d')).toBeInTheDocument();

    /* Métricas T2/M1 só quando a chave existe (oculto-quando-ausente). */
    expect(screen.getByText('90%')).toBeInTheDocument(); // success_rate 0.9
    expect(screen.getByText('3.2s')).toBeInTheDocument(); // p50
    expect(screen.getByText('85%')).toBeInTheDocument(); // bff 0.85
    /* Fonte sem as chaves (busbud) → '—' nas 3 colunas métricas. */
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(3);
  });

  it('404 (backend antigo / rewrite ausente) → painel oculto silenciosamente', async () => {
    mockAll({ summary: {}, sources: [] }, [], [], { sourcesOk: false });
    const { container } = render(<MonitorProviderBoard />);
    await act(async () => {});
    expect(container.querySelector('table')).toBeNull();
    expect(screen.queryByText('Provedores ao vivo')).not.toBeInTheDocument();
  });

  it('shape quebrado (payload não reconhecido) → painel oculto', async () => {
    mockAll({ x: 1 }, [], []);
    const { container } = render(<MonitorProviderBoard />);
    await act(async () => {});
    expect(container.querySelector('table')).toBeNull();
  });

  it('auto-refresh a cada 15s: o 2º tick refaz o fetch e atualiza as linhas', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2027-01-02T12:00:00Z').getTime());
    const T0 = Date.now();
    const iso = (minAgo: number) => new Date(T0 - minAgo * 60_000).toISOString();
    /* `next` mutável: cada fetch devolve o payload vigente na hora.
       TODAS as timestamps saem de `iso()` (relativas ao T0 congelado do
       fake clock) — nunca do NOW real do módulo. */
    let next: unknown = {
      summary: { total: 2, enabled: 2 },
      sources: [
        { name: 'clickbus', enabled: true, last_success: iso(40), success_rate: 0.9, path_bff_ratio: 0.85, p50_latency_s: 3.2 },
        { name: 'buser', enabled: true, last_success: iso(3), success_rate: 0.8, path_bff_ratio: 0.5, p50_latency_s: 2.1 },
      ],
    };
    const fetchFn = mockFetch((url) => {
      if (url.includes('/api/sources')) return Promise.resolve(jsonResponse(next));
      return Promise.resolve(jsonResponse([]));
    });

    render(<MonitorProviderBoard />);
    await act(async () => {}); // flush do fetch #1
    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(screen.getByText('há 40 min')).toBeInTheDocument();

    next = {
      ...PROVIDERS_A,
      sources: [
        { name: 'clickbus', enabled: true, last_success: iso(5), success_rate: 1.0, path_bff_ratio: 0.95, p50_latency_s: 9.9 },
      ],
    };
    act(() => { vi.advanceTimersByTime(PROVIDERS_REFRESH_MS); }); // tick #2 dispara o fetch #2
    await act(async () => { await Promise.resolve(); }); // flush do fetch #2

    expect(fetchFn).toHaveBeenCalledTimes(2);
    expect(screen.getByText('há 5 min')).toBeInTheDocument();
    expect(screen.getByText('9.9s')).toBeInTheDocument();
  });
});

/* ═══════════════════════════ PAINEL (b) ═══════════════════════════ */

describe('MonitorRecentSearches — BUSCAS RECENTES (GET /api/searches)', () => {
  it('lista as buscas com n_total e EXPANDIR mostra os chips por fonte', async () => {
    mockAll(PROVIDERS_A, SEARCHES_A, EVENTS_A);
    render(<MonitorRecentSearches />);

    expect(await screen.findByText('Buscas recentes')).toBeInTheDocument();
    /* Linha 1: origem → destino + data + tempo relativo + total. */
    const first = screen.getByRole('button', { name: /Detalhar são paulo/ });
    expect(first).toHaveTextContent('são paulo');
    expect(first).toHaveTextContent('curitiba');
    expect(first).toHaveTextContent('2027-01-05');
    expect(first).toHaveTextContent('7 resultados');
    expect(first).toHaveTextContent('volta: 2 resultados em 2027-01-08');
    expect(first).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(first);
    expect(first).toHaveAttribute('aria-expanded', 'true');

    /* Chips por fonte — a resposta à dúvida "os outros falharam?". */
    expect(screen.getByText('clickbus · ok · 3 rotas · 12.4s')).toBeInTheDocument();
    expect(screen.getByText('flixbus · 0 rotas · 9.1s')).toBeInTheDocument();
    expect(screen.getByText('buser · erro · 7.2s')).toBeInTheDocument();
    expect(screen.getByText('buson · estourou o prazo · 45s')).toBeInTheDocument();
    expect(screen.getByText('busbud · pulada')).toBeInTheDocument();
  });

  it('erro de validação e cache HIT têm suas linhas próprias (honestas)', async () => {
    mockAll(PROVIDERS_A, SEARCHES_A, []);
    render(<MonitorRecentSearches />);

    expect(await screen.findByText('busca terminou em erro: Cidade não encontrada: Foo')).toBeInTheDocument();
    expect(screen.getByText('atendida do cache local — nenhuma operadora chamada')).toBeInTheDocument();

    /* Expandir a busca em erro (sem por_fonte) → nota vazia honesta. */
    fireEvent.click(screen.getByRole('button', { name: /Detalhar rio de janeiro/ }));
    expect(screen.getByText('nenhuma chamada por fonte nesta busca')).toBeInTheDocument();
  });

  it('`[]` → linha vazia honesta; 404 ou shape não-array → painel oculto', async () => {
    mockAll(PROVIDERS_A, [], []);
    const first = render(<MonitorRecentSearches />);
    expect(await screen.findByText('Nenhuma busca registrada — o histórico é em memória e some no restart da API')).toBeInTheDocument();
    first.unmount();
    vi.unstubAllGlobals();

    /* 404 (backend antigo sem M2 / rewrite ausente) → oculto. */
    mockAll(PROVIDERS_A, [], [], { searchesOk: false });
    const notFound = render(<MonitorRecentSearches />);
    await act(async () => {});
    expect(notFound.container.querySelector('section')).toBeNull();
    vi.unstubAllGlobals();

    /* 200 mas shape não-array → parse null → oculto. */
    mockAll(PROVIDERS_A, { not: 'an array' }, []);
    const broken = render(<MonitorRecentSearches />);
    await act(async () => {});
    expect(broken.container.querySelector('section')).toBeNull();
  });

  it('refresh manual refaz o fetch na hora; auto-refresh a cada 10s faz o mesmo', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2027-01-02T12:00:00Z').getTime());
    const fetchFn = mockAll(PROVIDERS_A, [], []);
    render(<MonitorRecentSearches />);
    await act(async () => {}); // flush do fetch #1 (entries = [] → painel com vazio honesto)
    expect(fetchFn).toHaveBeenCalledTimes(1);

    /* Botão manual: aborta o voo e refaz na hora (fetch #2). */
    fireEvent.click(screen.getByRole('button', { name: 'Atualizar' }));
    await act(async () => {});
    expect(fetchFn).toHaveBeenCalledTimes(2);

    /* Auto-refresh: o tick de 10s dispara o fetch #3. */
    act(() => { vi.advanceTimersByTime(SEARCHES_REFRESH_MS); });
    await act(async () => { await Promise.resolve(); });
    expect(fetchFn).toHaveBeenCalledTimes(3);
  });

  it('parse: array não-vazio com linhas todas inválidas → null (oculto)', () => {
    expect(parseSearchesPayload([{ ts: 'x', origin: 1 }, 'nada'])).toBeNull();
    expect(parseSearchesPayload('lista')).toBeNull();
    expect(parseSearchesPayload([])).toEqual([]);
    const rows = parseSearchesPayload(SEARCHES_A);
    expect(rows?.[0].n_total).toBe(7);
    expect(rows?.[0].por_fonte[4].status).toBe('pulada');
    expect(rows?.[1].cache_hit).toBe(false);
    expect(rows?.[2].cache_hit).toBe(true);
  });
});

/* ═══════════════════════════ PAINEL (c) ═══════════════════════════ */

describe('MonitorLiveEvents — EVENTOS AO VIVO (GET /api/events)', () => {
  it('lista a cauda com resumo curto (exit · path · duração · challenge · chaves)', async () => {
    mockAll(PROVIDERS_A, [], EVENTS_A);
    render(<MonitorLiveEvents />);

    expect(await screen.findByText('Eventos ao vivo')).toBeInTheDocument();
    expect(screen.getByText('direct · bff · 8.3s')).toBeInTheDocument();
    expect(screen.getByText('1.2.3.4:8080 · browser · 31s · challenge')).toBeInTheDocument();
    expect(screen.getByText('direct · faltando: data · drift 9f2ab1cd')).toBeInTheDocument();
  });

  it('`[]` → vazio honesto; 404 ou shape quebrado → painel oculto', async () => {
    mockAll(PROVIDERS_A, [], []);
    const first = render(<MonitorLiveEvents />);
    expect(await screen.findByText('Nenhum evento de auditoria ainda (o arquivo de rotação ainda não existe)')).toBeInTheDocument();
    first.unmount();

    vi.unstubAllGlobals();
    mockAll(PROVIDERS_A, [], [], { eventsOk: false });
    const second = render(<MonitorLiveEvents />);
    await act(async () => {});
    expect(second.container.querySelector('section')).toBeNull();

    vi.unstubAllGlobals();
    mockAll(PROVIDERS_A, [], { event: 'sem ts aqui' });
    const broken = render(<MonitorLiveEvents />);
    await act(async () => {});
    expect(broken.container.querySelector('section')).toBeNull();
  });

  it('auto-refresh a cada 30s: o 2º tick refaz o fetch', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2027-01-02T12:00:00Z').getTime());
    let next: unknown = EVENTS_A;
    const fetchFn = mockFetch((url) => {
      if (url.includes('/api/events')) return Promise.resolve(jsonResponse(next));
      return Promise.resolve(jsonResponse([]));
    });
    render(<MonitorLiveEvents />);
    await act(async () => {});
    expect(screen.getByText('Eventos ao vivo')).toBeInTheDocument();

    next = [{ ts: Date.now() / 1000, event: 'success', source: 'flixbus', exit: 'direct', path: 'bff', duration_s: 4.4 }];
    act(() => { vi.advanceTimersByTime(EVENTS_REFRESH_MS); });
    await act(async () => { await Promise.resolve(); });

    expect(fetchFn).toHaveBeenCalledTimes(2);
    expect(screen.getByText('flixbus')).toBeInTheDocument();
    expect(screen.getByText('direct · bff · 4.4s')).toBeInTheDocument();
  });

  it('parse + resumo: campos ausentes seguem ausentes (verbatim)', () => {
    expect(parseEventsPayload([{ ts: NOW_S, event: 'pair_selected', source: 'clickbus', exit: 'direct', identity: 7 }])?.[0].source).toBe('clickbus');
    expect(parseEventsPayload([{ ts: NOW_S, event: 'pair_selected' }])?.[0].exit).toBeUndefined();
    expect(parseEventsPayload([42])).toBeNull();
    expect(parseEventsPayload({})).toBeNull();

    const summary = eventSummary(
      { ts: NOW_S, event: 'bff_drift', source: 'queropassagem', exit: 'direct', shape_hash: '9f2ab1cd', missing_keys: ['data', 'routes'] },
      { missing: (k) => `faltando: ${k}`, drift: (h) => `drift ${h.slice(0, 8)}` },
    );
    expect(summary).toEqual(['direct', 'faltando: data, routes', 'drift 9f2ab1cd']);
  });
});

/* ═══════════════════════════ PÁGINA + LINK ════════════════════════ */

describe('página /monitor — chrome + fallback por painel', () => {
  it('renderiza o chrome (título + voltar) mesmo com TODOS os painéis ocultos', async () => {
    mockAll(PROVIDERS_A, SEARCHES_A, EVENTS_A, { sourcesOk: false, searchesOk: false, eventsOk: false });
    render(<Monitor />);

    expect(await screen.findByText('Monitor ao vivo')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Voltar para a busca' })).toHaveAttribute('href', '/');
    /* Flush dos 3 painéis code-split + fetches 404 → todos ocultos. */
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.queryByText('Provedores ao vivo')).not.toBeInTheDocument();
    expect(screen.queryByText('Buscas recentes')).not.toBeInTheDocument();
    expect(screen.queryByText('Eventos ao vivo')).not.toBeInTheDocument();
  });

  it('com os 3 endpoints no ar, os 3 painéis aparecem', async () => {
    mockAll(PROVIDERS_A, SEARCHES_A, EVENTS_A);
    render(<Monitor />);
    expect(await screen.findByText('Provedores ao vivo')).toBeInTheDocument();
    expect(await screen.findByText('Buscas recentes')).toBeInTheDocument();
    expect(await screen.findByText('Eventos ao vivo')).toBeInTheDocument();
  });
});

describe('header da home — link "Monitor"', () => {
  it('exibe o link /monitor (discreto, padrão do nav do rodapé) com a aria-label descrita', async () => {
    /* Sources vazio: o SourcesPanel da home segue oculto (o teste mira
       só o link do header). */
    mockAll({ summary: {}, sources: [] }, [], []);
    render(<Home />);

    const link = await screen.findByRole('link', { name: 'Abrir o monitor ao vivo das buscas' });
    expect(link).toHaveTextContent('Monitor');
    expect(link).toHaveAttribute('href', '/monitor');
  });
});
