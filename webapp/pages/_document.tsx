import { Head, Html, Main, NextScript } from 'next/document';

/**
 * Script inline que aplica o tema (data-theme) ANTES da primeira pintura:
 * lê a escolha do usuário (localStorage 'theme') e, sem, a preferência do
 * sistema (prefers-color-scheme). Sem ele, o usuário dark vê um flash do
 * tema claro no load (achado FE-5). A lógica espelha readInitialTheme
 * de pages/index.tsx — manter as duas em sincronia.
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
  return (
    <Html lang="pt-BR">
      <Head>
        <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT_SCRIPT }} />
      </Head>
      <body>
        <Main />
        <NextScript />
      </body>
    </Html>
  );
}
