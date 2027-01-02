import { Head, Html, Main, NextScript } from 'next/document';

/**
 * Script do tema (data-theme) ANTES da primeira pintura: lê a escolha do
 * usuário (localStorage 'theme') e, sem, a preferência do sistema
 * (prefers-color-scheme). Sem ele, o usuário dark vê um flash do tema
 * claro no load (achado FE-5). A lógica espelha readInitialTheme de
 * pages/index.tsx — manter as duas em sincronia.
 *
 * P5/DE-1 + PD-1 — em PRODUÇÃO o script sai via arquivo externo
 * (public/theme-boot.js) para caber na CSP `script-src 'self'`; em dev
 * segue inline (o Next dev injeta scripts inline de qualquer modo e o
 * headers() do next.config.js não aplica CSP no dev).
 */
const THEME_BOOT_SCRIPT = `(function () {
  var theme = null;
  try {
    var saved = window.localStorage.getItem('theme');
    if (saved === 'light' || saved === 'dark') theme = saved;
  } catch (err) {
    /* storage bloqueado (modo privado): cai na preferência do sistema */
  }
  if (!theme && window.matchMedia) {
    theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', theme || 'light');
})();`;

export default function Document() {
  const isProduction = process.env.NODE_ENV === 'production';
  return (
    <Html lang="pt-BR">
      <Head>
        {/* L1 — logo da casa (arte do usuário, 2027-01): variantes em
            public/logo/ (preto/branco croppadas p/ o header por tema; a
            dourada gera os ícones via resampler stdlib — favicon 64,
            apple-touch 180, PWA 192/512 em public/icons/). O dourado é o
            accent da casa (token --gold): lê em aba clara E escura. */}
        <link rel="icon" type="image/png" href="/logo/findbus-favicon-64.png" />
        {/* P5/PD-1 — PWA: manifest + ícone apple-touch (ícones derivados da
            logo dourada, 2027-01; antes eram genéricos de
            scripts/generate_icons.py — script fica só de referência). */}
        <link rel="manifest" href="/manifest.webmanifest" />
        <meta name="mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="default" />
        <link rel="apple-touch-icon" sizes="180x180" href="/logo/findbus-apple-touch-180.png" />
        {isProduction ? (
          /* P5/DE-1 — CSP de produção: script externo, não inline. Sincrono
             de propósito (rode ANTES da 1ª pintura, sem flash de tema —
             Q16b/FE-5); a regra no-sync-scripts se aplica a scripts que
             bloqueiam o parse, e este roda no <head> antes do body. */
          // eslint-disable-next-line @next/next/no-sync-scripts
          <script src="/theme-boot.js" />
        ) : (
          <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
        )}
        {/* P5/PD-1 — service worker: registra APENAS em produção; em dev
            (next dev / NODE_ENV=development) não ativa (regra espelhada em
            lib/pwa.ts: shouldRegisterServiceWorker). `defer` para não
            bloquear o parse (registro pós-load). */}
        {isProduction && <script src="/sw-register.js" defer />}
      </Head>
      <body>
        <Main />
        <NextScript />
      </body>
    </Html>
  );
}
