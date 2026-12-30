/**
 * CityInput — grupo 2 do plano de teste do front (FE-1):
 * debounce da consulta, navegação seta/Enter/ESC e abort do fetch em
 * re-query. Testado contra a API atual (debounceMs + fetch em
 * /api/cities/search); se o componente mudar de contrato no front (F3),
 * ajustar aqui.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { CityInput } from '../components/CityInput';

interface Suggestion {
  name: string;
  state: string;
  score: number;
  method: 'substring' | 'alias' | 'fuzzy';
}

const SUGGESTIONS: Suggestion[] = [
  { name: 'Curitiba', state: 'PR', score: 1, method: 'substring' },
  { name: 'Curitibanos', state: 'SC', score: 0.9, method: 'fuzzy' },
];

let fetchCalls: { url: string; signal: AbortSignal | undefined }[];

beforeEach(() => {
  fetchCalls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      fetchCalls.push({ url: String(url), signal: init?.signal ?? undefined });
      return new Response(JSON.stringify(SUGGESTIONS), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    })
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

type PickedCity = { name: string; state: string };

function renderControlled(debounceMs?: number) {
  const onValueChange = vi.fn((_value: string, _city?: PickedCity) => undefined);
  function Harness() {
    const [value, setValue] = useState('');
    return (
      <CityInput
        label="Origem"
        value={value}
        onChange={(v, city) => {
          onValueChange(v, city);
          setValue(v);
        }}
        debounceMs={debounceMs}
      />
    );
  }
  const view = render(<Harness />);
  return { ...view, onValueChange };
}

const inputOf = () => screen.getByRole('combobox');

describe('CityInput — debounce', () => {
  it('só consulta /api/cities/search após o debounce (200ms por padrão)', async () => {
    vi.useFakeTimers();
    renderControlled();
    fireEvent.change(inputOf(), { target: { value: 'cur' } });
    expect(fetch).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(199);
    });
    expect(fetch).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetchCalls[0].url).toBe('/api/cities/search?q=cur');

    await vi.waitFor(() => {
      expect(screen.getByRole('listbox')).toBeInTheDocument();
    });
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('respeita o debounceMs customizado', async () => {
    vi.useFakeTimers();
    renderControlled(50);
    fireEvent.change(inputOf(), { target: { value: 'cur' } });

    act(() => {
      vi.advanceTimersByTime(50);
    });
    expect(fetch).toHaveBeenCalledTimes(1);

    await vi.waitFor(() => {
      expect(screen.getByRole('listbox')).toBeInTheDocument();
    });
  });
});

describe('CityInput — navegação por teclado', () => {
  async function openWithSuggestions() {
    vi.useFakeTimers();
    const { onValueChange } = renderControlled();
    fireEvent.change(inputOf(), { target: { value: 'cur' } });
    act(() => {
      vi.advanceTimersByTime(200);
    });
    await vi.waitFor(() => {
      expect(screen.getByRole('listbox')).toBeInTheDocument();
    });
    return { onValueChange };
  }

  it('seta para baixo/acima destaca opções (aria-selected)', async () => {
    await openWithSuggestions();
    const options = screen.getAllByRole('option');
    fireEvent.keyDown(inputOf(), { key: 'ArrowDown' });
    expect(options[0].getAttribute('aria-selected')).toBe('true');
    fireEvent.keyDown(inputOf(), { key: 'ArrowDown' });
    expect(options[1].getAttribute('aria-selected')).toBe('true');
    fireEvent.keyDown(inputOf(), { key: 'ArrowUp' });
    expect(options[0].getAttribute('aria-selected')).toBe('true');
  });

  it('Enter seleciona a opção destacada e chama onChange com a cidade', async () => {
    const { onValueChange } = await openWithSuggestions();
    fireEvent.keyDown(inputOf(), { key: 'ArrowDown' });
    fireEvent.keyDown(inputOf(), { key: 'Enter' });
    expect(onValueChange).toHaveBeenCalledWith(
      'Curitiba',
      expect.objectContaining({ name: 'Curitiba', state: 'PR' })
    );
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('ESC fecha o dropdown sem selecionar', async () => {
    const { onValueChange } = await openWithSuggestions();
    fireEvent.keyDown(inputOf(), { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(onValueChange).not.toHaveBeenCalledWith(expect.any(String), expect.anything());
  });

  it('clicar em uma sugestão seleciona a cidade', async () => {
    const { onValueChange } = await openWithSuggestions();
    fireEvent.click(screen.getByText('Curitibanos'));
    expect(onValueChange).toHaveBeenCalledWith(
      'Curitibanos',
      expect.objectContaining({ name: 'Curitibanos', state: 'SC' })
    );
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });
});

describe('CityInput — abort em re-query', () => {
  it('nova digitação aborta a consulta anterior (AbortController)', async () => {
    vi.useFakeTimers();
    renderControlled();
    fireEvent.change(inputOf(), { target: { value: 'cur' } });
    act(() => {
      vi.advanceTimersByTime(200);
    });
    fireEvent.change(inputOf(), { target: { value: 'curitiba' } });
    act(() => {
      vi.advanceTimersByTime(200);
    });

    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetchCalls[0].url).toBe('/api/cities/search?q=cur');
    expect(fetchCalls[1].url).toBe('/api/cities/search?q=curitiba');
    // O fetch da primeira consulta foi abortado pelo cleanup do effect.
    expect(fetchCalls[0].signal?.aborted).toBe(true);
    expect(fetchCalls[1].signal?.aborted).toBe(false);
  });
});
