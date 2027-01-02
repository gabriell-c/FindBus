/**
 * P5/SRC-PAINEL — painel discreto de saúde das 7 fontes (GET /api/sources).
 *
 * Contrato real do P4 (backend/main.py, @app.get('/api/sources')):
 *   { summary: { total, enabled },
 *     sources: [ { name, enabled, priority, last_success, success_rate } ] }
 * Aceita também o shape em mapa { fonte: { enabled, last_success?, note? } }
 * (o previsto no plano) — qualquer coisa que não bata nos dois shapes é
 * tratado como "endpoint ausente/antigo" e o painel se OCULTA (fallback
 * silencioso, sem regressão para builds sem o /api/sources).
 */
import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';

export interface SourceRow {
  name: string;
  enabled: boolean;
  last_success?: string | null;
  /* M1 (aditivo): taxa de sucesso recente da auditoria do stealth —
     `undefined` = campo ausente (shape antigo, escondido); `null` =
     backend novo sem estado da fonte (igual last_success). O parser do
     P4 nunca a trazia; a página /monitor é a 1ª consumidora. */
  success_rate?: number | null;
  /* T2 (aditivo): métricas por fonte da janela recente da auditoria.
     `undefined` = campo ausente (build antigo → escondido); `null` =
     backend novo sem estado para a fonte (igual success_rate). */
  path_bff_ratio?: number | null;
  p50_latency_s?: number | null;
}

type SourcesList = Array<Record<string, unknown>>;
type SourcesMap = Record<
  string,
  {
    enabled?: unknown;
    last_success?: unknown;
    note?: unknown;
    /* T2/M1 (aditivo): métricas opcionais — o shape antigo não as traz. */
    success_rate?: unknown;
    path_bff_ratio?: unknown;
    p50_latency_s?: unknown;
  }
>;

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** T2/M1 (aditivo): lê as métricas quando são number finitos (campo
    ausente ou valor não numérico → undefined). */
function metricsOf(entry: Record<string, unknown>): Pick<SourceRow, 'success_rate' | 'path_bff_ratio' | 'p50_latency_s'> {
  const out: Pick<SourceRow, 'success_rate' | 'path_bff_ratio' | 'p50_latency_s'> = {};
  if (typeof entry.success_rate === 'number' && Number.isFinite(entry.success_rate)) {
    out.success_rate = entry.success_rate;
  }
  if (typeof entry.path_bff_ratio === 'number' && Number.isFinite(entry.path_bff_ratio)) {
    out.path_bff_ratio = entry.path_bff_ratio;
  }
  if (typeof entry.p50_latency_s === 'number' && Number.isFinite(entry.p50_latency_s)) {
    out.p50_latency_s = entry.p50_latency_s;
  }
  return out;
}

/** Extrai as linhas de fontes dos dois shapes possíveis; null = não reconhecido. */
export function parseSourcesPayload(data: unknown): SourceRow[] | null {
  if (!isRecord(data)) return null;

  // Shape real do P4: { summary?, sources: [ { name, enabled, last_success } ] }
  const list = data.sources;
  if (Array.isArray(list) && list.length > 0 && isRecord(list[0])) {
    const rows = (list as SourcesList)
      .filter((s) => typeof s.name === 'string')
      .map((s) => ({
        name: String(s.name),
        enabled: s.enabled !== false,
        last_success: typeof s.last_success === 'string' ? s.last_success : null,
        ...metricsOf(s),
      }));
    return rows.length > 0 ? rows : null;
  }

  // Shape alternativo do plano: { fonte: { enabled, last_success?, note? } }.
  // Só considera chaves cujo valor TEM 'enabled' (descarta summary/payloads
  // de outra natureza, ex.: o SearchResponse de builds antigos).
  const mapKeys = Object.keys(data).filter((k) => {
    const v = (data as SourcesMap)[k];
    return isRecord(v) && 'enabled' in v;
  });
  if (mapKeys.length > 0) {
    const rows = mapKeys.map((name) => {
      const entry = (data as SourcesMap)[name];
      return {
        name,
        enabled: entry.enabled !== false,
        last_success: typeof entry.last_success === 'string' ? entry.last_success : null,
        ...metricsOf(entry),
      };
    });
    return rows;
  }

  return null;
}

export function SourcesPanel() {
  const { t } = useI18n();
  const [rows, setRows] = useState<SourceRow[] | null>(null);

  useEffect(() => {
    let disposed = false;
    // Promise.resolve() torna robusto tanto o fetch real (Promise) quanto
    // mocks de teste que devolvem o Response direto.
    Promise.resolve(fetch('/api/sources'))
      .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
      .then((data: unknown) => {
        const parsed = parseSourcesPayload(data);
        if (!disposed && parsed) setRows(parsed);
        // parsed === null (shape desconhecido) → segue oculto
      })
      .catch(() => {
        // Backend antigo/404/rede fora → painel oculto, sem erro na UI.
        if (!disposed) setRows(null);
      });
    return () => {
      disposed = true;
    };
  }, []);

  if (!rows || rows.length === 0) return null;

  const statusOf = (row: SourceRow): { key: 'sources.ok' | 'sources.offline' | 'sources.disabled'; color: string } => {
    if (!row.enabled) return { key: 'sources.disabled', color: 'var(--muted)' };
    if (row.last_success) return { key: 'sources.ok', color: 'var(--success)' };
    return { key: 'sources.offline', color: 'var(--muted)' };
  };

  return (
    <div
      role="status"
      aria-label={t('sources.aria')}
      className="mt-10 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[14px]"
      style={{ color: 'var(--muted)' }}
    >
      <span className="tracking-[0.18em] uppercase font-medium">{t('sources.title')}</span>
      {rows.map((row) => {
        const status = statusOf(row);
        /* T2 (aditivo): métricas só quando o /api/sources traz as chaves
           (build novo com auditoria); ausentes → nada (oculto, como todo
           o resto do painel para builds antigos). */
        const metrics: string[] = [];
        if (row.path_bff_ratio != null) metrics.push(t('sources.bffRatio', { v: Math.round(row.path_bff_ratio * 100) }));
        if (row.p50_latency_s != null) metrics.push(t('sources.p50', { v: row.p50_latency_s }));
        return (
          <span key={row.name} className="inline-flex items-center gap-1.5" title={t(status.key)}>
            <span
              aria-hidden
              className="inline-block w-1.5 h-1.5 rounded-full"
              style={{ background: status.color }}
            />
            <span style={{ color: row.enabled ? 'var(--ink-3)' : 'var(--muted)' }}>{row.name}</span>
            {metrics.length > 0 && (
              <span className="inline-flex items-center gap-1 tabular-nums" style={{ color: 'var(--muted)' }}>
                <span aria-hidden>·</span>
                <span>{metrics.join(' · ')}</span>
              </span>
            )}
          </span>
        );
      })}
    </div>
  );
}
