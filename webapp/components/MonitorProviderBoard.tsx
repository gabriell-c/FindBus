/**
 * M1 — painel (a) "PROVEDORES ao vivo" da página /monitor (GET /api/sources,
 * endpoint EXISTENTE do P4 — não é API nova; o shape é o atual: summary +
 * sources com last_success/success_rate + métricas T2 path_bff_ratio/
 * p50_latency_s).
 *
 * Contrato do painel:
 *  - 1 linha por fonte (hoje 8): nome + habilitada + última coleta em
 *    TEMPO RELATIVO + taxa de sucesso + p50 + fração BFF — as colunas T2/
 *    M1 só aparecem quando as chaves existem (padrão T25
 *    oculto-quando-ausente; '—' quando o campo veio null = backend novo
 *    sem estado da fonte, postura honesta);
 *  - auto-refresh ~15s (setInterval da casa, padrão ElapsedClock Q18) com
 *    AbortController POR TICK (padrão DateGrid/PriceHistory): o tick
 *    seguinte — e o unmount — aborta o fetch em voo (resposta tardia
 *    nunca sobrescreve uma mais recente);
 *  - fallback SILENCIOSO (padrão T20/SourcesPanel): 404/endpoint ausente/
 *    shape quebrado → `return null`; a página /monitor nunca quebra;
 *  - a11y (T21): TABELA SEMÂNTICA (<table>/th scope) com o status por
 *    TEXTO visível (a bolinha de cor é reforço, nunca o único canal —
 *    colorblind-safe); `aria-live="polite"` só no contador "atualizado
 *    Ns atrás" (não no painel inteiro);
 *  - dados NUNCA traduzidos (P5): os timestamps viram tempo relativo via
 *    as chaves monitor.rel.* (frase traduzida, número não); reusa
 *    `parseSourcesPayload` (exportado em SourcesPanel — zero parser
 *    duplicado) e o parser do P4 intacto para o resto da casa.
 */
import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';
import type { MessageKey } from '../i18n/pt';
import { parseSourcesPayload, type SourceRow } from './SourcesPanel';
import { useRelativeTime } from '../lib/relative-time';

/** Teto do auto-refresh do painel (o backend é SO leitura — nenhum tick
    dispara busca de operadora; o teto é conforto de UI, não de rede). */
export const PROVIDERS_REFRESH_MS = 15_000;

function isIso(v: string | null | undefined): v is string {
  return typeof v === 'string' && Number.isFinite(Date.parse(v));
}

