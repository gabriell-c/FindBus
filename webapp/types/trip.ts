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
}

export interface SearchBody {
  origin: string;
  destination: string;
  date: string;
  return_date?: string;
}

export interface SearchResponse {
  routes: Trip[];
  total: number;
  return_routes: Trip[];
  return_total: number;
  error?: string;
}
