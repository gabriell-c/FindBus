/**
 * T22 — exportação de itinerário em .ics, 100% client-side (Blob + download;
 * nada sai da máquina — postura local-first).
 *
 * Forma decidida (documento da decisão):
 *   - 1 VEVENT por PERNA (trecho), nunca evento único multi-valor: cada perna
 *     tem partida/chegada/empresa/URL próprias, e o RFC 5545 só permite UM
 *     DTSTART/DTEND por VEVENT; "1 evento por perna + resumo" criaria um
 *     evento fantasma duplicando a 1ª perna, então não há resumo.
 *   - Rota direta → 1 evento. Rota com escala → N eventos (1 por perna),
 *     todos no mesmo VCALENDAR com X-WR-CALNAME compartilhado.
 *
 * Fuso (contrato do FindBus): os parsers das BFFs emitem datas NAIVE em BRT
 * (UTC-3 fixo — Brasil abolirou o horário de verão em 2019). String SEM
 * offset ⇒ interpretada como BRT e convertida p/ UTC (form básica
 * YYYYMMDDTHHMMSSZ). String COM offset (Z/±HH:MM) ⇒ o próprio offset rege.
 * O parse é manual (regex) e independente do fuso da máquina: reprodutível
 * em qualquer runner/CI.
 *
 * Escaping RFC 5545 §3.1 (valores TEXT): `\` → `\\`, `;` → `\;`,
 * `,` → `\,`, nova linha → `\n` (literal). CRLF em todas as quebras; linhas
 * > 74 octets são dobradas (continuação inicia com espaço) por octet
 * (UTF-8), não por caractere.
 */
import type { Leg, Trip } from '../types/trip';
import { bookingUrlFor } from './booking';

/* BRT = UTC-3 fixo (Brasil, sem DST desde 2019). Minutos SUBTRAÍDOS da
   hora-naive p/ obter UTC: BRT está ATRÁS do UTC. */
const BRT_OFFSET_MINUTES = -3 * 60;

/**
 * Converte um timestamp ISO do contrato (naive BRT ou com offset) para a
 * forma básica UTC `YYYYMMDDTHHMMSSZ`. `null` quando não parseia — a perna
 * é pulada, o arquivo continua válido.
 */
export function isoToUtcStamp(iso: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:?\d{2})?$/.exec(
    iso.trim(),
  );
  if (!m) return null;
  const [, y, mo, d, h, mi, s, off] = m;
  let minutes = Number(mi);
  if (off && off !== 'Z') {
    // Local = UTC ± off  →  UTC = local - off.
    const sign = off[0] === '-' ? -1 : 1;
    const oh = parseInt(off.slice(1, 3), 10);
    const om = parseInt(off.slice(-2), 10);
    minutes -= sign * (oh * 60 + om);
  } else if (off === undefined) {
    // Naive: contrato BRT (UTC-3) → UTC = local - (-180) = local + 3h.
    minutes -= BRT_OFFSET_MINUTES;
  }
  const dt = new Date(Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), minutes, Number(s ?? 0)));
  const pad = (n: number) => String(n).padStart(2, '0');
  // Forma BÁSICA do RFC 5545 (sem dois-pontos): YYYYMMDDTHHMMSSZ
  return (
    `${dt.getUTCFullYear()}${pad(dt.getUTCMonth() + 1)}${pad(dt.getUTCDate())}` +
    `T${pad(dt.getUTCHours())}${pad(dt.getUTCMinutes())}${pad(dt.getUTCSeconds())}Z`
  );
}

