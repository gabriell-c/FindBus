import { useEffect, useId, useRef, useState } from 'react';
import type { FC } from 'react';
import { useI18n } from '../i18n';

/* T20 — min-preço por dia (GET /api/prices/calendar; fan-out cache-first
   no backend). A barra vive DENTRO da grade de atalhos: atalhos
   continuam sem preço (hoje/amanhã), a barra traz a janela de 14 dias com
   o menor preço real de cada dia.
   Endpoint ausente/falho (build antigo do backend) → barra se OCULTA,
   sem erro na UI (fallback silencioso, MESMO padrão do SourcesPanel). */
export interface PriceDay {
  date: string;
  min_price_brl: number | null;
  n_routes: number;
  from_cache: boolean;
}

/** Teto da janela da barra (o backend aceita 1..14 — usamos o máximo). */
export const PRICE_CAL_DAYS = 14;

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * Extrai a janela de min-preços do payload de /api/prices/calendar.
 * Defensivo: array ausente/vazio/linhas sem `date` → null (o endpoint
 * mudou ou não existe → a barra se oculta silenciosamente).
 */
export function parsePriceCalendar(data: unknown): PriceDay[] | null {
  if (!isRecord(data)) return null;
  const list = data.calendar;
  if (!Array.isArray(list) || list.length === 0) return null;
  const rows: PriceDay[] = [];
  for (const item of list) {
    if (!isRecord(item) || typeof item.date !== 'string') continue;
    const price =
      typeof item.min_price_brl === 'number' && Number.isFinite(item.min_price_brl)
        ? item.min_price_brl
        : null;
    rows.push({
      date: item.date,
      min_price_brl: price,
      n_routes: typeof item.n_routes === 'number' && Number.isFinite(item.n_routes) ? item.n_routes : 0,
      from_cache: item.from_cache === true,
    });
  }
  return rows.length > 0 ? rows : null;
}

/** 'YYYY-MM-DD' → 'dd/mm' (rotulo curto da célula; dados não traduzidos). */
export function formatPriceDayLabel(iso: string): string {
  const [y, m, d] = iso.split('-');
  return `${d}/${m}`;
}

interface DateGridProps {
  onDateSelect: (date: string) => void;
  selectedDate: string;
  label?: string;
  disabled?: boolean;
  /** Menor data aceita pelo calendário livre (ex.: a volta não pode ser antes da ida). */
  minDate?: string;
  /**
   * T20 — quando presente com as duas cidades, a grade busca a barra de
   * min-preço por dia (14 dias) e a renderiza dentro do diálogo; clicar
   * num dia seleciona a data. Ausente/nulo → grade como antes (zero fetch).
   */
  priceRange?: { origin: string; destination: string } | null;
}

const formatDate = (date: Date) => {
  const day = date.getDate().toString().padStart(2, '0');
  const month = (date.getMonth() + 1).toString().padStart(2, '0');
  const year = date.getFullYear();
  return `${day}/${month}/${year}`;
};

const formatDateISO = (d: Date) => {
  const year = d.getFullYear();
  const month = (d.getMonth() + 1).toString().padStart(2, '0');
  const day = d.getDate().toString().padStart(2, '0');
  return `${year}-${month}-${day}`;
};

