/**
 * T23 — faixa de headline no topo dos resultados (ResultsSummary):
 * menor preço / nº de opções / nº com escala / fonte da rota mais barata.
 * Dados todos da resposta (routes + total) — sem fetch; sem trips, oculta.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ResultsSummary } from '../components/ResultsSummary';
import type { Trip } from '../types/trip';

const directTrip: Trip = {
  type: 'direct',
  is_direct: true,
  bus_company: 'Guaíra',
  departure: '2026-12-31T08:00:00',
  arrival: '2026-12-31T14:30:00',
  price_brl: 159.9,
  source: 'clickbus',
};

const cheapestTrip: Trip = {
  ...directTrip,
  price_brl: 85,
  bus_company: 'Pólo',
  source: 'buser',
};

const connectionTrip: Trip = {
  type: 'combined',
  is_direct: false,
  is_hub: true,
  bus_company: 'Guaíra / Pólo',
  departure: '2026-12-31T06:00:00',
  arrival: '2026-12-31T23:45:00',
  price_brl: 120,
  source: 'clickbus / buser',
  legs: [
    {
      origin: 'São Paulo',
      destination: 'Limeira',
      departure: '2026-12-31T06:00:00',
      arrival: '2026-12-31T09:30:00',
      price_brl: 60,
      bus_company: 'Guaíra',
      source: 'clickbus',
    },
    {
      origin: 'Limeira',
      destination: 'Curitiba',
      departure: '2026-12-31T09:50:00',
      arrival: '2026-12-31T23:45:00',
      price_brl: 60,
      bus_company: 'Pólo',
      source: 'buser',
    },
  ],
  connection: {
    hub_city: 'Limeira',
    waiting_minutes: 20,
    arrival_first_leg: '2026-12-31T09:30:00',
    departure_second_leg: '2026-12-31T09:50:00',
  },
};

describe('ResultsSummary — headline da busca (T23)', () => {
  it('mostra menor preço, opções (total), escala e a fonte da rota mais barata', () => {
    render(<ResultsSummary trips={[directTrip, connectionTrip, cheapestTrip]} total={12} />);

    expect(screen.getByText('Menor preço: R$ 85,00')).toBeInTheDocument();
    expect(screen.getByText(/· 12 opções/)).toBeInTheDocument();
    expect(screen.getByText(/· 1 com escala/)).toBeInTheDocument();
    expect(screen.getByText(/· mais barato via buser/)).toBeInTheDocument();

    // a11y: região secundaria de nota com label próprio.
    const note = screen.getByRole('note');
    expect(note).toHaveAttribute('aria-label', 'Resumo da busca');
  });

  it('se oculta quando não há trips (fallback silencioso, padrão SourcesPanel)', () => {
    const { container } = render(<ResultsSummary trips={[]} total={0} />);
    expect(container.querySelector('[role="note"]')).toBeNull();
  });
});
