/**
 * T22 — geração do .ics client-side (webapp/lib/ics.ts):
 *  - 1 VEVENT por perna (decisão documentada no módulo);
 *  - datas: naive BRT (UTC-3 fixo, contrato das BFFs) → UTC; com offset → o offset rege;
 *  - escaping RFC 5545 (`;` `,` `\` e quebra de linha) + CRLF + fold de 75 octets;
 *  - URL de booking no campo URL (fallback home da operadora, mesma regra do card).
 * Teste da FUNÇÃO de geração, sem DOM (o download via Blob fica fora do escopo).
 */
import { describe, it, expect } from 'vitest';
import {
  buildItineraryIcs,
  icsFilename,
  icsEscapeText,
  isoToUtcStamp,
  nowUtcStamp,
} from '../lib/ics';
import type { Trip } from '../types/trip';

/* Relógio fixo para DTSTAMP determinístico (qualquer runner/fuso). */
const NOW = new Date(Date.UTC(2027, 0, 15, 10, 20, 30));

const directTrip: Trip = {
  type: 'direct',
  is_direct: true,
  bus_company: 'Guaíra',
  departure: '2026-12-31T08:00:00',
  arrival: '2026-12-31T14:30:00',
  price_brl: 159.9,
  source: 'clickbus',
  booking_url: 'https://www.clickbus.com.br/onibus?departureDate=31.12.2026',
  legs: [
    {
      origin: 'São Paulo',
      destination: 'Curitiba',
      departure: '2026-12-31T08:00:00',
      arrival: '2026-12-31T14:30:00',
      price_brl: 159.9,
      bus_company: 'Guaíra',
      source: 'clickbus',
      booking_url: 'https://www.clickbus.com.br/onibus?departureDate=31.12.2026',
    },
  ],
  origin_city: 'São Paulo',
  destination_city: 'Curitiba',
};

const combinedTrip: Trip = {
  type: 'combined',
  is_direct: false,
  is_hub: true,
  bus_company: 'Guaíra / Pólo',
  departure: '2026-12-31T06:00:00',
  arrival: '2026-12-31T23:45:00',
  price_brl: 240,
  source: 'clickbus / buser',
  legs: [
    {
      origin: 'São Paulo',
      destination: 'Limeira',
      departure: '2026-12-31T06:00:00',
      arrival: '2026-12-31T09:30:00',
      price_brl: 90,
      bus_company: 'Guaíra',
      source: 'clickbus',
      booking_url: 'https://www.clickbus.com.br/leg1',
    },
    {
      origin: 'Limeira',
      destination: 'Curitiba',
      departure: '2026-12-31T09:50:00',
      arrival: '2026-12-31T23:45:00',
      price_brl: 150,
      bus_company: 'Pólo',
      source: 'buser',
      booking_url: 'https://www.buser.com.br/leg2',
    },
  ],
  connection: {
    hub_city: 'Limeira',
    waiting_minutes: 20,
    arrival_first_leg: '2026-12-31T09:30:00',
    departure_second_leg: '2026-12-31T09:50:00',
  },
  origin_city: 'São Paulo',
  destination_city: 'Curitiba',
};

describe('isoToUtcStamp — fuso (contrato BRT-naive)', () => {
  it('data naive = BRT (UTC-3 fixo): 08:00 BRT → 11:00 UTC', () => {
    expect(isoToUtcStamp('2026-12-31T08:00:00')).toBe('20261231T110000Z');
  });

  it('Z explícito é UTC direto (não aplica BRT)', () => {
    expect(isoToUtcStamp('2026-12-31T08:00:00Z')).toBe('20261231T080000Z');
  });

  it('offset positivo: 08:00+05:00 → 03:00 UTC', () => {
    expect(isoToUtcStamp('2026-12-31T08:00:00+05:00')).toBe('20261231T030000Z');
  });

  it('offset negativo: 08:00-05:00 → 13:00 UTC', () => {
    expect(isoToUtcStamp('2026-12-31T08:00:00-05:00')).toBe('20261231T130000Z');
  });

  it('não parseia → null (perna pulada, arquivo continua válido)', () => {
    expect(isoToUtcStamp('amanhã')).toBeNull();
    expect(isoToUtcStamp('')).toBeNull();
  });
});

describe('icsEscapeText — RFC 5545', () => {
  it('escapa \\ ; , e quebra de linha (ordem: backslash primeiro)', () => {
    expect(icsEscapeText('a\\b;c,d\ne')).toBe('a\\\\b\\;c\\,d\\ne');
  });
});