export const DateGrid: React.FC<DateGridProps> = ({ onDateSelect, selectedDate, label, disabled, minDate, priceRange }) => {
  const { t } = useI18n();
  const [showGrid, setShowGrid] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const gridId = useId();
  /* Primitivos estáveis para os deps do effect (o objeto priceRange nasce
     novo a cada render do pai; os valores são que regem a refetch). */
  const priceOrigin = priceRange?.origin ?? '';
  const priceDestination = priceRange?.destination ?? '';
  const pricesEnabled = Boolean(priceOrigin && priceDestination);
  const pricesKey = pricesEnabled ? `${priceOrigin}\u241F${priceDestination}` : null;

  /* T20 — estado da barra de min-preço: `priceDays` null = nada carregado
     (ou endpoint ausente/falhou → barra oculta); `pricesLoadedKey` evita
     re-buscar as MESMAS cidades a cada abertura da grade (o backend já é
     cache-first; a refetch só acontece quando as cidades mudam). */
  const [priceDays, setPriceDays] = useState<PriceDay[] | null>(null);
  const [pricesLoading, setPricesLoading] = useState(false);
  const [pricesLoadedKey, setPricesLoadedKey] = useState<string | null>(null);

  useEffect(() => {
    if (!showGrid || !pricesKey) return;
    if (pricesLoadedKey === pricesKey && priceDays) return;
    let disposed = false;
    /* Início do fetch é sinalização de estado client-only (padrão documentado
       da casa, Q14/FE-2: assinatura pós-mount não é cascata — os setStates
       das callbacks assíncronas do fetch não são flagados pela regra). */
    /* eslint-disable react-hooks/set-state-in-effect */
    setPricesLoading(true);
    /* eslint-enable react-hooks/set-state-in-effect */
    const params = new URLSearchParams({
      origin: priceOrigin,
      destination: priceDestination,
      days: String(PRICE_CAL_DAYS),
    });
    // P3: o backend teta o fan-out da grade em 45s (CALENDAR_FANOUT_DEADLINE_S),
    // então 60s de abort aqui é só guarda contra caso patológico (rede/SW) —
    // a barra some e o estado volta ao padrão (a grade segue íntegra).
    const ctrl = new AbortController();
    const abortTimer = setTimeout(() => ctrl.abort(), 60_000);
    // Promise.resolve() robusta ao fetch real e a mocks de teste (Response direto).
    Promise.resolve(fetch(`/api/prices/calendar?${params.toString()}`, { signal: ctrl.signal }))
      .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
      .then((data: unknown) => {
        if (disposed) return;
        const rows = parsePriceCalendar(data);
        setPriceDays(rows);
        if (rows) setPricesLoadedKey(pricesKey);
      })
      .catch(() => {
        // 404/rede fora/abort (P3)/shape antigo → barra oculta (fallback silencioso).
        if (!disposed) setPriceDays(null);
      })
      .finally(() => {
        clearTimeout(abortTimer);
        if (!disposed) setPricesLoading(false);
      });
    return () => {
      disposed = true;
      clearTimeout(abortTimer);
      ctrl.abort();
    };
  }, [showGrid, pricesKey, pricesLoadedKey, priceDays, priceOrigin, priceDestination]);

  /* Barra decorativa (aria-hidden): largura relativa da janela — o dia
     mais barato fica quase vazio, o mais cheio chega a 100%. A cor usa
     token de tema (legível nos dois temas; o TEXTO carrega a a11y). */
  const pricedDays = (priceDays ?? []).filter((d) => d.min_price_brl != null);
  const minPrice = pricedDays.length ? Math.min(...pricedDays.map((d) => d.min_price_brl as number)) : 0;
  const maxPrice = pricedDays.length ? Math.max(...pricedDays.map((d) => d.min_price_brl as number)) : 0;
  const priceSpan = maxPrice - minPrice;
  const barWidth = (p: number) => (priceSpan === 0 ? 100 : 8 + ((p - minPrice) / priceSpan) * 92);
  const formatPrice = (p: number) => `R$ ${p.toFixed(2).replace('.', ',')}`;

  /* 'Hoje' recalcula a cada abertura (a grade fecha no SSR, então não há
     mismatch de hidratação; o atalho nunca fica congelado na data da build). */
  const today = new Date();

  // Q17 — atalhos mantidos + calendário livre (abaixo). Rótulos via i18n.
  const datesToShow = [
    { label: t('date.today'), date: new Date(today), isToday: true },
    { label: t('date.tomorrow'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1), isToday: false },
    { label: t('date.plus7'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7), isToday: false },
    { label: t('date.plus30'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 30), isToday: false },
  ];

  const closeGrid = () => setShowGrid(false);

  /* FE-7/Q21 — ESC fecha a grade e devolve o foco ao gatilho. Capture em
     window para não vazar para o handler global da página. */
  useEffect(() => {
    if (!showGrid) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setShowGrid(false);
        triggerRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [showGrid]);

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        onClick={() => { if (!disabled) setShowGrid(!showGrid); }}
        disabled={disabled}
        /* Q21 — trigger anunciava o painel sem ARIA; agora expand/haspopup/controls. */
        aria-expanded={showGrid}
        aria-haspopup="true"
        aria-controls={showGrid ? gridId : undefined}
        className={`w-full border px-4 py-3 rounded-xl text-left font-medium transition-colors flex items-center justify-between focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)] ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`}
        style={{
          /* Q16b — tokens de tema (antes bg-white/text-slate-700 fixos). */
          background: 'var(--surface)',
          borderColor: 'var(--line)',
          color: 'var(--ink)',
        }}
      >
        <span className="flex items-center gap-2">
          <svg aria-hidden className="shrink-0" style={{ color: 'var(--muted)' }} xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
            <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
            <line x1="16" y1="2" x2="16" y2="6" />
            <line x1="8" y1="2" x2="8" y2="6" />
            <line x1="3" y1="10" x2="21" y2="10" />
          </svg>
          {label && <span className="text-sm" style={{ color: 'var(--muted)' }}>{label}: </span>}
          {selectedDate
            ? formatDate(new Date(`${selectedDate}T00:00:00`))
            : t('date.select')}
        </span>
        <svg
          aria-hidden
          className={`w-5 h-5 transition-transform ${showGrid ? 'rotate-180' : ''}`}
          fill="none"
          style={{ color: 'var(--muted)' }}
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {showGrid && (
        <div
          id={gridId}
          role="dialog"
          aria-label={label ? t('date.selectWith', { label }) : t('date.select')}
          className="absolute top-full left-0 right-0 mt-2 border rounded-xl overflow-hidden z-50 animate-[fadeIn_.18s_ease-out]"
          style={{
            background: 'var(--surface)',
            borderColor: 'var(--line)',
            boxShadow: 'var(--shadow-hover)',
          }}
        >
          <div className="grid grid-cols-2 gap-2 p-3">
            {datesToShow.map(({ label: shortcut, date, isToday }) => {
              const dateISO = formatDateISO(date);
              const isSelected = selectedDate === dateISO;
              return (
                <button
                  key={shortcut}
                  onClick={() => {
                    onDateSelect(dateISO);
                    closeGrid();
                  }}
                  aria-pressed={isSelected}
                  className={`px-4 py-3 rounded-lg text-sm font-medium transition-all ${isToday ? 'ring-1 ring-[var(--gold-border)]' : ''}`}
                  style={isSelected
                    ? { background: 'var(--btn-bg)', color: 'var(--btn-text)' }
                    : { background: 'var(--surface-2)', color: 'var(--ink)' }}
                >
                  {shortcut}
                </button>
              );
            })}
          </div>

          {/* T20 — min-preço por dia (GET /api/prices/calendar). A barra só
              aparece com dados carregados ou em loading; endpoint ausente
              (build antigo) ou falha → se oculta na totalidade, silencioso
              (mesmo padrão do SourcesPanel). Célula clicável seleciona a
              data do dia (mesmo efeito dos atalhos acima). */}
          {pricesEnabled && (pricesLoading || (priceDays !== null && pricesLoadedKey === pricesKey)) && (
            <div className="px-3 pb-3" style={{ borderTop: '1px solid var(--line)' }}>
              <div className="flex items-center justify-between gap-2 mt-2 mb-1.5">
                <span className="text-xs font-medium" style={{ color: 'var(--muted)' }}>
                  {t('date.pricesTitle')}
                </span>
                {pricesLoading && (
                  <span className="flex items-center gap-1.5 text-xs" style={{ color: 'var(--muted)' }} aria-busy="true">
                    <span
                      aria-hidden
                      className="inline-block w-3 h-3 rounded-full border-2 animate-spin"
                      style={{ borderColor: 'var(--line)', borderTopColor: 'var(--gold)' }}
                    />
                    {t('date.pricesLoading')}
                  </span>
                )}
              </div>
              {!pricesLoading && priceDays ? (
                <div
                  role="group"
                  aria-label={t('date.pricesAria')}
                  className="flex gap-1.5 overflow-x-auto pb-1"
                >
                  {priceDays.map((d) => {
                    const selected = selectedDate === d.date;
                    return (
                      <button
                        key={d.date}
                        type="button"
                        aria-pressed={selected}
                        onClick={() => {
                          onDateSelect(d.date);
                          closeGrid();
                          triggerRef.current?.focus();
                        }}
                        className="shrink-0 w-[64px] rounded-lg px-1.5 py-1.5 text-center transition-all focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)]"
                        style={selected
                          ? { background: 'var(--btn-bg)', border: '1px solid var(--btn-bg)' }
                          : { background: 'var(--surface-2)', border: '1px solid var(--line)' }}
                      >
                        <span className="block text-[11px] font-semibold" style={{ color: selected ? 'var(--btn-text)' : 'var(--ink-3)' }}>
                          {formatPriceDayLabel(d.date)}
                        </span>
                        <span className="block text-[11px] font-bold tabular-nums" style={{ color: selected ? 'var(--btn-text)' : 'var(--ink)' }}>
                          {d.min_price_brl != null ? formatPrice(d.min_price_brl) : '—'}
                        </span>
                        <div aria-hidden className="mt-1 h-1 rounded-full overflow-hidden" style={{ background: 'var(--line)' }}>
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: d.min_price_brl != null ? `${barWidth(d.min_price_brl)}%` : '0%',
                              background: 'var(--gold)',
                            }}
                          />
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="flex gap-1.5 pb-1" aria-hidden>
                  {[0, 1, 2, 3, 4, 5].map((i) => (
                    <div
                      key={i}
                      className="shrink-0 w-[64px] h-11 rounded-lg"
                      style={{ background: 'var(--surface-2)', opacity: 0.45 + i * 0.07 }}
                    />
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Q17 — calendário livre para datas fora dos atalhos. */}
          <div className="px-3 pb-3" style={{ borderTop: '1px solid var(--line)' }}>
            <label className="block text-xs mb-1.5 mt-2" style={{ color: 'var(--muted)' }} htmlFor={`${gridId}-calendario`}>
              {t('date.other')}
            </label>
            <input
              id={`${gridId}-calendario`}
              type="date"
              min={minDate}
              value={selectedDate}
              onChange={(e) => {
                const v = e.target.value;
                if (!v) return;
                onDateSelect(v);
                closeGrid();
              }}
              className="w-full rounded-lg border px-3 py-2 text-[15px] focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)]"
              style={{ background: 'var(--surface-2)', borderColor: 'var(--line)', color: 'var(--ink)' }}
            />
          </div>

          <div className="border-t p-2" style={{ borderColor: 'var(--line)' }}>
            <button
              onClick={() => {
                closeGrid();
                triggerRef.current?.focus();
              }}
              className="w-full px-4 py-2 text-sm rounded-lg transition-colors hover:bg-[var(--surface-2)]"
              style={{ color: 'var(--muted)' }}
            >
              {t('date.close')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
