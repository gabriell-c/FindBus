import Head from 'next/head';
import Link from 'next/link';
import { useEffect } from 'react';
import type { ReactNode } from 'react';
import { LanguageSelector } from '../components/LanguageSelector';
import { useI18n } from '../i18n';

/*
 * Q22 — página de aviso de privacidade (/privacidade). Texto baseado no
 * achado LG-9 do QA (LGPD) + política de retenção LG-10 (docs/privacy.md).
 * Estilizada com os tokens de tema (var(--bg), var(--surface), ...) — segue
 * o padrão do index.tsx, sem paleta light fixa.
 *
 * Tema: a escolha mora no localStorage('theme') (definido pelo toggle da
 * home). Aplicamos o atributo no <html> em effect pós-mount — não no state
 * inicial — para o HTML do SSR bater com o primeiro render do cliente
 * (sem mismatch de hidratação, mesmo problema apontado em FE-5).
 *
 * P5/PD-2 — textos via i18n (pt/en); trechos de código/comando
 * (data/*, findbus wipe, rm -rf ...) NÃO são traduzidos. O <Head>
 * (title/description) segue pt-BR: HTML estático do build SSG.
 */
const applySavedTheme = () => {
  let saved = '';
  try {
    saved = localStorage.getItem('theme') ?? '';
  } catch {
    // storage bloqueado (modo privado / site data limpo): segue a preferência do sistema
  }
  const theme = saved === 'light' || saved === 'dark'
    ? saved
    : window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', theme);
};

