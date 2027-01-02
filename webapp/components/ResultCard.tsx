import { useState, useEffect, memo } from 'react';
import dynamic from 'next/dynamic';
import { useI18n } from '../i18n';
import type { Trip } from '../types/trip';
import { bookingUrlFor } from '../lib/booking';
import { buildItineraryIcs, downloadIcs, icsFilename } from '../lib/ics';

/* T24 — code-split: o modal de detalhes (e o Modal em si) sai do chunk do
   primeiro paint; o next/dynamic pré-carrega o chunk no background e o
   fallback nulo mantém o card estável durante a carga. O clique continua
   idempotente (abrir de novo antes de carregar só reabre, sem efeito
   colateral — o `open` segue controlado pelo estado do card). */
const Modal = dynamic(() => import('./Modal').then((m) => m.Modal), {
  loading: () => null,
});

// Modern UI/UX icons
const Bus = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M4 16V8a2 2 0 012-2h12a2 2 0 012 2v8" />
    <path d="M4 16h16v4a2 2 0 01-2 2H6a2 2 0 01-2-2v-4z" />
    <circle cx="8" cy="20" r="2" />
    <circle cx="16" cy="20" r="2" />
  </svg>
);

const Clock = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="12" cy="12" r="10" />
    <path d="M12 6v6l4 2" />
  </svg>
);

const ArrowRight = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <line x1="5" y1="12" x2="19" y2="12" />
    <polyline points="12 5 19 12 12 19" />
  </svg>
);

const Leaf = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z" />
    <path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12" />
  </svg>
);

const ExternalLink = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    <polyline points="15 3 21 3 21 9" />
    <line x1="10" y1="14" x2="21" y2="3" />
  </svg>
);

/* T22 — exportar itinerário em .ics (download client-side). */
const Ics = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 3v12" />
    <polyline points="8 11 12 15 16 11" />
    <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
  </svg>
);

const formatTime = (isoString: string) => {
  if (!isoString) return '--:--';
  const date = new Date(isoString);
  return date.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
};

const formatDate = (isoString: string) => {
  if (!isoString) return '';
  const date = new Date(isoString);
  return date.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' });
};

const formatDuration = (minutes: number) => {
  const hours = Math.floor(minutes / 60);
  const mins = Math.round(minutes % 60);
  if (hours === 0) return `${mins}min`;
  if (mins === 0) return `${hours}h`;
  return `${hours}h ${mins}min`;
};


/* O card re-renderiza a cada lote SSE (o map da lista roda de novo); com
   a MESMA referência de `trip` o memo salta o re-render — só trechos novos
   montam. */
