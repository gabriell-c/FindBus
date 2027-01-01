/**
 * T18 — estado da busca em location.search (leitura + escrita).
 *
 *  - `parseUrlState`: URL → estado inicial do card (deep-link/reload),
 *    com encode seguro (cidade com acento/espaço) e defaults defensivos
 *    (sort inválido → 'price', passageiros fora de 1..9 → 1, data
 *    não-ISO → '');
 *  - `serializeUrlState`: estado → query string (defaults omitidos — a URL
 *    de visita nova fica limpa);
 *  - `applyUrlState`: espelho via history.replaceState (pathname/hash
 *    preservados, sem nova entrada de navegação).
 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  parseUrlState,
  serializeUrlState,
  applyUrlState,
  DEFAULT_SORT,
  KNOWN_SORTS,
} from '../lib/url-state';

const stateOf = (qs: Record<string, string>) => new URLSearchParams(qs).toString();

describe('T18 — parseUrlState (URL → card)', () => {
  it('lê os 5 campos com encode seguro (acento/espaço nas cidades)', () => {
    const qs = stateOf({
      origin: 'São Paulo',
      destination: 'Rio de Janeiro',
      date: '2027-01-05',
      sort: 'duration',
      passengers: '3',
    });
    expect(parseUrlState(qs)).toEqual({
      origin: 'São Paulo',
      destination: 'Rio de Janeiro',
      date: '2027-01-05',
      sort: 'duration',
      passengers: 3,
    });
  });

  it('URL vazia → defaults (comportamento de sempre: sem deep-link)', () => {
    expect(parseUrlState('')).toEqual({
      origin: '',
      destination: '',
      date: '',
      sort: DEFAULT_SORT,
      passengers: 1,
    });
    expect(parseUrlState('?origin=São Paulo')).toEqual({
      origin: 'São Paulo',
      destination: '',
      date: '',
      sort: 'price',
      passengers: 1,
    });
  });

  it('sort fora do conjunto → default; passageiros fora de 1..9 → 1', () => {
    expect(parseUrlState(stateOf({ sort: 'injetado' }))).toMatchObject({ sort: 'price' });
    for (const bad of ['0', '10', '-2', '2.5', 'abc', '']) {
      expect(parseUrlState(stateOf({ passengers: bad }))).toMatchObject({ passengers: 1 });
    }
    for (const good of ['1', '9']) {
      expect(parseUrlState(stateOf({ passengers: good })).passengers).toBe(Number(good));
    }
  });

  it('data não-ISO → vazia (a página aplica "hoje"); demais campos seguem', () => {
    const s = parseUrlState(stateOf({ origin: 'Limeira', date: '05/01/2027' }));
    expect(s.date).toBe('');
    expect(s.origin).toBe('Limeira');
    const ok = parseUrlState(stateOf({ date: '2027-02-30' }));
    // Formato ISO válido (regex) — a validação de dia real é do backend.
    expect(ok.date).toBe('2027-02-30');
  });

  it('todos os sorts conhecidos aceitos', () => {
    for (const sort of KNOWN_SORTS) {
      expect(parseUrlState(stateOf({ sort })).sort).toBe(sort);
    }
  });
});

describe('T18 — serializeUrlState (card → URL)', () => {
  it('omite defaults: visita nova tem URL limpa', () => {
    expect(
      serializeUrlState({ origin: '', destination: '', date: '', sort: 'price', passengers: 1 })
    ).toBe('');
    expect(
      serializeUrlState({
        origin: 'São Paulo',
        destination: 'Curitiba',
        date: '2027-01-05',
        sort: 'price',
        passengers: 1,
      })
    ).toBe(stateOf({ origin: 'São Paulo', destination: 'Curitiba', date: '2027-01-05' }));
  });

  it('escreve sort e passageiros só quando diferem do default', () => {
    const qs = serializeUrlState({
      origin: '',
      destination: '',
      date: '2027-01-05',
      sort: 'savings',
      passengers: 2,
    });
    expect(qs).toContain('sort=savings');
    expect(qs).toContain('passengers=2');
    expect(qs).not.toContain('origin');
    expect(qs).not.toContain('destination');
  });

  it('round-trip: serialize → parse devolve o estado (cidades com acento)', () => {
    const state = {
      origin: 'São Paulo',
      destination: 'Rio de Janeiro',
      date: '2027-02-01',
      sort: 'price_desc',
      passengers: 4,
    };
    expect(parseUrlState(serializeUrlState(state))).toEqual(state);
  });
});

describe('T18 — applyUrlState (history.replaceState)', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/');
  });

  it('espelha a query na URL atual preservando pathname e hash', () => {
    window.history.replaceState(null, '', '/?a=1#topo');
    applyUrlState(serializeUrlState({ origin: 'São Paulo', destination: '', date: '', sort: 'price', passengers: 1 }));
    // MESMA codificação do URLSearchParams (espaço → '+', acento → %C3%A3).
    const expected = `?${new URLSearchParams({ origin: 'São Paulo' }).toString()}`;
    expect(window.location.search).toBe(expected);
    expect(window.location.pathname).toBe('/');
    expect(window.location.hash).toBe('#topo');
  });

  it('URL vazia limpa os parâmetros (estado resetado)', () => {
    window.history.replaceState(null, '', '/?origin=X&destination=Y');
    applyUrlState('');
    expect(window.location.search).toBe('');
  });
});
