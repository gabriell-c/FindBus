import { Poppins } from 'next/font/google';
import type { AppProps } from 'next/app';
import { I18nProvider } from '../i18n';
import '../styles/globals.css';

// Poppins (substitui a injeção de <link> via JS no index.tsx).
// O next/font do Next 16 expõe as itálicas do Poppins (`styles: ["normal","italic"]`
// no font-data.json), então as itálicas 300/400/500 do CSS antigo são carregadas
// de verdade via `style: ['normal','italic']` — não há mais fallback sintético.
// `weight` segue discreto (300-700) porque este next/font modela o Poppins com
// pesos fixos, não como fonte variável (`weight: 'variable'` não passa no type).
const poppins = Poppins({
  subsets: ['latin'],
  weight: ['300', '400', '500', '600', '700'],
  style: ['normal', 'italic'],
  display: 'swap',
});

export default function MyApp({ Component, pageProps }: AppProps) {
  /* P5/PD-2 — provider de i18n (pt/en, localStorage 'findbus.lang', default
     pt-BR). SSR inicializa em 'pt' de ambos os lados; effect pós-mount aplica
     o idioma salvo (mesmo padrão Q14/FE-2 da casa — sem mismatch). */
  return (
    <I18nProvider>
      <div className={poppins.className}>
        <Component {...pageProps} />
      </div>
    </I18nProvider>
  );
}
