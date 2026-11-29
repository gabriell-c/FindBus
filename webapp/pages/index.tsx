import { useState, useEffect, useRef } from 'react';
import { CityInput } from '../components/CityInput';
import { ResultCard } from '../components/ResultCard';
import SkeletonCard from '../components/SkeletonCard';
import { DateGrid } from '../components/DateGrid';

/* ═══════════════════════════ ICONS ═══════════════════════════ */
const I = ({ s = 18, children, ...rest }: any) => (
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
const Star = ({ s }: { s?: number }) => <I s={s}><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" /></I>;
const Clock = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></I>;
const Users = ({ s }: { s?: number }) => <I s={s}><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75" /></I>;
const Globe = ({ s }: { s?: number }) => <I s={s}><circle cx="12" cy="12" r="10" /><path d="M2 12h20M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z" /></I>;
const CreditCard = ({ s }: { s?: number }) => <I s={s}><rect x="2" y="5" width="20" height="14" rx="2" /><path d="M2 10h20" /></I>;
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
function MagneticButton({ children, onClick, disabled, loading }: any) {
  const ref = useRef<HTMLButtonElement>(null);
  const [off, setOff] = useState({ x: 0, y: 0 });
  const [hv, setHv] = useState(false);
  return (
    <button
      ref={ref}
      onMouseMove={(e) => {
        if (!ref.current) return;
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
        transform: `translate(${off.x}px, ${off.y}px)`,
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
            Buscando passagens...
          </>
        ) : children}
      </span>
    </button>
  );
}

/* ═══════════════════ SPOTLIGHT CARD ═══════════════════ */
function Spotlight({ children, delay = 0 }: { children: React.ReactNode; delay?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: 50, y: 50 });
  const [hv, setHv] = useState(false);
  return (
    <div ref={ref}
      onMouseMove={(e) => {
        if (!ref.current) return;
        const r = ref.current.getBoundingClientRect();
        setPos({ x: ((e.clientX - r.left) / r.width) * 100, y: ((e.clientY - r.top) / r.height) * 100 });
      }}
      onMouseEnter={() => setHv(true)} onMouseLeave={() => setHv(false)}
      className="relative animate-[fadeUp_.6s_ease-out_both]" style={{ animationDelay: `${delay}ms` }}>
      <div className="pointer-events-none absolute inset-0 z-20 rounded-2xl transition-opacity duration-300"
        style={{ opacity: hv ? 1 : 0, background: `radial-gradient(420px circle at ${pos.x}% ${pos.y}%, var(--gold-bg), transparent 55%)` }} />
      <div className={`transition-transform duration-500 ease-[cubic-bezier(.16,1,.3,1)] ${hv ? 'scale-[1.005]' : 'scale-100'}`}>
        {children}
      </div>
    </div>
  );
}

