import Head from 'next/head';
import Link from 'next/link';
import { useEffect } from 'react';
import type { ReactNode } from 'react';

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
            <span className="text-[15px] tracking-wide font-medium">Voltar para a busca</span>
          </Link>
          <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--muted)' }}>Privacidade</span>
        </header>

        {/* ── TÍTULO ── */}
        <div className="mb-10 animate-[fadeUp_.7s_ease-out_.08s_both]">
          <div className="flex items-center gap-3 mb-5">
            <span className="w-9 h-px" style={{ background: 'var(--gold)' }} />
            <span className="text-[16px] tracking-[0.18em] uppercase font-medium" style={{ color: 'var(--gold)' }}>Aviso de privacidade</span>
          </div>
          <h1 className="text-[2rem] md:text-[2.8rem] font-semibold leading-[1.05] tracking-[-0.035em]">
            Seus dados ficam na sua máquina.
          </h1>
          <p className="mt-4 text-[17px] leading-relaxed font-light" style={{ color: 'var(--ink-3)' }}>
            O FindBus é <span style={{ color: 'var(--ink)', fontWeight: 500 }}>local-first</span>: as buscas rodam no seu
            computador. Esta página diz o que é gerado, para onde vai e como apagar tudo — sem enrolação.
          </p>
        </div>

        <div className="space-y-5">

          <Section kicker="Nada de rastreamento" title="Sem cookies, sem cadastro, sem servidor nosso" delay={0}>
            <p>A webapp não usa cookies, não rastreia e não envia seus dados a nenhum servidor. Não existe cadastro —
              não coletamos nome, e-mail, telefone ou localização.</p>
            <p>Os resultados que você vê são <strong style={{ color: 'var(--ink)', fontWeight: 500 }}>raspados de sites
              públicos</strong> das operadoras (ClickBus, Buser, FlixBus, QueroPassagem, DeOnibus, Buson e BlaBlaCar)
              e não passam por nenhum servidor do FindBus.</p>
          </Section>

          <Section kicker="No seu computador" title="O que é gerado (só em data/ do projeto)" delay={90}>
            <p>Tudo que existe em disco fica na pasta <Code>data/</Code> do repositório, em três tipos de arquivo:</p>
            <ul className="space-y-2.5 pl-4">
              {[
                { item: 'data/scraper_cache.db', desc: 'cache de preços/horários das operadoras, com validade de 6h' },
                { item: 'data/stealth_state/', desc: 'estado anti-detecção: pool de saídas IP, identidades sintéticas de navegador, eventos de rotação — sem nenhum dado seu' },
                { item: 'data/browser_profile/', desc: 'perfis de navegador (cookies das operadoras) para acelerar buscas repetidas' },
              ].map((row) => (
                <li key={row.item} className="flex items-start gap-2.5">
                  <span className="mt-2 w-1.5 h-1.5 rounded-full shrink-0" style={{ background: 'var(--gold)' }} />
                  <span><Code>{row.item}</Code> — {row.desc}</span>
                </li>
              ))}
            </ul>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>Por quê:</strong> para coletar passagens nas
              operadoras sem ser bloqueado. <strong style={{ color: 'var(--ink)', fontWeight: 500 }}>Para onde vai:</strong>{' '}
              nada sai para servidor nosso.</p>
          </Section>

          <Section kicker="Seja transparente" title="Seu IP público pode ser visto por terceiros" delay={180}>
            <Callout>
              <p><strong>Quando o pool de proxies grátis está ativo, o IP público da sua máquina é visível para os
                relés de proxy</strong> (terceiros que podem registrá-lo) e para as listas públicas de onde o pool é
                colhido. Não encaminhe dados sensíveis por esse caminho — o FindBus só trafega buscas de passagem
                por sites públicos.</p>
            </Callout>
            <p>Você pode desligar o pool de proxies e sair pela sua própria conexão: basta setar{' '}
              <Code>stealth.enabled: false</Code> em <Code>config/default_settings.yaml</Code>
              {' '}(&ldquo;modo direct&rdquo; — menos terceiros, porém a operadora vê seu IP residencial).</p>
            <p>Se você configurar o solver de CAPTCHA opcional (<Code>2captcha</Code> via <Code>CAPTCHA_API_KEY</Code>),
              os desafios de CAPTCHA são enviados a esse serviço. Sem a chave, o fluxo não sai da sua máquina.</p>
          </Section>

          <Section kicker="LGPD" title="Base legal e retenção" delay={270}>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>Base legal (LGPD):</strong> legítimo interesse do
              titular na busca local de preços, com minimização — nenhum dado de contato é tratado, e
              preços/horários das operadoras não são dados pessoais.</p>
            <p><strong style={{ color: 'var(--ink)', fontWeight: 500 }}>Retenção:</strong> o cache expira em 6h;
              saídas mortas de proxy expiram em 48h. Para o resto (estado stealth e perfis de browser),
              recomenda-se apagar a cada ~30 dias sem uso.</p>
          </Section>

          <Section kicker="Seu direito" title="Como apagar tudo" delay={360}>
            <p>Um comando apaga <Code>data/stealth_state</Code>, <Code>data/browser_profile</Code> e os caches <Code>*.db</Code> — nada fica em nuvem, o esquecimento é imediato e local:</p>
            <Callout>
              <p className="font-mono text-[15px]">findbus wipe</p>
            </Callout>
            <p>Manualmente (Linux/macOS): <Code>rm -rf data/stealth_state data/browser_profile data/*.db</Code>.</p>
          </Section>

        </div>

        {/* ── RODAPÉ ── */}
        <footer className="mt-12 pt-6 text-[15px] flex items-center justify-between flex-wrap gap-3 animate-[fadeUp_.6s_ease-out_.2s_both]"
          style={{ borderTop: '1px solid var(--line)', color: 'var(--muted)' }}>
          <span>Documento completo no repositório: <Code>docs/privacy.md</Code></span>
          <Link href="/" className="flex items-center gap-2 transition-opacity hover:opacity-70" style={{ color: 'var(--ink-3)' }}>
            <ArrowLeft s={14} /> Início
          </Link>
        </footer>
      </main>
    </div>
  );
}
