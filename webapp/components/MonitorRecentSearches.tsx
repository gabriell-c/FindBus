/**
 * M1 — painel (b) "BUSCAS RECENTES" da página /monitor
 * (GET /api/searches — M2, ring buffer em memória da API; some no
 * restart, postura efêmera documentada no docstring do endpoint).
 *
 * Este painel é a resposta visual à dúvida "achei 1 resultado, os outros
 * falharam?": cada busca é expandível por FONTE, com chips de status
 * (ok / zero / erro / timeout / pulada — o mesmo vocabulário que o
 * pipeline de busca emite na fase de diretas) + n_rotas + duracao_s.
 *
 * Contrato do painel:
 *  - linha = origem → destino + data + hora (tempo relativo) + n_total;
 *    `cache_hit` → selo "atendida do cache local — nenhuma operadora
 *    chamada"; `erro` → linha com a mensagem; volta (aditivo) → selo;
 *  - auto-refresh ~10s (padrão da casa) + BOTÃO de refresh manual
 *    (mesmo fetch, abortando o voo — resposta tardia nunca sobrescreve);
 *  - `[]` → linha vazia HONESTA (o endpoint sempre 200 quando existe);
 *    404/endpoint ausente/shape quebrado → `return null` (fallback
 *    silencioso T20 — backend antigo sem M2: o chrome da página segue);
 *  - a11y (T21): status por TEXTO visível nos chips (cor = reforço,
 *    nunca o único canal — colorblind-safe), `<button aria-expanded
 *    aria-controls>` por linha expansível;
 *  - dados NUNCA traduzidos (P5): nomes de cidades como o usuário
 *    digitou, data canônica YYYY-MM-DD e duração em s saem crús; só as
 *    frases são i18n.
 */
import { useEffect, useRef, useState } from 'react';
import { useI18n } from '../i18n';
import type { MessageKey } from '../i18n/pt';
import { useRelativeTime } from '../lib/relative-time';

export const SEARCHES_LIMIT = 50;
export const SEARCHES_REFRESH_MS = 10_000;

/** Vocabulário de status da fase de diretas do backend (M2): o
    desconhecido (build futuro) segue no chip como TEXTO CRU — nunca
    some, nunca vira "ok". */
const STATUS_KEYS: Record<string, MessageKey> = {
  ok: 'monitor.status.ok',
  zero: 'monitor.status.zero',
  erro: 'monitor.status.erro',
  timeout: 'monitor.status.timeout',
  pulada: 'monitor.status.pulada',
};

const STATUS_COLORS: Record<string, string> = {
  ok: 'var(--success)',
  zero: 'var(--gold)',
  erro: 'var(--danger)',
  timeout: 'var(--danger)',
  pulada: 'var(--muted)',
};

export interface MonitorSourceStatus {
  nome: string;
  /** 'ok' | 'zero' | 'erro' | 'timeout' | 'pulada' (ou texto cru novo). */
  status: string;
  n_rotas: number | null;
  duracao_s: number | null;
}

