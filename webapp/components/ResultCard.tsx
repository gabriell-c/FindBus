import { useState, useEffect } from 'react';
import { Modal } from './Modal';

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

interface Leg {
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

interface ConnectionInfo {
  hub_city: string;
  waiting_minutes: number;
  arrival_first_leg: string;
  departure_second_leg: string;
}

interface Trip {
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
}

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

const isUsableBookingUrl = (url?: string): boolean => {
  // Só aceitamos uma URL absoluta de produção, não localhost/dev nem query de busca
  // genérica que redireciona. O backend já entrega a URL no padrão exato do
  // provedor, então confiamos nela.
  if (!url) return false;
  if (/^http:\/\//.test(url)) return false; // nunca um link local (dev)
  if (url.includes('127.0.0.1') || url.includes('localhost')) return false;
  if (!/^https?:\/\//.test(url)) return false;
  return true;
};

// Fallback conservador: quando o backend NÃO enviou booking_url, leva o usuário
// à página de busca da operadora (onde ele completa a busca), em vez de um
// deep-link que pode não resolver. Cada provedor tem a sua.
const operatorSearchHome = (source: string, origin: string, destination: string): string => {
  const src = (source || '').toLowerCase();
  if (src.includes('buser'))
    return 'https://www.buser.com.br/onibus';
  if (src.includes('flixbus'))
    return 'https://www.flixbus.com.br';
  if (src.includes('blablacar'))
    return 'https://www.blablacar.com.br/';
  if (src.includes('deonibus'))
    return 'https://deonibus.com/passagens-de-onibus';
  if (src.includes('queropassagem'))
    return 'https://www.queropassagem.com.br/onibus';
  if (src.includes('buson'))
    return 'https://www.buson.com.br/';
  return 'https://www.clickbus.com.br/onibus';
};

const bookingUrlFor = (
  source?: string,
  _origin?: string,
  _destination?: string,
  existing?: string,
): string => {
  // 1) Fonte da verdade: a URL que o backend já montou no padrão do provedor.
  if (isUsableBookingUrl(existing)) return existing;
  // 2) Ausente/inválida → home de busca da operadora (nunca deep-link cego).
  return operatorSearchHome(source || '', _origin || '', _destination || '');
};


export const ResultCard = ({ trip }: { trip: Trip }) => {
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
  const hasConnectionLegs = (trip.legs?.length ?? 0) > 1;
  const isDirect =
    trip.type === 'direct' ||
    trip.is_direct === true ||
    (!hasConnectionLegs && trip.type !== 'combined' && !trip.is_hub && !trip.connection);
  const savings = trip.savings_brl ?? 0;
  const savingsPercent = trip.savings_pct ?? 0;
  const duration = trip.duration_minutes ?? 0;

  const mainLeg = trip.legs?.[0];
  const bookingUrl = bookingUrlFor(
    trip.source || mainLeg?.source,
    trip.origin || mainLeg?.origin,
    trip.destination || mainLeg?.destination,
    trip.booking_url
  );

  return (
    <div data-testid="result-card" className="result-card group relative bg-white border border-slate-200 rounded-2xl p-5 shadow-sm hover:shadow-xl hover:border-indigo-300 transition-all duration-300 hover:-translate-y-1">
      {/* Savings Badge */}
      {savings > 0 && (
        <div className="absolute -top-2 -right-2 z-10">
          <div className="flex items-center gap-1 px-3 py-1.5 bg-gradient-to-r from-emerald-500 to-teal-500 text-white rounded-full shadow-lg text-xs font-bold">
            <Leaf />
            <span>Economia de R$ {savings.toFixed(2)}</span>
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
            <span className={`px-3 py-1 rounded-full text-xs font-bold ${
              isDirect
                ? 'bg-emerald-100 text-emerald-700 border border-emerald-200'
                : 'bg-purple-100 text-purple-700 border border-purple-200'
            }`}>
              {isDirect
                ? 'DIRETO'
                : `CONEXÃO VIA ${(trip.connection?.hub_city || trip.legs?.[0]?.destination || 'ESCALA').toUpperCase()}`}
            </span>
            {trip.source && (
              <span className="px-2 py-1 bg-slate-100 text-slate-600 rounded-full text-[10px] font-medium">
                {trip.source}
              </span>
            )}
            {trip.is_best_price && (
              <span className="ml-1 px-2 py-1 bg-emerald-500 text-white rounded-full text-[10px] font-black">
                Melhor Preço
              </span>
            )}
          </div>
          <p className="text-xs text-slate-500 font-medium">{trip.bus_company}</p>
          {trip.bus_type && (
            <p className="text-xs text-slate-400 mt-0.5">{trip.bus_type}</p>
          )}
        </div>

        {/* Price - Large and Prominent */}
        <div className="text-right">
          <div className="flex items-baseline gap-1 justify-end">
            {trip.is_best_price && (
              <span className="mr-2 px-2 py-0.5 bg-emerald-500 text-white rounded-full text-[10px] font-black animate-pulse">
                Melhor Preço
              </span>
            )}
            <span className="text-xs text-slate-400">R$</span>
            <span className="text-3xl font-black text-slate-900 tracking-tight">
              {price.toFixed(2).replace('.', ',')}
            </span>
          </div>
          {trip.direct_reference_price && trip.direct_reference_price > price && (
            <p className="text-xs text-slate-400 line-through mt-1">
              R$ {trip.direct_reference_price.toFixed(2).replace('.', ',')}
            </p>
          )}
        </div>
      </div>

      {/* Time Info & Timeline */}
      <div className="bg-slate-50 rounded-xl p-4 mb-4">
        {/* Main Departure/Arrival Header */}
        <div className="flex items-center justify-between mb-3">
          <div className="text-left">
            <p className="text-xl font-black text-slate-900">
              {formatTime(trip.departure)}
            </p>
            <p className="text-xs text-slate-600 font-semibold">
              {trip.origin_city || trip.origin}
            </p>
          </div>

          <div className="flex flex-col items-center">
            <div className="flex items-center gap-1.5 px-3 py-1 bg-white rounded-full border border-slate-200 shadow-2xs text-xs text-slate-600 font-semibold mb-1">
              <Clock />
              <span>{formatDuration(duration)}</span>
            </div>
            {isDirect ? (
              // "Direta" = uma perna, sem baldeação. Não é "sem paradas":
              // ônibus direto faz paradas (restroom, troca de tripulação, etc.).
              <span className="text-[11px] text-emerald-600 font-bold tracking-tight">Rota direta</span>
            ) : (
              <span className="text-[11px] text-purple-600 font-bold tracking-tight">
                Via {trip.connection?.hub_city} ({trip.connection?.waiting_minutes?.toFixed(0)}m escala)
              </span>
            )}
          </div>

          <div className="text-right">
            <p className="text-xl font-black text-slate-900">
              {formatTime(trip.arrival)}
            </p>
            <p className="text-xs text-slate-600 font-semibold">
              {trip.destination_city || trip.destination}
            </p>
          </div>
        </div>

        {/* Visual Timeline Bar for Connections */}
        {!isDirect && trip.legs && trip.legs.length > 1 && (
          <div className="mt-3 pt-3 border-t border-slate-200/60">
            <div className="relative flex items-center justify-between px-2">
              {/* Connecting Line */}
              <div className="absolute left-6 right-6 top-1/2 -translate-y-1/2 h-1 bg-gradient-to-r from-emerald-400 via-purple-400 to-indigo-400 rounded-full z-0"></div>

              {/* Node 1: Origin */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-3.5 h-3.5 rounded-full bg-emerald-500 ring-4 ring-white shadow-xs"></div>
                <span className="text-[10px] text-slate-500 font-bold mt-1">1ª Perna</span>
              </div>

              {/* Node 2: Connection Hub */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-4 h-4 rounded-full bg-purple-600 ring-4 ring-white shadow-xs flex items-center justify-center">
                  <div className="w-1.5 h-1.5 bg-white rounded-full"></div>
                </div>
                <span className="text-[10px] text-purple-700 font-extrabold mt-1 bg-purple-100 px-1.5 py-0.5 rounded">
                  {trip.connection?.hub_city}
                </span>
              </div>

              {/* Node 3: Destination */}
              <div className="relative z-10 flex flex-col items-center">
                <div className="w-3.5 h-3.5 rounded-full bg-indigo-600 ring-4 ring-white shadow-xs"></div>
                <span className="text-[10px] text-slate-500 font-bold mt-1">Chegada</span>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Footer Actions */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        <button
          onClick={() => setOpen(true)}
          className="py-2.5 px-4 bg-slate-100 text-slate-700 rounded-xl font-semibold text-xs sm:text-sm hover:bg-slate-200 transition-all duration-200 active:scale-95 flex items-center justify-center gap-1.5"
        >
          <span>Ver Detalhes e Timeline</span>
        </button>

        {isDirect || !trip.legs || trip.legs.length <= 1 ? (
          <a
            href={bookingUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="flex-1 py-2.5 bg-gradient-to-r from-emerald-600 to-teal-600 text-white rounded-xl font-semibold text-xs sm:text-sm hover:from-emerald-700 hover:to-teal-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-md hover:shadow-lg active:scale-95"
          >
            <span>Comprar Passagem Direta</span>
            <ExternalLink />
          </a>
        ) : (
          <div className="flex-1 flex gap-2">
            {trip.legs.map((leg, i) => (
              <a
                key={i}
                href={bookingUrlFor(leg.source, leg.origin, leg.destination, leg.booking_url)}
                target="_blank"
                rel="noopener noreferrer"
                className="flex-1 py-2 px-2 bg-gradient-to-r from-indigo-600 to-purple-600 text-white rounded-xl font-bold text-xs hover:from-indigo-700 hover:to-purple-700 transition-all duration-200 flex items-center justify-center gap-1 shadow-sm hover:shadow-md text-center"
                title={`Comprar ${i + 1}º Trecho (${leg.origin} -> ${leg.destination})`}
              >
                <span>{i + 1}º Trecho (R$ {leg.price_brl?.toFixed(0)})</span>
                <ExternalLink />
              </a>
            ))}
          </div>
        )}
      </div>

      {/* Modal */}
      <Modal isOpen={open} onClose={() => setOpen(false)} title="Detalhes da Viagem">
        <div className="space-y-6">
          {/* Price Summary */}
          <div className="bg-gradient-to-br from-slate-50 to-emerald-50 rounded-xl p-4 border border-emerald-100">
            <div className="flex items-center justify-between mb-3">
              <span className="text-sm text-slate-600 font-medium">Preço Total</span>
              {savings > 0 && (
                <span className="flex items-center gap-1 px-3 py-1 bg-emerald-500 text-white rounded-full text-xs font-bold">
                  <Leaf />
                  Economize R$ {savings.toFixed(2)} ({savingsPercent.toFixed(0)}%)
                </span>
              )}
            </div>
            <div className="flex items-baseline gap-1">
              <span className="text-sm text-slate-500">R$</span>
              <span className="text-4xl font-black text-emerald-600">
                {price.toFixed(2).replace('.', ',')}
              </span>
              <span className="text-sm text-slate-400 ml-2">por pessoa</span>
            </div>
            {trip.direct_reference_price && trip.direct_reference_price > price && (
              <p className="text-xs text-slate-500 mt-2">
                Preço de referência: <span className="line-through">R$ {trip.direct_reference_price.toFixed(2).replace('.', ',')}</span>
              </p>
            )}
          </div>

          {/* Trip Info Grid */}
          <div className="grid grid-cols-2 gap-4">
            <div className="bg-slate-50 rounded-lg p-3">
              <p className="text-xs text-slate-500 mb-1">Data de Saída</p>
              <p className="font-semibold text-slate-900">{formatDate(trip.departure)}</p>
            </div>
            <div className="bg-slate-50 rounded-lg p-3">
              <p className="text-xs text-slate-500 mb-1">Duração</p>
              <p className="font-semibold text-slate-900">{formatDuration(duration)}</p>
            </div>
            <div className="bg-slate-50 rounded-lg p-3">
              <p className="text-xs text-slate-500 mb-1">Horário de Saída</p>
              <p className="font-semibold text-slate-900">{formatTime(trip.departure)}</p>
            </div>
            <div className="bg-slate-50 rounded-lg p-3">
              <p className="text-xs text-slate-500 mb-1">Horário de Chegada</p>
              <p className="font-semibold text-slate-900">{formatTime(trip.arrival)}</p>
            </div>
          </div>

          {/* Legs Details */}
          {trip.legs && trip.legs.length > 0 && (
            <div>
              <h3 className="font-bold text-slate-800 text-sm mb-3 flex items-center justify-between">
                <span className="flex items-center gap-2">
                  <Bus />
                  Passo a Passo da Viagem ({trip.legs.length} Trechos)
                </span>
                {trip.legs.length > 1 && (
                  <span className="text-xs text-purple-600 bg-purple-50 px-2 py-0.5 rounded-full border border-purple-200">
                    Rota com Escala em {trip.connection?.hub_city}
                  </span>
                )}
              </h3>

              <div className="space-y-4">
                {trip.legs.map((leg, i) => (
                  <div key={i} className="relative bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
                    <div className="flex items-center justify-between mb-3">
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 bg-indigo-600 text-white text-xs font-bold rounded-md">
                          Passo {i + 1}
                        </span>
                        <span className="font-bold text-slate-900 text-sm">
                          {leg.origin} → {leg.destination}
                        </span>
                      </div>
                      <span className="text-emerald-600 font-extrabold text-base">
                        R$ {leg.price_brl?.toFixed(2)}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center justify-between text-xs text-slate-600 bg-slate-50 p-3 rounded-lg gap-2 mb-3">
                      <div className="flex items-center gap-2">
                        <Clock />
                        <span className="font-semibold text-slate-900">{formatTime(leg.departure)}</span>
                        <span>até</span>
                        <span className="font-semibold text-slate-900">{formatTime(leg.arrival)}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 bg-white rounded border border-slate-200 font-medium">
                          {leg.bus_company}
                        </span>
                        <span className="px-2 py-0.5 bg-white rounded border border-slate-200 text-slate-500">
                          {leg.bus_type}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-xs text-slate-500 font-medium">
                        Vendido por: <strong className="text-slate-700 capitalize">{leg.source || 'Empresa'}</strong>
                      </span>
                      <a
                        href={bookingUrlFor(leg.source, leg.origin, leg.destination, leg.booking_url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 px-4 py-2 bg-gradient-to-r from-emerald-600 to-teal-600 text-white hover:from-emerald-700 hover:to-teal-700 rounded-lg text-xs font-bold transition-all duration-200 shadow-sm hover:shadow active:scale-95"
                      >
                        <span>Comprar {i + 1}º Trecho</span>
                        <ExternalLink />
                      </a>
                    </div>

                    {/* Layover Alert between legs */}
                    {i < trip.legs.length - 1 && trip.connection && (
                      <div className="mt-4 pt-3 border-t border-slate-200">
                        <div className="p-3 bg-purple-50 rounded-xl border border-purple-200 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-xs text-purple-900">
                            <span className="text-base">🕒</span>
                            <div>
                              <p className="font-bold">
                                Escala no Terminal de {trip.connection.hub_city}
                              </p>
                              <p className="text-purple-700">
                                Tempo de espera: <strong>{trip.connection.waiting_minutes?.toFixed(0)} minutos</strong>
                              </p>
                            </div>
                          </div>
                          {(trip.connection.waiting_minutes ?? 0) < 45 ? (
                            <span className="text-[11px] font-bold text-amber-700 bg-amber-100 px-2.5 py-1 rounded-full">
                              ⚠️ Conexão Curta
                            </span>
                          ) : (
                            <span className="text-[11px] font-bold text-emerald-700 bg-emerald-100 px-2.5 py-1 rounded-full">
                              ✅ Tempo Seguro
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
            <div className="bg-amber-50 border border-amber-200 rounded-lg p-3">
              <p className="text-xs text-amber-700 font-medium mb-1">Paradas intermediárias</p>
              <p className="text-xs text-amber-600">{trip.stops.join(', ')}</p>
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-col sm:flex-row gap-3 pt-2">
            {!isDirect && trip.legs && trip.legs.length > 1 ? (
              <button
                onClick={() => {
                  trip.legs.forEach((leg) => {
                    const url = bookingUrlFor(leg.source, leg.origin, leg.destination, leg.booking_url);
                    if (url) window.open(url, '_blank');
                  });
                }}
                className="flex-1 py-3 bg-gradient-to-r from-indigo-600 to-purple-600 text-white rounded-xl font-bold text-sm hover:from-indigo-700 hover:to-purple-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-lg hover:shadow-xl active:scale-95"
              >
                <span>Comprar Todos os Trechos (Abrir {trip.legs.length} Abas)</span>
                <ExternalLink />
              </button>
            ) : (
              <a
                href={bookingUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="flex-1 py-3 bg-gradient-to-r from-emerald-600 to-teal-600 text-white rounded-xl font-bold text-sm hover:from-emerald-700 hover:to-teal-700 transition-all duration-200 flex items-center justify-center gap-2 shadow-lg hover:shadow-xl active:scale-95"
              >
                <span>Ir para Compra</span>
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
              className="px-6 py-3 bg-slate-100 text-slate-700 rounded-xl font-medium text-sm hover:bg-slate-200 transition-colors focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2"
            >
              Fechar (ESC)
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
