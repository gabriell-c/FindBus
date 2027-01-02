/**
 * M1 — página /monitor: o dashboard AO VIVO que responde à dúvida
 * "achei 1 resultado — os outros provedores falharam, ou só existia
 * isso?". 3 painéis, cada um com fallback silencioso próprio
 * (padrão T20/SourcesPanel):
 *   (a) PROVEDORES ao vivo — GET /api/sources (endpoint EXISTENTE do P4;
 *       auto-refresh ~15s, tabela semântica com status por texto);
 *   (b) BUSCAS RECENTES — GET /api/searches (M2, ring buffer em memória
 *       da API; auto-refresh ~10s + refresh manual; expandível por
 *       fonte: chips ok/zero/erro/timeout/pulada + n_rotas + duracao_s);
 *   (c) EVENTOS AO VIVO — GET /api/events (M3, cauda do JSONL do stealth;
 *       auto-refresh ~30s; vazio → linha honesta, 404 → oculto).
 *
 * Chrome segue o padrão da 2ª página existente (pages/privacidade.tsx):
 *   - <Head> pt-BR (HTML estático do build SSG — P5/PD-2);
 *   - applySavedTheme pós-mount (sem mismatch de hidratação — FE-5);
 *   - cards rounded-2xl com tokens de tema (var(--surface)/var(--gold)/
 *     var(--line));
 *   - link "voltar para a busca" (next/link href="/", i18n).
 * Os painéis são code-split (T24, padrão dos painéis da home) e a
 * página renderiza o chrome mesmo com os 3 ocultos (ex.: backend antigo
 * sem M2/M3, com /api/sources só → o provedor segue visível).
 *
 * Postura local/efêmera (mesma filosofia T7/D1): o buffer de buscas some
 * no restart da API — o painel (b) deixa isso escrito na linha vazia
 * (chave monitor.recent.empty). Dados BRL/datas NUNCA são traduzidos
 * (P5). Zero dependência nova (fetch + setInterval da casa; sem lib de
 * chart/timer).
 */
import Head from 'next/head';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { useEffect } from 'react';
import { LanguageSelector } from '../components/LanguageSelector';
import { useI18n } from '../i18n';

/* M1/T24 — code-split: cada painel sai do 1º paint da página; o fallback
   nulo mantém o comportamento "oculto" idêntico (cada painel tem
   fallback silencioso próprio — 404/shape quebrado → nada). */
const MonitorProviderBoard = dynamic(
  () => import('../components/MonitorProviderBoard').then((m) => m.MonitorProviderBoard),
  { loading: () => null },
);
const MonitorRecentSearches = dynamic(
  () => import('../components/MonitorRecentSearches').then((m) => m.MonitorRecentSearches),
  { loading: () => null },
);
const MonitorLiveEvents = dynamic(
  () => import('../components/MonitorLiveEvents').then((m) => m.MonitorLiveEvents),
  { loading: () => null },
);

/* Ícone (mesmo traço do privacidade.tsx). */
const ArrowLeft = ({ s = 16 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M19 12H5M12 19l-7-7 7-7" />
  </svg>
);

/* Mesma função do privacidade.tsx (padrão da 2ª página): aplica o tema
   salvo só no <html> em effect pós-mount — o SSR renderiza neutro e a
   hidratação não mismatcha (Q22/FE-5). */
const applySavedTheme = () => {
  let saved = '';
  try {
    saved = localStorage.getItem('theme') ?? '';
  } catch {
    /* storage bloqueado (modo privado / site data limpo): segue o sistema */
  }
  const theme = saved === 'light' || saved === 'dark'
    ? saved
    : window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', theme);
};

export default function Monitor() {
  const { t } = useI18n();
  useEffect(applySavedTheme, []);

  return (
    <div className="min-h-screen antialiased relative overflow-x-hidden transition-colors duration-500"
      style={{ background: 'var(--bg)', color: 'var(--ink)' }}>

      {/* AMBIENT (mesma linguagem da home). */}
      <div className="fixed inset-0 pointer-events-none z-0">
        <div className="absolute -top-40 -right-40 w-[500px] h-[500px] rounded-full blur-[130px]" style={{ background: 'var(--ambient-1)' }} />
        <div className="absolute bottom-0 right-1/3 w-[600px] h-[400px] rounded-full blur-[150px]" style={{ background: 'var(--ambient-2)' }} />
      </div>

      <main className="relative z-10 max-w-5xl mx-auto px-5 md:px-8 pt-8 md:pt-10 pb-16">
        <Head>
          <title>Monitor — FindBus</title>
          <meta name="description" content="Monitor ao vivo do FindBus: saúde dos provedores, buscas recentes por fonte e eventos de auditoria do anti-detecção." />
        </Head>

        {/* ── TOPO ── */}
        <header className="flex items-center justify-between mb-10 animate-[fadeUp_.6s_ease-out]">
          <Link href="/" className="flex items-center gap-2.5 px-4 py-2.5 rounded-full transition-colors hover:opacity-80"
            style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}>
            <ArrowLeft s={15} />
            <span className="text-[15px] tracking-wide font-medium">{t('monitor.back')}</span>
          </Link>
          <div className="flex items-center gap-3">
            <LanguageSelector />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('home.monitor')}</span>
          </div>
        </header>

        {/* ── TÍTULO ── */}
        <div className="mb-8 animate-[fadeUp_.7s_ease-out_.08s_both]">
          <div className="flex items-center gap-3 mb-5">
            <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--gold)' }}>{t('home.monitor')}</span>
          </div>
          <h1 className="text-[2rem] md:text-[2.8rem] font-semibold leading-[1.05] tracking-[-0.035em]">
            {t('monitor.title')}
          </h1>
        </div>

        {/* ── 3 PAINÉIS (cada um com fallback silencioso próprio; o
               chrome acima segue mesmo com os 3 ocultos). ── */}
        <div className="space-y-5">
          <MonitorProviderBoard />
          <MonitorRecentSearches />
          <MonitorLiveEvents />
        </div>

        {/* ── RODAPÉ ── */}
        <footer className="mt-12 pt-6 text-[15px] flex items-center justify-between flex-wrap gap-3 animate-[fadeUp_.6s_ease-out_.2s_both]"
          style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
          <Link href="/" className="flex items-center gap-2 transition-opacity hover:opacity-70" style={{ color: 'var(--ink-3)' }}>
            <ArrowLeft s={14} /> {t('privacy.footerHome')}
          </Link>
        </footer>
      </main>
    </div>
  );
}
