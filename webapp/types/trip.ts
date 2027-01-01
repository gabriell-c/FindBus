/**
 * Tipos compartilhados de rotas (ida) e pernas de conexão.
 * Espelham o contrato do backend (POST /api/search):
 * a resposta sempre inclui `return_routes`/`return_total` e cada rota
 * pode carregar `also_providers` (provedores extras do mesmo trecho).
 */

export interface Leg {
  origin: string;
  destination: string;
  departure: string;
  arrival: string;
  price_brl: number;
  bus_company: string;
  source: string;
  booking_url?: string;
  bus_type?: string;
  /** T3 (aditivo): dados do trecho já pagos pelas BFFs — ausentes em builds
   * antigos/outras fontes (a UI esconde, nunca quebra). */
  amenities?: string[];
  terminal?: string | null;
  original_price_brl?: number | null;
}

export interface ConnectionInfo {
  hub_city: string;
  waiting_minutes: number;
  arrival_first_leg: string;
  departure_second_leg: string;
}

export interface Trip {
  id?: string;
  type?: string;
  is_direct?: boolean;
  is_hub?: boolean;
  is_best_price?: boolean;
  bus_company: string;
  departure: string;
  arrival: string;
  price_brl: number;
  total_price?: number;
  savings_brl?: number;
  savings_pct?: number;
  direct_reference_price?: number;
  source?: string;
  booking_url?: string;
  bus_type?: string;
  duration_minutes?: number;
  stops?: string[];
  origin?: string;
  destination?: string;
  connection?: ConnectionInfo;
  legs?: Leg[];
  origin_city?: string;
  destination_city?: string;
  /** Provedores extras que vendem o mesmo trecho (ex.: ["buser", "flixbus"]). */
  also_providers?: string[];
  /** T3 (aditivo): comodidades do trecho (ex.: ["E-ticket", "wifi"]);
   * em rota direta vive no topo; em escala, vive por perna (ver Leg). */
  amenities?: string[];
  /** T3 (aditivo): terminal/rodoviaria de partida (outras fontes: ausente). */
  terminal?: string | null;
  /** T3 (aditivo): preço antes do desconto (só quando original > preço atual). */
  original_price_brl?: number | null;
}

export interface SearchBody {
  origin: string;
  destination: string;
  date: string;
  return_date?: string;
  /** T10 (aditivo): nº de passageiros (1..9); ausente = 1 (comportamento
   * antigo exato — a chave de cache só muda com >1). */
  passengers?: number;
}

export interface SearchResponse {
  routes: Trip[];
  total: number;
  return_routes: Trip[];
  return_total: number;
  error?: string;
}
