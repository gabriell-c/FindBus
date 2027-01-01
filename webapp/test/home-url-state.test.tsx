/**
 * T18 + T19 na página real (pages/index.tsx):
 *  - T18 — deep-link/reload: location.search vira o estado inicial do card
 *    (origin/destination/date/sort/passengers, encode seguro) e as mudanças
 *    do card espelham de volta via history.replaceState;
 *  - T19 — chip de busca salva (localStorage) re-executa a busca em 1
 *    clique com os PRÓPRIOS valores (inclusive passageiros/ida&volta).
 *
 * Sem EventSource em jsdom → a busca caminha pelo fallback POST /api/search
 * (o mesmo do browser antigo) — é nele que assercionamos o corpo.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import Home from '../pages/index';
import { FAVORITES_STORAGE_KEY, type SavedSearch } from '../lib/favorites';

function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 404,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

const EMPTY_SEARCH = { routes: [], total: 0, return_routes: [], return_total: 0 };

function installFetch() {
  const fn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/api/cities')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse({ status: 'ok' }));
    if (url.includes('/api/sources')) return Promise.resolve(jsonResponse({ summary: {}, sources: [] }));
    if (url.includes('/api/prices/calendar')) return Promise.resolve(jsonResponse({ calendar: [] }));
    if (url.includes('/api/search')) {
      // POST fallback (jsdom não tem EventSource): resposta vazia, ok.
      void init;
      return Promise.resolve(jsonResponse(EMPTY_SEARCH));
    }
    return Promise.resolve(jsonResponse({}));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('T18 — deep-link: URL → estado inicial do card', () => {
  it('cidades com acento/espaço + data + sort + passageiros reconstróem o card', async () => {
    const qs = new URLSearchParams({
      origin: 'São Paulo',
      destination: 'Curitiba',
      date: '2027-01-05',
      sort: 'duration',
      passengers: '3',
    }).toString();
    window.history.replaceState(null, '', `/?${qs}`);
    installFetch();
    render(<Home />);

    // Campos do card (aplicados pós-mount; SSR parte do neutro — sem mismatch).
    await waitFor(() => expect(screen.getByLabelText('Origem')).toHaveValue('São Paulo'));
    expect(screen.getByLabelText('Destino')).toHaveValue('Curitiba');
    expect(screen.getByLabelText('Número de passageiros')).toHaveValue('3');
    // Gatilho da grade de ida mostra a data do deep-link (dd/mm/aaaa).
    expect(screen.getByRole('button', { name: /05\/01\/2027/ })).toBeInTheDocument();
  });

  it('URL limpa → card neutro + data de hoje (comportamento de sempre)', async () => {
    installFetch();
    render(<Home />);
    await waitFor(() => expect(screen.getByLabelText('Origem')).toHaveValue(''));
    const today = new Date();
    const expected = `${String(today.getDate()).padStart(2, '0')}/${String(today.getMonth() + 1).padStart(2, '0')}/${today.getFullYear()}`;
    expect(screen.getByRole('button', { name: new RegExp(expected.replace(/\//g, '\\/')) })).toBeInTheDocument();
  });
});

describe('T18 — espelho: card → URL (history.replaceState)', () => {
  it('digitar cidades espelha na URL atual (encode seguro, sem entrada de navegação)', async () => {
    installFetch();
    render(<Home />);
    fireEvent.change(await screen.findByLabelText('Origem'), { target: { value: 'São Paulo' } });
    fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Rio de Janeiro' } });

    await waitFor(() => {
      const params = new URLSearchParams(window.location.search);
      expect(params.get('origin')).toBe('São Paulo');
      expect(params.get('destination')).toBe('Rio de Janeiro');
    });
    expect(window.location.pathname).toBe('/');
  });
});

describe('T19 — chips de buscas salvas (localStorage, 1 clique)', () => {
  it('busca persistida vira chip; clicar re-executa com os próprios valores (pax + ida&volta)', async () => {
    const fav: SavedSearch = {
      origin: 'Londrina',
      destination: 'Maringá',
      date: '2027-03-10',
      sort: 'price',
      passengers: 2,
      return_date: '2027-03-17',
    };
    localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify([fav]));
    const fn = installFetch();
    render(<Home />);

    const chip = await screen.findByRole('button', { name: /Buscar de novo Londrina para Maringá/ });
    expect(chip.textContent).toContain('ida & volta');
    fireEvent.click(chip);

    // Card reaplicado + POST com os valores do chip (passengers 2 + volta).
    await waitFor(() => {
      const call = fn.mock.calls.find(
        (c) => String(c[0]).includes('/api/search') && (c[1] as RequestInit | undefined)?.method === 'POST'
      );
      expect(call).toBeDefined();
      const init = call![1] as { body?: string } | undefined;
      const body = JSON.parse(init?.body ?? 'null') as Record<string, unknown>;
      expect(body).toMatchObject({
        origin: 'Londrina',
        destination: 'Maringá',
        date: '2027-03-10',
        return_date: '2027-03-17',
        passengers: 2,
      });
    });
  });

  it('nova busca entra na lista de chips (storage + UI) sem duplicar a mesma busca', async () => {
    installFetch();
    render(<Home />);
    fireEvent.change(await screen.findByLabelText('Origem'), { target: { value: 'São Paulo' } });
    fireEvent.change(screen.getByLabelText('Destino'), { target: { value: 'Belo Horizonte' } });
    fireEvent.change(screen.getByLabelText('Número de passageiros'), { target: { value: '4' } });
    fireEvent.click(screen.getByRole('button', { name: /Buscar passagens/ }));

    await screen.findByText('Buscas salvas');
    expect(JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) ?? '[]')).toHaveLength(1);

    // Busca de novo (mesma assinatura) → chip único, promovido ao topo.
    fireEvent.click(screen.getByRole('button', { name: /Buscar passagens/ }));
    await waitFor(() => expect(screen.getAllByRole('button', { name: /Buscar de novo/ })).toHaveLength(1));
    expect(JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) ?? '[]')).toHaveLength(1);
  });
});
