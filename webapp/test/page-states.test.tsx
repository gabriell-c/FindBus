/**
 * Estados da página (grupo 1 do plano de teste do front, FE-1):
 * loading/skeleton, vazio, erro e cancelado — tudo com fetch mockado.
 * Renderiza a página real (pages/index.tsx) e mocka o `fetch` global para
 * `/api/search` (busca), `/api/cities/search` (autocomplete do CityInput)
 * e `/api/health` (sonda de saúde da badge — W-1: antes era /api/cities).
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import Home from '../pages/index';
import type { SearchResponse } from '../types/trip';

type SearchHandler = (init?: RequestInit) => Response | Promise<Response>;

// Resposta "Response-like" sem depender do global Response (jsdom pode não
// expor). A página consome apenas `res.ok` e `res.json()`.
function jsonResponse(body: unknown, ok = true): Response {
  return {
    ok,
    status: ok ? 200 : 500,
    json: () => Promise.resolve(body),
  } as unknown as Response;
}

// fetch que nunca resolve a menos que o signal seja abortado — usado para
// manter o estado de loading e exercitar o cancelamento.
function pendingUntilAbort(init?: RequestInit): Promise<Response> {
  const signal = init?.signal;
  return new Promise<Response>((_resolve, reject) => {
    const onAbort = () => reject(new DOMException('The operation was aborted.', 'AbortError'));
    if (signal?.aborted) {
      onAbort();
      return;
    }
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

function installFetch(handler: SearchHandler) {
  const fn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/api/cities/search')) {
      // Autocomplete do CityInput (debounce): sem sugestões.
      return Promise.resolve(jsonResponse([]));
    }
    if (url.includes('/api/health')) {
      // Sonda de saúde da API (GET /api/health, Q18/W-1 da página): 200 ok.
      return Promise.resolve(jsonResponse({ status: 'ok' }));
    }
    return handler(init);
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

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Estados da página de busca', () => {
  it('sonda a saúde da API em /api/health (W-1) e marca o badge "online" — sem baixar /api/cities', async () => {
    const empty: SearchResponse = {
      routes: [], total: 0, return_routes: [], return_total: 0,
    };
    const fn = installFetch(() => jsonResponse(empty));
    render(<Home />);

    expect(await screen.findByText('Sistema online')).toBeInTheDocument();
    const urls = fn.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('/api/health'))).toBe(true);
    expect(urls.some((u) => u.includes('/api/cities'))).toBe(false);
  });

  it('mostra skeleton/cancelamento durante a busca (loading)', async () => {
    installFetch(() => pendingUntilAbort());
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    // Seção de loading com skeleton + botão de cancelar.
    expect(await screen.findByText('Buscando em tempo real')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Cancelar busca/ })).toBeInTheDocument();
  });

  it('mostra o estado cancelado quando o usuário cancela a busca', async () => {
    installFetch((init) => pendingUntilAbort(init));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    expect(await screen.findByRole('button', { name: /Cancelar busca/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Cancelar busca/ }));

    // Canceled + vazio ⇒ "Busca cancelada" (e não "Sem resultados").
    expect(await screen.findByText('Busca cancelada')).toBeInTheDocument();
    expect(screen.getByText(/Você cancelou a busca/)).toBeInTheDocument();
  });

  it('mostra o estado vazio quando a busca retorna zero rotas', async () => {
    const empty: SearchResponse = {
      routes: [],
      total: 0,
      return_routes: [],
      return_total: 0,
    };
    installFetch(() => jsonResponse(empty));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    expect(await screen.findByText('Sem resultados')).toBeInTheDocument();
    expect(screen.getByText(/Não encontramos rotas de/)).toBeInTheDocument();
  });

  it('mostra o estado de erro quando a API devolve um erro', async () => {
    const errored: SearchResponse = {
      routes: [],
      total: 0,
      return_routes: [],
      return_total: 0,
      error: 'Cidade não encontrada: Foo',
    };
    installFetch(() => jsonResponse(errored));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Não foi possível completar a busca');
    expect(screen.getByText('Cidade não encontrada: Foo')).toBeInTheDocument();
  });

  it('mostra a mensagem honesta do backend quando a resposta HTTP falha com corpo JSON', async () => {
    installFetch(() => jsonResponse({ error: 'O servidor está ocupado. Tente de novo.' }, false));
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('O servidor está ocupado. Tente de novo.');
  });

  it('mostra erro genérico quando a resposta HTTP falha sem corpo JSON', async () => {
    const noBody = {
      ok: false,
      status: 502,
      json: () => Promise.reject(new Error('sem corpo JSON')),
    } as unknown as Response;
    installFetch(() => noBody);
    render(<Home />);
    await fillCities();
    fireEvent.click(searchButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Falha ao buscar passagens no servidor. Tente novamente em instantes.'
    );
  });
});
