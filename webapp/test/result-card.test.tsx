/**
 * ResultCard — grupo 3 do plano de teste do front (FE-1):
 * formatação BRL, rota com 2 pernas + aviso de escala curta (<45min) e
 * fallback de bookingUrl (home de busca da operadora). Testado contra a
 * API atual ({ trip: Trip }); se o contrato mudar no front (F3), ajustar.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { ResultCard } from '../components/ResultCard';
import type { Leg, Trip } from '../types/trip';

const leg: Leg = {
  origin: 'São Paulo',
  destination: 'Curitiba',
  departure: '2026-12-31T08:00:00',
  arrival: '2026-12-31T14:30:00',
  price_brl: 159.9,
  bus_company: 'Guaíra',
  source: 'clickbus',
};

const directTrip: Trip = {
  type: 'direct',
  is_direct: true,
  bus_company: 'Guaíra',
  departure: leg.departure,
  arrival: leg.arrival,
  price_brl: 159.9,
  source: 'clickbus',
  booking_url: 'https://www.clickbus.com.br/onibus?departureDate=31.12.2026',
  duration_minutes: 390,
  legs: [leg],
  origin_city: 'São Paulo',
  destination_city: 'Curitiba',
};

function combinedTrip(overOptions: { waitingMinutes: number }): Trip {
  return {
    type: 'combined',
    is_hub: true,
    bus_company: 'Guaíra / Pólo',
    departure: '2026-12-31T06:00:00',
    arrival: '2026-12-31T23:45:00',
    price_brl: 240,
    source: 'clickbus',
    duration_minutes: 1065,
    connection: {
      hub_city: 'Limeira',
      waiting_minutes: overOptions.waitingMinutes,
      arrival_first_leg: '2026-12-31T09:30:00',
      departure_second_leg: '2026-12-31T09:50:00',
    },
    legs: [
      {
        ...leg,
        destination: 'Limeira',
        departure: '2026-12-31T06:00:00',
        arrival: '2026-12-31T09:30:00',
        price_brl: 90,
        source: 'clickbus',
        booking_url: undefined,
      },
      {
        ...leg,
        origin: 'Limeira',
        departure: '2026-12-31T09:50:00',
        arrival: '2026-12-31T23:45:00',
        price_brl: 150,
        bus_company: 'Pólo',
        source: 'buser',
        booking_url: undefined,
      },
    ],
  };
}

describe('ResultCard — formatação BRL', () => {
  it('exibe o preço com vírgula decimal (R$ 159,90)', () => {
    render(<ResultCard trip={directTrip} />);
    expect(screen.getByTestId('result-card')).toBeInTheDocument();
    expect(screen.getByText('159,90')).toBeInTheDocument();
  });

  it('exibe o badge de economia (R$ 40,50 / 20%)', async () => {
    const trip: Trip = {
      ...directTrip,
      savings_brl: 40.5,
      savings_pct: 20.4,
      direct_reference_price: 200.4,
    };
    render(<ResultCard trip={trip} />);
    // W-6 — badge de economia com vírgula decimal pt-BR (mesmo pattern do
    // preço principal: toFixed(2).replace('.', ',')).
    expect(screen.getByText('Economia de R$ 40,50')).toBeInTheDocument();
    expect(screen.getByText('20%')).toBeInTheDocument();
    expect(screen.getByText('R$ 200,40')).toBeInTheDocument();

    // O resumo de preço do modal segue o mesmo formato (W-6, linha ~344).
    // T24 — modal é lazy (next/dynamic): o conteúdo chega no próximo tick;
    // findByText aguarda o chunk resolver.
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(await screen.findByText('Economize R$ 40,50 (20%)')).toBeInTheDocument();
  });

  it('classifica a rota como DIRETO quando tem uma perna', () => {
    render(<ResultCard trip={directTrip} />);
    expect(screen.getByText('DIRETO')).toBeInTheDocument();
    expect(screen.getByText('Rota direta')).toBeInTheDocument();
  });
});

describe('ResultCard — rota com 2 pernas + aviso de escala', () => {
  it('mostra o badge de conexão via hub e os botões por trecho', async () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 60 })} />);
    expect(screen.getByText('CONEXÃO VIA LIMEIRA')).toBeInTheDocument();
    expect(screen.getByText(/Via Limeira \(60m escala\)/)).toBeInTheDocument();
    expect(screen.getByText(/1º Trecho \(R\$ 90\)/)).toBeInTheDocument();
    expect(screen.getByText(/2º Trecho \(R\$ 150\)/)).toBeInTheDocument();

    // W-6 — preços das pernas no modal com vírgula decimal pt-BR
    // (T24 — modal lazy: findByText aguarda o chunk).
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(await screen.findByText('R$ 90,00')).toBeInTheDocument();
    expect(await screen.findByText('R$ 150,00')).toBeInTheDocument();
  });

  it('avisa "Conexão Curta" no modal quando a escala tem menos de 45min', async () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 30 })} />);
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(await screen.findByText('Escala no Terminal de Limeira')).toBeInTheDocument();
    expect(await screen.findByText(/Conexão Curta/)).toBeInTheDocument();
    expect(screen.queryByText(/Tempo Seguro/)).not.toBeInTheDocument();
  });

  it('mostra "Tempo Seguro" no modal quando a escala tem 45min ou mais', async () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 60 })} />);
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(await screen.findByText(/Tempo Seguro/)).toBeInTheDocument();
    expect(screen.queryByText(/Conexão Curta/)).not.toBeInTheDocument();
  });
});

describe('ResultCard — fallback de bookingUrl', () => {
  it('mantém a booking_url válida enviada pelo backend', () => {
    render(<ResultCard trip={directTrip} />);
    const link = screen.getByRole('link', { name: /Comprar Passagem Direta/ });
    expect(link).toHaveAttribute('href', directTrip.booking_url);
  });

  it('cai na home de busca da operadora quando booking_url está ausente', () => {
    render(<ResultCard trip={{ ...directTrip, booking_url: undefined, source: 'buser' }} />);
    const link = screen.getByRole('link', { name: /Comprar Passagem Direta/ });
    expect(link).toHaveAttribute('href', 'https://www.buser.com.br/onibus');
  });

  it('rejeita booking_url http:// (dev) e cai no fallback da operadora', () => {
    render(
      <ResultCard trip={{ ...directTrip, booking_url: 'http://localhost:3000/bus', source: 'flixbus' }} />
    );
    const link = screen.getByRole('link', { name: /Comprar Passagem Direta/ });
    expect(link).toHaveAttribute('href', 'https://www.flixbus.com.br');
  });

  it('usa o fallback por perna quando a rota combinada não tem booking_url', () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 60 })} />);
    expect(
      screen.getByTitle('Comprar 1º Trecho (São Paulo -> Limeira)')
    ).toHaveAttribute('href', 'https://www.clickbus.com.br/onibus');
    expect(
      screen.getByTitle('Comprar 2º Trecho (Limeira -> Curitiba)')
    ).toHaveAttribute('href', 'https://www.buser.com.br/onibus');
  });
});

/* ── T3 — campos aditivos: comodidades, terminal, desconto ── */
describe('ResultCard — T3: comodidades / terminal / desconto (aditivo)', () => {
  it('chips de comodidades: máx. 4 visíveis + "+N" (oculto quando ausente)', () => {
    const trip: Trip = {
      ...directTrip,
      amenities: ['E-ticket', 'Ar-condicionado', 'Fraldário', 'Wi-Fi', 'Recaro', 'Tomada USB'],
    };
    render(<ResultCard trip={trip} />);
    for (const a of ['E-ticket', 'Ar-condicionado', 'Fraldário', 'Wi-Fi']) {
      expect(screen.getByText(a)).toBeInTheDocument();
    }
    expect(screen.getByText('+2')).toBeInTheDocument();
    expect(screen.queryByText('Recaro')).not.toBeInTheDocument();
    expect(screen.queryByText('Tomada USB')).not.toBeInTheDocument();

    // Sem campo (build antigo/outra fonte) → sem chips, sem "+N".
    const bare = render(<ResultCard trip={directTrip} />);
    expect(bare.container.querySelector('[data-testid="result-card"]')).toBeInTheDocument();
    expect(screen.queryByText('+0')).not.toBeInTheDocument();
  });

  it('comodidades caem na 1ª perna quando o campo vive por trecho (escala)', () => {
    const trip = combinedTrip({ waitingMinutes: 60 });
    trip.legs = [
      { ...trip.legs![0], amenities: ['E-ticket', 'Wi-Fi'] },
      { ...trip.legs![1], amenities: ['E-ticket'] },
    ];
    render(<ResultCard trip={trip} />);
    expect(screen.getByText('Wi-Fi')).toBeInTheDocument();
  });

  it('mostra o terminal de partida quando a fonte traz (aditivo)', () => {
    const trip: Trip = { ...directTrip, terminal: 'Terminal Rodoviário Tietê' };
    render(<ResultCard trip={trip} />);
    expect(screen.getByText('Sai de Terminal Rodoviário Tietê')).toBeInTheDocument();

    const noTerminal = render(<ResultCard trip={directTrip} />);
    expect(noTerminal.container.textContent).not.toContain('Sai de');
  });

  it('desconto: preço original riscado + % quando original_price_brl > preço', () => {
    const trip: Trip = { ...directTrip, price_brl: 150, original_price_brl: 200 };
    render(<ResultCard trip={trip} />);
    expect(screen.getByText(/R\$ 200,00/)).toBeInTheDocument();
    expect(screen.getByText('-25%')).toBeInTheDocument();
  });

  it('desconto por perna soma no card de escala', () => {
    const trip = combinedTrip({ waitingMinutes: 60 });
    trip.price_brl = 240;
    trip.legs = [
      { ...trip.legs![0], price_brl: 90, original_price_brl: 100 },
      { ...trip.legs![1], price_brl: 150, original_price_brl: 200 },
    ];
    render(<ResultCard trip={trip} />);
    // 300 de original vs 240 efetivo → 20%
    expect(screen.getByText('-20%')).toBeInTheDocument();
    expect(screen.getByText(/R\$ 300,00/)).toBeInTheDocument();
  });

  it('sem original_price_brl, não inventa desconto (aditivo intacto)', () => {
    render(<ResultCard trip={directTrip} />);
    expect(screen.queryByText('-25%')).not.toBeInTheDocument();
  });
});

