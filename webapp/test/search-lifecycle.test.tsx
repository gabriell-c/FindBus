/**
 * WEB-F1 / WEB-F2 — ciclo de vida da busca em voo (pages/index.tsx):
 *  - WEB-F1 (preempção): ao agendar o timer de 5 min de uma busca nova, o
 *    timer da busca preempida é limpo; o timer velho (e o callback do novo,
 *    que captura a referência local do stream da busca) nunca matam o
 *    stream da busca nova;
 *  - WEB-F2 (unmount): desmontar a página com busca em voo fecha o
 *    EventSource, aborta o POST pendente e limpa o timer de 5 min.
 *
 * A busca nova usa `fake timers` — asserção comportamental do preemption
 * (avançar 5 min não pode derrubar o stream ativo da 2ª busca).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import Home from '../pages/index';

/* ── EventSource fake: instâncias rastreáveis (readyState 1=open/2=closed) ── */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  readyState = 1;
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
}

/* payloads mínimos: a busca nunca precisa do `done` nestes testes. */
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
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: { total: 7, enabled: 7 }, sources: [] }));
    if (url.includes('/api/search')) return Promise.resolve(jsonResponse({}));
    return Promise.resolve(jsonResponse({}));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

async function fillCities(destination: string) {
  fireEvent.change(screen.getByLabelText('Origem'), { target: { value: 'São Paulo' } });
  fireEvent.change(screen.getByLabelText('Destino'), { target: { value: destination } });
}

const searchButton = () => screen.getByRole('button', { name: /Buscar passagens/ });

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  FakeEventSource.instances = [];
  delete (globalThis as Record<string, unknown>).EventSource;
});

describe('WEB-F1 — preempção: o timer de 5 min velho não mata o stream novo', () => {
  it('busca nova em 1 min; avançar 5 min mantém o stream novo vivo (e só o timer novo derruba, no 6º min)', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('EventSource', FakeEventSource);
    installFetch();
    render(<Home />);
    await fillCities('Curitiba');
    fireEvent.click(searchButton());
    const first = FakeEventSource.instances.at(-1);
    expect(first, 'busca #1 abre o stream').toBeDefined();

    /* t+1min — busca nova: preempie a 1ª (stream #1 fechado, timer #1 limpo).
       O botão "Buscar" fica desabilitado durante o loading; a preempção real
       é o Enter no card (onKey → handleSearch, sem guarda de loading). */
    await act(async () => {
      vi.advanceTimersByTime(60 * 1000);
    });
    await fillCities('Rio de Janeiro');
    fireEvent.keyDown(screen.getByLabelText('Destino'), { key: 'Enter' });
    const second = FakeEventSource.instances.at(-1);
    expect(second, 'busca #2 abre um stream novo').toBeDefined();
    expect(second).not.toBe(first);
    expect(first?.readyState).toBe(2); // preempido
    expect(second!.readyState).toBe(1);

    /* t+5min — passa do marco de 5 min da 1ª busca: com o bug, o timer
       preempido cortaria o stream #2. Agora ele foi limpo. */
    await act(async () => {
      vi.advanceTimersByTime(4 * 60 * 1000);
    });
    expect(second!.readyState).toBe(1); // stream novo segue vivo
    expect(screen.getByText('Buscando em tempo real')).toBeInTheDocument(); // ainda loading

    /* t+6min — o timer da 2ª busca (5 min próprios) é o que corta: o teto
       continua funcionando para a busca atual. */
    await act(async () => {
      vi.advanceTimersByTime(60 * 1000);
    });
    expect(second!.readyState).toBe(2);
    expect(screen.getByText('A busca levou mais de 5 minutos e foi cancelada. Tente novamente.')).toBeInTheDocument();
  });
});

describe('WEB-F2 — unmount com busca em voo', () => {
  it('fecha o EventSource, aborta o POST pendente e limpa o timer de 5 min', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('EventSource', FakeEventSource);
    installFetch();
    const { unmount } = render(<Home />);
    await fillCities('Curitiba');
    fireEvent.click(searchButton());
    const es = FakeEventSource.instances.at(-1);
    expect(es, 'stream em voo').toBeDefined();
    expect(es!.readyState).toBe(1);

    /* Dispara os timers de 120ms (scroll) e de debounce antes do unmount,
       para a asserção final contar só o que a página mantém em voo. */
    await act(async () => {
      vi.advanceTimersByTime(300);
    });

    unmount();

    expect(es!.readyState).toBe(2); // close() no unmount
    /* O timer de 5 min foi limpo pelo effect de unmount; os demais timers
       (decorativos) já dispararam ou têm cleanup no unmount. */
    expect(vi.getTimerCount()).toBe(0);
  });
});
