import { useState, useEffect, useRef, useCallback } from 'react';
import type { ReactNode, KeyboardEvent as ReactKeyboardEvent, SVGProps } from 'react';
import Head from 'next/head';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { CityInput } from '../components/CityInput';
import { ResultCard } from '../components/ResultCard';
import SkeletonCard from '../components/SkeletonCard';
import { ResultsSummary } from '../components/ResultsSummary';
import { DateGrid } from '../components/DateGrid';
import { LanguageSelector } from '../components/LanguageSelector';
import { useI18n } from '../i18n';
import { usePrefersReducedMotion } from '../lib/motion';
import { parseUrlState, serializeUrlState, applyUrlState } from '../lib/url-state';
import {
  type SavedSearch,
  loadFavorites,
  saveFavorites,
  withFavorite,
  favoriteSignature,
} from '../lib/favorites';
import type { SearchBody, SearchResponse, Trip } from '../types/trip';

/* T24 — code-split: o painel de fontes (fetch de /api/sources + render)
   sai do primeiro paint; pré-carrega em background e o fallback nulo
   mantém a área em branco durante a carga (o comportamento "oculto" do
   panel — fallback silencioso — é idêntico). */
const SourcesPanel = dynamic(
  () => import('../components/SourcesPanel').then((m) => m.SourcesPanel),
  { loading: () => null },
);

/* DASHBOARD — histórico de preço local da perna IDA (GET /api/prices/history,
   T7; SVG puro, zero dependência nova). Mesmo padrão T24: sai do 1º paint;
   o fallback nulo mantém o comportamento de "oculto" idêntico (o painel tem
   fallback silencioso próprio — janela vazia/404/build antigo → nada). */
const PriceHistory = dynamic(
  () => import('../components/PriceHistory').then((m) => m.PriceHistory),
  { loading: () => null },
);

/* P04/Q27 — a busca sai por URL RELATIVA '/api/search': os rewrites do
   next.config.js a fazem proxy para o backend (API_BASE_INTERNAL) no server
   do Next, sem CORS. Funciona em qualquer deploy. (O achado FE-3 era o
   fetch absoluto em NEXT_PUBLIC_API_BASE, que quebrava fora de localhost;
   hoje não há mais consumidor da variável no front.) */

/* P32 — o backend pode levar minutos; abortamos após 5 minutos. */
const SEARCH_TIMEOUT_MS = 5 * 60 * 1000;

/* Retry de erro TRANSITÓRIO do stream (falha de rede / 5xx na conexão SSE):
   até 2 tentativas in-place, com backoff curto, ANTES do fallback POST.
   Erro PERMANENTE (evento `error` com data do servidor) e o timeout de 5
   min seguem sem retry, exatamente como antes. */
const STREAM_TRANSIENT_RETRIES = 2;
const STREAM_RETRY_BACKOFF_MS = [500, 1500];

/* Q14 — data local em ISO (yyyy-mm-dd). Usada para aplicar 'hoje'
   pós-mount sem congelar a data da build no HTML estático. */
const toISODate = (d: Date): string =>
  `${d.getFullYear()}-${(d.getMonth() + 1).toString().padStart(2, '0')}-${d.getDate().toString().padStart(2, '0')}`;

/* Tema: lê a escolha do usuário (localStorage) ou a do sistema
   (prefers-color-scheme). Em SSR, 'light' — mantém o HTML inicial igual.
   Q16b — storage bloqueado (modo privado) faz getItem lançar: cai na
   preferência do sistema em vez de quebrar a página. */
type Theme = 'light' | 'dark';
const readInitialTheme = (): Theme => {
  if (typeof document === 'undefined') return 'light';
  let saved: string | null = null;
  try {
    saved = localStorage.getItem('theme');
  } catch {
    /* storage indisponível: usa a preferência do sistema */
  }
  if (saved === 'light' || saved === 'dark') return saved;
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};

/**
 * P35 — key estável SEM índice de array: composta pelos campos da rota
 * (URL de booking, preço, partida da 1ª perna e source).
 */
const routeKey = (route: Trip): string =>
  [
    route.booking_url ?? '',
    String(route.price_brl ?? ''),
    route.legs?.[0]?.departure ?? route.departure ?? '',
    route.source ?? '',
  ].join('|');

/* P5/ST-2 — lote 'partial' do SSE: { source, routes: Trip[] } (shape
   contratual do P4). Defensivo: qualquer coisa que não bata é ignorado —
   o evento 'done' é o que rege o estado final. */
const isRouteBatch = (v: unknown): v is { routes: Trip[] } =>
  typeof v === 'object' && v !== null && Array.isArray((v as { routes?: unknown }).routes);

/* Mescla lotes parciais (defensivo contra lotes sobrepostos). */
const mergeStreamRoutes = (prev: Trip[], next: Trip[]): Trip[] => {
  const seen = new Set(prev.map(routeKey));
  const added = next.filter((r) => !seen.has(routeKey(r)));
  return added.length > 0 ? [...prev, ...added] : prev;
};

