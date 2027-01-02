import { Poppins } from 'next/font/google';
import type { AppProps } from 'next/app';
import { I18nProvider } from '../i18n';
import '../styles/globals.css';

// Poppins (substitui a injeção de <link> via JS no index.tsx).
// `weight` segue discreto (300-700) porque este next/font modela o Poppins com
// pesos fixos, não como fonte variável (`weight: 'variable'` não passa no type).
//
// Onda T9 (performance): apenas `style: ['normal']` — as itálicas reais do
// Poppins (300/400/500) saíram do bundle; os usos decorativos de `italic`
// (hero, títulos de estado vazio, _error) ficam com itálica sintética do
// navegador (font-synthesis: oblique) — aceitável para texto pontual.
//
// Limitação documentada (subsets): no next/font do Next 16 (16.5.x), a opção
// `subsets` NÃO filtra os blocos @font-face que entram no build — a URL do
// Google Fonts é montada só de família + eixos (pesos/estilos) + display, e
// o loader baixa TODOS os subconjuntos da resposta da API css2 (o Poppins
// traz devanagari, latin-ext e latin — 3 blocos por peso/estilo). `subsets`
// só decide quais arquivos são PRELOADados (find-font-files-in-css:
// `preloadFontFile: subsets.includes(currentSubset)`). Ou seja: não há
// configuração que retire o subset Devanagari do bundle; a única alavanca
// que temos aqui é o `style` (metade dos arquivos). `subsets: ['latin']`
// fica por isso mesmo (preload correto, sem efeito no tamanho).
const poppins = Poppins({
  subsets: ['latin'],
  weight: ['300', '400', '500', '600', '700'],
  style: ['normal'],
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