/** DTSTAMP (agora) na forma básica UTC — `now` injetável p/ testes. */
export function nowUtcStamp(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}` +
    `T${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}Z`
  );
}

/** Escaping de valor TEXT do RFC 5545 §3.1.1 (ordem importa: `\` primeiro). */
export function icsEscapeText(value: string): string {
  return value
    .replace(/\\/g, '\\\\')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,')
    .replace(/\n/g, '\\n');
}

/** Comprimento em octets UTF-8 (fold RFC 5545 §3.1 conta bytes, não chars). */
const utf8Bytes = (s: string): number => new TextEncoder().encode(s).length;

/**
 * Dobra a linha em no máximo `max` octets; cada continuação inicia com um
 * espaço (que conta no teto). `max` 74 + o espaço da continuação ⇒ linhas
 * de até 75 octets, o limite do RFC.
 */
function foldIcsLine(line: string, max = 74): string {
  if (utf8Bytes(line) <= max) return line;
  const out: string[] = [];
  let rest = line;
  let first = true;
  let budget = max;
  while (utf8Bytes(rest) > budget) {
    let lo = 0;
    let hi = rest.length;
    // achar o maior corte (em CARACTERES) cujo trecho cabe nos `budget` octets
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (utf8Bytes(rest.slice(0, mid)) <= budget) lo = mid;
      else hi = mid - 1;
    }
    out.push((first ? '' : ' ') + rest.slice(0, Math.max(lo, 1)));
    rest = rest.slice(Math.max(lo, 1));
    first = false;
    budget = max; // as continuações podem usar o teto inteiro de novo
  }
  if (rest.length > 0) out.push((first ? '' : ' ') + rest);
  return out.join('\r\n');
}

/** Linha `NAME:VALUE` com escaping TEXT (só p/ propriedades TEXTuais). */
const textProp = (name: string, value: string): string => `${name}:${icsEscapeText(value)}`;

interface IcsOptions {
  /** Injetável p/ testes (DTSTAMP). */
  now?: Date;
}

/** Perna sintética quando o build não carrega `legs` (contrato antigo). */
const tripAsLegs = (trip: Trip): Leg[] => {
  if (trip.legs && trip.legs.length > 0) return trip.legs;
  const synthetic: Leg = {
    origin: trip.origin ?? trip.origin_city ?? '',
    destination: trip.destination ?? trip.destination_city ?? '',
    departure: trip.departure,
    arrival: trip.arrival,
    price_brl: trip.price_brl ?? trip.total_price ?? 0,
    bus_company: trip.bus_company,
    source: trip.source ?? '',
    booking_url: trip.booking_url,
    bus_type: trip.bus_type,
  };
  return [synthetic];
};

/**
 * Monta um VEVENT de UMA perna (ou a perna sintética da rota direta).
 * `urlFallback` = booking_url do nível da rota, usado só em rota de 1 perna
 * (na escala, a URL da rota O→D não vale para as pernas).
 */
function renderLegEvent(
  trip: Trip,
  leg: Leg,
  index: number,
  legCount: number,
  now: Date,
  urlFallback?: string,
): string[] {
  const dtstart = isoToUtcStamp(leg.departure);
  const dtend = isoToUtcStamp(leg.arrival);
  // Perna sem datas válidas: pulada (o restante do arquivo segue válido).
  if (!dtstart || !dtend) return [];

  const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const uid = `findbus-${slug(trip.origin ?? trip.origin_city ?? 'rota')}-${slug(trip.destination ?? trip.destination_city ?? '')}-${dtstart}-${index}@findbus.local`;
  const url = bookingUrlFor(leg.source, leg.booking_url ?? urlFallback);
  const legLabel = legCount > 1 ? `Trecho ${index + 1}/${legCount}: ` : '';
  const company = leg.bus_company || 'Ônibus';
  const summary = legCount > 1
    ? `FindBus ${legLabel}${company} ${leg.origin} → ${leg.destination}`
    : `FindBus ${company} ${leg.origin} → ${leg.destination}`;

  const descriptionLines = [
    `${company}${leg.bus_type ? ` (${leg.bus_type})` : ''} — ${leg.origin} → ${leg.destination}`,
    `Preço: R$ ${(leg.price_brl ?? 0).toFixed(2)} por pessoa`,
    `Vendido por: ${leg.source || 'operadora'}`,
    `Compra: ${url}`,
    'FindBus não vende passagens; a compra acontece no site da operadora.',
  ];

  return [
    'BEGIN:VEVENT',
    `UID:${uid}`,
    `DTSTAMP:${nowUtcStamp(now)}`,
    `DTSTART:${dtstart}`,
    `DTEND:${dtend}`,
    textProp('SUMMARY', summary),
    textProp('DESCRIPTION', descriptionLines.join('\n')),
    `URL:${url}`,
    'STATUS:CONFIRMED',
    'TRANSP:OPAQUE',
    'END:VEVENT',
  ];
}

/**
 * Gera o arquivo .ics completo do itinerário (VCALENDAR com 1 VEVENT por
 * perna; CRLF em todas as quebras; linhas dobradas).
 */
export function buildItineraryIcs(trip: Trip, opts: IcsOptions = {}): string {
  const now = opts.now ?? new Date();
  const legs = tripAsLegs(trip);
  // URL da rota vale só para a única perna; escala usa as URLs por perna.
  const urlFallback = legs.length === 1 ? trip.booking_url : undefined;
  const events = legs
    .map((leg, i) => renderLegEvent(trip, leg, i, legs.length, now, urlFallback))
    .flat();

  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//FindBus//Busca de ônibus//PT-BR',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'X-WR-CALNAME:FindBus itinerário',
    ...events,
    'END:VCALENDAR',
  ];
  return lines.map((l) => foldIcsLine(l)).join('\r\n') + '\r\n';
}

/** Nome de arquivo do download: `findbus-{origem}-{destino}-{data}.ics`. */
export function icsFilename(trip: Trip): string {
  const slug = (s: string) => s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const day = isoToUtcStamp(trip.departure)?.slice(0, 8) ?? 'rota';
  return `findbus-${slug(trip.origin ?? trip.origin_city ?? 'r')}-${slug(trip.destination ?? trip.destination_city ?? 'd')}-${day}.ics`;
}

/**
 * Download client-side (Blob + <a download>): nada sai da máquina.
 * `revokeObjectURL` é tardio (o navegador já consumiu o blob ao clique).
 */
export function downloadIcs(filename: string, ics: string): void {
  const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => {
    try {
      URL.revokeObjectURL(url);
    } catch {
      /* ambientes sem implementações completas (ex.: jsdom) seguem sem o
         release tardio — o blob já foi consumido pelo clique. */
    }
  }, 1000);
}
