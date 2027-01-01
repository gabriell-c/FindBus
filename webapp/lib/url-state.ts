/**
 * T18 — estado da busca em `location.search` (share/reload/deep-link).
 *
 * Os nomes dos parâmetros são o MESMO par de campos que já monta o
 * URLSearchParams da API (origin/destination/date/sort/passengers) — um
 * link copiado do navegador vira estado inicial do card de busca, sem
 * tradução entre dois vocabulários. O encode é seguro por construção
 * (URLSearchParams: cidade com acento/espaço, ex.: "São Paulo").
 *
 * Política de escrita (espelhada via history.replaceState, sem entrada de
 * navegação): defaults NÃO são escritos — visita nova tem URL limpa
 * (sort='price' e passengers=1 são o comportamento padrão da busca).
 */
export interface UrlSearchState {
  origin: string;
  destination: string;
  date: string;
  sort: string;
  passengers: number;
}

export const DEFAULT_SORT = 'price';

/** Mesmo conjunto de `sort` que o card de resultados oferece (POST/SSE). */
export const KNOWN_SORTS: ReadonlySet<string> = new Set([
  'price',
  'price_desc',
  'duration',
  'departure',
  'departure_desc',
  'savings',
]);

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Lê o estado do card de uma query string (`window.location.search`).
 * Defensivo: qualquer valor fora do domínio vira o default (sort inválido →
 * 'price', passageiros fora de 1..9 → 1, data não-ISO → '') — deep-link
 * adulterado nunca quebra a página.
 */
export function parseUrlState(search: string): UrlSearchState {
  const params = new URLSearchParams(search);
  const dateRaw = (params.get('date') ?? '').trim();
  const sortRaw = params.get('sort') ?? DEFAULT_SORT;
  const passengersRaw = Number(params.get('passengers'));
  return {
    origin: (params.get('origin') ?? '').trim(),
    destination: (params.get('destination') ?? '').trim(),
    date: ISO_DATE_RE.test(dateRaw) ? dateRaw : '',
    sort: KNOWN_SORTS.has(sortRaw) ? sortRaw : DEFAULT_SORT,
    passengers:
      Number.isInteger(passengersRaw) && passengersRaw >= 1 && passengersRaw <= 9
        ? passengersRaw
        : 1,
  };
}

/** Monta a query string a espelhar (vazia quando tudo é default). */
export function serializeUrlState(state: UrlSearchState): string {
  const params = new URLSearchParams();
  if (state.origin) params.set('origin', state.origin);
  if (state.destination) params.set('destination', state.destination);
  if (state.date) params.set('date', state.date);
  if (state.sort !== DEFAULT_SORT) params.set('sort', state.sort);
  if (state.passengers >= 2) params.set('passengers', String(state.passengers));
  return params.toString();
}

/**
 * Espelha o estado na URL atual via history.replaceState (mantém pathname e
 * hash; sem nova entrada de navegação — o deep-link é partilhável sem
 * poluir o histórico). No SSR é no-op.
 */
export function applyUrlState(queryString: string): void {
  if (typeof window === 'undefined') return;
  const url = new URL(window.location.href);
  url.search = queryString;
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}
