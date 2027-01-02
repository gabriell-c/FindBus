/**
 * P5/ST-2 — busca progressiva via SSE (GET /api/search/stream, contrato P4):
 *  - evento `start` ({ deadline_s }, aditivo) atualiza a previsão da região
 *    de loading (aria-live); backend antigo (sem o evento) → texto genérico;
 *  - evento `partial` ({ source, routes }) substitui o skeleton enquanto o
 *    stream corre; `done` aplica o payload final (mesmo shape do POST);
 *  - evento `error` do servidor ({ error }) mostra a mensagem pt-BR (mesma
 *    do POST) SEM fallback;
 *  - erro TRANSITÓRIO de transporte (error sem data, ex.: falha de rede/5xx)
 *    → retry 1-2x no próprio stream (backoff 500/1500ms) e, esgotado,
 *    fallback para o POST /api/search de hoje;
 *  - sem EventSource (jsdom sem stub / browser antigo) → POST direto.
 *
 * Renderiza a página real (pages/index.tsx) com `fetch` e `EventSource`
 * fakeados. Os testes de retry usam `vi.useFakeTimers` — lá, `findByText`
 * penduraria no loop de polling (polling com timers fake): asserções
 * síncronas após `act(async () => {})` + `vi.useRealTimers` no afterEach
 * (blindagem contra vazamento de timers de um teste que estourou timeout).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import Home from '../pages/index';
import type { SearchResponse, Trip } from '../types/trip';

/* ── EventSource fake: os testes disparam os eventos à mão ── */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  readyState = 1;
  onmessage: ((ev: { data: string | null }) => void) | null = null;
  private listeners: Map<string, Array<(ev: { data: string | null }) => void>> = new Map();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, fn: (ev: { data: string | null }) => void) {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  removeEventListener() {}

  close() {
    this.readyState = 2;
  }

  /** Simula um evento do servidor (partial/done/error com payload JSON). */
  emit(type: string, data?: string | null) {
    (this.listeners.get(type) ?? []).forEach((fn) => fn({ data: data ?? null }));
  }
}

/* ── payloads de teste ── */
const partialTrip: Trip = {
  bus_company: 'Expresso Fictício',
  departure: '2026-06-01T08:00:00',
  arrival: '2026-06-01T10:30:00',
  price_brl: 90,
  source: 'clickbus',
  type: 'direct',
  is_direct: true,
};

const finalTrip: Trip = { ...partialTrip, price_brl: 85, source: 'buser' };

const finalPayload: SearchResponse = {
  routes: [finalTrip],
  total: 1,
  return_routes: [],
  return_total: 0,
};

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 500,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

/** Instala o fetch com todos os endpoints que a página chama. */
function installFetch(postSearch: () => Response | Promise<Response>) {
  const fn = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/sources')) {
      // shape real do P4 — painel de fontes renderiza
      return Promise.resolve(
        jsonResponse({
          summary: { total: 7, enabled: 7 },
          sources: ['clickbus', 'buser', 'flixbus', 'queropassagem', 'deonibus', 'buson', 'blablacar'].map((name) => ({
            name,
            enabled: true,
            last_success: '2026-12-31T00:00:00Z',
          })),
        })
      );
    }
    if (url.includes('/api/search') && !url.includes('/stream')) {
      return Promise.resolve(postSearch());
    }
    return Promise.resolve(jsonResponse({}));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

async function fillCities() {
  fireEvent.change(screen.getByLabelText('Origem'), { target: { value: 'São Paulo' } });
  fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Curitiba' } });
}

function searchButton() {
  return screen.getByRole('button', { name: /Buscar passagens/ });
}

function postCalls(fn: ReturnType<typeof installFetch>) {
  return fn.mock.calls.filter((c) => String(c[0]).includes('/api/search') && !String(c[0]).includes('/stream'));
}

afterEach(() => {
  /* useRealTimers ANTES de tudo: um teste que estourar o timeout do vitest
     sem correr o `finally` não pode deixar timers fake contaminando o
     próximo (waitFor/findByText pendurariam no polling). */
  vi.useRealTimers();
  vi.unstubAllGlobals();
  FakeEventSource.instances = [];
  delete (globalThis as Record<string, unknown>).EventSource;
});