describe('buildItineraryIcs — envelope', () => {
  it('VCALENDAR com CRLF, VERSION/PRODID e 1 evento por perna', () => {
    const ics = buildItineraryIcs(directTrip, { now: NOW });
    expect(ics.startsWith('BEGIN:VCALENDAR\r\n')).toBe(true);
    expect(ics.endsWith('END:VCALENDAR\r\n')).toBe(true);
    expect(ics).toContain('VERSION:2.0');
    expect(ics).toContain('PRODID:-//FindBus//Busca de ônibus//PT-BR');
    expect(ics).toContain('X-WR-CALNAME:FindBus itinerário');
    expect(ics.split('BEGIN:VEVENT')).toHaveLength(2); // 1 evento
    expect(ics).toContain('DTSTAMP:20270115T102030Z');
  });

  it('data naive BRT vira DTSTART em UTC (08:00 BRT → 11:00Z)', () => {
    const ics = buildItineraryIcs(directTrip, { now: NOW });
    expect(ics).toContain('DTSTART:20261231T110000Z');
    expect(ics).toContain('DTEND:20261231T173000Z');
  });

  it('rota com escala = 2 VEVENTs, com DTSTART/DTEND/URL próprias e UIDs distintos', () => {
    const ics = buildItineraryIcs(combinedTrip, { now: NOW });
    const events = ics.split('BEGIN:VEVENT').slice(1);
    expect(events).toHaveLength(2);
    const [ev1, ev2] = events;
    expect(ev1).toContain('DTSTART:20261231T090000Z'); // 06:00 BRT
    expect(ev1).toContain('URL:https://www.clickbus.com.br/leg1');
    expect(ev1).toContain('Trecho 1/2');
    expect(ev2).toContain('DTSTART:20261231T125000Z'); // 09:50 BRT
    expect(ev2).toContain('URL:https://www.buser.com.br/leg2');
    expect(ev2).toContain('Trecho 2/2');
    expect(ev1.match(/UID:(.*)\r\n/)![1]).not.toBe(ev2.match(/UID:(.*)\r\n/)![1]);
  });

  it('SEM booking_url cai na home de busca da operadora (regra do card)', () => {
    const trip: Trip = {
      ...directTrip,
      source: 'buser',
      booking_url: undefined,
      legs: [{ ...directTrip.legs![0], source: 'buser', booking_url: undefined }],
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    expect(ics).toContain('URL:https://www.buser.com.br/onibus');
  });

  it('booking_url dev/localhost é rejeitada (mesma regra isUsableBookingUrl)', () => {
    const trip: Trip = {
      ...directTrip,
      legs: [{ ...directTrip.legs![0], booking_url: 'http://127.0.0.1:8000/bus' }],
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    expect(ics).toContain('URL:https://www.clickbus.com.br/onibus');
    expect(ics).not.toContain('127.0.0.1');
  });

  it('escapa ; , em texto (empresa) e multi-linha no DESCRIPTION', () => {
    const trip: Trip = {
      ...directTrip,
      legs: [
        {
          ...directTrip.legs![0],
          bus_company: 'Viação A;B, Turismo',
          booking_url: undefined,
        },
      ],
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    // O fold (linhas > 74 octets) pode quebrar substrings longos: asserção
    // sobre o conteúdo LÓGICO (desdobrado: remove CRLF + espaço de continuação).
    const unfolded = ics.replace(/\r\n /g, '');
    expect(unfolded).toContain('Viação A\\;B\\, Turismo');
    // 5 linhas de descrição unidas por \n literal (escapado). O preço no .ics
    // fica em formato de dados (ponto decimal — não é UI, é conteúdo do arquivo).
    expect(unfolded).toContain('Preço: R$ 159.90 por pessoa\\n');
    expect(unfolded).not.toContain('R$ 159.90 por pessoa\n');
  });

  it('linhas > 74 octets são dobradas (continuação inicia com espaço)', () => {
    const company = 'Empresa ' + 'x'.repeat(400);
    const trip: Trip = {
      ...directTrip,
      legs: [{ ...directTrip.legs![0], bus_company: company, booking_url: undefined }],
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    const lines = ics.split('\r\n');
    // RFC 5545: linhas NÃO devem exceder 75 octets (CRLF à parte).
    for (const line of lines) {
      expect(new TextEncoder().encode(line).length).toBeLessThanOrEqual(75);
    }
    // Houve fold de verdade: ao menos uma continuação com espaço à esquerda.
    expect(lines.some((l) => l.startsWith(' '))).toBe(true);
  });

  it('perna sem datas válidas é pulada; o calendário continua válido', () => {
    const trip: Trip = {
      ...combinedTrip,
      legs: [
        combinedTrip.legs![0],
        { ...combinedTrip.legs![1], departure: 'data-bizarra' },
      ],
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    expect(ics.split('BEGIN:VEVENT')).toHaveLength(2); // só a perna 1
    expect(ics).toContain('END:VCALENDAR');
  });

  it('build antigo (sem `legs`) usa a perna sintética da rota', () => {
    const trip: Trip = {
      ...directTrip,
      legs: undefined,
      departure: '2026-12-31T08:00:00Z', // aware: UTC direto
    };
    const ics = buildItineraryIcs(trip, { now: NOW });
    expect(ics.split('BEGIN:VEVENT')).toHaveLength(2);
    expect(ics).toContain('DTSTART:20261231T080000Z');
  });
});

describe('icsFilename / nowUtcStamp', () => {
  it('nome de arquivo slugueado (acentos removidos) com a data da partida', () => {
    expect(icsFilename(directTrip)).toBe('findbus-sao-paulo-curitiba-20261231.ics');
  });

  it('nowUtcStamp na forma básica UTC', () => {
    expect(nowUtcStamp(NOW)).toBe('20270115T102030Z');
  });
});