/* ═══════════════════════════ ICONS ═══════════════════════════ */
type IconProps = { s?: number } & SVGProps<SVGSVGElement>;
const I = ({ s = 18, children, ...rest }: IconProps) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" {...rest}>
    {children}
  </svg>
);
const MapPin = ({ s }: { s?: number }) => <I s={s}><path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 1118 0z" /><circle cx="12" cy="10" r="3" /></I>;
const MapPinFill = ({ s = 18 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="currentColor">
    <path d="M12 23s-9-6-9-13a9 9 0 0118 0c0 7-9 13-9 13z" /><circle cx="12" cy="10" r="3" fill="var(--surface)" />
  </svg>
);
const Swap = ({ s }: { s?: number }) => <I s={s}><path d="M7 4v16M7 4l-3 3M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3" /></I>;
const Search = ({ s }: { s?: number }) => <I s={s}><circle cx="11" cy="11" r="8" /><path d="M21 21l-4.35-4.35" /></I>;
const ArrowR = ({ s }: { s?: number }) => <I s={s}><path d="M5 12h14M12 5l7 7-7 7" /></I>;
const ArrowUpRight = ({ s }: { s?: number }) => <I s={s}><path d="M7 17L17 7M7 7h10v10" /></I>;
const ChevronL = ({ s }: { s?: number }) => <I s={s}><polyline points="15 18 9 12 15 6" /></I>;
const ChevronR = ({ s }: { s?: number }) => <I s={s}><polyline points="9 18 15 12 9 6" /></I>;
const ChevronD = ({ s }: { s?: number }) => <I s={s}><polyline points="6 9 12 15 18 9" /></I>;
const Check = ({ s }: { s?: number }) => <I s={s} strokeWidth="2.6"><polyline points="20 6 9 17 4 12" /></I>;
const Alert = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="10" /><path d="M12 8v4M12 16h.01" /></I>;
const Zap = ({ s }: { s?: number }) => <I s={s}><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" /></I>;
const Coins = ({ s }: { s?: number }) => <I s={s}><circle cx="8" cy="8" r="6" /><path d="M18.09 10.37A6 6 0 1110.34 18M7 6h1v4M16.71 13.88l.7.71-2.82 2.82" /></I>;
const Bus = ({ s }: { s?: number }) => <I s={s} strokeWidth="1.5"><path d="M8 6v6M15 6v6M2 12h19.6M18 18h3s.5-1.7.8-2.8c.1-.4.2-.8.2-1.2s-.1-.8-.2-1.2l-1.4-5C20.1 6.8 19.1 6 18 6H4a2 2 0 00-2 2v10h3" /><circle cx="7" cy="18" r="2" /><path d="M9 18h5" /><circle cx="16" cy="18" r="2" /></I>;
const Refresh = ({ s }: { s?: number }) => <I s={s}><path d="M23 4v6h-6M1 20v-6h6" /><path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0020.49 15" /></I>;
const Sparkles = ({ s }: { s?: number }) => <I s={s}><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3zM19 15l.9 2.6L22 18.5l-2.1.9L19 22l-.9-2.6L16 18.5l2.1-.9L19 15z" /></I>;
const Route = ({ s }: { s?: number }) => <I s={s}><circle cx="6" cy="19" r="3" /><path d="M9 19h8.5a3.5 3.5 0 000-7h-11a3.5 3.5 0 010-7H15" /><circle cx="18" cy="5" r="3" /></I>;
const Calendar = ({ s }: { s?: number }) => <I s={s}><rect x="3" y="4" width="18" height="18" rx="2" /><path d="M16 2v4M8 2v4M3 10h18" /></I>;
const Wallet = ({ s }: { s?: number }) => <I s={s}><path d="M20 12V8H6a2 2 0 010-4h12v4M4 6v12a2 2 0 002 2h14v-4M18 12a2 2 0 000 4h4v-4z" /></I>;
const Compass = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="10" /><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" /></I>;
const Trending = ({ s }: { s?: number }) => <I s={s}><path d="M16 17h6v-6M22 17l-8.5-8.5-5 5L2 7" /></I>;
const Shield = ({ s }: { s?: number }) => <I s={s}><path d="M12 2l8 4v6c0 5-3.5 9-8 10-4.5-1-8-5-8-10V6l8-4z" /><polyline points="9 12 11 14 15 10" /></I>;
const Sun = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" /></I>;
const Moon = ({ s }: { s?: number }) => <I s={s}><path d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z" /></I>;
const Filter = ({ s }: { s?: number }) => <I s={s}><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" /></I>;
const SortAZ = ({ s }: { s?: number }) => <I s={s}><path d="M3 6h13M3 12h9M3 18h5M17 8l3-3 3 3M20 5v14" /></I>;
const Ticket = ({ s }: { s?: number }) => <I s={s}><path d="M2 9a3 3 0 010 6v4a1 1 0 001 1h18a1 1 0 001-1v-4a3 3 0 010-6V5a1 1 0 00-1-1H3a1 1 0 00-1 1v4z" /><path d="M13 5v2M13 17v2M13 11v2" /></I>;
const Clock = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></I>;
const Users = ({ s }: { s?: number }) => <I s={s}><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75" /></I>;
const Star = ({ s }: { s?: number }) => <I s={s}><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" /></I>;
const XMark = ({ s }: { s?: number }) => <I s={s}><path d="M18 6L6 18M6 6l12 12" /></I>;
const Kbd = ({ s }: { s?: number }) => <I s={s}><rect x="3" y="6" width="18" height="12" rx="2" /><path d="M7 10h.01M12 10h.01M17 10h.01M7 14h10" /></I>;

/* ═══════════════════ ANIMATED COUNTER ═══════════════════ */
function AnimatedNumber({ value }: { value: number }) {
  const [d, setD] = useState(0);
  const prev = useRef(0);
  useEffect(() => {
    const start = performance.now(); const from = prev.current; const to = value;
    let raf = 0;
    const tick = (now: number) => {
      const t = Math.min((now - start) / 900, 1);
      const e = 1 - Math.pow(1 - t, 3);
      setD(Math.round(from + (to - from) * e));
      if (t < 1) raf = requestAnimationFrame(tick); else prev.current = to;
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value]);
  return <>{d}</>;
}

/* ═══════════════════ MAGNETIC BUTTON ═══════════════════ */
interface MagneticButtonProps {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  loading?: boolean;
}
export function MagneticButton({ children, onClick, disabled, loading }: MagneticButtonProps) {
  const ref = useRef<HTMLButtonElement>(null);
  const [off, setOff] = useState({ x: 0, y: 0 });
  const [hv, setHv] = useState(false);
  /* T21 — com prefers-reduced-motion, o transform JS (seguir o mouse)
     desliga: o botão continua clicável, só não se move. */
  const reduced = usePrefersReducedMotion();
  const { t } = useI18n();
  return (
    <button
      ref={ref}
      onMouseMove={(e) => {
        if (reduced || !ref.current) return;
        const r = ref.current.getBoundingClientRect();
        setOff({ x: (e.clientX - r.left - r.width / 2) * 0.14, y: (e.clientY - r.top - r.height / 2) * 0.28 });
      }}
      onMouseEnter={() => setHv(true)}
      onMouseLeave={() => { setOff({ x: 0, y: 0 }); setHv(false); }}
      onClick={onClick}
      disabled={disabled}
      className="group relative w-full mt-7 py-4 rounded-2xl overflow-hidden font-semibold text-[17px] tracking-wide disabled:opacity-40 disabled:cursor-not-allowed transition-[box-shadow] duration-500"
      style={{
        background: 'var(--btn-bg)', color: 'var(--btn-text)',
        transform: reduced ? undefined : `translate(${off.x}px, ${off.y}px)`,
        transition: hv ? 'transform .15s ease-out, box-shadow .5s' : 'transform .55s cubic-bezier(.16,1,.3,1), box-shadow .5s',
      }}
    >
      <span className="absolute inset-0 translate-y-full group-hover:translate-y-0 transition-transform duration-500 ease-[cubic-bezier(.16,1,.3,1)]"
        style={{ background: 'linear-gradient(135deg, var(--gold-bright), var(--gold))' }} />
      <span className="absolute inset-y-0 -left-full group-hover:left-full w-1/2 bg-gradient-to-r from-transparent via-white/30 to-transparent transition-all duration-1000 ease-out skew-x-[-20deg]" />
      <span className="relative z-10 flex items-center justify-center gap-2.5">
        {loading ? (
          <>
            <span className="w-5 h-5 rounded-full border-2 border-white/30 border-t-white animate-spin" />
            {t('search.loading')}
          </>
        ) : children}
      </span>
    </button>
  );
}

/* ═══════════════════ SPOTLIGHT CARD ═══════════════════ */
export function Spotlight({ children, delay = 0 }: { children: ReactNode; delay?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: 50, y: 50 });
  const [hv, setHv] = useState(false);
  /* T21 — com prefers-reduced-motion, o spot não segue o mouse e o
     scale JS fica desligado (o gradiente continua estático, no centro). */
  const reduced = usePrefersReducedMotion();
  return (
    <div ref={ref}
      onMouseMove={(e) => {
        if (reduced || !ref.current) return;
        const r = ref.current.getBoundingClientRect();
        setPos({ x: ((e.clientX - r.left) / r.width) * 100, y: ((e.clientY - r.top) / r.height) * 100 });
      }}
      onMouseEnter={() => setHv(true)} onMouseLeave={() => setHv(false)}
      className="relative animate-[fadeUp_.6s_ease-out_both]" style={{ animationDelay: `${delay}ms` }}>
      <div className="pointer-events-none absolute inset-0 z-20 rounded-2xl transition-opacity duration-300"
        style={{ opacity: hv ? 1 : 0, background: `radial-gradient(420px circle at ${reduced ? 50 : pos.x}% ${reduced ? 50 : pos.y}%, var(--gold-bg), transparent 55%)` }} />
      <div className={`transition-transform duration-500 ease-[cubic-bezier(.16,1,.3,1)] ${hv && !reduced ? 'scale-[1.005]' : 'scale-100'}`}>
        {children}
      </div>
    </div>
  );
}

/* ═══════════════════ RELOGIO DE BUSCA (Q18) ═══════════════════ */
/* Skeleton sozinho por até 5 min é indistinguível de 'travou': relógio
   de decorrido + teto esperado. Remonta a cada busca (render só no
   estado loading). */
function ElapsedClock() {
  const [elapsed, setElapsed] = useState(0);
  const { t } = useI18n();
  useEffect(() => {
    const started = Date.now();
    const id = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, []);
  const min = Math.floor(elapsed / 60);
  const sec = elapsed % 60;
  return (
    <span className="tabular-nums" style={{ color: 'var(--ink)' }}>
      {min > 0 ? `${min}min ` : ''}{sec}s {t('loading.elapsed')}
    </span>
  );
}

/* ═══════════════════════════ PAGE ═══════════════════════════ */
type ApiHealth = 'checking' | 'online' | 'offline';

export default function Home() {
  const { t } = useI18n();
  const [theme, setTheme] = useState<Theme>(readInitialTheme);
  const [origin, setOrigin] = useState('');
  const [destination, setDestination] = useState('');
  /* Q14/FE-2 — SSR neutro (''): o build estático não sabe qual é 'hoje';
     o effect pós-mount aplica a data de hoje. Como SSR e cliente começam
     do mesmo '', não há mismatch de hidratação. */
  const [departureDate, setDepartureDate] = useState('');
  const [returnDate, setReturnDate] = useState('');
  const [roundTrip, setRoundTrip] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [canceled, setCanceled] = useState(false);
  const [results, setResults] = useState<Trip[]>([]);
  const [total, setTotal] = useState(0);
  const [returnResults, setReturnResults] = useState<Trip[]>([]);
  const [returnTotal, setReturnTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(10);
  const [sort, setSort] = useState('price');
  /* T10/T18 — passageiros da busca (1..9; default 1 = comportamento antigo
     exato: a chave de cache só muda, aditivamente, com >1). */
  const [passengers, setPassengers] = useState(1);
  const [companyFilter, setCompanyFilter] = useState('');
  /* T19 — chips de buscas salvas (localStorage; teto 8; re-executa em 1
     clique). Estado em memória: storage bloqueado (modo privado) segue
     valendo na sessão, padrão do tema. */
  const [favorites, setFavorites] = useState<SavedSearch[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const resultsRef = useRef<HTMLDivElement>(null);
  /* Q18/W-1 — a badge 'Sistema online' era decorativa: agora sonda a API
     (GET /api/health via rewrite — payload mínimo) e mostra 'indisponível'
     quando não alcança. Antes era /api/cities: ~515KB por load só para
     checar res.ok. */
  const [apiHealth, setApiHealth] = useState<ApiHealth>('checking');

  /* P5/ST-2 — busca progressiva: lotes parciais (SSE) substituem o
     skeleton enquanto o stream corre; 'done' aplica o payload final. */
  const [streamResults, setStreamResults] = useState<Trip[]>([]);
  /* Evento `start` do stream ({ deadline_s }): o prazo global que o
     servidor reservou para a busca — a região de loading (aria-live)
     mostra a previsão ("até N min") enquanto aguarda o 1º resultado.
     Null quando o backend não emite o evento (contrato antigo). */
  const [streamDeadlineS, setStreamDeadlineS] = useState<number | null>(null);
  /* P5/ST-2 — a busca estourou o teto de 5 min (distinto de 'falhou'):
     a seção de volta mostra a mensagem específica de timeout. */
  const [searchTimedOut, setSearchTimedOut] = useState(false);

  useEffect(() => {
    /* Q14/FE-2 — aplica 'hoje' só após a hidratação. O build estático não
       conhece a data atual, então o SSR renderiza '' (neutro) e o effect
       preenche. O react-hooks/set-state-in-effect é um false positive neste
       caso: a inicialização pós-mount de um valor client-only é o padrão
       recomendado para evitar o mismatch (react.dev/learn).
       T18 — deep-link/reload: o card parte do location.search (novo = vazio,
       e a data volta a ser 'hoje', como antes).
       T19 — busca persistida no navegador (guarda de modo privado interna). */
    /* eslint-disable react-hooks/set-state-in-effect */
    const u = parseUrlState(window.location.search);
    setOrigin(u.origin);
    setDestination(u.destination);
    setSort(u.sort);
    setPassengers(u.passengers);
    setDepartureDate(u.date || toISODate(new Date()));
    setFavorites(loadFavorites());
    /* eslint-enable react-hooks/set-state-in-effect */
  }, []);

  /* T18 — espelha o estado do card na URL (history.replaceState, sem nova
     entrada de navegação): reload/deep-link reconstroem a busca. Defaults
     (sort 'price', 1 passageiro, campos vazios) não poluem a URL. */
  useEffect(() => {
    applyUrlState(serializeUrlState({ origin, destination, date: departureDate, sort, passengers }));
  }, [origin, destination, departureDate, sort, passengers]);

  useEffect(() => {
    /* W-1 — sonda de saúde leve: GET /api/health → 200 {"status":"ok"}; só
       lê res.ok, não importa o payload (o endpoint não tem outro
       consumidor no front). */
    let disposed = false;
    fetch('/api/health')
      .then((res) => { if (!disposed) setApiHealth(res.ok ? 'online' : 'offline'); })
      .catch(() => { if (!disposed) setApiHealth('offline'); });
    return () => { disposed = true; };
  }, []);

  /* P32 — cancelamento explícito + preempção de pedido anterior */
  const abortRef = useRef<AbortController | null>(null);
  const timeoutRef = useRef<number | null>(null);
  /* P5/ST-2 — EventSource ativo da busca em curso (SSE não aceita signal). */
  const streamRef = useRef<EventSource | null>(null);
  const cancelSearch = useCallback(() => {
    abortRef.current?.abort();
    /* SSE: close() não dispara callback nenhum — finalizar o cancelamento
       aqui. No caminho POST, o abort dispara o catch (idempotente). */
    streamRef.current?.close();
    streamRef.current = null;
    if (timeoutRef.current !== null) {
      window.clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
    if (abortRef.current !== null) {
      abortRef.current = null;
      setCanceled(true);
      setStreamResults([]);
      setStreamDeadlineS(null);
      setLoading(false);
    }
    /* Setters do useState (estáveis): dependências explícitas para o
       React Compiler preservar a memoização (preserve-manual-memoization). */
  }, [setCanceled, setStreamResults, setStreamDeadlineS, setLoading]);

  /* WEB-F2 — unmount: fecha stream em voo, aborta o POST pendente e
     limpa o timer de 5 min (evita callbacks num componente desmontado). */
  useEffect(
    () => () => {
      streamRef.current?.close();
      abortRef.current?.abort();
      if (timeoutRef.current !== null) window.clearTimeout(timeoutRef.current);
    },
    []
  );

  /* theme: aplica o atributo em <html> sempre que o tema muda. O estado já
     vem do readInitialTheme (initialization no render), então o effect só
     sincroniza o DOM — sem setState em cascata. */
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);
  const toggleTheme = () => {
    const next: Theme = theme === 'light' ? 'dark' : 'light';
    setTheme(next);
    /* Q16b — storage bloqueado (modo privado) faz setItem lançar: o toggle
       segue funcionando em memória mesmo sem persistência. */
    try {
      localStorage.setItem('theme', next);
    } catch {
      /* sem persistência disponível: mantém o tema apenas nesta sessão */
    }
  };

  /* ESC */
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && results.length === 0 && !loading) {
        setOrigin(''); setDestination(''); setPage(1); setResults([]); setError(null);
        /* Q15/CR-7 — resetar o estado de busca junto: sem isso, após uma
           busca vazia o ESC deixa a tela 'sem resultados' com cidades em
           branco (hasSearched ainda true). */
        setHasSearched(false); setCanceled(false);
        setStreamResults([]); setSearchTimedOut(false);
      }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [loading, results]);

  const swapCities = () => { setOrigin(destination); setDestination(origin); };
  const toggleRoundTrip = () => {
    setRoundTrip(!roundTrip);
    if (!roundTrip && departureDate) setReturnDate(departureDate); else setReturnDate('');
  };

  /* T19 — re-execução de busca salva: o fetch carrega os PRÓPRIOS valores
     do chip (o setState é assíncrono; sem isso, a busca sairia com o card
     ainda no estado antigo). */
  const fetchTrips = async (
    pageO?: number,
    sortO?: string,
    compO?: string,
    searchO?: { origin: string; destination: string; date: string; returnDate?: string; passengers?: number }
  ) => {
    const tp = pageO ?? page, ts = sortO ?? sort, tc = compO ?? companyFilter;
    const s = searchO ?? { origin, destination, date: departureDate, returnDate };
    const pax = searchO?.passengers ?? passengers;
    const first = tp === 1;
    if (first) {
      setLoading(true);
      setTimeout(() => resultsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120);
    }
    setError(null);
    setCanceled(false);
    setSearchTimedOut(false);
    setStreamResults([]);
    setStreamDeadlineS(null);
    setPage(tp); setSort(ts); setCompanyFilter(tc);

    /* P32 — aborta pedido pendente (POST) e o stream ativo (SSE) e
       registra o novo (cancel + timeout 5 min). */
    abortRef.current?.abort();
    streamRef.current?.close();
    streamRef.current = null;
    const controller = new AbortController();
    abortRef.current = controller;
    /* WEB-F1 — captura local do stream DESTA busca: o timer de 5 min
       fecha apenas o stream a que pertence e nunca o `streamRef.current`
       (que pode já ser o stream da busca nova). */
    let ownStream: EventSource | null = null;
    let timedOut = false;
    /* Erro transitório do stream (falha de rede/5xx): contagem de
       retries DESTA busca — esgotados, o fallback POST entra. */
    let streamTransientRetries = 0;
    /* WEB-F1 — limpa o timer da busca preempida antes de sobrescrever a
       referência: ele nunca pode matar o stream da busca nova. */
    if (timeoutRef.current !== null) window.clearTimeout(timeoutRef.current);
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
      /* SSE não tem abort: corta o stream DESTA busca (referência local). */
      ownStream?.close();
      if (streamRef.current === ownStream) streamRef.current = null;
      /* Teto de 5 min: finaliza como o timeout de sempre (mensagem
         honesta em pt-BR, estados zerados). */
      if (abortRef.current === controller) {
        abortRef.current = null;
        setSearchTimedOut(true);
        setError(t('error.timeout'));
        setResults([]); setTotal(0);
        setReturnResults([]); setReturnTotal(0);
        setStreamResults([]);
        setLoading(false);
      }
    }, SEARCH_TIMEOUT_MS);
    timeoutRef.current = timeoutId;

    /* Limpeza de fim de pedido — espelha o finally do POST (só o pedido
       mais recente zera loading; o preempto não mexe no estado novo). */
    const settleLifecycle = () => {
      const isCurrent = abortRef.current === controller;
      window.clearTimeout(timeoutId);
      if (timeoutRef.current === timeoutId) timeoutRef.current = null;
      if (isCurrent) {
        abortRef.current = null;
        setLoading(false);
      }
    };

    const applyData = (data: SearchResponse) => {
      setStreamResults([]);
      if (data.error) {
        setError(data.error);
        setResults([]); setTotal(0);
        setReturnResults([]); setReturnTotal(0);
      } else {
        setResults(data.routes ?? []);
        setTotal(data.total ?? 0);
        setReturnResults(data.return_routes ?? []);
        setReturnTotal(data.return_total ?? 0);
      }
      settleLifecycle();
    };

    /* Fallback de hoje: POST /api/search (rewrite relativo, Q27/FE-3).
       Mantido intacto — o streaming é um aprimoramento, não uma troca. */
    const postSearch = async () => {
      try {
        const body: SearchBody = { origin: s.origin, destination: s.destination, date: s.date };
        if (s.returnDate) body.return_date = s.returnDate;
        /* T10 — só envia com >1 (ausente = 1 pax, contrato antigo exato). */
        if (pax > 1) body.passengers = pax;
        const params = new URLSearchParams({
          page: String(tp),
          pageSize: String(pageSize),
          sort: ts,
        });
        if (tc) params.set('filterCompany', tc);
        const res = await fetch(`/api/search?${params.toString()}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (!res.ok) {
          /* Q19 — usa a mensagem honesta do backend quando ele devolve um
             corpo JSON com `error`; senão, mensagem genérica. */
          let serverMessage = t('error.server');
          try {
            const errData: { error?: string } = await res.json();
            if (errData.error) serverMessage = errData.error;
          } catch {
            /* resposta sem corpo JSON: mantém a mensagem genérica */
          }
          throw new Error(serverMessage);
        }
        const data: SearchResponse = await res.json();
        applyData(data);
      } catch (e: unknown) {
        if (controller.signal.aborted) {
          if (timedOut) {
            /* O callback do timeout já finalizou (setError/clear/lifecycle). */
          } else if (abortRef.current === controller) {
            // P32 — o usuário clicou em "Cancelar busca": sem erro, só estado de cancelado.
            setCanceled(true);
            setStreamResults([]);
          }
          // Pedido preempito por busca nova não muda nada (o novo fetch rege a UI).
        } else {
          /* Q19 — 'Failed to fetch' (TypeError do fetch) vira a mensagem de
             rede; erros lançados acima (resposta do backend) já trazem a
             mensagem honesta. */
          const message =
            e instanceof TypeError ? t('error.network')
            : e instanceof Error ? e.message
            : t('error.generic');
          setError(message);
          setResults([]); setTotal(0);
          setReturnResults([]); setReturnTotal(0);
          setStreamResults([]);
        }
        if (!controller.signal.aborted || timedOut) settleLifecycle();
      }
    };

    /* P5/ST-2 — progressivo: EventSource no GET /api/search/stream (P4).
       Eventos:
         * `start`   → {"deadline_s": N} (aditivo; backend antigo não emite)
                       — previsão na região de loading (aria-live);
         * `partial` → { source, routes } por fonte (lotes substituem o
           skeleton enquanto o stream corre);
         * `done`    → payload final IDÊNTICO ao POST /api/search;
         * `error`   → evento do servidor (data JSON {"error": msg}) mostra a
                       mensagem (mesma do POST) SEM fallback — o pipeline do
                       backend já falhou; falha de TRANSPORTE (data vazia,
                       ex.: backend antigo sem o endpoint) → retry transitório
                       1-2x (backoff 500/1500ms) e, esgotado, fallback POST.
       Sem EventSource (jsdom, browsers antigos) → POST direto. */
    const openStream = () => {
      if (typeof EventSource === 'undefined') {
        void postSearch();
        return;
      }
      const params = new URLSearchParams({
        origin: s.origin,
        destination: s.destination,
        date: s.date,
        page: String(tp),
        pageSize: String(pageSize),
        sort: ts,
      });
      if (s.returnDate) params.set('return_date', s.returnDate);
      if (tc) params.set('filterCompany', tc);
      /* T10 — só entra no query com >1 (ausente = 1 pax, contrato antigo). */
      if (pax > 1) params.set('passengers', String(pax));
      const es = new EventSource(`/api/search/stream?${params.toString()}`);
      streamRef.current = es;
      ownStream = es;
      let settled = false;
      const settle = (fn: () => void) => {
        if (settled) return;
        settled = true;
        es.close(); // impede o auto-reconnect do EventSource
        if (streamRef.current === es) streamRef.current = null;
        fn();
      };
      es.addEventListener('partial', (ev) => {
        if (settled) return;
        const raw = (ev as MessageEvent).data;
        if (!raw) return;
        try {
          const parsed: unknown = JSON.parse(raw);
          if (isRouteBatch(parsed) && parsed.routes.length > 0) {
            setStreamResults((prev) => mergeStreamRoutes(prev, parsed.routes));
          }
        } catch (err) {
          /* Lote malformado: ignora (o evento final done/error rege), mas
             documenta — não engolir em silêncio. */
          console.warn('FindBus: lote partial malformado do SSE', err);
        }
      });
      /* `start` (aditivo — backend antigo não emite): {"deadline_s": N} é o
         prazo global que o servidor reservou para a busca. A região de
         loading (aria-live) passa a mostrar a previsão "até N min" em vez
         do texto genérico de aguarda. Ausente/inválido → comportamento
         antigo intacto. */
      es.addEventListener('start', (ev) => {
        if (settled) return;
        const raw = (ev as MessageEvent).data;
        if (!raw) return;
        try {
          const parsed = JSON.parse(raw) as { deadline_s?: unknown };
          if (typeof parsed.deadline_s === 'number' && Number.isFinite(parsed.deadline_s) && parsed.deadline_s > 0) {
            setStreamDeadlineS(parsed.deadline_s);
          }
        } catch (err) {
          console.warn('FindBus: evento start do SSE malformado', err);
        }
      });
      es.addEventListener('done', (ev) => {
        if (settled) return;
        settle(() => {
          let data: SearchResponse;
          try {
            data = JSON.parse((ev as MessageEvent).data ?? '{}') as SearchResponse;
          } catch {
            setError(t('error.generic'));
            setResults([]); setTotal(0);
            setReturnResults([]); setReturnTotal(0);
            setStreamResults([]);
            settleLifecycle();
            return;
          }
          applyData(data);
        });
      });
      es.addEventListener('error', (ev) => {
        if (settled) return;
        const raw = (ev as MessageEvent).data;
        if (raw) {
          /* `error` do P4 ({"error": msg}) — mesma mensagem do POST. */
          let message = t('error.generic');
          try {
            const parsed = JSON.parse(raw) as { error?: string };
            if (parsed.error) message = parsed.error;
          } catch {
            /* mantém a mensagem genérica */
          }
          settle(() => {
            setError(message);
            setResults([]); setTotal(0);
            setReturnResults([]); setReturnTotal(0);
            setStreamResults([]);
            settleLifecycle();
          });
        } else {
          /* Erro TRANSITÓRIO de transporte (falha de rede / 5xx / endpoint
             que derrubou a conexão): retry 1-2x no próprio stream, com
             backoff curto, ANTES de cair no fallback POST de sempre.
             Erro PERMANENTE (evento `error` com data acima) e cancel/timeout
             não chegam aqui — seguem o caminho de hoje. */
          if (controller.signal.aborted) return; // cancel/timeout já tratou
          if (streamTransientRetries < STREAM_TRANSIENT_RETRIES) {
            streamTransientRetries += 1;
            const backoffMs = STREAM_RETRY_BACKOFF_MS[streamTransientRetries - 1];
            settle(() => {
              /* O guard `aborted` re-checa no disparo: uma busca nova (ou o
                 teto de 5 min) já abortou este controller → o retry morre
                 aqui, sem abrir stream de uma busca morta. */
              window.setTimeout(() => {
                if (controller.signal.aborted) return;
                openStream();
              }, backoffMs);
            });
            return;
          }
          /* Retries esgotados (ou 1º erro já esgotou a cota): o POST de
             hoje é o fallback — sem regressão. */
          settle(() => {
            if (controller.signal.aborted) return; // cancel/timeout já tratou
            void postSearch();
          });
        }
      });
    };

    openStream();
  };

  /* Q16/FE-8 — volta antes de (ou na mesma data de) ida é bloqueada na
     busca (botão desabilitado + atalho impedido), não só avisada. */
  const returnBeforeDeparture =
    roundTrip && departureDate !== '' && returnDate !== '' &&
    new Date(returnDate) <= new Date(departureDate);

  const handleSearch = () => {
    if (!origin || !destination) { setError(t('search.errorOriginDestination')); return; }
    if (!departureDate) { setError(t('search.errorDepartureDate')); return; }
    if (returnBeforeDeparture) {
      setError(t('search.errorReturnBefore'));
      return;
    }
    /* T19 — busca vira chip (dedupe + teto 8 na lib; storage bloqueado só
       persiste em memória — o chip continua re-execuando na sessão). */
    const fav: SavedSearch = {
      origin,
      destination,
      date: departureDate,
      sort,
      passengers,
      ...(roundTrip && returnDate ? { return_date: returnDate } : {}),
    };
    const nextFavs = withFavorite(favorites, fav);
    setFavorites(nextFavs);
    saveFavorites(nextFavs);
    setPage(1); setHasSearched(true); fetchTrips(1, sort, companyFilter);
  };

  /* T19 — re-execução em 1 clique: aplica as cidades/datas/ordenação/
     passageiros do chip NO card e busca com os PRÓPRIOS valores do chip
     (override no fetch, sem esperar o ciclo de estado assíncrono). */
  const runFavorite = (fav: SavedSearch) => {
    setOrigin(fav.origin);
    setDestination(fav.destination);
    setDepartureDate(fav.date);
    setReturnDate(fav.return_date ?? '');
    setRoundTrip(Boolean(fav.return_date));
    setSort(fav.sort);
    setPassengers(fav.passengers);
    setCompanyFilter('');
    setPage(1);
    setHasSearched(true);
    fetchTrips(
      1,
      fav.sort,
      '',
      {
        origin: fav.origin,
        destination: fav.destination,
        date: fav.date,
        returnDate: fav.return_date,
        passengers: fav.passengers,
      }
    );
  };
  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>) => { if (e.key === 'Enter') { e.preventDefault(); handleSearch(); } };

  const hasResults = !loading && !error && results.length > 0;
  const isEmpty = !loading && !error && results.length === 0 && hasSearched;
  const isIdle = !loading && !error && results.length === 0 && !hasSearched;
  const showReturnSection = Boolean(returnDate) && (loading || hasSearched);

  const returnDateLabel = returnDate
    ? new Date(`${returnDate}T00:00:00`).toLocaleDateString('pt-BR')
    : '';

  return (
    <div className="min-h-screen antialiased relative overflow-x-hidden transition-colors duration-500"
      style={{ background: 'var(--bg)', color: 'var(--ink)' }}>

      {/* Q21 — metadados de documento (lang em _document.tsx, favicon em public/). */}
      <Head>
        <title>FindBus — compare passagens de ônibus e economize</title>
        <meta name="description" content="Busca grátis de passagens de ônibus: compare preços de diversas operadoras e encontre a rota mais barata, com escala quando compensa. A compra acontece no site da operadora." />
        <meta property="og:title" content="FindBus — compare passagens de ônibus e economize" />
        <meta property="og:description" content="Busca grátis de passagens de ônibus, com rota direta ou com escala mais barata. A compra acontece no site da operadora." />
        <meta property="og:type" content="website" />
        <meta name="theme-color" content="#0c0f14" />
      </Head>

      {/* ── AMBIENT ── */}
      <div className="fixed inset-0 pointer-events-none z-0">
        <div className="absolute -top-40 -right-40 w-[600px] h-[600px] rounded-full blur-[130px]" style={{ background: 'var(--ambient-1)' }} />
        <div className="absolute top-1/4 -left-40 w-[500px] h-[500px] rounded-full blur-[120px]" style={{ background: 'var(--ambient-2)' }} />
        <div className="absolute bottom-0 right-1/3 w-[700px] h-[500px] rounded-full blur-[150px]" style={{ background: 'var(--ambient-1)' }} />
      </div>
      <div aria-hidden className="fixed inset-0 pointer-events-none z-0 mix-blend-overlay"
        style={{
          opacity: 'var(--overlay-grain)',
          backgroundImage: `url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 200 200'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='3' stitchTiles='stitch'/></filter><rect width='100%' height='100%' filter='url(%23n)' opacity='0.55'/></svg>")`,
        }} />

      <main className="relative z-10 max-w-5xl mx-auto px-5 md:px-8 pt-8 md:pt-10 pb-20">

        {/* ── HEADER ── */}
        <header className="flex items-center justify-between mb-12 animate-[fadeUp_.7s_ease-out]">
          <div className="flex items-center gap-3">
            {/* L1 — logo da casa (arte do usuário): variante segue o tema por
                [data-theme] no globals.css (mesmo padrão W-2 do toggle — sem
                estilo inline derivado de state, SSR/hidratação idênticos).
                O nome da marca vai no wordmark ao lado, logo alt="" (decorativo).
                <img> puro de propósito (sem next/image): a casa não usa o
                optimizer (CSP img-src 'self' intacta) e a troca por tema é
                display:none CSS-puro — o wrapper do next/image quebraria a
                sobreposição 1:1 das duas variantes. */}
            <div className="w-11 h-11">
              {/* eslint-disable-next-line @next/next/no-img-element -- L1: ver comentário acima */}
              <img src="/logo/findbus-logo-preto.png" alt=""
                className="logo-brand-light w-11 h-11 object-contain" width={44} height={44} />
              {/* eslint-disable-next-line @next/next/no-img-element -- L1: ver comentário acima */}
              <img src="/logo/findbus-logo-branco.png" alt=""
                className="logo-brand-dark w-11 h-11 object-contain" width={44} height={44} />
            </div>
            <div>
              <p className="text-[18px] font-semibold tracking-tight leading-none">FindBus</p>
              <p className="text-[16px] tracking-[0.18em] uppercase mt-1.5" style={{ color: 'var(--muted)' }}>{t('home.subtitle')}</p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {/* M1 — monitor ao vivo (página /monitor: 3 painéis —
                provedores, buscas recentes por fonte e eventos do
                stealth). Link discreto no header, padrão do nav do
                rodapé (next/link — regra @next/next/no-html-link-for-
                pages); a aria-label completa o texto "Monitor" com o
                contexto (home.monitorAria). */}
            <Link
              href="/monitor"
              aria-label={t('home.monitorAria')}
              className="px-3.5 py-2 rounded-full text-[15px] tracking-wide font-medium transition-colors underline-offset-4 hover:underline"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}
            >
              {t('home.monitor')}
            </Link>
            {/* P5/PD-2 — seletor de idioma no topo (pt/en, persiste em localStorage). */}
            <LanguageSelector />
            {/* Q18/W-1 — a badge agora reflete o estado real da API (GET /api/health). */}
            <div className="hidden sm:flex items-center gap-2.5 px-4 py-2 rounded-full"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)', backdropFilter: 'blur(12px)' }}>
              <span className="relative flex w-2 h-2">
                {apiHealth === 'online' && (
                  <span className="absolute inset-0 rounded-full animate-ping opacity-60" style={{ background: 'var(--success)' }} />
                )}
                <span className="relative w-2 h-2 rounded-full" style={{
                  background: apiHealth === 'online' ? 'var(--success)' : apiHealth === 'offline' ? 'var(--danger)' : 'var(--muted)',
                }} />
              </span>
              <span className="text-[16px] tracking-wide font-medium" style={{ color: 'var(--ink-3)' }}>
                {apiHealth === 'online' ? t('health.online') : apiHealth === 'offline' ? t('health.offline') : t('health.checking')}
              </span>
            </div>

            <button
              onClick={toggleTheme}
              aria-label={t('theme.toggleAria')}
              className="theme-toggle relative w-11 h-11 rounded-full grid place-items-center overflow-hidden transition-colors duration-300 hover:scale-105 active:scale-95"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
            >
              {/* W-2 — visibilidade/rotação dos ícones guiadas por [data-theme]
                  no globals.css (o boot script do _document já resolveu o tema
                  antes da 1ª pintura). Sem estilo inline derivado do state
                  `theme` ⇒ SSR e hidratação renderizam idêntico (sem warning)
                  e não há flash de ícone errado para usuário dark. */}
              <div className="theme-icon theme-icon-moon" aria-hidden>
                <Moon s={18} />
              </div>
              <div className="theme-icon theme-icon-sun" aria-hidden>
                <Sun s={18} />
              </div>
            </button>
          </div>
        </header>

        {/* ── TITLE ── */}
        <div className="mb-10 max-w-2xl animate-[fadeUp_.7s_ease-out_.08s_both]">
          <div className="flex items-center gap-3 mb-5">
            <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--gold)' }}>{t('hero.kicker')}</span>
          </div>
          <h1 className="text-[2.4rem] md:text-[3.4rem] font-semibold leading-[1.04] tracking-[-0.035em]">
            {t('hero.titleA')}
            <br />
            <span className="font-light italic" style={{ color: 'var(--muted)' }}>{t('hero.titleB')}</span>
          </h1>
          <p className="mt-5 text-[17px] max-w-md leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>
            {t('hero.subtitle')}
          </p>
        </div>

        {/* ── SEARCH CARD ── */}
        <div className="relative animate-[fadeUp_.8s_ease-out_.16s_both]">
          <div className="absolute -inset-[1px] rounded-[27px] blur-[2px] pointer-events-none"
            style={{ background: 'linear-gradient(to bottom, var(--gold-border), transparent 45%)' }} />
          <div className="relative rounded-[26px] overflow-hidden transition-colors duration-500"
            style={{ background: 'var(--surface)', border: '1px solid var(--line)', boxShadow: 'var(--shadow-card)' }}>
            <div className="absolute top-0 inset-x-0 h-px" style={{ background: 'linear-gradient(to right, transparent, var(--gold), transparent)' }} />

            <div className="relative p-6 md:p-8 lg:p-10" onKeyDown={onKey}>
              <div className="flex items-center justify-between mb-8 flex-wrap gap-3">
                <div className="flex items-center gap-2.5">
                  <Sparkles s={16} />
                  <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('search.kicker')}</span>
                </div>
                <button type="button" role="switch" aria-checked={roundTrip} onClick={toggleRoundTrip} className="group flex items-center gap-3">
                  <span className="text-[16px] tracking-[0.12em] uppercase font-medium transition-colors"
                    style={{ color: roundTrip ? 'var(--ink)' : 'var(--muted)' }}>{t('search.roundTrip')}</span>
                  <div aria-hidden className="relative w-12 h-[26px] rounded-full transition-colors duration-300"
                    style={{ background: roundTrip ? 'var(--btn-bg)' : 'var(--line)' }}>
                    <div className="absolute top-[3px] w-5 h-5 rounded-full transition-all duration-300"
                      style={{ left: roundTrip ? '25px' : '3px', background: roundTrip ? 'var(--gold)' : 'var(--surface)' }} />
                  </div>
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] gap-3 items-center mb-4">
                <CityInput label={t('search.origin')} value={origin} onChange={(v: string) => setOrigin(v)} placeholder={t('search.originPlaceholder')} icon={<MapPinFill />} />
                <button type="button" onClick={swapCities} aria-label={t('search.swapAria')}
                  className="w-12 h-12 mx-auto md:mx-0 rounded-full grid place-items-center transition-all duration-500 ease-[cubic-bezier(.16,1,.3,1)] hover:rotate-180
                    bg-[var(--surface-2)] border border-[var(--line)] text-[var(--ink)]
                    hover:bg-[var(--btn-bg)] hover:border-[var(--btn-bg)] hover:text-[var(--gold)]">
                  <Swap s={18} />
                </button>
                <CityInput label={t('search.destination')} value={destination} onChange={(v: string) => setDestination(v)} placeholder={t('search.destinationPlaceholder')} icon={<MapPin />} />
              </div>

              <div className={`grid grid-cols-1 ${roundTrip ? 'md:grid-cols-2' : ''} gap-4`}>
                {/* Q17 — calendário livre (input type="date") + atalhos; Q16 —
                   a volta não pode cair antes da ida (minDate). */}
                <DateGrid
                  onDateSelect={setDepartureDate}
                  selectedDate={departureDate}
                  label={t('date.departure')}
                  minDate={toISODate(new Date())}
                  /* T20 — barra de min-preço por dia (só a grade de IDA; a de
                     volta segue como antes — a janela de preços vale para a
                     data que o usuário está escolhendo agora). */
                  priceRange={origin && destination ? { origin, destination } : null}
                />
                {roundTrip && (
                  <div className="animate-[fadeUp_.4s_ease-out]">
                    <DateGrid onDateSelect={setReturnDate} selectedDate={returnDate} label={t('date.return')} disabled={!departureDate} minDate={departureDate || undefined} />
                  </div>
                )}
              </div>

              {roundTrip && departureDate && returnDate && new Date(returnDate) <= new Date(departureDate) && (
                <p className="text-[16px] mt-3 flex items-center gap-2 animate-[fadeUp_.3s]" style={{ color: 'var(--danger)' }}>
                  <Alert s={15} /> {t('search.returnAfterDeparture')}
                </p>
              )}

              {/* T10/T18 — nº de passageiros (1..9). Default 1 = comportamento
                 antigo exato; com >1, a busca usa chave de cache própria
                 (aditivo _pN) e repassa às BFFs que aceitam. O valor entra
                 na URL espelhada (T18) quando difere de 1. */}
              <div className="mt-5 flex items-center gap-2.5">
                <Users s={15} />
                <label htmlFor="findbus-passengers" className="text-[15px] font-medium" style={{ color: 'var(--muted)' }}>
                  {t('search.passengers')}
                </label>
                <select
                  id="findbus-passengers"
                  aria-label={t('search.passengersAria')}
                  value={passengers}
                  onChange={(e) => setPassengers(Number(e.target.value))}
                  className="appearance-none rounded-lg px-3 py-1.5 text-[15px] font-medium cursor-pointer transition-colors focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)]"
                  style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}
                >
                  {Array.from({ length: 9 }, (_, i) => i + 1).map((n) => (
                    <option key={n} value={n}>{n}</option>
                  ))}
                </select>
              </div>

              {/* Q20 — copy honesta: o FindBus não vende e não parcela;
                 ele compara e a compra acontece no site da operadora. */}
              <div className="mt-6 pt-5 flex flex-wrap items-center gap-x-6 gap-y-2.5 text-[16px]"
                style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
                <span className="flex items-center gap-2"><Route s={15} /> {t('feature.direct')}</span>
                <span className="flex items-center gap-2"><Zap s={15} /> {t('feature.fast')}</span>
                <span className="flex items-center gap-2"><Shield s={15} /> {t('feature.free')}</span>
                <span className="flex items-center gap-2"><Coins s={15} /> {t('feature.operator')}</span>
              </div>

              <MagneticButton onClick={handleSearch} disabled={!origin || !destination || loading || returnBeforeDeparture} loading={loading}>
                <Search s={17} />
                <span>{t('search.button')}</span>
                <span className="hidden sm:flex items-center gap-1 px-2 py-0.5 rounded-md text-[14px] opacity-60"
                  style={{ border: '1px solid currentColor' }}>
                  <Kbd s={12} /> ⏎
                </span>
              </MagneticButton>

              {/* P32 — cancelamento explícito enquanto a busca roda (até 5 min) */}
              {loading && (
                <button type="button" onClick={cancelSearch}
                  className="mt-4 w-full flex items-center justify-center gap-2 py-2.5 rounded-xl text-[15px] font-medium transition-colors
                    bg-[var(--surface-2)] border border-[var(--line)] text-[var(--ink)]
                    hover:border-[var(--gold-border)] hover:text-[var(--gold)]">
                  <XMark s={14} />
                  {t('search.cancel')}
                </button>
              )}
            </div>
          </div>
        </div>

        {/* ── T19 — BUSCAS SALVAS (chips; 1 clique re-executa a busca) ──
           Persistem em localStorage (guarda de modo privado na lib); até 8,
           mais recente primeiro; oculto quando não há busca salva. */}
        {favorites.length > 0 && (
          <section aria-label={t('favorites.title')} className="mt-6 animate-[fadeUp_.5s_ease-out]">
            <div className="flex items-center gap-2.5 mb-3">
              <Star s={14} />
              <span className="text-[14px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
                {t('favorites.title')}
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              {favorites.map((f) => {
                const chip = t('favorites.chip', {
                  o: f.origin,
                  d: f.destination,
                  date: `${f.date.slice(8, 10)}/${f.date.slice(5, 7)}`,
                });
                const extras = [
                  f.return_date ? t('favorites.roundTrip') : null,
                  f.passengers > 1 ? t('favorites.pax', { n: f.passengers }) : null,
                ].filter((x): x is string => x !== null);
                return (
                  <button
                    key={favoriteSignature(f)}
                    type="button"
                    onClick={() => runFavorite(f)}
                    title={t('favorites.hint')}
                    aria-label={t('favorites.aria', { o: f.origin, d: f.destination })}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full text-[14px] font-medium transition-all duration-300 hover:scale-[1.02] active:scale-95"
                    style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}
                  >
                    <span>{chip}</span>
                    {extras.length > 0 && (
                      <span className="text-[12px] font-semibold" style={{ color: 'var(--muted)' }}>
                        {extras.join(' · ')}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {/* ── ERROR ── */}
        {error && (
          <div role="alert" className="mt-5 rounded-2xl p-5 flex items-start gap-3 animate-[fadeUp_.4s]"
            style={{ background: 'var(--danger-bg)', border: '1px solid var(--danger)' }}>
            <div className="w-9 h-9 rounded-full grid place-items-center shrink-0"
              style={{ background: 'var(--danger)', color: 'var(--surface)' }}>
              <Alert s={16} />
            </div>
            <div>
              <p className="text-[16px] font-medium" style={{ color: 'var(--danger)' }}>{t('error.header')}</p>
              <p className="text-[16px] mt-0.5 opacity-80" style={{ color: 'var(--danger)' }}>{error}</p>
            </div>
          </div>
        )}

        {/* ── RESULTS HEADER + LIST ── */}
        <div ref={resultsRef} className="scroll-mt-6">
          {hasResults && (
            <>
              <div className="mt-12 mb-7 animate-[fadeUp_.6s]">
                <div className="flex items-end justify-between flex-wrap gap-4">
                  <div>
                    <div className="flex items-center gap-2.5 mb-2">
                      <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} />
                      <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('results.title')}</span>
                    </div>
                    <h2 className="text-[2rem] md:text-[2.6rem] font-semibold tracking-[-0.03em] leading-none flex items-baseline gap-2 flex-wrap">
                      <AnimatedNumber value={total} />
                      <span className="font-light italic text-[0.7em]" style={{ color: 'var(--muted)' }}>
                        {total === 1 ? t('results.ticket') : t('results.tickets')}
                      </span>
                    </h2>
                    <p className="text-[16px] mt-2 flex items-center gap-2 flex-wrap" style={{ color: 'var(--ink-3)' }}>
                      <span className="flex items-center gap-1.5"><MapPinFill s={14} /> {origin}</span>
                      <ArrowR s={13} />
                      <span className="flex items-center gap-1.5"><MapPin s={14} /> {destination}</span>
                      <span className="opacity-40">·</span>
                      <span className="flex items-center gap-1.5"><Calendar s={14} /> {new Date(departureDate + 'T00:00:00').toLocaleDateString('pt-BR')}</span>
                    </p>
                  </div>

                  <div className="flex items-center gap-2 flex-wrap">
                    <div className="relative">
                      <select value={sort} aria-label={t('page.ariaSort')}
                        onChange={(e) => { setSort(e.target.value); setPage(1); fetchTrips(1, e.target.value, companyFilter); }}
                        className="appearance-none pl-9 pr-9 py-2.5 rounded-xl text-[16px] font-medium cursor-pointer transition-colors focus:outline-none"
                        style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                        <option value="price">{t('sort.price')}</option>
                        <option value="price_desc">{t('sort.priceDesc')}</option>
                        <option value="duration">{t('sort.duration')}</option>
                        <option value="departure">{t('sort.departure')}</option>
                        <option value="departure_desc">{t('sort.departureDesc')}</option>
                        <option value="savings">{t('sort.savings')}</option>
                      </select>
                      <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><SortAZ s={15} /></span>
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><ChevronD s={14} /></span>
                    </div>
                    <div className="relative">
                      <select value={companyFilter} aria-label={t('page.ariaCompany')}
                        onChange={(e) => { setCompanyFilter(e.target.value); setPage(1); fetchTrips(1, sort, e.target.value); }}
                        className="appearance-none pl-9 pr-9 py-2.5 rounded-xl text-[16px] font-medium cursor-pointer transition-colors focus:outline-none"
                        style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                        <option value="">{t('filter.all')}</option>
                        <option value="clickbus">ClickBus</option>
                        <option value="buser">Buser</option>
                        <option value="flixbus">FlixBus</option>
                        <option value="queropassagem">QueroPassagem</option>
                        <option value="deonibus">DeÔnibus</option>
                        <option value="buson">Buson</option>
                        <option value="blablacar">BlaBlaCar</option>
                      </select>
                      <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><Filter s={15} /></span>
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><ChevronD s={14} /></span>
                    </div>
                  </div>
                </div>
              </div>

              {/* T23 — faixa de headline com o mínimo da busca (oculta sem resultados). */}
              <ResultsSummary trips={results} total={total} />

              {/* D1–D5 — dashboard de preço (histórico local T7) da perna
                  IDA O→D, na mesma faixa de headline dos resultados. O
                  componente só monta aqui (hasResults); janela vazia/404/
                  endpoint ausente → ele devolve null (fallback silencioso
                  T20) e nunca quebra a busca. A perna VOLTA fica fora de
                  escopo (mesmo escopo da barra T20 da grade). */}
              <PriceHistory origin={origin} destination={destination} />

              <div className="space-y-3">
                {results.map((route, idx) => (
                  <Spotlight key={routeKey(route)} delay={Math.min(idx * 55, 380)}>
                    <ResultCard trip={route} />
                  </Spotlight>
                ))}
              </div>

              {total > pageSize && (
                <div className="mt-10 pt-7 flex items-center justify-between flex-wrap gap-3" style={{ borderTop: '1px solid var(--line)' }}>
                  <span className="text-[16px] tracking-wide flex items-center gap-2" style={{ color: 'var(--muted)' }}>
                    <Ticket s={15} /> {t('page.label')} <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{page}</span> {t('page.of')} {Math.ceil(total / pageSize)}
                  </span>
                  <div className="flex gap-2">
                    <button disabled={page <= 1}
                      onClick={() => { const p = page - 1; setPage(p); fetchTrips(p, sort, companyFilter); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                      className="px-4 py-2.5 rounded-xl text-[16px] font-medium flex items-center gap-1.5 disabled:opacity-30 transition-all"
                      style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                      <ChevronL s={15} /> {t('page.prev')}
                    </button>
                    <button disabled={page >= Math.ceil(total / pageSize)}
                      onClick={() => { const p = page + 1; setPage(p); fetchTrips(p, sort, companyFilter); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                      className="px-4 py-2.5 rounded-xl text-[16px] font-medium flex items-center gap-1.5 disabled:opacity-30 transition-all"
                      style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                      {t('page.next')} <ChevronR s={15} />
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {/* ── P06 — SEÇÃO VOLTA (reusa ResultCard; loading/vazio/erro próprios) ── */}
        {showReturnSection && (
          <section aria-labelledby="secao-volta" className="mt-16">
            <div className="flex items-center gap-3 mb-7 animate-[fadeUp_.6s] flex-wrap">
              <div className="flex items-center gap-2.5">
                <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} />
                <h2 id="secao-volta" className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>
                  {t('return.title')}
                </h2>
              </div>
              <p className="text-[16px] flex items-center gap-2 flex-wrap" style={{ color: 'var(--ink-3)' }}>
                <span className="flex items-center gap-1.5"><MapPinFill s={14} /> {destination}</span>
                <ArrowR s={13} />
                <span className="flex items-center gap-1.5"><MapPin s={14} /> {origin}</span>
                <span className="opacity-40">·</span>
                <span className="flex items-center gap-1.5"><Calendar s={14} /> {returnDateLabel}</span>
              </p>
            </div>

            {error ? (
              <div role="alert" className="rounded-2xl p-5 flex items-start gap-3"
                style={{ background: 'var(--danger-bg)', border: '1px solid var(--danger)' }}>
                <Alert s={16} />
                <div>
                  <p className="text-[16px] font-medium" style={{ color: 'var(--danger)' }}>
                    {searchTimedOut ? t('return.timeoutTitle') : t('return.failedTitle')}
                  </p>
                  <p className="text-[16px] mt-0.5 opacity-80" style={{ color: 'var(--danger)' }}>{error}</p>
                </div>
              </div>
            ) : loading ? (
              <div className="space-y-3" aria-busy="true" aria-label={t('return.searching')}>
                {[0, 1].map((i) => (
                  <div key={i} className="rounded-2xl overflow-hidden"
                    style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}>
                    <SkeletonCard />
                  </div>
                ))}
              </div>
            ) : returnResults.length > 0 ? (
              <>
                <p className="text-[16px] mb-5 flex items-center gap-2" style={{ color: 'var(--ink-3)' }}>
                  <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{returnTotal}</span>
                  {returnTotal === 1 ? t('return.found') : t('return.foundMany')}
                </p>
                <div className="space-y-3">
                  {returnResults.map((route, idx) => (
                    <Spotlight key={routeKey(route)} delay={Math.min(idx * 55, 380)}>
                      <ResultCard trip={route} />
                    </Spotlight>
                  ))}
                </div>
              </>
            ) : canceled ? (
              <div className="rounded-2xl p-8 text-center" style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}>
                <p className="text-[16px]" style={{ color: 'var(--ink-3)' }}>{t('return.canceled')}</p>
              </div>
            ) : (
              <div className="rounded-2xl p-8 text-center" style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}>
                <p className="text-[16px] font-medium mb-1" style={{ color: 'var(--ink)' }}>{t('return.none')}</p>
                <p className="text-[16px]" style={{ color: 'var(--ink-3)' }}>
                  {t('return.noneA')} <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{destination}</span> {t('return.noneB')}{' '}
                  <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{origin}</span> {t('return.noneC')}{' '}
                  <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{returnDateLabel}</span>.
                </p>
              </div>
            )}
          </section>
        )}

        {/* ── LOADING (P5/ST-2 — lotes parciais do SSE substituem o skeleton) ── */}
        {loading && (
          <div className="mt-12">
            <div className="flex items-center gap-2.5 mb-2">
              <span className="w-2 h-2 rounded-full animate-pulse" style={{ background: 'var(--gold)' }} />
              <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('loading.title')}</span>
            </div>
            {/* Q18 — relógio + teto: skeleton sozinho por 5 min parece 'travou'. */}
            <p className="text-[16px] flex items-center gap-2 mb-5" style={{ color: 'var(--ink-3)' }}>
              <Clock s={14} />
              <ElapsedClock />
              <span style={{ color: 'var(--muted)' }}>· {t('loading.mayTake')}</span>
            </p>
            {/* T21/P4 — a REGIÃO live existe desde o início do loading (e não
               só após o 1º lote): leitores de tela só anunciam mudanças em
               regiões que já estavam montadas — senão a 1ª chegada fica muda. */}
            <p className="text-[16px] flex items-center gap-2 mb-5" style={{ color: 'var(--ink-3)' }} aria-live="polite">
              <Sparkles s={14} /> {streamResults.length > 0
                ? t('loading.progress', { n: streamResults.length })
                : streamDeadlineS != null
                  ? t('loading.awaitingDeadline', { n: Math.max(1, Math.ceil(streamDeadlineS / 60)) })
                  : t('loading.awaiting')}
            </p>
            {streamResults.length > 0 ? (
              <div className="space-y-3">
                {streamResults.map((route, idx) => (
                  <Spotlight key={routeKey(route)} delay={Math.min(idx * 55, 380)}>
                    <ResultCard trip={route} />
                  </Spotlight>
                ))}
              </div>
            ) : (
              <div className="space-y-3">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="rounded-2xl overflow-hidden animate-[fadeUp_.6s_ease-out_both]"
                    style={{ background: 'var(--surface)', border: '1px solid var(--line)', animationDelay: `${i * 90}ms` }}>
                    <SkeletonCard />
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* ── EMPTY: NO RESULTS / CANCELADO ── */}
        {isEmpty && (
          <div className="mt-12 animate-[fadeUp_.6s]">
            <div className="rounded-[26px] p-10 md:p-14 text-center"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}>
              <div className="w-16 h-16 mx-auto mb-6 rounded-2xl grid place-items-center"
                style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--gold)' }}>
                <Bus s={28} />
              </div>
              <p className="text-[16px] tracking-[0.2em] uppercase font-medium mb-3" style={{ color: 'var(--muted)' }}>
                {canceled ? t('empty.canceled') : t('empty.none')}
              </p>
              <h3 className="text-[1.8rem] md:text-[2.2rem] font-semibold tracking-[-0.03em] leading-tight">
                {canceled ? (
                  <>{t('empty.canceledTitleA')} <span className="font-light italic" style={{ color: 'var(--muted)' }}>{t('empty.canceledTitleB')}</span>.</>
                ) : (
                  <>{t('empty.noneTitleA')} <span className="font-light italic" style={{ color: 'var(--muted)' }}>{t('empty.noneTitleB')}</span>.</>
                )}
              </h3>
              <p className="text-[16px] mt-4 max-w-md mx-auto leading-relaxed" style={{ color: 'var(--ink-3)' }}>
                {canceled ? (
                  t('empty.canceledBody')
                ) : (
                  <>
                    {t('empty.noneA')} <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{origin}</span> {t('empty.noneB')}{' '}
                    <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{destination}</span> {t('empty.noneC')}{' '}
                    <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{new Date(departureDate + 'T00:00:00').toLocaleDateString('pt-BR')}</span>.
                  </>
                )}
              </p>
              <div className="flex flex-col sm:flex-row items-center justify-center gap-2.5 mt-8">
                <button onClick={() => { setPage(1); fetchTrips(1, sort, companyFilter); }}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-[16px] font-medium transition-all"
                  style={{ background: 'var(--btn-bg)', color: 'var(--btn-text)' }}>
                  <Refresh s={15} /> {canceled ? t('empty.retryCanceled') : t('empty.retry')}
                </button>
                <button onClick={() => {
                  setOrigin(''); setDestination('');
                  setDepartureDate(toISODate(new Date()));
                  setReturnDate(''); setCompanyFilter(''); setSort('price'); setPassengers(1); setPage(1); setHasSearched(false);
                  setCanceled(false); setStreamResults([]); setSearchTimedOut(false);
                }}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-[16px] font-medium transition-all"
                  style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                  {t('empty.clear')}
                </button>
              </div>
              <div className="mt-10 pt-6 flex items-center justify-center gap-2 text-[16px]" style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
                <Compass s={15} /> {t('empty.hint')}
              </div>
            </div>
          </div>
        )}

        {/* ── EMPTY: INITIAL ── */}
        {isIdle && (
          <div className="mt-16 animate-[fadeUp_.7s_ease-out_.1s_both]">
            <div className="flex items-center gap-3 mb-9">
              <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
              <span className="text-[16px] tracking-[0.2em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('how.title')}</span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
              {[
                { n: '01', icon: <Route s={22} />, title: t('how.step1Title'), desc: t('how.step1Desc'), hint: <MapPinFill s={12} /> },
                { n: '02', icon: <Calendar s={22} />, title: t('how.step2Title'), desc: t('how.step2Desc'), hint: <Clock s={12} /> },
                { n: '03', icon: <Wallet s={22} />, title: t('how.step3Title'), desc: t('how.step3Desc'), hint: <Coins s={12} /> },
              ].map((s, i) => (
                <div key={s.n} className="group relative rounded-2xl p-6 transition-all duration-400
                  bg-[var(--surface)] border border-[var(--line)]
                  group-hover:border-[var(--gold-border)] group-hover:[box-shadow:var(--shadow-hover)]"
                  style={{ animationDelay: `${i * 90 + 200}ms` }}>
                  <div className="flex items-start justify-between mb-5">
                    <div className="w-11 h-11 rounded-xl grid place-items-center transition-all duration-400"
                      style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--gold)' }}>
                      {s.icon}
                    </div>
                    <span className="text-[16px] tracking-[0.2em] font-medium" style={{ color: 'var(--muted)' }}>{s.n}</span>
                  </div>
                  <h4 className="text-[17px] font-semibold tracking-tight mb-1.5 flex items-center gap-2">
                    {s.title} <span className="opacity-50">{s.hint}</span>
                  </h4>
                  <p className="text-[16px] leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>{s.desc}</p>
                  <div className="absolute top-3 right-3 opacity-0 group-hover:opacity-100 transition-opacity" style={{ color: 'var(--gold)' }}>
                    <ArrowUpRight s={14} />
                  </div>
                </div>
              ))}
            </div>
            <div className="mt-10 pt-8 flex flex-wrap items-center gap-5 text-[16px]" style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
              {/* Q20 — copy honesta: não garantimos o menor preço nem vendemos nada. */}
              <span className="flex items-center gap-2"><Trending s={15} /> {t('how.priceNote')}</span>
              <span className="flex items-center gap-2"><Shield s={15} /> {t('how.buyNote')}</span>
              <span className="flex items-center gap-2"><Check s={15} /> {t('how.liveNote')}</span>
            </div>
          </div>
        )}

      </main>

      {/* ── P5/SRC-PAINEL — saúde das fontes (oculto quando o backend não
            expõe /api/sources — fallback silencioso). ── */}
      <SourcesPanel />

      {/* ── FOOTER ── */}
      <footer className="relative z-10 max-w-5xl mx-auto px-5 md:px-8 pb-12">
        <div className="flex flex-wrap items-center justify-between gap-3 py-6 text-[15px]"
          style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
          <p>{t('footer.disclaimer')}</p>
          <nav aria-label={t('footer.aria')} className="flex items-center gap-5">
            {/* Contrato F4 — a página /privacidade é criada por outro agente; o link fica pronto.
                Usa next/link (regra @next/next/no-html-link-for-pages). */}
            <Link href="/privacidade" className="underline-offset-4 hover:underline" style={{ color: 'var(--ink-3)' }}>
              {t('footer.privacy')}
            </Link>
          </nav>
        </div>
      </footer>
    </div>
  );
}
