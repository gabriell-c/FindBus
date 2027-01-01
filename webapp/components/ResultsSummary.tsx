/**
 * T23 — faixa de headline no topo dos resultados: menor preço, nº de opções,
 * nº com escala e a fonte da rota mais barata.
 *
 * Tudo já vem na resposta (routes + total) — nenhum fetch extra. Componente
 * puramente derivativo: sem `trips` ele renderiza `null` (oculta, mesmo
 * padrão de fallback silencioso do SourcesPanel).
 *
 * Observações honestas (documentadas no contrato):
 *  - "menor preço"/"com escala"/"via fonte" calculam sobre os `trips` passados
 *    (a página atual, que com o sort padrão 'price' contém a rota mais
 *    barata); `total` é o conjunto completo devolvido pelo backend.
 *  - BRL não é traduzido (regra P5): o "R$ X" permanece em pt/en.
 */
import { useI18n } from '../i18n';
import type { Trip } from '../types/trip';

const priceOf = (trip: Trip): number => trip.price_brl ?? trip.total_price ?? 0;

/** Mesma leitura de "rota com escala" que o ResultCard aplica (DIRETO/CONEXÃO). */
const hasConnection = (trip: Trip): boolean =>
  trip.type === 'combined' ||
  (trip.is_direct !== true && (trip.legs?.length ?? 1) > 1);

export function ResultsSummary({ trips, total }: { trips: Trip[]; total: number }) {
  const { t } = useI18n();
  if (trips.length === 0) return null;

  let cheapest = trips[0];
  for (const trip of trips) if (priceOf(trip) < priceOf(cheapest)) cheapest = trip;
  const minPrice = priceOf(cheapest);
  const connections = trips.filter(hasConnection).length;
  const cheapestSource = cheapest.source || cheapest.bus_company;

  return (
    <div
      role="note"
      aria-label={t('results.summaryAria')}
      className="mb-5 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl px-4 py-3 text-[15px]"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      <span className="font-bold" style={{ color: 'var(--ink)' }}>
        {t('results.summaryLowest', { price: minPrice.toFixed(2).replace('.', ',') })}
      </span>
      <span style={{ color: 'var(--muted)' }}>
        · {t('results.summaryOptions', { n: total })}
      </span>
      <span style={{ color: 'var(--muted)' }}>
        · {t('results.summaryConnections', { n: connections })}
      </span>
      {cheapestSource && (
        <span style={{ color: 'var(--muted)' }}>
          · {t('results.summaryCheapestVia', { source: cheapestSource })}
        </span>
      )}
    </div>
  );
}