describe('ST-2 — busca progressiva (SSE) + fallback POST', () => {
  it('renderiza parciais no lugar dos skeletons e aplica o payload final em done', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    installFetch(() => jsonResponse(finalPayload));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    const es = FakeEventSource.instances.at(-1);
    expect(es).toBeDefined();
    expect(es?.url).toContain('/api/search/stream?');
    expect(es?.url).toContain('origin=S%C3%A3o+Paulo');

    // Fase de carregamento com o skeleton (antes do 1º partial).
    expect(screen.getByText('Buscando em tempo real')).toBeInTheDocument();

    // `partial` → card real substitui o skeleton.
    es!.emit('partial', JSON.stringify({ source: 'clickbus', routes: [partialTrip] }));
    await screen.findByText('90,00');
    expect(screen.getByText('Buscando em tempo real')).toBeInTheDocument();

    // `done` → payload final (1 passagem de R$ 85,00) e fim do loading.
    es!.emit('done', JSON.stringify(finalPayload));
    await screen.findByText('Resultados');
    await screen.findByText('85,00');
    expect(screen.queryByText('Buscando em tempo real')).not.toBeInTheDocument();
  });

  it('evento `error` do servidor mostra a mensagem pt-BR sem cair no POST', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    const fn = installFetch(() => jsonResponse(finalPayload));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    const es = FakeEventSource.instances.at(-1);
    expect(es).toBeDefined();
    es!.emit('error', JSON.stringify({ error: 'Cidade não encontrada: Foo' }));

    expect(await screen.findByText('Cidade não encontrada: Foo')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Não foi possível completar a busca');
    // O fallback NÃO foi usado: nenhum POST /api/search.
    expect(postCalls(fn)).toHaveLength(0);
  });

  it('falha de transporte: após os 2 retries transitórios, cai no fallback POST', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    const fn = installFetch(() => jsonResponse(finalPayload));
    vi.useFakeTimers();
    try {
      render(<Home />);
      await fillCities();
      fireEvent.click(searchButton());

      /* 'error' sem data = erro transitório (falha de rede/5xx). A busca
         não cai direto no POST: retry 1-2x no próprio stream (backoff
         500/1500ms) e, só então, o fallback. */
      const es1 = FakeEventSource.instances.at(-1);
      expect(es1).toBeDefined();
      act(() => { es1!.emit('error'); });
      act(() => { vi.advanceTimersByTime(500); });
      expect(FakeEventSource.instances).toHaveLength(2);

      act(() => { FakeEventSource.instances[1].emit('error'); });
      act(() => { vi.advanceTimersByTime(1500); });
      expect(FakeEventSource.instances).toHaveLength(3);

      act(() => { FakeEventSource.instances[2].emit('error'); });
      // 3ª falha: retries esgotados → POST. O promise do fetch resolve no
      // flush de microtarefas (o `act` abaixo dá o passo final); com timers
      // fake, `findByText` penduraria no loop de polling — asserção síncrona.
      await act(async () => {});
      expect(postCalls(fn)).toHaveLength(1);

      expect(screen.getByText('Resultados')).toBeInTheDocument();
      expect(screen.getByText('85,00')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('sem EventSource disponível, vai direto para o POST (sem regressão)', async () => {
    expect(typeof (globalThis as Record<string, unknown>).EventSource).toBe('undefined');
    const fn = installFetch(() => jsonResponse(finalPayload));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    await screen.findByText('Resultados');
    await screen.findByText('85,00');
    expect(postCalls(fn)).toHaveLength(1);
    // Nenhum stream foi aberto.
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it('evento `start` ({ deadline_s }) atualiza a previsão da região de loading (aria-live)', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    installFetch(() => jsonResponse(finalPayload));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    const es = FakeEventSource.instances.at(-1);
    expect(es).toBeDefined();
    /* Sem `start` (backend antigo): texto de espera genérico, na região
       aria-live (a região existe desde o início do loading — T21). */
    const awaiting = screen.getByText('aguardando os primeiros resultados…');
    expect(awaiting.closest('[aria-live="polite"]')).not.toBeNull();

    /* `start` com deadline_s válido: a previsão substitui o texto genérico. */
    es!.emit('start', JSON.stringify({ deadline_s: 240 }));
    await screen.findByText('aguardando os primeiros resultados (previsão: até 4 min)…');

    /* deadline_s inválido não mexe no estado: a previsão não muda. */
    es!.emit('start', JSON.stringify({ deadline_s: 'x' }));
    expect(await screen.findAllByText(/previsão: até 4 min/)).toHaveLength(1);
  });

  it('retry transitório bem-sucedido: o 2º stream completa a busca (sem POST)', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    const fn = installFetch(() => jsonResponse(finalPayload));
    vi.useFakeTimers();
    try {
      render(<Home />);
      await fillCities();
      fireEvent.click(searchButton());

      const es1 = FakeEventSource.instances.at(-1);
      act(() => { es1!.emit('error'); }); // transitório → retry em 500ms
      act(() => { vi.advanceTimersByTime(500); });

      const es2 = FakeEventSource.instances.at(-1);
      expect(FakeEventSource.instances).toHaveLength(2);
      expect(es2).toBeDefined();
      act(() => { es2!.emit('done', JSON.stringify(finalPayload)); });
      await act(async () => {});

      /* A busca terminou pelo stream: nenhum POST fallback. */
      expect(postCalls(fn)).toHaveLength(0);
      expect(screen.getByText('85,00')).toBeInTheDocument();
      expect(screen.queryByText('Buscando em tempo real')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
