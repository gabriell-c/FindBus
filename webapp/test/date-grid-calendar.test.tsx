/**
 * T20 — barra de min-preço por dia dentro da grade de datas
 * (GET /api/prices/calendar, 14 dias; loading; fallback silencioso quando
 * o endpoint não existe — MESMO padrão do SourcesPanel).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  DateGrid,
  parsePriceCalendar,
  formatPriceDayLabel,
  PRICE_CAL_DAYS,
} from '../components/DateGrid';

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

const CALENDAR_PAYLOAD = {
  origin: 'São Paulo',
  destination: 'Rio de Janeiro',
  days: 14,
  calendar: [
    { date: '2027-01-01', min_price_brl: 112.5, n_routes: 14, from_cache: true },
    { date: '2027-01-02', min_price_brl: 89.9, n_routes: 21, from_cache: false },
    { date: '2027-01-03', min_price_brl: null, n_routes: 0, from_cache: true },
  ],
  incomplete: [],
  warning: null,
};

function renderGridWithPrices(handler?: (url: string) => Promise<Response>) {
  const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/api/prices/calendar')) {
      if (!handler) return Promise.resolve(jsonResponse({ detail: 'N/A' }, false));
      return handler(url);
    }
    return Promise.resolve(jsonResponse([]));
  });
  vi.stubGlobal('fetch', fetchFn);

  const onDateSelect = vi.fn();
  function Wrapper() {
    const [selected, setSelected] = useState('');
    return (
      <DateGrid
        onDateSelect={(d) => {
          onDateSelect(d);
          setSelected(d);
        }}
        selectedDate={selected}
        label="Data de ida"
        priceRange={{ origin: 'São Paulo', destination: 'Rio de Janeiro' }}
      />
    );
  }
  const view = render(<Wrapper />);
  const open = () => fireEvent.click(screen.getByRole('button', { name: /Selecionar data|Data de ida/ }));
  return { ...view, onDateSelect, open, fetchFn };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('T20 — barra de min-preço por dia (grade de datas)', () => {
  it('busca /api/prices/calendar com dias=14 ao abrir a grade com as cidades', async () => {
    const { fetchFn, open } = renderGridWithPrices(() => Promise.resolve(jsonResponse(CALENDAR_PAYLOAD)));
    open();
    await screen.findByText('Menor preço por dia');
    expect(fetchFn).toHaveBeenCalledWith(
      expect.stringContaining('/api/prices/calendar?'),
      // P3: o fetch da grade carrega um AbortController (guard de 60s) — 2º arg.
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    const call = fetchFn.mock.calls.find((c) => String(c[0]).includes('/api/prices/calendar'));
    expect(call).toBeDefined();
    const called = String(call![0]);
    const qs = new URLSearchParams(called.split('?')[1]);
    expect(qs.get('origin')).toBe('São Paulo');
    expect(qs.get('destination')).toBe('Rio de Janeiro');
    expect(qs.get('days')).toBe(String(PRICE_CAL_DAYS));
  });

  it('exibe o menor preço por dia (R$ pt-BR; "—" no dia sem rota) e seleciona a data ao clicar', async () => {
    const { onDateSelect, open } = renderGridWithPrices(() => Promise.resolve(jsonResponse(CALENDAR_PAYLOAD)));
    open();
    expect(await screen.findByText('R$ 89,90')).toBeInTheDocument();
    expect(screen.getByText('R$ 112,50')).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();

    // Célula clicável: seleciona a data do dia e fecha a grade (efeito dos atalhos).
    fireEvent.click(screen.getByRole('button', { name: /02\/01[\s\S]*89,90/ }));
    expect(onDateSelect).toHaveBeenCalledWith('2027-01-02');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('loading: enquanto a busca roda, mostra o estado de carregamento', async () => {
    const { open } = renderGridWithPrices(() => new Promise(() => {})); // nunca resolve
    open();
    expect(await screen.findByText('Carregando preços…')).toBeInTheDocument();
  });

  it('endpoint 404 (build antigo) → barra se oculta silenciosamente (fallback do SourcesPanel)', async () => {
    const { open } = renderGridWithPrices(() => Promise.resolve(jsonResponse({ detail: 'Not Found' }, false)));
    open();
    // A grade segue íntegra (atalhos + calendário livre); a barra não aparece.
    await screen.findByRole('dialog');
    await new Promise((r) => setTimeout(r, 0)); // deixa o fetch mock assentar
    expect(screen.queryByText('Menor preço por dia')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hoje' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fechar' })).toBeInTheDocument();
  });

  it('payload sem a chave calendar (shape antigo) → barra oculta', async () => {
    const { open } = renderGridWithPrices(() => Promise.resolve(jsonResponse({ summary: {}, sources: [] })));
    open();
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText('Menor preço por dia')).not.toBeInTheDocument();
  });

  it('P3: o fetch da grade carrega um AbortSignal (guard de timeout 60s — a barra não trava a UI)', async () => {
    const { fetchFn, open } = renderGridWithPrices(() => Promise.resolve(jsonResponse(CALENDAR_PAYLOAD)));
    open();
    await screen.findByText('Menor preço por dia');
    const call = fetchFn.mock.calls.find((c) => String((c as unknown[])[0] ?? '').includes('/api/prices/calendar'));
    expect(call).toBeDefined();
    const options = (call as unknown as [string, RequestInit])[1];
    expect(options).toBeDefined();
    expect(options.signal).toBeInstanceOf(AbortSignal);
  });

  it('sem priceRange (ou cidades vazias): zero fetch do endpoint', async () => {
    const fetchFn = vi.fn(async () => jsonResponse([]));
    vi.stubGlobal('fetch', fetchFn);
    render(
      <div>
        <DateGrid onDateSelect={() => {}} selectedDate="" label="Data de ida" />
        <DateGrid onDateSelect={() => {}} selectedDate="" label="Vazia" priceRange={{ origin: '', destination: '' }} />
      </div>
    );
    fireEvent.click(screen.getByRole('button', { name: /Data de ida/ }));
    await new Promise((r) => setTimeout(r, 0));
    expect(
      fetchFn.mock.calls.filter((c) => String((c as unknown[])[0] ?? '').includes('/api/prices/calendar'))
    ).toHaveLength(0);
  });
});

describe('T20 — parsePriceCalendar (defensivo)', () => {
  it('extrai as linhas do shape do endpoint; preços não numéricos → null', () => {
    const rows = parsePriceCalendar(CALENDAR_PAYLOAD);
    expect(rows?.map((r) => [r.date, r.min_price_brl])).toEqual([
      ['2027-01-01', 112.5],
      ['2027-01-02', 89.9],
      ['2027-01-03', null],
    ]);
    expect(rows?.[0]).toMatchObject({ n_routes: 14, from_cache: true });
    const broken = parsePriceCalendar({ calendar: [{ date: '2027-01-01', min_price_brl: 'R$ 99' }] });
    expect(broken?.[0].min_price_brl).toBeNull();
  });

  it('sem calendar/array vazio/não-objeto → null (barra oculta)', () => {
    expect(parsePriceCalendar({})).toBeNull();
    expect(parsePriceCalendar({ calendar: [] })).toBeNull();
    expect(parsePriceCalendar({ calendar: [null, { min_price_brl: 5 }] })).toBeNull();
    expect(parsePriceCalendar(null)).toBeNull();
    expect(parsePriceCalendar('x')).toBeNull();
  });

  it('rotulo curto dd/mm', () => {
    expect(formatPriceDayLabel('2027-01-05')).toBe('05/01');
    expect(formatPriceDayLabel('2027-12-31')).toBe('31/12');
  });
});
