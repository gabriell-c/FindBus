import { Poppins } from 'next/font/google';
import type { AppProps } from 'next/app';
import '../styles/globals.css';

// Poppins (substitui a injeção de <link> via JS no index.tsx).
// Itálicas 300/400/500 do CSS antigo não são suportadas pelo next/font,
// então usamos o eixo normal 300-700; itálicas caem em fallback do browser.
const poppins = Poppins({
  subsets: ['latin'],
  weight: ['300', '400', '500', '600', '700'],
  display: 'swap',
});

export default function MyApp({ Component, pageProps }: AppProps) {
  return (
    <div className={poppins.className}>
      <Component {...pageProps} />
    </div>
  );
}
