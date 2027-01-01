/**
 * T19 — chips de buscas salvas em localStorage (padrão do tema: a guarda de
 * modo privado é a MESMA — getItem/setItem cercados de try/catch; storage
 * bloqueado vira lista em memória, sem quebrar a página).
 *
 * - teto de 8 entradas (as mais recentes primeiro; re-salvar uma busca que
 *   já existe só a move para o topo — sem duplicar);
 * - o formato vive em `findbus.favorites` (JSON); leitura valida cada
 *   entrada (campos fora do domínio caem no default — nada quebra);
 * - re-execução em 1 clique é feita pela página (runFavorite): aplica as
 *   cidades/datas/ordenação/passageiros e dispara a busca com os MESMOS
 *   valores, sem esperar o ciclo de estado assíncrono.
 */
import { DEFAULT_SORT, KNOWN_SORTS } from './url-state';

export interface SavedSearch {
  origin: string;
  destination: string;
  date: string;
  sort: string;
  passengers: number;
  /** Presente só em ida & volta (re-executa a perna de volta junto). */
  return_date?: string;
}

export const FAVORITES_STORAGE_KEY = 'findbus.favorites';
export const FAVORITES_MAX = 8;

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/** Assinatura de dedupe: mesma busca (inclusive nº de passageiros). */
export function favoriteSignature(f: SavedSearch): string {
  return [f.origin, f.destination, f.date, f.sort, String(f.passengers), f.return_date ?? ''].join('|');
}

/** Valida/normaliza uma entrada vinda do storage (defensivo). */
function normalize(entry: unknown): SavedSearch | null {
  if (typeof entry !== 'object' || entry === null) return null;
  const e = entry as Partial<Record<keyof SavedSearch, unknown>>;
  const origin = typeof e.origin === 'string' ? e.origin : '';
  const destination = typeof e.destination === 'string' ? e.destination : '';
  const date = typeof e.date === 'string' && ISO_DATE_RE.test(e.date) ? e.date : '';
  if (!origin || !destination || !date) return null;
  const sort = typeof e.sort === 'string' && KNOWN_SORTS.has(e.sort) ? e.sort : DEFAULT_SORT;
  const passengers =
    typeof e.passengers === 'number' && Number.isInteger(e.passengers) && e.passengers >= 1 && e.passengers <= 9
      ? e.passengers
      : 1;
  const returnDate = typeof e.return_date === 'string' && ISO_DATE_RE.test(e.return_date) ? e.return_date : undefined;
  return { origin, destination, date, sort, passengers, return_date: returnDate };
}

/** Lê as buscas salvas; storage bloqueado (modo privado) → [] (guarda do tema). */
export function loadFavorites(): SavedSearch[] {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(FAVORITES_STORAGE_KEY);
  } catch {
    /* storage indisponível: segue sem persistência (memória só) */
    return [];
  }
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map(normalize).filter((f): f is SavedSearch => f !== null).slice(0, FAVORITES_MAX);
  } catch {
    /* JSON corrompido no storage: descarta (nunca deixa a página quebrar) */
    return [];
  }
}

/** Persiste (guarda de modo privado idêntica à do tema: falha é memória só). */
export function saveFavorites(list: SavedSearch[]): void {
  try {
    localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify(list.slice(0, FAVORITES_MAX)));
  } catch {
    /* sem persistência disponível: a lista segue valendo nesta sessão */
  }
}

/**
 * Insere `next` no topo da lista; uma busca já salva (mesma assinatura) só
 * é promovida, e o teto de 8 corta as mais antigas.
 */
export function withFavorite(list: SavedSearch[], next: SavedSearch): SavedSearch[] {
  const rest = list.filter((f) => favoriteSignature(f) !== favoriteSignature(next));
  return [next, ...rest].slice(0, FAVORITES_MAX);
}