/* ═══════════════════════════ PAGE ═══════════════════════════ */
export default function Home() {
  const [theme, setTheme] = useState<'light' | 'dark'>('light');
  const [origin, setOrigin] = useState('');
  const [destination, setDestination] = useState('');
  const [departureDate, setDepartureDate] = useState(() => {
    const t = new Date();
    return `${t.getFullYear()}-${(t.getMonth() + 1).toString().padStart(2, '0')}-${t.getDate().toString().padStart(2, '0')}`;
  });
  const [returnDate, setReturnDate] = useState('');
  const [roundTrip, setRoundTrip] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(10);
  const [sort, setSort] = useState('price');
  const [companyFilter, setCompanyFilter] = useState('');
  const [hasSearched, setHasSearched] = useState(false);
  const resultsRef = useRef<HTMLDivElement>(null);

  /* Poppins */
  useEffect(() => {
    if (typeof document === 'undefined' || document.querySelector('link[data-poppins]')) return;
    const p1 = Object.assign(document.createElement('link'), { rel: 'preconnect', href: 'https://fonts.googleapis.com' });
    const p2 = Object.assign(document.createElement('link'), { rel: 'preconnect', href: 'https://fonts.gstatic.com' });
    p2.crossOrigin = 'anonymous';
    const l = Object.assign(document.createElement('link'), {
      rel: 'stylesheet', href: 'https://fonts.googleapis.com/css2?family=Poppins:ital,wght@0,300;0,400;0,500;0,600;0,700;1,300;1,400;1,500&display=swap',
    });
    l.setAttribute('data-poppins', '1');
    document.head.append(p1, p2, l);
  }, []);

  /* theme boot */
  useEffect(() => {
    const saved = localStorage.getItem('theme');
    const prefers = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const init = saved === 'light' || saved === 'dark' ? saved : (prefers ? 'dark' : 'light');
    setTheme(init);
    document.documentElement.setAttribute('data-theme', init);
  }, []);
  const toggleTheme = () => {
    const next = theme === 'light' ? 'dark' : 'light';
    setTheme(next);
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('theme', next);
  };

  /* ESC */
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && results.length === 0 && !loading) {
        setOrigin(''); setDestination(''); setPage(1); setResults([]); setError(null);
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

  const fetchTrips = async (pageO?: number, sortO?: string, compO?: string) => {
    const tp = pageO ?? page, ts = sortO ?? sort, tc = compO ?? companyFilter;
    const first = tp === 1;
    if (first) setLoading(true);
    setError(null); setPage(tp); setSort(ts); setCompanyFilter(tc);
    if (first) setTimeout(() => resultsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120);
    try {
      const body: any = { origin, destination, date: departureDate };
      if (roundTrip && returnDate) body.return_date = returnDate;
      const url = new URL('http://127.0.0.1:8000/api/search');
      url.searchParams.set('page', String(tp));
      url.searchParams.set('pageSize', String(pageSize));
      url.searchParams.set('sort', ts);
      if (tc) url.searchParams.set('filterCompany', tc);
      const res = await fetch(url.toString(), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error('Falha ao buscar passagens no servidor');
      const data = await res.json();
      if (data.error) { setError(data.error); setResults([]); setTotal(0); }
      else { setResults(data.routes || []); setTotal(data.total || 0); }
    } catch (e: any) {
      setError(e.message || 'Erro de conexão com a API'); setResults([]); setTotal(0);
    } finally { setLoading(false); }
  };

  const handleSearch = () => {
    if (!origin || !destination) { setError('Por favor, preencha origem e destino.'); return; }
    setPage(1); setHasSearched(true); fetchTrips(1, sort, companyFilter);
  };
  const onKey = (e: React.KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); handleSearch(); } };

  const hasResults = !loading && results.length > 0;
  const isEmpty = !loading && results.length === 0 && hasSearched;
  const isIdle = !loading && results.length === 0 && !hasSearched;

  return (
    <div className="min-h-screen antialiased relative overflow-x-hidden transition-colors duration-500"
      style={{ background: 'var(--bg)', color: 'var(--ink)', fontFamily: "'Poppins', ui-sans-serif, system-ui, sans-serif" }}>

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
            <div className="relative w-11 h-11 rounded-xl grid place-items-center overflow-hidden" style={{ background: 'var(--btn-bg)' }}>
              <div className="absolute inset-0" style={{ background: 'linear-gradient(135deg, var(--gold-bg), transparent)' }} />
              <div className="absolute inset-[1px] rounded-[10px]" style={{ border: '1px solid var(--line-2)' }} />
              <span className="relative font-semibold text-[18px] tracking-tight" style={{ color: 'var(--gold)' }}>V</span>
            </div>
            <div>
              <p className="text-[18px] font-semibold tracking-tight leading-none">Viaje</p>
              <p className="text-[16px] tracking-[0.18em] uppercase mt-1.5" style={{ color: 'var(--muted)' }}>Premium</p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="hidden sm:flex items-center gap-2.5 px-4 py-2 rounded-full"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)', backdropFilter: 'blur(12px)' }}>
              <span className="relative flex w-2 h-2">
                <span className="absolute inset-0 rounded-full animate-ping opacity-60" style={{ background: 'var(--success)' }} />
                <span className="relative w-2 h-2 rounded-full" style={{ background: 'var(--success)' }} />
              </span>
              <span className="text-[16px] tracking-wide font-medium" style={{ color: 'var(--ink-3)' }}>Sistema online</span>
            </div>

            <button
              onClick={toggleTheme}
              aria-label="Alternar tema"
              className="relative w-11 h-11 rounded-full grid place-items-center overflow-hidden transition-colors duration-300 hover:scale-105 active:scale-95"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}
            >
              <div className="absolute inset-0 grid place-items-center transition-all duration-500"
                style={{ opacity: theme === 'light' ? 1 : 0, transform: theme === 'light' ? 'rotate(0) scale(1)' : 'rotate(-90deg) scale(.6)', color: 'var(--gold)' }}>
                <Moon s={18} />
              </div>
              <div className="absolute inset-0 grid place-items-center transition-all duration-500"
                style={{ opacity: theme === 'dark' ? 1 : 0, transform: theme === 'dark' ? 'rotate(0) scale(1)' : 'rotate(90deg) scale(.6)', color: 'var(--gold)' }}>
                <Sun s={18} />
              </div>
            </button>
          </div>
        </header>

        {/* ── TITLE ── */}
        <div className="mb-10 max-w-2xl animate-[fadeUp_.7s_ease-out_.08s_both]">
          <div className="flex items-center gap-3 mb-5">
            <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--gold)' }}>Encontre seu caminho</span>
          </div>
          <h1 className="text-[2.4rem] md:text-[3.4rem] font-semibold leading-[1.04] tracking-[-0.035em]">
            A melhor rota
            <br />
            <span className="font-light italic" style={{ color: 'var(--muted)' }}>começa aqui.</span>
          </h1>
          <p className="mt-5 text-[17px] max-w-md leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>
            Compare passagens de 60+ empresas em segundos. Menos ruído, mais viajem.
          </p>
        </div>

        {/* ── LIVE ACTIVITY ── */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 mb-6 animate-[fadeUp_.7s_ease-out_.12s_both]">
          <span className="flex items-center gap-2 text-[16px] font-medium" style={{ color: 'var(--ink-3)' }}>
            <Users s={15} /> 247 pessoas buscando
          </span>
          <span className="w-1 h-1 rounded-full" style={{ background: 'var(--line-2)' }} />
          <span className="flex items-center gap-2 text-[16px] font-medium" style={{ color: 'var(--ink-3)' }}>
            <Star s={15} /> 4.8 avaliação
          </span>
          <span className="w-1 h-1 rounded-full" style={{ background: 'var(--line-2)' }} />
          <span className="flex items-center gap-2 text-[16px] font-medium" style={{ color: 'var(--ink-3)' }}>
            <Globe s={15} /> 60+ empresas
          </span>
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
                  <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>Planejar viagem</span>
                </div>
                <button type="button" onClick={toggleRoundTrip} className="group flex items-center gap-3">
                  <span className="text-[16px] tracking-[0.12em] uppercase font-medium transition-colors"
                    style={{ color: roundTrip ? 'var(--ink)' : 'var(--muted)' }}>Ida & volta</span>
                  <div className="relative w-12 h-[26px] rounded-full transition-colors duration-300"
                    style={{ background: roundTrip ? 'var(--btn-bg)' : 'var(--line)' }}>
                    <div className="absolute top-[3px] w-5 h-5 rounded-full transition-all duration-300"
                      style={{ left: roundTrip ? '25px' : '3px', background: roundTrip ? 'var(--gold)' : 'var(--surface)' }} />
                  </div>
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] gap-3 items-center mb-4">
                <CityInput label="Origem" value={origin} onChange={(v: string) => setOrigin(v)} placeholder="Ex: São Paulo" icon={<MapPinFill />} />
                <button type="button" onClick={swapCities} aria-label="Inverter origem e destino"
                  className="w-12 h-12 mx-auto md:mx-0 rounded-full grid place-items-center transition-all duration-500 ease-[cubic-bezier(.16,1,.3,1)] hover:rotate-180"
                  style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}
                  onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--btn-bg)'; e.currentTarget.style.color = 'var(--gold)'; e.currentTarget.style.borderColor = 'var(--btn-bg)'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.background = 'var(--surface-2)'; e.currentTarget.style.color = 'var(--ink)'; e.currentTarget.style.borderColor = 'var(--line)'; }}>
                  <Swap s={18} />
                </button>
                <CityInput label="Destino" value={destination} onChange={(v: string) => setDestination(v)} placeholder="Ex: Curitiba" icon={<MapPin />} />
              </div>

              <div className={`grid grid-cols-1 ${roundTrip ? 'md:grid-cols-2' : ''} gap-4`}>
                <DateGrid onDateSelect={setDepartureDate} selectedDate={departureDate} />
                {roundTrip && (
                  <div className="animate-[fadeUp_.4s_ease-out]">
                    <DateGrid onDateSelect={setReturnDate} selectedDate={returnDate} label="Data de volta" disabled={!departureDate} />
                  </div>
                )}
              </div>

              {roundTrip && departureDate && returnDate && new Date(returnDate) <= new Date(departureDate) && (
                <p className="text-[16px] mt-3 flex items-center gap-2 animate-[fadeUp_.3s]" style={{ color: 'var(--danger)' }}>
                  <Alert s={15} /> A data de volta deve ser posterior à data de ida.
                </p>
              )}

              {/* feature strip */}
              <div className="mt-6 pt-5 flex flex-wrap items-center gap-x-6 gap-y-2.5 text-[16px]"
                style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
                <span className="flex items-center gap-2"><Route s={15} /> Rotas diretas</span>
                <span className="flex items-center gap-2"><Zap s={15} /> Conexões rápidas</span>
                <span className="flex items-center gap-2"><Shield s={15} /> Compra segura</span>
                <span className="flex items-center gap-2"><Coins s={15} /> Melhor preço</span>
                <span className="flex items-center gap-2"><CreditCard s={15} /> Parcelamos</span>
              </div>

              <MagneticButton onClick={handleSearch} disabled={!origin || !destination || loading} loading={loading}>
                <Search s={17} />
                <span>Buscar passagens</span>
                <span className="hidden sm:flex items-center gap-1 px-2 py-0.5 rounded-md text-[14px] opacity-60"
                  style={{ border: '1px solid currentColor' }}>
                  <Kbd s={12} /> ⏎
                </span>
              </MagneticButton>
            </div>
          </div>
        </div>

        {/* ── ERROR ── */}
        {error && (
          <div className="mt-5 rounded-2xl p-5 flex items-start gap-3 animate-[fadeUp_.4s]"
            style={{ background: 'var(--danger-bg)', border: '1px solid var(--danger)' }}>
            <div className="w-9 h-9 rounded-full grid place-items-center shrink-0"
              style={{ background: 'var(--danger)', color: 'var(--surface)' }}>
              <Alert s={16} />
            </div>
            <div>
              <p className="text-[16px] font-medium" style={{ color: 'var(--danger)' }}>Não foi possível completar a busca</p>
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
                      <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>Resultados</span>
                    </div>
                    <h2 className="text-[2rem] md:text-[2.6rem] font-semibold tracking-[-0.03em] leading-none flex items-baseline gap-2 flex-wrap">
                      <AnimatedNumber value={total} />
                      <span className="font-light italic text-[0.7em]" style={{ color: 'var(--muted)' }}>
                        {total === 1 ? 'passagem' : 'passagens'}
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
                      <SortAZ s={15} />
                      <select value={sort}
                        onChange={(e) => { setSort(e.target.value); setPage(1); fetchTrips(1, e.target.value, companyFilter); }}
                        className="appearance-none pl-9 pr-9 py-2.5 rounded-xl text-[16px] font-medium cursor-pointer transition-colors focus:outline-none"
                        style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                        <option value="price">Menor preço</option>
                        <option value="price_desc">Maior preço</option>
                        <option value="duration">Mais rápida</option>
                        <option value="departure">Partida cedo</option>
                        <option value="departure_desc">Partida tarde</option>
                        <option value="savings">Maior economia</option>
                      </select>
                      <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><SortAZ s={15} /></span>
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><ChevronD s={14} /></span>
                    </div>
                    <div className="relative">
                      <select value={companyFilter}
                        onChange={(e) => { setCompanyFilter(e.target.value); setPage(1); fetchTrips(1, sort, e.target.value); }}
                        className="appearance-none pl-9 pr-9 py-2.5 rounded-xl text-[16px] font-medium cursor-pointer transition-colors focus:outline-none"
                        style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                        <option value="">Todas</option>
                        <option value="clickbus">ClickBus</option>
                        <option value="buser">Buser</option>
                        <option value="flixbus">FlixBus</option>
                        <option value="queropassagem">QueroPassagem</option>
                        <option value="deonibus">DeÔnibus</option>
                        <option value="buson">Buson</option>
                        <option value="blablacar">BlaBlaCar</option>
                        <option value="Cometa">Cometa</option>
                      </select>
                      <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><Filter s={15} /></span>
                      <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--muted)' }}><ChevronD s={14} /></span>
                    </div>
                  </div>
                </div>
              </div>

              <div className="space-y-3">
                {results.map((route, idx) => (
                  <Spotlight key={`${route.booking_url}-${route.price_brl}-${idx}`} delay={Math.min(idx * 55, 380)}>
                    <ResultCard trip={route} />
                  </Spotlight>
                ))}
              </div>

              {total > pageSize && (
                <div className="mt-10 pt-7 flex items-center justify-between flex-wrap gap-3" style={{ borderTop: '1px solid var(--line)' }}>
                  <span className="text-[16px] tracking-wide flex items-center gap-2" style={{ color: 'var(--muted)' }}>
                    <Ticket s={15} /> Página <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{page}</span> de {Math.ceil(total / pageSize)}
                  </span>
                  <div className="flex gap-2">
                    <button disabled={page <= 1}
                      onClick={() => { const p = page - 1; setPage(p); fetchTrips(p, sort, companyFilter); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                      className="px-4 py-2.5 rounded-xl text-[16px] font-medium flex items-center gap-1.5 disabled:opacity-30 transition-all"
                      style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                      <ChevronL s={15} /> Anterior
                    </button>
                    <button disabled={page >= Math.ceil(total / pageSize)}
                      onClick={() => { const p = page + 1; setPage(p); fetchTrips(p, sort, companyFilter); window.scrollTo({ top: 0, behavior: 'smooth' }); }}
                      className="px-4 py-2.5 rounded-xl text-[16px] font-medium flex items-center gap-1.5 disabled:opacity-30 transition-all"
                      style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                      Próxima <ChevronR s={15} />
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {/* ── LOADING ── */}
        {loading && (
          <div className="mt-12">
            <div className="flex items-center gap-2.5 mb-5">
              <span className="w-2 h-2 rounded-full animate-pulse" style={{ background: 'var(--gold)' }} />
              <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>Buscando em tempo real</span>
            </div>
            <div className="space-y-3">
              {[0, 1, 2].map((i) => (
                <div key={i} className="rounded-2xl overflow-hidden animate-[fadeUp_.6s_ease-out_both]"
                  style={{ background: 'var(--surface)', border: '1px solid var(--line)', animationDelay: `${i * 90}ms` }}>
                  <SkeletonCard />
                </div>
              ))}
            </div>
          </div>
        )}

        {/* ── EMPTY: NO RESULTS ── */}
        {isEmpty && (
          <div className="mt-12 animate-[fadeUp_.6s]">
            <div className="rounded-[26px] p-10 md:p-14 text-center"
              style={{ background: 'var(--surface)', border: '1px solid var(--line)' }}>
              <div className="w-16 h-16 mx-auto mb-6 rounded-2xl grid place-items-center"
                style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--gold)' }}>
                <Bus s={28} />
              </div>
              <p className="text-[16px] tracking-[0.2em] uppercase font-medium mb-3" style={{ color: 'var(--muted)' }}>Sem resultados</p>
              <h3 className="text-[1.8rem] md:text-[2.2rem] font-semibold tracking-[-0.03em] leading-tight">
                Nada por aqui <span className="font-light italic" style={{ color: 'var(--muted)' }}>— ainda</span>.
              </h3>
              <p className="text-[16px] mt-4 max-w-md mx-auto leading-relaxed" style={{ color: 'var(--ink-3)' }}>
                Não encontramos rotas de <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{origin}</span> para{' '}
                <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{destination}</span> em{' '}
                <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{new Date(departureDate + 'T00:00:00').toLocaleDateString('pt-BR')}</span>.
              </p>
              <div className="flex flex-col sm:flex-row items-center justify-center gap-2.5 mt-8">
                <button onClick={() => { setPage(1); fetchTrips(1, sort, companyFilter); }}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-[16px] font-medium transition-all"
                  style={{ background: 'var(--btn-bg)', color: 'var(--btn-text)' }}>
                  <Refresh s={15} /> Tentar novamente
                </button>
                <button onClick={() => {
                  setOrigin(''); setDestination('');
                  const t = new Date();
                  setDepartureDate(`${t.getFullYear()}-${(t.getMonth() + 1).toString().padStart(2, '0')}-${t.getDate().toString().padStart(2, '0')}`);
                  setReturnDate(''); setCompanyFilter(''); setSort('price'); setPage(1); setHasSearched(false);
                }}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-[16px] font-medium transition-all"
                  style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
                  Limpar busca
                </button>
              </div>
              <div className="mt-10 pt-6 flex items-center justify-center gap-2 text-[16px]" style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
                <Compass s={15} /> Tente datas próximas ou remova filtros para mais opções.
              </div>
            </div>
          </div>
        )}

        {/* ── EMPTY: INITIAL ── */}
        {isIdle && (
          <div className="mt-16 animate-[fadeUp_.7s_ease-out_.1s_both]">
            <div className="flex items-center gap-3 mb-9">
              <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
              <span className="text-[16px] tracking-[0.2em] uppercase font-medium" style={{ color: 'var(--muted)' }}>Como funciona</span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
              {[
                { n: '01', icon: <Route s={22} />, title: 'Escolha as cidades', desc: 'Informe a origem e o destino da sua viagem.', hint: <MapPinFill s={12} /> },
                { n: '02', icon: <Calendar s={22} />, title: 'Selecione as datas', desc: 'Ida simples ou ida e volta — você decide.', hint: <Clock s={12} /> },
                { n: '03', icon: <Wallet s={22} />, title: 'Compare e viaje', desc: 'Veja as melhores ofertas de 60+ empresas.', hint: <Coins s={12} /> },
              ].map((s, i) => (
                <div key={s.n} className="group relative rounded-2xl p-6 transition-all duration-400"
                  style={{ background: 'var(--surface)', border: '1px solid var(--line)', animationDelay: `${i * 90 + 200}ms` }}
                  onMouseEnter={(e) => { e.currentTarget.style.borderColor = 'var(--gold-border)'; e.currentTarget.style.boxShadow = 'var(--shadow-hover)'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.borderColor = 'var(--line)'; e.currentTarget.style.boxShadow = 'none'; }}>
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
              <span className="flex items-center gap-2"><Trending s={15} /> Melhores preços garantidos</span>
              <span className="flex items-center gap-2"><Shield s={15} /> Compra 100% segura</span>
              <span className="flex items-center gap-2"><Check s={15} /> Atualizado em tempo real</span>
            </div>
          </div>
        )}

      </main>

      {/* ── GLOBAL CSS ── */}
      <style>{`
        :root, [data-theme="light"] {
          --bg: #faf6ef;
          --surface: #ffffff;
          --surface-2: #f5ede0;
          --ink: #0c0f14;
          --ink-3: #5c5a56;
          --muted: #8b8680;
          --line: #ebe2d0;
          --line-2: rgba(201,169,106,.35);
          --gold: #a8874a;
          --gold-bright: #d4af7a;
          --gold-bg: rgba(201,169,106,.12);
          --gold-border: rgba(201,169,106,.45);
          --success: #10b981;
          --danger: #dc2626;
          --danger-bg: rgba(220,38,38,.06);
          --shadow-card: 0 40px 100px -40px rgba(12,15,20,.22);
          --shadow-hover: 0 20px 50px -25px rgba(12,15,20,.28);
          --btn-bg: #0c0f14;
          --btn-text: #faf6ef;
          --overlay-grain: 0.28;
          --ambient-1: rgba(201,169,106,.10);
          --ambient-2: rgba(212,175,122,.07);
        }
        [data-theme="dark"] {
          --bg: #08090d;
          --surface: #0f1219;
          --surface-2: #151922;
          --ink: #f5efe4;
          --ink-3: #a8a29a;
          --muted: #8b8680;
          --line: rgba(250,246,239,.08);
          --line-2: rgba(201,169,106,.25);
          --gold: #d4af7a;
          --gold-bright: #e6c898;
          --gold-bg: rgba(212,175,122,.14);
          --gold-border: rgba(212,175,122,.35);
          --success: #34d399;
          --danger: #f87171;
          --danger-bg: rgba(248,113,113,.10);
          --shadow-card: 0 40px 100px -40px rgba(0,0,0,.75);
          --shadow-hover: 0 20px 50px -20px rgba(212,175,122,.18);
          --btn-bg: #d4af7a;
          --btn-text: #08090d;
          --overlay-grain: 0.16;
          --ambient-1: rgba(212,175,122,.10);
          --ambient-2: rgba(201,169,106,.06);
        }
        html, body { transition: background-color .5s ease, color .5s ease; }
        body { background: var(--bg); color: var(--ink); }
        @keyframes fadeUp {
          from { opacity: 0; transform: translateY(22px); }
          to { opacity: 1; transform: translateY(0); }
        }
        @keyframes fadeIn {
          from { opacity: 0; } to { opacity: 1; }
        }
        ::selection { background: var(--gold-bg); color: var(--ink); }
        html { scroll-behavior: smooth; }
        button, select { font-family: inherit; }
        *:focus-visible {
          outline: none;
          box-shadow: 0 0 0 3px var(--gold-bg);
        }
        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after {
            animation-duration: .01ms !important;
            transition-duration: .01ms !important;
          }
        }
      `}</style>
    </div>
  );
}