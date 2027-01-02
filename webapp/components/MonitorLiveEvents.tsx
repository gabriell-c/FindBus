/**
 * M1 — painel (c) "EVENTOS AO VIVO" da página /monitor
 * (GET /api/events — M3, cauda do `data/stealth_state/rotation_events.jsonl`
 * via o leitor existente `RotationAudit.tail`; arquivo ausente → `[]`).
 *
 * Contrato do painel:
 *  - 1 linha por evento: tipo (`event`) + fonte + tempo relativo + RESUMO
 *    curto (exit, path bff/browser, duração, sinal de challenge e chaves
 *    faltantes no bff_drift) — campos opcionais ausentes seguem ausentes
 *    (pass-through verbatim do JSONL, postura honesta);
 *  - auto-refresh ~30s (padrão da casa; o endpoint é LEITURA DE ARQUIVO —
 *    nenhum tick dispara busca de operadora nem consome slot do pacer);
 *  - `200 + []` → linha vazia HONESTA ("nenhum evento de auditoria
 *    ainda"); 404/transporte/shape quebrado → `return null` (fallback
 *    silencioso T20 — a página /monitor nunca quebra);
 *  - a11y (T21): TEXTO carrega tudo (tipo, resumo, tempo relativo);
 *    cor é reforço, nunca o único canal; `aria-live="polite"` não cobre
 *    a lista (30s de cauda não podem anunciar linha a linha — o título
 *    do painel dá o contexto);
 *  - dados NUNCA traduzidos (P5): tipo de evento, fonte, exit, hash e
 *    chaves faltantes saem crús; só as frases são i18n.
 */
import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';
import { useRelativeTime } from '../lib/relative-time';

export const EVENTS_LIMIT = 50;
export const EVENTS_REFRESH_MS = 30_000;

/** Linha do JSONL (append-only; GC: main cap 5.000 → rola p/ .old;
    o `tail` lê só o main, documentado no endpoint). Campos opcionais
    variam por tipo de evento — ausentes seguem ausentes (verbatim). */
