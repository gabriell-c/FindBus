/**
 * T19 — chips de buscas salvas (localStorage, teto 8, guarda de modo
 * privado no padrão do tema, dedupe por assinatura, validação defensiva).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  FAVORITES_MAX,
  FAVORITES_STORAGE_KEY,
  favoriteSignature,
  loadFavorites,
  saveFavorites,
  withFavorite,
  type SavedSearch,
} from '../lib/favorites';

const makeFav = (over: Partial<SavedSearch> = {}): SavedSearch => ({
  origin: 'São Paulo',
  destination: 'Rio de Janeiro',
  date: '2027-01-05',
  sort: 'price',
  passengers: 1,
  ...over,
});

describe('T19 — withFavorite (dedupe + teto)', () => {
  it('nova busca vai para o topo; re-salvar promove sem duplicar', () => {
    const a = makeFav();
    const list = withFavorite([], a);
    expect(list).toEqual([a]);
    const other = makeFav({ destination: 'Curitiba' });
    const withOther = withFavorite(list, other);
    expect(withOther.map((f) => f.destination)).toEqual(['Curitiba', 'Rio de Janeiro']);
    // Re-salvar a 1ª → sobe para o topo, sem cópia.
    const resaved = withFavorite(withOther, a);
    expect(resaved.map((f) => f.destination)).toEqual(['Rio de Janeiro', 'Curitiba']);
    expect(resaved).toHaveLength(2);
  });

  it('assinaturas que diferem só em passageiros/ida&volta não fundem', () => {
    const p1 = makeFav();
    const p2 = makeFav({ passengers: 2 });
    const rt = makeFav({ return_date: '2027-01-12' });
    const list = withFavorite(withFavorite(withFavorite([], p1), p2), rt);
    expect(list).toHaveLength(3);
    expect(favoriteSignature(p1)).not.toBe(favoriteSignature(p2));
  });

  it(`teto de ${FAVORITES_MAX}: excedendo, corta as mais antigas`, () => {
    const full = Array.from(
      { length: FAVORITES_MAX },
      (_, i) => makeFav({ destination: `Destino ${i}`, date: `2027-01-${String(i + 1).padStart(2, '0')}` })
    );
    const out = withFavorite(full, makeFav({ destination: 'Nova' }));
    expect(out).toHaveLength(FAVORITES_MAX);
    expect(out[0].destination).toBe('Nova');
    expect(out.map((f) => f.destination)).not.toContain('Destino 7'); // mais antiga cortada
    expect(out.map((f) => f.destination)).toContain('Destino 0'); // mais recente da lista antiga
  });
});

describe('T19 — persistência (guarda de modo privado)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('save + load: round-trip no storage', () => {
    const list = [makeFav(), makeFav({ destination: 'Curitiba', return_date: '2027-01-12' })];
    saveFavorites(list);
    expect(JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) ?? '[]')).toHaveLength(2);
    expect(loadFavorites()).toEqual(list);
  });

  it('storage bloqueado (modo privado): nada lança; lista fica só em memória', () => {
    const setSpy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('security');
    });
    const getSpy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('security');
    });
    expect(() => saveFavorites([makeFav()])).not.toThrow();
    expect(loadFavorites()).toEqual([]);
    setSpy.mockRestore();
    getSpy.mockRestore();
  });

  it('JSON corrompido no storage → lista vazia (a página não quebra)', () => {
    localStorage.setItem(FAVORITES_STORAGE_KEY, '{isso não é json');
    expect(loadFavorites()).toEqual([]);
  });

  it('entrada fora do domínio: campos inválidos caem no default; sem cidades/data descarta', () => {
    localStorage.setItem(
      FAVORITES_STORAGE_KEY,
      JSON.stringify([
        { origin: 'Limeira', destination: 'Uberlândia', date: '2027-03-01', sort: 'inexistente', passengers: 99 },
        { origin: 'X', destination: 'Y', date: '31/01/2027' }, // não-ISO → descartada
        'lixo-solto',
      ])
    );
    expect(loadFavorites()).toEqual([
      { origin: 'Limeira', destination: 'Uberlândia', date: '2027-03-01', sort: 'price', passengers: 1 },
    ]);
  });

  it('listas estocadas acima do teto são cortadas na leitura', () => {
    const many = Array.from({ length: FAVORITES_MAX + 4 }, (_, i) => makeFav({ destination: `D${i}` }));
    saveFavorites(many);
    expect(loadFavorites()).toHaveLength(FAVORITES_MAX);
  });
});
