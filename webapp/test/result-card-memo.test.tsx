/**
 * ResultCard — memo (item 11): a lista de resultados re-renderiza a cada
 * lote SSE e o card re-renderizava junto; com a MESMA referência de `trip`
 * o `React.memo` salta o re-render — só trechos novos montam.
 *
 * Como medir o "pulou"? O React.Profiler dispara a cada re-render do ANCESTOR
 * (não discrimina o filho memo), então o teste usa o canal certo: o
 * componente interno é `ResultCard.type` — um spy trocado temporariamente
 * conta cada execução de verdade da função do card. Mesma referência de
 * `trip` + re-render do pai → zero execuções a mais (o memo saltou);
 * referência nova → executa (controle).
 *
 * Hermético (jsdom, sem rede); o swap é por-escopo-de-teste (afterEach
 * restaura o original; vitest isola o módulo por arquivo).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useState } from 'react';
import type { ReactElement } from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { ResultCard } from '../components/ResultCard';
import type { Trip } from '../types/trip';

type CardInnerFn = (props: { trip: Trip }) => ReactElement;

const stableTrip: Trip = {
  type: 'direct',
  is_direct: true,
  bus_company: 'Guaíra',
  departure: '2026-12-31T08:00:00',
  arrival: '2026-12-31T14:30:00',
  price_brl: 159.9,
  source: 'clickbus',
};

const memoWrapper = ResultCard as unknown as {
  $$typeof: symbol;
  type: CardInnerFn;
  compare: unknown;
};
const originalInner = memoWrapper.type;

let innerSpy: ReturnType<typeof vi.fn<CardInnerFn>>;

/* Pai que re-renderiza SEM mexer no `trip` (botão 1) e que troca a
   referência do `trip` (botão 2 = re-render legítimo). */
function Harness({ trip }: { trip: Trip }) {
  const [tick, setTick] = useState(0);
  const [nextTrip, setNextTrip] = useState<Trip | null>(null);
  return (
    <div>
      <ResultCard trip={nextTrip ?? trip} />
      <button type="button" onClick={() => setTick((v) => v + 1)}>
        pai re-renderiza {tick}
      </button>
      <button type="button" onClick={() => setNextTrip({ ...trip, price_brl: 999 })}>
        trip novo
      </button>
    </div>
  );
}

describe('ResultCard — memo: re-renderiza só quando a referência de trip muda', () => {
  beforeEach(() => {
    innerSpy = vi.fn((props: { trip: Trip }) => originalInner(props));
    memoWrapper.type = innerSpy;
  });

  afterEach(() => {
    memoWrapper.type = originalInner;
    innerSpy = undefined as unknown as ReturnType<typeof vi.fn<CardInnerFn>>;
  });

  it('a exportação é um wrapper React.memo (compare ausente = shallowEqual)', () => {
    expect(memoWrapper.$$typeof).toBe(Symbol.for('react.memo'));
    expect(typeof memoWrapper.type).toBe('function');
    expect(memoWrapper.compare).toBeNull();
  });

  it('re-render do pai com o MESMO trip não re-executa o card', async () => {
    render(<Harness trip={stableTrip} />);
    /* mount executa o card 1 vez... */
    expect(innerSpy).toHaveBeenCalledTimes(1);
    /* ...e assenta o chunk do modal lazy para não sujar a contagem. */
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });

    /* Dois re-renders do pai com a MESMA referência de trip: o memo
       (shallowEqual no { trip }) faz o card saltar — zero execuções novas. */
    fireEvent.click(screen.getByRole('button', { name: 'pai re-renderiza 0' }));
    fireEvent.click(screen.getByRole('button', { name: 'pai re-renderiza 1' }));
    await act(async () => {});

    expect(innerSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('result-card')).toBeInTheDocument();
    expect(screen.getByText('159,90')).toBeInTheDocument();
  });

  it('trocar a referência do trip re-executa o card (controle)', async () => {
    render(<Harness trip={stableTrip} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(innerSpy).toHaveBeenCalledTimes(1);

    /* Referência nova → shallowEqual falha → o card efetivamente
       re-renderiza. */
    fireEvent.click(screen.getByRole('button', { name: 'trip novo' }));
    await act(async () => {});

    expect(innerSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByText('999,00')).toBeInTheDocument();
  });
});
