import { memo, useEffect, useState } from 'react';
import { useI18n } from '../i18n';
import { formatPriceDayLabel } from './DateGrid';

/* D1–D5 — dashboard de preço da perna IDA (O→D) a partir do histórico
   LOCAL (GET /api/prices/history, T7 — leitura do SQLite do cache, 1 linha
   por scrape bem-sucedido).
   * SVG puro (zero dependência de chart; DOM + tokens de tema var(--*),
     MESMA filosofia da barra T20 da DateGrid: "a cor usa token; o TEXTO
     carrega a a11y");
   * dados BRL/pt-BR NUNCA traduzidos (regra da casa P5 — só as frases);
   * fallback silencioso (padrão T20/SourcesPanel): janela vazia / 404
     (build antigo do backend ou rewrite ausente) / shape desconhecido →
     o componente devolve null — o fluxo de busca NUNCA quebra;
   * postura honesta: o dado é local/efêmero (findbus wipe / GC 365d) — em
     hospedagem sem coletas a janela nasce vazia e o painel se oculta
     (chave 'pricehist.posture' documenta na UI). */

export interface PriceHistoryEntry {
  source: string;
  /** DATA de PARTIDA da coleta (calendário BRT) — o eixo do gráfico. */
  travel_date: string;
  /** Hora da COLETA (ms UTC). Semântica: gráfico/melhor-dia agrupam por
      travel_date; a TENDÊNCIA usa ts ("7d" = 7 dias de coleta, não de
      viagem). Trocar um pelo outro gera a "viagem mais barata" errada. */
  ts: number;
  /** Menor preço do LOTE daquele scrape (BRL/pessoa). */
  min_price_brl: number;
  avg_price_brl: number | null;
  n_segments: number | null;
}

/** Janela de coleta buscada (o backend aceita 1..365 — usamos 30). */
export const PRICE_HIST_DAYS = 30;

/** Tolerância da tendência: |Δ| < TREND_EPS → "estável". */
export const TREND_EPS = 0.05;

/** O endpoint é SO leitura do SQLite (sem pacer): o abort de 30s é guarda
    de caso patológico (rede/SW), nunca parte do design do backend. */
const FETCH_GUARD_MS = 30_000;

const DAY_MS = 86_400_000;

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * Extrai as entradas do /api/prices/history (defensivo, padrão
 * parsePriceCalendar da T20): exige `entries` array; cada linha precisa de
 * `min_price_brl` number finito E `ts` ISO parseável E `travel_date` string
 * (linhas quebradas são descartadas). Tudo descartado (ou payload não
 * reconhecido) → null → painel oculto.
 */
export function parsePriceHistoryPayload(data: unknown): PriceHistoryEntry[] | null {
  if (!isRecord(data) || !Array.isArray(data.entries)) return null;
  const rows: PriceHistoryEntry[] = [];
  for (const item of data.entries as unknown[]) {
    if (!isRecord(item)) continue;
    const min = item.min_price_brl;
    if (typeof min !== 'number' || !Number.isFinite(min)) continue;
    const tsRaw = item.ts;
    const ts = typeof tsRaw === 'string' ? Date.parse(tsRaw) : NaN;
    if (!Number.isFinite(ts)) continue;
    const travelDate = item.travel_date;
    if (typeof travelDate !== 'string') continue;
    rows.push({
      source: typeof item.source === 'string' ? item.source : '',
      travel_date: travelDate,
      ts,
      min_price_brl: min,
      avg_price_brl:
        typeof item.avg_price_brl === 'number' && Number.isFinite(item.avg_price_brl)
          ? item.avg_price_brl
          : null,
      n_segments:
        typeof item.n_segments === 'number' && Number.isFinite(item.n_segments)
          ? item.n_segments
          : null,
    });
  }
  return rows.length > 0 ? rows : null;
}

export interface PerDayPoint {
  /** 'YYYY-MM-DD' (travel_date da coleta). */
  date: string;
  /** Menor preço do dia (entre todas as fontes que coletaram). */
  min: number;
  /** Nº de coletas (linhas) do dia. */
  count: number;
}

/**
 * Menor preço POR DIA: a mesma (rota, travel_date) pode ter VÁRIAS linhas
 * (uma por fonte) — agrupa por travel_date e tira o min. Ordenado cronológico
 * (ISO string → ordem léxica = temporal).
 */