export const ResultCard = memo(function ResultCardView({ trip }: { trip: Trip }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);

  // Keyboard navigation - ESC to close modal
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && open) {
        setOpen(false);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open]);

  const price = trip.price_brl ?? trip.total_price ?? 0;
  const legs = trip.legs ?? [];
  const hasConnectionLegs = legs.length > 1;
  const isDirect =
    trip.type === 'direct' ||
    trip.is_direct === true ||
    (!hasConnectionLegs && trip.type !== 'combined' && !trip.is_hub && !trip.connection);
  const savings = trip.savings_brl ?? 0;
  const savingsPercent = trip.savings_pct ?? 0;
  const duration = trip.duration_minutes ?? 0;

  const mainLeg = legs?.[0];
  const bookingUrl = bookingUrlFor(
    trip.source || mainLeg?.source,
    trip.booking_url
  );

  /* T3 (aditivo): dados do trecho que as BFFs já pagam. Campos ausentes
     (builds antigos / outras fontes) deixam a UI escondida — nunca quebram. */
  const amenities = trip.amenities?.length ? trip.amenities : (mainLeg?.amenities ?? []);
  const terminal = trip.terminal ?? mainLeg?.terminal ?? null;
  const originalPrice =
    trip.original_price_brl != null ? trip.original_price_brl
    : legs.length > 0 && legs.every((l) => l.original_price_brl != null)
      ? legs.reduce((sum, l) => sum + (l.original_price_brl ?? 0), 0)
      : null;
  const discountPct =
    originalPrice != null && originalPrice > price && originalPrice > 0
      ? Math.round(((originalPrice - price) / originalPrice) * 100)
      : 0;

  /* T22 — exporta o itinerário em .ics (client-side; 1 evento por perna). */
  const onExportIcs = () => {
    downloadIcs(icsFilename(trip), buildItineraryIcs(trip));
  };

  return (
    <div data-testid="result-card" className="result-card group relative rounded-2xl p-5 shadow-sm hover:shadow-xl transition-all duration-300 hover:-translate-y-1"
      style={{
        /* Q16b — tokens de tema (antes bg-white/border-slate-200 fixos,
           que deixavam o card branco sobre o fundo escuro). */
        background: 'var(--surface)',
        border: '1px solid var(--line)',
      }}>
      {/* Savings Badge */}
      {savings > 0 && (
        <div className="absolute -top-2 -right-2 z-10">
          <div className="flex items-center gap-1 px-3 py-1.5 bg-gradient-to-r from-emerald-500 to-teal-500 text-white rounded-full shadow-lg text-xs font-bold">
            <Leaf />
            <span>{t('card.save', { value: savings.toFixed(2).replace('.', ',') })}</span>
            <span className="bg-white/20 px-1.5 py-0.5 rounded text-[10px]">
              {savingsPercent.toFixed(0)}%
            </span>
          </div>
        </div>
      )}

      {/* Card Header */}
      <div className="flex items-start justify-between mb-4">
        <div className="flex-1">
          <div className="flex items-center gap-2 mb-2">
            {/* W-4 — chips por borda+texto tema-agnóstico (mesma abordagem
                de CityInput.getMethodColor), em vez de bg-*-100 fixos que
                viravam blocos pastel claros no dark. */}
            <span className={`px-3 py-1 rounded-full text-xs font-bold ${
              isDirect
                ? 'border border-emerald-500/40 text-emerald-600'
                : 'border border-purple-500/40 text-purple-600'
            }`}>
              {isDirect
                ? t('card.direct')
                : t('card.connection', { hub: (trip.connection?.hub_city || legs?.[0]?.destination || 'ESCALA').toUpperCase() })}
            </span>
            {trip.source && (
              <span className="px-2 py-1 bg-[var(--surface-2)] text-[var(--ink-3)] rounded-full text-[10px] font-medium">
                {trip.source}
              </span>
            )}
            {trip.also_providers && trip.also_providers.length > 0 && (
              <span
                className="px-2 py-1 border border-amber-500/40 text-amber-600 rounded-full text-[10px] font-semibold"
                title={`Também disponível em: ${trip.also_providers.join(', ')}`}
              >
                {t('card.alsoIn')} {trip.also_providers.join(', ')}
              </span>
            )}
            {trip.is_best_price && (
              <span className="ml-1 px-2 py-1 bg-emerald-500 text-white rounded-full text-[10px] font-black">
                {t('card.bestPrice')}
              </span>
            )}
          </div>
          <p className="text-xs text-[var(--muted)] font-medium">{trip.bus_company}</p>
          {trip.bus_type && (
            <p className="text-xs text-[var(--muted)] mt-0.5">{trip.bus_type}</p>
          )}
          {/* T3 — chips de comodidades: dados da BFF (não traduzidos);
              máx. 4 visíveis + "+N". Ausentes → linha não renderiza. */}
          {amenities.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-1.5">
              {amenities.slice(0, 4).map((a) => (
                <span key={a} className="px-2 py-0.5 bg-[var(--surface-2)] border border-[var(--line)] rounded-full text-[10px] font-medium"
                  style={{ color: 'var(--ink-3)' }}>
                  {a}
                </span>
              ))}
              {amenities.length > 4 && (
                <span className="px-2 py-0.5 bg-[var(--surface-2)] rounded-full text-[10px] font-bold"
                  style={{ color: 'var(--muted)' }}>
                  {t('card.amenitiesMore', { n: amenities.length - 4 })}
                </span>
              )}
            </div>
          )}
        </div>

        {/* Price - Large and Prominent */}
        <div className="text-right">
          <div className="flex items-baseline gap-1 justify-end">
            {trip.is_best_price && (
              <span className="mr-2 px-2 py-0.5 bg-emerald-500 text-white rounded-full text-[10px] font-black animate-pulse">
                {t('card.bestPrice')}
              </span>
            )}
            <span className="text-xs text-[var(--muted)]">R$</span>
            <span className="text-3xl font-black text-[var(--ink)] tracking-tight">
              {price.toFixed(2).replace('.', ',')}
            </span>
          </div>
          {trip.direct_reference_price && trip.direct_reference_price > price && (
            <p className="text-xs text-[var(--muted)] line-through mt-1">
              R$ {trip.direct_reference_price.toFixed(2).replace('.', ',')}
            </p>
          )}
          {/* T3 — desconto da própria passagem (preço original riscado + %),
              só quando a fonte traz original_price_brl > preço atual. */}
          {discountPct > 0 && originalPrice != null && (
            <p className="text-xs text-[var(--muted)] mt-1">
              <span className="line-through">R$ {originalPrice.toFixed(2).replace('.', ',')}</span>{' '}
              <span className="font-black" style={{ color: 'var(--success)' }}>-{discountPct}%</span>
            </p>
          )}
        </div>
      </div>

      {/* Time Info & Timeline */}
      <div className="bg-[var(--surface-2)] rounded-xl p-4 mb-4">
        {/* Main Departure/Arrival Header */}
        <div className="flex items-center justify-between mb-3">
          <div className="text-left">
            <p className="text-xl font-black text-[var(--ink)]">
              {formatTime(trip.departure)}
            </p>
            <p className="text-xs text-[var(--ink-3)] font-semibold">
              {trip.origin_city || trip.origin}
            </p>
            {/* T3 — terminal/rodoviaria de partida (quando a fonte traz). */}
            {terminal && (
              <p className="text-[11px] mt-0.5" style={{ color: 'var(--muted)' }}>
                {t('card.terminal', { name: terminal })}
              </p>
            )}
          </div>

          <div className="flex flex-col items-center">
            <div className="flex items-center gap-1.5 px-3 py-1 bg-[var(--surface)] rounded-full border border-[var(--line)] shadow-2xs text-xs text-[var(--ink-3)] font-semibold mb-1">
              <Clock />
              <span>{formatDuration(duration)}</span>
            </div>
            {isDirect ? (
              // "Direta" = uma perna, sem baldeação. Não é "sem paradas":
              // ônibus direto faz paradas (restroom, troca de tripulação, etc.).
              <span className="text-[11px] text-emerald-600 font-bold tracking-tight">{t('card.routeDirect')}</span>
            ) : (
              <span className="text-[11px] text-purple-600 font-bold tracking-tight">
                {t('card.via', {
                  hub: trip.connection?.hub_city ?? '',
                  mins: trip.connection?.waiting_minutes?.toFixed(0) ?? '0',
                })}
              </span>
            )}
          </div>

          <div className="text-right">
            <p className="text-xl font-black text-[var(--ink)]">
              {formatTime(trip.arrival)}
            </p>
            <p className="text-xs text-[var(--ink-3)] font-semibold">
              {trip.destination_city || trip.destination}
            </p>
          </div>
        </div>

        {/* Visual Timeline Bar for Connections */}
        {!isDirect && legs && legs.length > 1 && (
          <div className="mt-3 pt-3 border-t border-[var(--line)]">
            <div className="relative flex items-center justify-between px-2">
              {/* Connecting Line */}
              <div className="absolute left-6 right-6 top-1/2 -translate-y-1/2 h-1 bg-gradient-to-r from-emerald-400 via-purple-400 to-indigo-400 rounded-full z-0"></div>

              {/* Node 1: Origin */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-3.5 h-3.5 rounded-full bg-emerald-500 ring-4 ring-[var(--surface-2)] shadow-xs"></div>
                <span className="text-[10px] text-[var(--muted)] font-bold mt-1">{t('card.firstLeg')}</span>
              </div>

              {/* Node 2: Connection Hub */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-4 h-4 rounded-full bg-purple-600 ring-4 ring-[var(--surface-2)] shadow-xs flex items-center justify-center">
                  <div className="w-1.5 h-1.5 bg-white rounded-full"></div>
                </div>
                <span className="text-[10px] text-purple-600 font-extrabold mt-1 border border-purple-500/40 px-1.5 py-0.5 rounded">
                  {trip.connection?.hub_city}
                </span>
              </div>

              {/* Node 3: Destination */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-3.5 h-3.5 rounded-full bg-indigo-600 ring-4 ring-[var(--surface-2)] shadow-xs"></div>
                <span className="text-[10px] text-[var(--muted)] font-bold mt-1">{t('card.arrival')}</span>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Footer Actions */}
      {/* Q20 — aviso de saída externa ANTES do link de booking: o FindBus
         não vende; a compra acontece no site da operadora. */}
      <p className="text-[11px] flex items-center gap-1.5 mb-3" style={{ color: 'var(--muted)' }}>
        <ExternalLink />
        {t('card.bookingWarning')}
      </p>
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        {/* T22 — export .ics do itinerário (download client-side, local-first). */}
        <button
          onClick={onExportIcs}
          title={t('card.icsAria')}
          aria-label={t('card.icsAria')}
          className="py-2.5 px-4 bg-[var(--surface-2)] text-[var(--ink)] rounded-xl font-semibold text-xs sm:text-sm hover:bg-[var(--line)] transition-all duration-200 active:scale-95 flex items-center justify-center gap-1.5"
        >
          <Ics />
          <span>{t('card.ics')}</span>
        </button>

        <button
          onClick={() => setOpen(true)}
          className="py-2.5 px-4 bg-[var(--surface-2)] text-[var(--ink)] rounded-xl font-semibold text-xs sm:text-sm hover:bg-[var(--line)] transition-all duration-200 active:scale-95 flex items-center justify-center gap-1.5"
        >
          <span>{t('card.details')}</span>
        </button>

        {isDirect || !legs || legs.length <= 1 ? (
          <a
            href={bookingUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="flex-1 py-2.5 bg-gradient-to-r from-emerald-600 to-teal-600 text-white rounded-xl font-semibold text-xs sm:text-sm hover:from-emerald-700 hover:to-teal-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-md hover:shadow-lg active:scale-95"
          >
            <span>{t('card.buyDirect')}</span>
            <ExternalLink />
          </a>
        ) : (
          <div className="flex-1 flex gap-2">
            {legs.map((leg, i) => (
              <a
                key={i}
                href={bookingUrlFor(leg.source, leg.booking_url)}
                target="_blank"
                rel="noopener noreferrer"
                className="flex-1 py-2 px-2 bg-gradient-to-r from-indigo-600 to-purple-600 text-white rounded-xl font-bold text-xs hover:from-indigo-700 hover:to-purple-700 transition-all duration-200 flex items-center justify-center gap-1 shadow-sm hover:shadow-md text-center"
                title={t('card.legTitle', { n: i + 1, o: leg.origin ?? '', d: leg.destination ?? '' })}
              >
                <span>{t('card.legFull', { n: i + 1, price: leg.price_brl?.toFixed(0) ?? '' })}</span>
                <ExternalLink />
              </a>
            ))}
          </div>
        )}
      </div>

      {/* Modal */}
      <Modal isOpen={open} onClose={() => setOpen(false)} title={t('card.modalTitle')}>
        <div className="space-y-6">
          {/* Price Summary */}
          <div className="bg-[var(--surface-2)] rounded-xl p-4 border" style={{ borderColor: 'var(--line)' }}>
            <div className="flex items-center justify-between mb-3">
              <span className="text-sm text-[var(--ink-3)] font-medium">{t('card.totalPrice')}</span>
              {savings > 0 && (
                <span className="flex items-center gap-1 px-3 py-1 bg-emerald-500 text-white rounded-full text-xs font-bold">
                  <Leaf />
                  {t('card.saveBadge', {
                    value: savings.toFixed(2).replace('.', ','),
                    pct: savingsPercent.toFixed(0),
                  })}
                </span>
              )}
            </div>
            <div className="flex items-baseline gap-1">
              <span className="text-sm text-[var(--muted)]">R$</span>
              <span className="text-4xl font-black text-[var(--success)]">
                {price.toFixed(2).replace('.', ',')}
              </span>
              <span className="text-sm text-[var(--muted)] ml-2">{t('card.perPerson')}</span>
            </div>
            {trip.direct_reference_price && trip.direct_reference_price > price && (
              <p className="text-xs text-[var(--muted)] mt-2">
                {t('card.reference')} <span className="line-through">R$ {trip.direct_reference_price.toFixed(2).replace('.', ',')}</span>
              </p>
            )}
          </div>

          {/* Trip Info Grid */}
          <div className="grid grid-cols-2 gap-4">
            <div className="bg-[var(--surface-2)] rounded-lg p-3">
              <p className="text-xs text-[var(--muted)] mb-1">{t('card.departureDate')}</p>
              <p className="font-semibold text-[var(--ink)]">{formatDate(trip.departure)}</p>
            </div>
            <div className="bg-[var(--surface-2)] rounded-lg p-3">
              <p className="text-xs text-[var(--muted)] mb-1">{t('card.duration')}</p>
              <p className="font-semibold text-[var(--ink)]">{formatDuration(duration)}</p>
            </div>
            <div className="bg-[var(--surface-2)] rounded-lg p-3">
              <p className="text-xs text-[var(--muted)] mb-1">{t('card.departureTime')}</p>
              <p className="font-semibold text-[var(--ink)]">{formatTime(trip.departure)}</p>
            </div>
            <div className="bg-[var(--surface-2)] rounded-lg p-3">
              <p className="text-xs text-[var(--muted)] mb-1">{t('card.arrivalTime')}</p>
              <p className="font-semibold text-[var(--ink)]">{formatTime(trip.arrival)}</p>
            </div>
          </div>

          {/* Legs Details */}
          {legs && legs.length > 0 && (
            <div>
              <h3 className="font-bold text-[var(--ink)] text-sm mb-3 flex items-center justify-between">
                <span className="flex items-center gap-2">
                  <Bus />
                  {t('card.stepsTitle', { n: legs.length })}
                </span>
                {legs.length > 1 && (
                  <span className="text-xs text-purple-600 px-2 py-0.5 rounded-full border border-purple-500/40">
                    {t('card.hubBadge', { city: trip.connection?.hub_city ?? '' })}
                  </span>
                )}
              </h3>

              <div className="space-y-4">
                {legs.map((leg, i) => (
                  <div key={i} className="relative bg-[var(--surface)] rounded-xl p-4 border border-[var(--line)] shadow-sm">
                    <div className="flex items-center justify-between mb-3">
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 bg-indigo-600 text-white text-xs font-bold rounded-md">
                          {t('card.step', { n: i + 1 })}
                        </span>
                        <span className="font-bold text-[var(--ink)] text-sm">
                          {leg.origin} → {leg.destination}
                        </span>
                      </div>
                      <span className="text-emerald-600 font-extrabold text-base">
                        R$ {leg.price_brl?.toFixed(2).replace('.', ',')}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center justify-between text-xs text-[var(--ink-3)] bg-[var(--surface-2)] p-3 rounded-lg gap-2 mb-3">
                      <div className="flex items-center gap-2">
                        <Clock />
                        <span className="font-semibold text-[var(--ink)]">{formatTime(leg.departure)}</span>
                        <span>{t('card.until')}</span>
                        <span className="font-semibold text-[var(--ink)]">{formatTime(leg.arrival)}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 bg-[var(--surface)] rounded border border-[var(--line)] font-medium">
                          {leg.bus_company}
                        </span>
                        <span className="px-2 py-0.5 bg-[var(--surface)] rounded border border-[var(--line)] text-[var(--muted)]">
                          {leg.bus_type}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-xs text-[var(--muted)] font-medium">
                        {t('card.soldBy')} <strong className="text-[var(--ink)] capitalize">{leg.source || 'Empresa'}</strong>
                      </span>
                      <a
                        href={bookingUrlFor(leg.source, leg.booking_url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 px-4 py-2 bg-gradient-to-r from-emerald-600 to-teal-600 text-white hover:from-emerald-700 hover:to-teal-700 rounded-lg text-xs font-bold transition-all duration-200 shadow-sm hover:shadow active:scale-95"
                      >
                        <span>{t('card.buyLeg', { n: i + 1 })}</span>
                        <ExternalLink />
                      </a>
                    </div>

                    {/* Layover Alert between legs */}
                    {i < legs.length - 1 && trip.connection && (
                      <div className="mt-4 pt-3 border-t border-[var(--line)]">
                        <div className="p-3 bg-[var(--surface-2)] rounded-xl border border-purple-500/40 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-xs text-[var(--ink)]">
                            <span className="text-base">🕒</span>
                            <div>
                              <p className="font-bold">
                                {t('card.hubStop', { city: trip.connection.hub_city })}
                              </p>
                              <p className="text-purple-600">
                                <strong>{t('card.waitTime', { n: trip.connection.waiting_minutes?.toFixed(0) ?? '0' })}</strong>
                              </p>
                            </div>
                          </div>
                          {(trip.connection.waiting_minutes ?? 0) < 45 ? (
                            <span className="text-[11px] font-bold text-amber-600 border border-amber-500/40 px-2.5 py-1 rounded-full">
                              ⚠️ {t('card.shortConnection')}
                            </span>
                          ) : (
                            <span className="text-[11px] font-bold text-emerald-600 border border-emerald-500/40 px-2.5 py-1 rounded-full">
                              ✅ {t('card.safeTime')}
                            </span>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Stops */}
          {trip.stops && trip.stops.length > 0 && (
            <div className="bg-[var(--surface-2)] border border-amber-500/40 rounded-lg p-3">
              <p className="text-xs text-amber-600 font-medium mb-1">{t('card.stopsTitle')}</p>
              <p className="text-xs text-[var(--ink-3)]">{trip.stops.join(', ')}</p>
            </div>
          )}

          {/* Q20 — modal de escala deixa explícito que a compra é por trecho. */}
          {!isDirect && legs && legs.length > 1 && (
            <div className="rounded-lg p-3 text-xs flex items-start gap-2"
              style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}>
              <ExternalLink />
              <span>
                {t('card.buyEachPrefix')} <strong style={{ color: 'var(--ink)' }}>{t('card.buyEachStrong', { n: legs.length })}</strong>{' '}
                {t('card.buyEachSuffix', { n: legs.length })}
              </span>
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-col sm:flex-row gap-3 pt-2">
            {!isDirect && legs && legs.length > 1 ? (
              <button
                onClick={() => {
                  legs.forEach((leg) => {
                    const url = bookingUrlFor(leg.source, leg.booking_url);
                    if (url) window.open(url, '_blank');
                  });
                }}
                className="flex-1 py-3 bg-gradient-to-r from-indigo-600 to-purple-600 text-white rounded-xl font-bold text-sm hover:from-indigo-700 hover:to-purple-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-lg hover:shadow-xl active:scale-95"
              >
                <span>{t('card.buyAll', { n: legs.length })}</span>
                <ExternalLink />
              </button>
            ) : (
              <a
                href={bookingUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="flex-1 py-3 bg-gradient-to-r from-emerald-600 to-teal-600 text-white rounded-xl font-bold text-sm hover:from-emerald-700 hover:to-teal-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-lg hover:shadow-xl active:scale-95"
              >
                <span>{t('card.goBuy')}</span>
                <ExternalLink />
              </a>
            )}
            <button
              onClick={() => setOpen(false)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  setOpen(false);
                }
              }}
              className="px-6 py-3 bg-[var(--surface-2)] text-[var(--ink)] rounded-xl font-medium text-sm hover:bg-[var(--line)] transition-colors focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)] focus:ring-offset-2"
            >
              {t('card.closeEsc')}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
});