export interface MonitorEventRow {
  /** UTC-epoch float (s) — `round(time.time(), 3)` da grava. */
  ts: number;
  /** 'pair_selected' | 'direct_retry' | 'refresh' | 'success' | 'failure'
      | 'identity_retired' | 'bff_drift' (tipos novos seguem crús). */
  event: string;
  source?: string;
  exit?: string;
  path?: string;
  duration_s?: number;
  shape_hash?: string;
  missing_keys?: string[];
  /** Sinais do evento `failure` (challenge/zero_results/...) — mantido
      cru; o resumo só lê `challenge` (o sinal que importa na UI). */
  signals?: Record<string, unknown>;
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * Defensivo (padrão parseSourcesPayload/parseSearchesPayload): exige
 * array; cada linha precisa de `ts` number finito + `event` string.
 * Array VAZIO → `[]` (linha vazia honesta); não-vazio com TODAS as
 * linhas inválidas → `null` (shape quebrado → painel oculto).
 */
export function parseEventsPayload(data: unknown): MonitorEventRow[] | null {
  if (!Array.isArray(data)) return null;
  const rows: MonitorEventRow[] = [];
  for (const item of data) {
    if (!isRecord(item)) continue;
    const ts = item.ts;
    if (typeof ts !== 'number' || !Number.isFinite(ts)) continue;
    if (typeof item.event !== 'string') continue;
    rows.push({
      ts,
      event: item.event,
      source: typeof item.source === 'string' ? item.source : undefined,
      exit: typeof item.exit === 'string' ? item.exit : undefined,
      path: typeof item.path === 'string' ? item.path : undefined,
      duration_s:
        typeof item.duration_s === 'number' && Number.isFinite(item.duration_s)
          ? item.duration_s
          : undefined,
      shape_hash: typeof item.shape_hash === 'string' ? item.shape_hash : undefined,
      missing_keys:
        Array.isArray(item.missing_keys) && (item.missing_keys as unknown[]).every((k) => typeof k === 'string')
          ? (item.missing_keys as string[])
          : undefined,
      signals: isRecord(item.signals) ? (item.signals as Record<string, unknown>) : undefined,
    });
  }
  if (data.length > 0 && rows.length === 0) return null;
  return rows;
}

/** Resumo curto da linha (o que aparece depois do timestamp): só campos
    presentes — "direct · bff · 8.3s", "challenge", "faltando: data". */
export function eventSummary(
  row: MonitorEventRow,
  i18n: { missing: (keys: string) => string; drift: (hash: string) => string }
): string[] {
  const parts: string[] = [];
  if (row.exit) parts.push(row.exit);
  if (row.path) parts.push(row.path);
  if (row.duration_s != null) parts.push(`${row.duration_s}s`);
  if (row.signals?.challenge === true) parts.push('challenge');
  if (row.missing_keys && row.missing_keys.length > 0) parts.push(i18n.missing(row.missing_keys.join(', ')));
  if (row.shape_hash) parts.push(i18n.drift(row.shape_hash.slice(0, 8)));
  return parts;
}

export function MonitorLiveEvents() {
  const { t } = useI18n();
  const { label } = useRelativeTime();
  /* `null` = painel oculto (404/transporte/shape quebrado); `[]` = vazio
     honesto (arquivo de rotação ainda não existe / foi limpo). */
  const [rows, setRows] = useState<MonitorEventRow[] | null>(null);

  useEffect(() => {
    let disposed = false;
    let ctrl: AbortController | null = null;
    const load = () => {
      ctrl?.abort();
      ctrl = new AbortController();
      Promise.resolve(fetch(`/api/events?limit=${EVENTS_LIMIT}`, { signal: ctrl.signal }))
        .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
        .then((data: unknown) => {
          if (disposed) return;
          setRows(parseEventsPayload(data));
        })
        .catch(() => {
          /* 404 (backend antigo sem M3 / rewrite ausente) ou rede fora →
             painel oculto (fallback silencioso T20). */
          if (!disposed) setRows(null);
        });
    };
    load();
    const id = window.setInterval(load, EVENTS_REFRESH_MS);
    return () => {
      disposed = true;
      window.clearInterval(id);
      ctrl?.abort();
    };
  }, []);

  if (rows === null) return null;

  return (
    <section
      aria-label={t('monitor.events.aria')}
      className="rounded-2xl p-5 md:p-6"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      <div className="flex items-center gap-2.5 mb-4">
        <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} aria-hidden />
        <h2 className="text-[16px] tracking-[0.14em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
          {t('monitor.events')}
        </h2>
      </div>

      {rows.length === 0 ? (
        <p className="text-[15px] font-light" style={{ color: 'var(--muted)' }}>
          {t('monitor.events.empty')}
        </p>
      ) : (
        <ul role="list" className="space-y-2.5">
          {rows.map((row, i) => {
            const summary = eventSummary(row, {
              missing: (keys) => t('monitor.events.missing', { keys }),
              drift: (hash) => t('monitor.events.drift', { hash }),
            });
            return (
              <li key={`${row.ts}-${i}`} className="flex items-baseline gap-x-2.5 flex-wrap text-[15px]">
                {/* O tipo do evento em destaque + a fonte (quando existe)
                    — TEXTO sempre (a cor do dot é reforço). */}
                <span className="inline-flex items-center gap-1.5 font-medium" style={{ color: 'var(--ink)' }}>
                  <span
                    aria-hidden
                    className="inline-block w-1.5 h-1.5 rounded-full"
                    style={{ background: row.event === 'success' ? 'var(--success)' : row.event === 'failure' ? 'var(--danger)' : 'var(--muted)' }}
                  />
                  {row.event}
                </span>
                {row.source !== undefined && (
                  <span style={{ color: 'var(--ink-3)' }}>{row.source}</span>
                )}
                <span className="text-[14px] tabular-nums" style={{ color: 'var(--muted)' }}>
                  {label(row.ts * 1000)}
                </span>
                {summary.length > 0 && (
                  <span className="text-[14px] tabular-nums" style={{ color: 'var(--muted)' }}>
                    {summary.join(' · ')}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export default MonitorLiveEvents;