export function perDayMin(entries: PriceHistoryEntry[]): PerDayPoint[] {
  const byDate = new Map<string, { min: number; count: number }>();
  for (const e of entries) {
    const cur = byDate.get(e.travel_date);
    if (cur === undefined) {
      byDate.set(e.travel_date, { min: e.min_price_brl, count: 1 });
    } else {
      cur.min = Math.min(cur.min, e.min_price_brl);
      cur.count += 1;
    }
  }
  return [...byDate.entries()]
    .map(([date, v]) => ({ date, min: v.min, count: v.count }))
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

/**
 * "Viagem mais barata registrada": o travel_date do min GLOBAL da janela.
 * É a DATA DE PARTIDA da coleta mais barata — NÃO uma recomendação de
 * "quando comprar" (o dado é histórico local, não cotação). Empate → a
 * data mais ANTECIDA (determinístico).
 */
export function bestDay(entries: PriceHistoryEntry[]): { date: string; price: number } | null {
  let best: { date: string; price: number } | null = null;
  for (const e of entries) {
    if (
      best === null ||
      e.min_price_brl < best.price ||
      (e.min_price_brl === best.price && e.travel_date < best.date)
    ) {
      best = { date: e.travel_date, price: e.min_price_brl };
    }
  }
  return best;
}

/** Mediana (vetor par/ímpar). Vazio → null. */
export function medianOf(vals: number[]): number | null {
  if (vals.length === 0) return null;
  const s = [...vals].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 === 0 ? (s[mid - 1] + s[mid]) / 2 : s[mid];
}

export type Trend = 'up' | 'down' | 'flat';

/**
 * Tendência de COLETA: min dos últimos 7 dias (metade A) vs os 7 dias
 * anteriores (metade B) — "7d" = 7 dias de COLETA (ts), não de viagem
 * (travel_date). Ambas as metades precisam ter ≥1 linha; senão null → o
 * chip fica OCULTO (sem "dados insuficientes" poluindo a UI).
 * pct = (A-B)/B (B>0); |pct| < TREND_EPS → 'flat', senão o sinal.
 */
export function trendOf(entries: PriceHistoryEntry[], now: number = Date.now()): Trend | null {
  let a: number | null = null;
  let b: number | null = null;
  for (const e of entries) {
    if (e.ts >= now - 7 * DAY_MS && e.ts < now) {
      a = a === null ? e.min_price_brl : Math.min(a, e.min_price_brl);
    } else if (e.ts >= now - 14 * DAY_MS && e.ts < now - 7 * DAY_MS) {
      b = b === null ? e.min_price_brl : Math.min(b, e.min_price_brl);
    }
  }
  if (a === null || b === null) return null;
  if (b <= 0) return a < b ? 'down' : a > b ? 'up' : 'flat';
  const pct = (a - b) / b;
  if (Math.abs(pct) < TREND_EPS) return 'flat';
  return pct < 0 ? 'down' : 'up';
}

/** BRL pt-BR (regra da casa: R$ + vírgula decimal, nunca traduzido). */
const fmtBRL = (p: number): string => `R$ ${p.toFixed(2).replace('.', ',')}`;

interface PriceHistoryProps {
  /** Cidades da perna IDA (o dashboard da perna VOLTA fica fora de escopo,
      igual à T20 que pôs a barra só na grade de ida). Vazias → zero fetch. */
  origin: string;
  destination: string;
}

/* ── Geometria do gráfico (SVG puro, sem lib). 1 coluna por travel_date:
     hit-area generosa + barra fina (4px de raio nas pontas) + rótulos.
     Acima de ~14 barras o container rola horizontalmente. */
const GUTTER_L = 64; // eixo Y em BRL ("R$ X,XX")
const COL_W = 48;
const BAR_W = 24;
const PLOT_TOP = 28;
const PLOT_H = 140;
const PLOT_BOTTOM = 22; // rótulo de data sob a baseline

export const PriceHistory = memo(function PriceHistoryView({ origin, destination }: PriceHistoryProps) {
  const { t } = useI18n();
  /* Chave estável de refetch (padrão DateGrid T20): só refetcha quando as
     CIDADES mudam; as MESMAS cidades não refetcham a cada render. */
  const key = origin && destination ? `${origin}\u241F${destination}` : null;

  const [entries, setEntries] = useState<PriceHistoryEntry[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    if (key === null) return;
    /* Mesma cidade já carregada (ou com falha conhecida) → nada a fazer. */
    if (loadedKey === key && entries !== null) return;
    let disposed = false;
    /* Sinal de loading é client-only (padrão documentado da casa, Q14/FE-2). */
    /* eslint-disable react-hooks/set-state-in-effect */
    setLoading(true);
    /* eslint-enable react-hooks/set-state-in-effect */
    const params = new URLSearchParams({
      origin,
      destination,
      days: String(PRICE_HIST_DAYS),
    });
    const ctrl = new AbortController();
    const abortTimer = setTimeout(() => ctrl.abort(), FETCH_GUARD_MS);
    /* Promise.resolve() robusta ao fetch real e a mocks de teste
       (Response direto) — mesmo padrão do SourcesPanel/DateGrid. */
    Promise.resolve(fetch(`/api/prices/history?${params.toString()}`, { signal: ctrl.signal }))
      .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
      .then((data: unknown) => {
        if (disposed) return;
        const rows = parsePriceHistoryPayload(data);
        setEntries(rows);
        if (rows !== null) setLoadedKey(key);
      })
      .catch(() => {
        /* 404 (build antigo / rewrite ausente), rede fora, abort do guard
           ou shape desconhecido → painel oculto (fallback silencioso T20). */
        if (!disposed) setEntries(null);
      })
      .finally(() => {
        clearTimeout(abortTimer);
        if (!disposed) setLoading(false);
      });
    return () => {
      disposed = true;
      clearTimeout(abortTimer);
      ctrl.abort();
    };
  }, [key, loadedKey, entries, origin, destination]);

  if (key === null) return null;

  /* Loading (exato padrão DateGrid T20: região aria-busy + spinner). */
  if (loading) {
    return (
      <section
        aria-label={t('pricehist.title', { days: PRICE_HIST_DAYS })}
        className="mt-5 rounded-2xl p-5 animate-[fadeUp_.5s_ease-out]"
        style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
      >
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <h3 className="text-[16px] tracking-[0.14em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
            {t('pricehist.title', { days: PRICE_HIST_DAYS })}
          </h3>
          <span className="flex items-center gap-1.5 text-xs" style={{ color: 'var(--muted)' }} aria-busy="true">
            <span
              aria-hidden
              className="inline-block w-3 h-3 rounded-full border-2 animate-spin"
              style={{ borderColor: 'var(--line)', borderTopColor: 'var(--gold)' }}
            />
            {t('pricehist.loading')}
          </span>
        </div>
      </section>
    );
  }

  /* Sem dados (janela vazia / 404 / shape quebrado / backend antigo) →
     oculto na totalidade (fallback silencioso T20). */
  if (entries === null || loadedKey !== key) return null;

  /* ── Estatísticas puras (derivadas; as funções são exportadas p/ teste) ── */
  const perDay = perDayMin(entries);
  const bd = bestDay(entries);
  if (bd === null) return null;
  const median = medianOf(perDay.map((p) => p.min));
  /* delta = (menor-mediana)/mediana: mediana 0 (improvável) ou ausente →
     o tile de delta fica OCULTO (o tile de menor na janela permanece). */
  const vsMedian =
    median !== null && median > 0 ? Math.round(((bd.price - median) / median) * 100) : null;
  const trend = trendOf(entries);
  const hovered = hover !== null ? perDay[hover] : undefined;

  /* Altura proporcional ao min/max da janela (mesma fórmula da barra da
     DateGrid T20 — o dia mais barato fica mais vazia, o cheio chega a
     100%); a barra do min global brilha em var(--gold). */
  const lo = Math.min(...perDay.map((p) => p.min));
  const hi = Math.max(...perDay.map((p) => p.min));
  const span = hi - lo;
  const barHeight = (v: number) => ((span === 0 ? 100 : 8 + ((v - lo) / span) * 92) / 100) * PLOT_H;
  const gridLevels = span === 0 ? [lo] : [lo, (lo + hi) / 2, hi];
  const width = GUTTER_L + perDay.length * COL_W + 16;
  const height = PLOT_TOP + PLOT_H + PLOT_BOTTOM;

  return (
    <section
      aria-label={t('pricehist.title', { days: PRICE_HIST_DAYS })}
      className="mt-5 rounded-2xl p-5 animate-[fadeUp_.5s_ease-out]"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h3 className="text-[16px] tracking-[0.14em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
          {t('pricehist.title', { days: PRICE_HIST_DAYS })}
        </h3>
        {/* Postura honesta: dado local das buscas do usuário, não cotação. */}
        <span className="text-xs" style={{ color: 'var(--muted)' }}>
          {t('pricehist.posture')}
        </span>
      </div>

      {/* Chips de resumo — o TEXTO visível carrega os valores (a11y). */}
      <div className="mt-3 flex flex-wrap gap-2 text-[14px]">
        <span
          className="px-3 py-1.5 rounded-full font-semibold tabular-nums transition-colors"
          style={{ background: 'var(--gold-bg)', border: '1px solid var(--gold-border)', color: 'var(--ink)' }}
        >
          {t('pricehist.minWindow', { price: bd.price.toFixed(2).replace('.', ','), day: formatPriceDayLabel(bd.date) })}
        </span>
        {vsMedian !== null && (
          <span
            className="px-3 py-1.5 rounded-full tabular-nums transition-colors"
            style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
          >
            {t('pricehist.vsMedian', { delta: vsMedian })}
          </span>
        )}
        {trend !== null && (
          <span
            className="px-3 py-1.5 rounded-full transition-colors"
            style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
          >
            <span aria-hidden>{trend === 'up' ? '↑' : trend === 'down' ? '↓' : '→'}</span>{' '}
            {t(trend === 'up' ? 'pricehist.trend.up' : trend === 'down' ? 'pricehist.trend.down' : 'pricehist.trend.flat')}
          </span>
        )}
        <span
          className="px-3 py-1.5 rounded-full tabular-nums transition-colors"
          style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
        >
          {t('pricehist.bestDay', { day: formatPriceDayLabel(bd.date) })}
        </span>
      </div>

      {/* Tooltip por barra (readout acima do gráfico; valor primeiro):
          altura reservada para não pular o layout quando aparece/some. */}
      <div className="mt-3 h-5 text-[14px] font-medium tabular-nums" style={{ color: 'var(--ink)' }}>
        {hovered !== undefined && `${fmtBRL(hovered.min)} · ${formatPriceDayLabel(hovered.date)}`}
      </div>

      {/* Container role="img" (a série é descrita no aria-label); o SVG é
          decorativo (aria-hidden) — os valores seguem nos chips/texto. */}
      <div
        role="img"
        aria-label={t('pricehist.aria', {
          days: PRICE_HIST_DAYS,
          min: bd.price.toFixed(2).replace('.', ','),
          day: formatPriceDayLabel(bd.date),
        })}
        className="overflow-x-auto"
      >
        <svg aria-hidden width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
          {/* Eixo Y em BRL (recessivo) — 1 escala só, sem duplo eixo. */}
          {gridLevels.map((v, i) => {
            const frac = span === 0 ? 1 : (v - lo) / span;
            const y = PLOT_TOP + PLOT_H - frac * PLOT_H;
            return (
              <g key={i}>
                <line
                  x1={GUTTER_L}
                  x2={width - 16}
                  y1={y}
                  y2={y}
                  stroke="var(--line)"
                  strokeWidth={1}
                  strokeDasharray={v === lo ? undefined : '3 4'}
                />
                <text x={GUTTER_L - 8} y={y + 3} textAnchor="end" fontSize={10} fill="var(--muted)">
                  {fmtBRL(v)}
                </text>
              </g>
            );
          })}

          {/* 1 barra por travel_date (ordenado); o min global em var(--gold),
              as demais recessivas em var(--line-2) — visível nos 2 temas. */}
          {perDay.map((p, i) => {
            const h = barHeight(p.min);
            const x = GUTTER_L + i * COL_W + (COL_W - BAR_W) / 2;
            const y = PLOT_TOP + PLOT_H - h;
            const isMin = p.min === lo;
            const isHovered = hover === i;
            return (
              <g key={p.date}>
                <rect
                  x={x}
                  y={y}
                  width={BAR_W}
                  height={h}
                  rx={4}
                  fill={isMin ? 'var(--gold)' : 'var(--line-2)'}
                  stroke={isHovered ? 'var(--ink-3)' : 'none'}
                  strokeWidth={isHovered ? 1.5 : 0}
                  className="transition-colors"
                />
                {/* Rótulo direto do valor (seletivo — 1 por barra; o
                    tooltip é reforço, nunca gate). */}
                <text
                  x={x + BAR_W / 2}
                  y={y - 6}
                  textAnchor="middle"
                  fontSize={9}
                  fill="var(--ink-3)"
                  style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {p.min.toFixed(2).replace('.', ',')}
                </text>
                <text x={x + BAR_W / 2} y={PLOT_TOP + PLOT_H + 14} textAnchor="middle" fontSize={10} fill="var(--muted)">
                  {formatPriceDayLabel(p.date)}
                </text>
              </g>
            );
          })}

          {/* Hit-areas invisíveis por coluna (alvo > a marca; o hover pinta
              a barra e alimenta o readout). Sem movimento JS — transição de
              cor apenas (prefers-reduced-motion não tem o que gatear). */}
          {perDay.map((p, i) => (
            <rect
              key={`hit-${p.date}`}
              data-hit={i}
              x={GUTTER_L + i * COL_W}
              y={0}
              width={COL_W}
              height={height}
              fill="transparent"
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
            />
          ))}
        </svg>
      </div>
    </section>
  );
});