/* ── T22 — exportação .ics (download client-side) ── */
describe('ResultCard — T22: exportar .ics', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('o botão gera o .ics da rota (1 evento por perna, UTC correto)', async () => {
    const created = vi.fn().mockReturnValue('blob:findbus/fake');
    vi.spyOn(URL, 'createObjectURL').mockImplementation(created);
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});

    render(<ResultCard trip={directTrip} />);
    fireEvent.click(screen.getByRole('button', { name: 'Exportar itinerário em .ics' }));

    expect(created).toHaveBeenCalledTimes(1);
    const blob = created.mock.calls[0][0] as Blob;
    expect(blob.type).toContain('text/calendar');
    const text = await blob.text();
    // 08:00 BRT (naive do contrato) → 11:00 UTC
    expect(text).toContain('BEGIN:VCALENDAR\r\n');
    expect(text).toContain('DTSTART:20261231T110000Z');
    expect(text).toContain('DTEND:20261231T173000Z');
    expect(text).toContain('URL:https://www.clickbus.com.br/onibus?departureDate=31.12.2026');
    expect(text).toContain('END:VCALENDAR');
    expect(text).not.toContain('127.0.0.1');
  });

  it('rota com escala exporta 2 eventos, com URL de booking de cada perna', async () => {
    const created = vi.fn().mockReturnValue('blob:findbus/fake');
    vi.spyOn(URL, 'createObjectURL').mockImplementation(created);
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});

    const trip = combinedTrip({ waitingMinutes: 60 });
    trip.legs = [
      { ...trip.legs![0], booking_url: 'https://www.clickbus.com.br/leg1' },
      { ...trip.legs![1], booking_url: 'https://www.buser.com.br/leg2' },
    ];
    render(<ResultCard trip={trip} />);
    fireEvent.click(screen.getByRole('button', { name: 'Exportar itinerário em .ics' }));

    const text = await (created.mock.calls[0][0] as Blob).text();
    expect(text.split('BEGIN:VEVENT')).toHaveLength(3); // 2 eventos
    expect(text).toContain('URL:https://www.clickbus.com.br/leg1');
    expect(text).toContain('URL:https://www.buser.com.br/leg2');
  });
});