export function MonitorProviderBoard() {
  const { t } = useI18n();
  const { nowMs, label } = useRelativeTime();
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  /* Momento (ms) do último fetch bem-sucedido — alimenta o contador
     "atualizado Ns atrás" (o tick de 1s do useRelativeTime o mantém vivo). */
  const [updatedAt, setUpdatedAt] = useState(0);

  useEffect(() => {
    let disposed = false;
    let ctrl: AbortController | null = null;
    const load = () => {
      /* Padrão DateGrid/PriceHistory: o tick seguinte aborta o fetch em
         voo; o unmount aborta o pendente (resposta tardia nunca vira
         estado de um componente que não existe mais). */
      ctrl?.abort();
      ctrl = new AbortController();
      /* Promise.resolve() robusta ao fetch real e a mocks de teste
         (Response direto) — mesmo padrão da casa. */
      Promise.resolve(fetch('/api/sources', { signal: ctrl.signal }))
        .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
        .then((data: unknown) => {
          if (disposed) return;
          const parsed = parseSourcesPayload(data);
          setRows(parsed);
          if (parsed !== null) setUpdatedAt(Date.now());
        })
        .catch(() => {
          /* 404 (build antigo sem /api/sources), rede fora ou shape
             desconhecido → painel oculto (fallback silencioso T20). */
          if (!disposed) setRows(null);
        });
    };
    load();
    const id = window.setInterval(load, PROVIDERS_REFRESH_MS);
    return () => {
      disposed = true;
      window.clearInterval(id);
      ctrl?.abort();
    };
  }, []);

  if (rows === null) return null;

  const statusOf = (row: SourceRow): { key: 'sources.ok' | 'sources.offline' | 'sources.disabled'; color: string } => {
    if (!row.enabled) return { key: 'sources.disabled', color: 'var(--muted)' };
    if (row.last_success) return { key: 'sources.ok', color: 'var(--success)' };
    return { key: 'sources.offline', color: 'var(--muted)' };
  };

  const secAgo = Math.max(0, Math.floor((nowMs - updatedAt) / 1000));

  return (
    <section
      aria-label={t('monitor.providers.aria', { n: rows.length })}
      className="rounded-2xl p-5 md:p-6"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      <div className="flex items-center justify-between gap-3 flex-wrap mb-4">
        <div className="flex items-center gap-2.5">
          <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} aria-hidden />
          <h2 className="text-[16px] tracking-[0.14em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
            {t('monitor.providers')}
          </h2>
        </div>
        {/* O contador é o único aria-live do painel (padrão T21: não o
            painel inteiro — os 15s de refresh não podem anunciar tudo). */}
        <span className="text-[14px] tabular-nums" style={{ color: 'var(--muted)' }} aria-live="polite">
          {t('monitor.providers.updated', { n: secAgo })}
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-[15px]" style={{ borderCollapse: 'collapse' }} aria-label={t('monitor.providers.aria', { n: rows.length })}>
          <thead>
            <tr style={{ borderBottom: '1px solid var(--line)' }}>
              {(
                [
                  'monitor.providers.col.name',
                  'monitor.providers.col.status',
                  'monitor.providers.col.last',
                  'monitor.providers.col.success',
                  'monitor.providers.col.p50',
                  'monitor.providers.col.bff',
                ] as MessageKey[]
              ).map((k) => (
                <th key={k} scope="col" className="py-2 px-2.5 text-left text-[13px] tracking-[0.1em] uppercase font-medium whitespace-nowrap" style={{ color: 'var(--muted)' }}>
                  {t(k)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const status = statusOf(row);
              const lastMs = isIso(row.last_success) ? Date.parse(row.last_success) : null;
              return (
                <tr key={row.name} style={{ borderBottom: '1px solid var(--line)' }}>
                  <th scope="row" className="py-2.5 px-2.5 text-left font-medium" style={{ color: row.enabled ? 'var(--ink)' : 'var(--muted)' }}>
                    {row.name}
                  </th>
                  <td className="py-2.5 px-2.5 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5">
                      {/* A bolinha de cor é decorativa (aria-hidden); o
                          TEXTO do status é o canal de informação real. */}
                      <span aria-hidden className="inline-block w-1.5 h-1.5 rounded-full" style={{ background: status.color }} />
                      {t(status.key)}
                    </span>
                  </td>
                  <td className="py-2.5 px-2.5 whitespace-nowrap tabular-nums" style={{ color: 'var(--ink-3)' }}>
                    {lastMs !== null ? label(lastMs) : '—'}
                  </td>
                  <td className="py-2.5 px-2.5 tabular-nums" style={{ color: 'var(--ink-3)' }}>
                    {row.success_rate != null ? `${Math.round(row.success_rate * 100)}%` : '—'}
                  </td>
                  <td className="py-2.5 px-2.5 tabular-nums" style={{ color: 'var(--ink-3)' }}>
                    {row.p50_latency_s != null ? `${row.p50_latency_s}s` : '—'}
                  </td>
                  <td className="py-2.5 px-2.5 tabular-nums" style={{ color: 'var(--ink-3)' }}>
                    {row.path_bff_ratio != null ? `${Math.round(row.path_bff_ratio * 100)}%` : '—'}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default MonitorProviderBoard;
