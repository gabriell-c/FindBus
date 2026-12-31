/**
 * ResultCard — grupo 3 do plano de teste do front (FE-1):
 * formatação BRL, rota com 2 pernas + aviso de escala curta (<45min) e
 * fallback de bookingUrl (home de busca da operadora). Testado contra a
 * API atual ({ trip: Trip }); se o contrato mudar no front (F3), ajustar.
 */
import { describe, it, expect } from 'vitest';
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

  it('exibe o badge de economia (R$ 40,50 / 20%)', () => {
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
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(screen.getByText('Economize R$ 40,50 (20%)')).toBeInTheDocument();
  });

  it('classifica a rota como DIRETO quando tem uma perna', () => {
    render(<ResultCard trip={directTrip} />);
    expect(screen.getByText('DIRETO')).toBeInTheDocument();
    expect(screen.getByText('Rota direta')).toBeInTheDocument();
  });
});

describe('ResultCard — rota com 2 pernas + aviso de escala', () => {
  it('mostra o badge de conexão via hub e os botões por trecho', () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 60 })} />);
    expect(screen.getByText('CONEXÃO VIA LIMEIRA')).toBeInTheDocument();
    expect(screen.getByText(/Via Limeira \(60m escala\)/)).toBeInTheDocument();
    expect(screen.getByText(/1º Trecho \(R\$ 90\)/)).toBeInTheDocument();
    expect(screen.getByText(/2º Trecho \(R\$ 150\)/)).toBeInTheDocument();

    // W-6 — preços das pernas no modal com vírgula decimal pt-BR.
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(screen.getByText('R$ 90,00')).toBeInTheDocument();
    expect(screen.getByText('R$ 150,00')).toBeInTheDocument();
  });

  it('avisa "Conexão Curta" no modal quando a escala tem menos de 45min', () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 30 })} />);
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(screen.getByText('Escala no Terminal de Limeira')).toBeInTheDocument();
    expect(screen.getByText(/Conexão Curta/)).toBeInTheDocument();
    expect(screen.queryByText(/Tempo Seguro/)).not.toBeInTheDocument();
  });

  it('mostra "Tempo Seguro" no modal quando a escala tem 45min ou mais', () => {
    render(<ResultCard trip={combinedTrip({ waitingMinutes: 60 })} />);
    fireEvent.click(screen.getByRole('button', { name: /Ver Detalhes e Timeline/ }));
    expect(screen.getByText(/Tempo Seguro/)).toBeInTheDocument();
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