export interface MonitorSearchEntry {
  /** UTC-epoch float (s) — o front converte p/ tempo relativo. */
  ts: number;
  /** Nome como o usuário digitou (crú da request — não traduzido). */
  origin: string;
  destination: string;
  /** Data canônica YYYY-MM-DD da perna de ida. */
  date: string;
  por_fonte: MonitorSourceStatus[];
  n_total: number;
  erro: string | null;
  /** true ⇒ por_fonte = [] e NADA foi chamado (cache local, 6h). */
  cache_hit: boolean;
  /** Aditivos (combo): null/0 em perna única. */
  return_date: string | null;
  return_total: number;
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * Defensivo (padrão parseSourcesPayload): exige array; cada linha precisa
 * de `ts` number finito + `origin`/`destination` strings (linhas quebradas
 * são descartadas). Array VAZIO → `[]` (linha vazia honesta); array
 * não-vazio com TODAS as linhas inválidas → `null` (shape quebrado →
 * painel oculto).
 */
export function parseSearchesPayload(data: unknown): MonitorSearchEntry[] | null {
  if (!Array.isArray(data)) return null;
  const rows: MonitorSearchEntry[] = [];
  for (const item of data) {
    if (!isRecord(item)) continue;
    const ts = item.ts;
    if (typeof ts !== 'number' || !Number.isFinite(ts)) continue;
    if (typeof item.origin !== 'string' || typeof item.destination !== 'string') continue;
    rows.push({
      ts,
      origin: item.origin,
      destination: item.destination,
      date: typeof item.date === 'string' ? item.date : '',
      por_fonte: Array.isArray(item.por_fonte)
        ? (item.por_fonte as unknown[])
            .filter(isRecord)
            .map((s) => ({
              nome: typeof s.nome === 'string' ? s.nome : '',
              status: typeof s.status === 'string' ? s.status : '',
              n_rotas:
                typeof s.n_rotas === 'number' && Number.isFinite(s.n_rotas) ? s.n_rotas : null,
              duracao_s:
                typeof s.duracao_s === 'number' && Number.isFinite(s.duracao_s) ? s.duracao_s : null,
            }))
        : [],
      n_total: typeof item.n_total === 'number' && Number.isFinite(item.n_total) ? item.n_total : 0,
      erro: typeof item.erro === 'string' ? item.erro : null,
      cache_hit: item.cache_hit === true,
      return_date: typeof item.return_date === 'string' ? item.return_date : null,
      return_total:
        typeof item.return_total === 'number' && Number.isFinite(item.return_total)
          ? item.return_total
          : 0,
    });
  }
  if (data.length > 0 && rows.length === 0) return null;
  return rows;
}

export function MonitorRecentSearches() {
  const { t } = useI18n();
  const { label } = useRelativeTime();
  /* `null` = painel oculto (404/transporte/shape quebrado); `[]` = vazio
     honesto (o endpoint nunca dá 404 quando existe). */
  const [entries, setEntries] = useState<MonitorSearchEntry[] | null>(null);
  /* Linhas expandidas (índice na lista atual; um refresh reseta de boa —
     a lista é efêmera, igual ao buffer da API). */
  const [openIdx, setOpenIdx] = useState<Set<number>>(new Set());
  /* O efeito de auto-refresh expõe a função de carga num ref: o botão
     manual a reusa (aborta o fetch em voo e refaz na hora, idêntico ao
     tick de 10s) sem recriar o efeito a cada render. */
  const loadRef = useRef<() => void>(() => {});

  useEffect(() => {
    let disposed = false;
    let ctrl: AbortController | null = null;
    const load = () => {
      /* Padrão DateGrid/PriceHistory: o tick seguinte (ou o botão manual)
         aborta o fetch em voo; o unmount aborta o pendente. */
      ctrl?.abort();
      ctrl = new AbortController();
      Promise.resolve(fetch(`/api/searches?limit=${SEARCHES_LIMIT}`, { signal: ctrl.signal }))
        .then((res: Response) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
        .then((data: unknown) => {
          if (disposed) return;
          setEntries(parseSearchesPayload(data));
        })
        .catch(() => {
          /* 404 (backend antigo sem M2 / rewrite ausente) ou rede fora →
             painel oculto (fallback silencioso T20). */
          if (!disposed) setEntries(null);
        });
    };
    loadRef.current = load;
    load();
    const id = window.setInterval(load, SEARCHES_REFRESH_MS);
    return () => {
      disposed = true;
      window.clearInterval(id);
      ctrl?.abort();
      loadRef.current = () => {};
    };
  }, []);

  if (entries === null) return null;

  const toggle = (i: number) => {
    setOpenIdx((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  };

  /* O TEXTO do chip carrega a a11y (status + duração); a bolinha de cor é
     reforço decorativo (colorblind-safe por construção). O n_rotas só é
     informativo no 'ok' — o 'zero' já o diz no label ('0 rotas'), e nos
     demais (erro/timeout/pulada) a fonte não contribuiu. */
  const chipParts = (s: MonitorSourceStatus): string[] => {
    const key = STATUS_KEYS[s.status];
    const parts = [s.nome, key ? t(key) : s.status];
    if (s.status === 'ok' && s.n_rotas != null) {
      parts.push(t(s.n_rotas === 1 ? 'monitor.status.route' : 'monitor.status.routes', { n: s.n_rotas }));
    }
    if (s.duracao_s != null) parts.push(`${s.duracao_s}s`);
    return parts;
  };

  return (
    <section
      aria-label={t('monitor.recent.aria')}
      className="rounded-2xl p-5 md:p-6"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
    >
      <div className="flex items-center justify-between gap-3 flex-wrap mb-4">
        <div className="flex items-center gap-2.5">
          <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} aria-hidden />
          <h2 className="text-[16px] tracking-[0.14em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
            {t('monitor.recent')}
          </h2>
        </div>
        <button
          type="button"
          onClick={() => loadRef.current()}
          className="px-3.5 py-1.5 rounded-full text-[14px] font-medium transition-colors"
          style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
        >
          {t('monitor.recent.refresh')}
        </button>
      </div>

      {entries.length === 0 ? (
        <p className="text-[15px] font-light" style={{ color: 'var(--muted)' }}>
          {t('monitor.recent.empty')}
        </p>
      ) : (
        <ul role="list">
          {entries.map((e, i) => {
            const open = openIdx.has(i);
            const panelId = `monitor-recent-${i}`;
            return (
              <li key={`${e.ts}-${i}`} className="py-3" style={{ borderBottom: '1px solid var(--line)' }}>
                <button
                  type="button"
                  aria-expanded={open}
                  aria-controls={panelId}
                  aria-label={`${t('monitor.recent.expand', { o: e.origin, d: e.destination })} · ${
                    e.erro !== null ? t('monitor.recent.failed', { msg: e.erro }) : t('monitor.recent.total', { n: e.n_total })
                  }`}
                  onClick={() => toggle(i)}
                  className="w-full flex items-center gap-2.5 flex-wrap text-left rounded-lg px-1.5 py-1"
                >
                  <span className="text-[15px] font-medium" style={{ color: 'var(--ink)' }}>
                    {e.origin} <span aria-hidden style={{ color: 'var(--gold)' }}>→</span> {e.destination}
                  </span>
                  {e.date !== '' && (
                    <span className="text-[14px] tabular-nums" style={{ color: 'var(--muted)' }}>
                      {e.date}
                    </span>
                  )}
                  <span className="text-[14px] tabular-nums" style={{ color: 'var(--muted)' }}>
                    {label(e.ts * 1000)}
                  </span>
                  {e.erro === null && !e.cache_hit && (
                    <span className="text-[14px] font-medium tabular-nums" style={{ color: 'var(--ink-3)' }}>
                      {t('monitor.recent.total', { n: e.n_total })}
                    </span>
                  )}
                  {e.cache_hit && (
                    <span
                      className="px-2.5 py-0.5 rounded-full text-[13px] font-medium whitespace-nowrap"
                      style={{ background: 'var(--gold-bg)', border: '1px solid var(--gold-border)', color: 'var(--ink)' }}
                    >
                      {t('monitor.recent.cached')}
                    </span>
                  )}
                  {e.return_total > 0 && e.return_date !== null && (
                    <span
                      className="px-2.5 py-0.5 rounded-full text-[13px] tabular-nums"
                      style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
                    >
                      {t('monitor.recent.returnLeg', { n: e.return_total, d: e.return_date })}
                    </span>
                  )}
                </button>

                {e.erro !== null && (
                  <p className="mt-1.5 pl-1.5 text-[14px]" style={{ color: 'var(--danger)' }}>
                    {t('monitor.recent.failed', { msg: e.erro })}
                  </p>
                )}

                {open && (
                  <div id={panelId} className="mt-2.5 pl-1.5 flex items-center gap-1.5 flex-wrap">
                    {e.por_fonte.length === 0 ? (
                      <span className="text-[14px] font-light" style={{ color: 'var(--muted)' }}>
                        {t('monitor.recent.noSources')}
                      </span>
                    ) : (
                      e.por_fonte.map((s) => (
                        <span
                          key={`${s.nome}-${s.status}-${i}`}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[13px] tabular-nums whitespace-nowrap"
                          style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
                        >
                          <span
                            aria-hidden
                            className="inline-block w-1.5 h-1.5 rounded-full"
                            style={{ background: STATUS_COLORS[s.status] ?? 'var(--muted)' }}
                          />
                          {chipParts(s).join(' · ')}
                        </span>
                      ))
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export default MonitorRecentSearches;