/* Ícone (mesmo traço dos ícones da home) */
const ArrowLeft = ({ s = 16 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M19 12H5M12 19l-7-7 7-7" />
  </svg>
);

/* Seção de conteúdo: card com kicker dourado + título + parágrafos/filhos */
function Section({ kicker, title, children, delay = 0 }: {
  kicker: string; title: string; children: ReactNode; delay?: number;
}) {
  return (
    <section className="rounded-2xl p-6 md:p-8 animate-[fadeUp_.6s_ease-out_both]"
      style={{ background: 'var(--surface)', border: '1px solid var(--line)', animationDelay: `${delay}ms` }}>
      <div className="flex items-center gap-2.5 mb-3">
        <span className="w-2 h-2 rounded-full" style={{ background: 'var(--gold)' }} />
        <span className="text-[14px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{kicker}</span>
      </div>
      <h2 className="text-[22px] md:text-[24px] font-semibold tracking-tight mb-3">{title}</h2>
      <div className="space-y-3 text-[16px] leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>
        {children}
      </div>
    </section>
  );
}

/* Destaque: box com cor de fundo suave (ex.: o aviso de IP público) */
function Callout({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-xl p-4 text-[15px] leading-relaxed"
      style={{ background: 'var(--gold-bg)', border: '1px solid var(--gold-border)', color: 'var(--ink)' }}>
      {children}
    </div>
  );
}

const Code = ({ children }: { children: ReactNode }) => (
  <code className="px-1.5 py-0.5 rounded-md text-[14px] font-medium whitespace-nowrap"
    style={{ background: 'var(--surface-2)', border: '1px solid var(--line)', color: 'var(--ink)' }}>
    {children}
  </code>
);

export default function Privacidade() {
  const { t } = useI18n();
  useEffect(applySavedTheme, []);

  return (
    <div className="min-h-screen antialiased relative overflow-x-hidden transition-colors duration-500"
      style={{ background: 'var(--bg)', color: 'var(--ink)' }}>

      {/* AMBIENT (mesma linguagem da home) */}
      <div className="fixed inset-0 pointer-events-none z-0">
        <div className="absolute -top-40 -right-40 w-[500px] h-[500px] rounded-full blur-[130px]" style={{ background: 'var(--ambient-1)' }} />
        <div className="absolute bottom-0 right-1/3 w-[600px] h-[400px] rounded-full blur-[150px]" style={{ background: 'var(--ambient-2)' }} />
      </div>

      <main className="relative z-10 max-w-3xl mx-auto px-5 md:px-8 pt-8 md:pt-10 pb-16">

        <Head>
          <title>Privacidade — FindBus</title>
          <meta name="description" content="Aviso de privacidade do FindBus: o que é gerado no seu computador, para onde vai e como apagar tudo." />
        </Head>

        {/* ── TOPO ── */}
        <header className="flex items-center justify-between mb-10 animate-[fadeUp_.6s_ease-out]">
          <Link href="/" className="flex items-center gap-2.5 px-4 py-2.5 rounded-full transition-colors hover:opacity-80"
            style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--ink-3)' }}>
            <ArrowLeft s={15} />
            <span className="text-[15px] tracking-wide font-medium">{t('privacy.back')}</span>
          </Link>
          <div className="flex items-center gap-3">
            <LanguageSelector />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>{t('privacy.kicker')}</span>
          </div>
        </header>

        {/* ── TÍTULO ── */}
        <div className="mb-10 animate-[fadeUp_.7s_ease-out_.08s_both]">
          <div className="flex items-center gap-3 mb-5">
            <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--gold)' }}>{t('privacy.kickerTop')}</span>
          </div>
          <h1 className="text-[2rem] md:text-[2.8rem] font-semibold leading-[1.05] tracking-[-0.035em]">
            {t('privacy.title')}
          </h1>
          <p className="mt-4 text-[17px] leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>
            {t('privacy.subtitleA')} <span style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.localFirst')}</span>{t('privacy.subtitleB')}
          </p>
        </div>

        <div className="space-y-5">

          <Section kicker={t('privacy.s1Kicker')} title={t('privacy.s1Title')} delay={0}>
            <p>{t('privacy.s1p1')}</p>
            <p>{t('privacy.s1p2a')} <strong style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.s1p2aStrong')}</strong>{' '}
              {t('privacy.s1p2aB')}</p>
          </Section>

          <Section kicker={t('privacy.s2Kicker')} title={t('privacy.s2Title')} delay={90}>
            <p>{t('privacy.s2IntroA')} <Code>data/</Code> {t('privacy.s2IntroB')}</p>
            <ul className="space-y-2.5 pl-4">
              {[
                { item: 'data/scraper_cache.db', desc: t('privacy.s2Item1') },
                { item: 'data/stealth_state/', desc: t('privacy.s2Item2') },
                { item: 'data/browser_profile/', desc: t('privacy.s2Item3') },
              ].map((row) => (
                <li key={row.item} className="flex items-start gap-2.5">
                  <span className="mt-2 w-1.5 h-1.5 rounded-full shrink-0" style={{ background: 'var(--gold)' }} />
                  <span><Code>{row.item}</Code> — {row.desc}</span>
                </li>
              ))}
            </ul>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.s2Why')}</strong> {t('privacy.s2WhyText')}{' '}
              <strong style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.s2Where')}</strong>{' '}
              {t('privacy.s2WhereText')}</p>
          </Section>

          <Section kicker={t('privacy.s3Kicker')} title={t('privacy.s3Title')} delay={180}>
            <Callout>
              <p><strong>{t('privacy.s3CalloutStrong')}</strong> {t('privacy.s3CalloutText')}</p>
            </Callout>
            <p>{t('privacy.s3SetA')} <Code>stealth.enabled: false</Code> {t('privacy.s3SetB')}{' '}
              <Code>config/default_settings.yaml</Code> {t('privacy.s3Direct')}</p>
            <p>{t('privacy.s3CaptchaA')} (<Code>2captcha</Code> {t('privacy.s3CaptchaB')} <Code>CAPTCHA_API_KEY</Code>)
              {t('privacy.s3CaptchaC')}</p>
          </Section>

          <Section kicker={t('privacy.s4Kicker')} title={t('privacy.s4Title')} delay={270}>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.s4p1a')}</strong> {t('privacy.s4p1b')}</p>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>{t('privacy.s4p2a')}</strong> {t('privacy.s4p2b')}</p>
          </Section>

          <Section kicker={t('privacy.s5Kicker')} title={t('privacy.s5Title')} delay={360}>
            <p>{t('privacy.s5IntroA')} <Code>data/stealth_state</Code>, <Code>data/browser_profile</Code> {t('privacy.s5IntroB')}{' '}
              <Code>*.db</Code> {t('privacy.s5IntroC')}</p>
            <Callout>
              <p className="font-mono text-[15px]">findbus wipe</p>
            </Callout>
            <p>{t('privacy.s5ManualA')} <Code>rm -rf data/stealth_state data/browser_profile data/*.db</Code>.</p>
          </Section>

        </div>

        {/* ── RODAPÉ ── */}
        <footer className="mt-12 pt-6 text-[15px] flex items-center justify-between flex-wrap gap-3 animate-[fadeUp_.6s_ease-out_.2s_both]"
          style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
          <span>{t('privacy.footerDoc')} <Code>docs/privacy.md</Code></span>
          <Link href="/" className="flex items-center gap-2 transition-opacity hover:opacity-70" style={{ color: 'var(--ink-3)' }}>
            <ArrowLeft s={14} /> {t('privacy.footerHome')}
          </Link>
        </footer>
      </main>
    </div>
  );
}
