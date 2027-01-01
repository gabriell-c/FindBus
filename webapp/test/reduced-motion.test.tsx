/**
 * T21 — a11y do streaming + movimento:
 *  - contador progressivo da busca (SSE) com `aria-live="polite"`;
 *  - MagneticButton/Spotlight respeitam `prefers-reduced-motion: reduce`
 *    (os handlers de mouse deixam de alimentar os transforms JS).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import Home, { MagneticButton, Spotlight } from '../pages/index';
import type { SearchResponse, Trip } from '../types/trip';

/* ── matchMedia: o setup.ts já estuba (matches:false). Estes helpers
      trocam/repõem a implementação para simular o SO em "reduzir
      animações". A propriedade é `writable: true` (setup.ts). ── */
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
  setPrefersReducedMotion(false); // devolve o comportamento neutro
});

describe('MagneticButton — gate prefers-reduced-motion', () => {
  it('segue o mouse com transform JS quando NÃO pediu movimento reduzido', () => {
    render(
      <MagneticButton onClick={() => {}}>
        Buscar
      </MagneticButton>
    );
    const btn = screen.getByRole('button', { name: /Buscar/ }) as HTMLElement;
    // jsdom: getBoundingClientRect() todo zero → off = (clientX*0.14, clientY*0.28)
    fireEvent.mouseMove(btn, { clientX: 100, clientY: 50 });
    expect(btn.style.transform).toMatch(/translate\(14(\.\d+)?px, 14(\.\d+)?px\)/);
  });

  it('DESliga o transform JS quando prefers-reduced-motion: reduce', () => {
    setPrefersReducedMotion(true);
    render(
      <MagneticButton onClick={() => {}}>
        Buscar
      </MagneticButton>
    );
    const btn = screen.getByRole('button', { name: /Buscar/ }) as HTMLElement;
    fireEvent.mouseMove(btn, { clientX: 100, clientY: 50 });
    // Sem transform inline: o botão fica onde está (apenas a cor/sombra mudam).
    expect(btn.style.transform).toBe('');
    // O botão segue funcional (só o movimento JS foi cortado).
    expect(btn).toBeEnabled();
    expect(btn).not.toHaveAttribute('disabled');
  });
});

describe('Spotlight — gate prefers-reduced-motion', () => {
  it('escala o card (JS) no hover quando NÃO pediu movimento reduzido', () => {
    render(<Spotlight>conteúdo</Spotlight>);
    // getByText devolve o próprio div de escala (o texto é filho direto dele).
    const scaleDiv = screen.getByText('conteúdo') as HTMLElement;
    fireEvent.mouseEnter(scaleDiv);
    expect(scaleDiv.className).toContain('scale-[1.005]');
  });

  it('com reduce: sem escala JS e o spot fica central (não segue o mouse)', () => {
    setPrefersReducedMotion(true);
    render(<Spotlight>conteúdo</Spotlight>);
    const scaleDiv = screen.getByText('conteúdo') as HTMLElement;
    const root = scaleDiv.parentElement!;
    const gradient = root.querySelector('.pointer-events-none')!;

    fireEvent.mouseEnter(scaleDiv);
    expect(scaleDiv.className).not.toContain('scale-[1.005]');
    expect(scaleDiv.className).toContain('scale-100');

    fireEvent.mouseMove(root, { clientX: 30, clientY: 40 });
    // handler no-op → posição fixa no centro.
    expect((gradient as HTMLElement).style.background).toContain('at 50% 50%');
  });
});

/* ════════════ a11y do streaming: contador com aria-live ════════════ */

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  private listeners = new Map<string, Array<(ev: { data: string | null }) => void>>();
  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: { data: string | null }) => void) {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }
  close() {}
  emit(type: string, data?: string | null) {
    (this.listeners.get(type) ?? []).forEach((fn) => fn({ data: data ?? null }));
  }
}

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

describe('contador progressivo do SSE — aria-live="polite" (T21)', () => {
  it('a região do contador anuncia progresso sem ser assertiva', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
        if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
        if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
        return Promise.resolve(
          jsonResponse({ routes: [], total: 0, return_routes: [], return_total: 0 } as SearchResponse),
        );
      }),
    );

    const partial: Trip = {
      type: 'direct',
      is_direct: true,
      bus_company: 'Guaíra',
      departure: '2026-12-31T08:00:00',
      arrival: '2026-12-31T14:30:00',
      price_brl: 159.9,
      source: 'clickbus',
    };

    render(<Home />);
    fireEvent.change(screen.getByLabelText('Origem'), { target: { value: 'São Paulo' } });
    fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Curitiba' } });
    fireEvent.click(screen.getByRole('button', { name: /Buscar passagens/ }));

    const es = FakeEventSource.instances.at(-1);
    expect(es).toBeDefined();
    es!.emit('partial', JSON.stringify({ source: 'clickbus', routes: [partial] }));
    es!.emit('partial', JSON.stringify({ source: 'clickbus', routes: [partial] })); // idempotente

    const counter = await screen.findByText(/resultados encontrados até agora/);
    expect(counter).toHaveAttribute('aria-live', 'polite');
    // O contador segue visível durante a busca (antes do `done`).
    expect(screen.getByText('Buscando em tempo real')).toBeInTheDocument();
  });

  it('P4: a região live existe DESDE o início do loading (antes do 1º lote)', async () => {
    vi.stubGlobal('EventSource', FakeEventSource);
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
        if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
        if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
        return Promise.resolve(
          jsonResponse({ routes: [], total: 0, return_routes: [], return_total: 0 } as SearchResponse),
        );
      }),
    );

    render(<Home />);
    fireEvent.change(screen.getByLabelText('Origem'), { target: { value: 'São Paulo' } });
    fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Curitiba' } });
    fireEvent.click(screen.getByRole('button', { name: /Buscar passagens/ }));

    // Nenhum evento `partial` ainda: a região live já está montada com o
    // estado "aguardando" — é ela quem anunciará a 1ª chegada (leitor de
    // tela só anuncia mudanças em regiões já existentes no DOM).
    const awaiting = screen.getByText('aguardando os primeiros resultados…');
    expect(awaiting).toHaveAttribute('aria-live', 'polite');
  });
});
