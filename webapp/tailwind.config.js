/**
 * @type {import('tailwindcss').Config}
 *
 * Fonte única de verdade do visual do FindBus.
 *
 * Os tokens SEMÂNTICOS abaixo espelham as cores que a UI já usa (sem risco
 * visual, pois apenas ESTENDEM a paleta padrão — as classes `indigo-600` etc.
 * continuam válidas até os componentes migrarem aos tokens). Nova regra:
 * componentes novos / reescritos usam SEMPRE os tokens:
 *
 *   - primary  (indigo)  → ações, foco, seleção, botões
 *   - success  (emerald) → economia / destaque positivo
 *   - danger   (red)     → erros
 *   - accent   (purple)  → rota direta / comparação
 *   - neutral  (slate)   → fundo, texto, bordas, hierarquia
 */
const colors = require('tailwindcss/colors');

module.exports = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx}",
    "./components/**/*.{js,ts,jsx,tsx}",
    "./styles/**/*.{css,scss,sass}"
  ],
  theme: {
    extend: {
      colors: {
        primary: colors.indigo,
        success: colors.emerald,
        danger: colors.red,
        accent: colors.purple,
        neutral: colors.slate,
      },
      // Sombras consistentes (hoje há shadow-sm / shadow-lg / shadow-indigo-500/20 soltas)
      boxShadow: {
        card: '0 1px 3px 0 rgb(0 0 0 / 0.08), 0 1px 2px -1px rgb(0 0 0 / 0.08)',
        'card-hover': '0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1)',
        'glow-primary': '0 10px 15px -3px rgb(79 70 229 / 0.2)',
      },
      // Raios consistentes (rounded-xl/2xl já usados — nomeamos os 2 padrões)
      borderRadius: {
        card: '1rem',      // = rounded-xl (cartões, inputs)
        'card-lg': '1.5rem' // = rounded-2xl (cartões grandes)
      },
      // Espaçamento base (8px grid)
      spacing: {
        '2xs': '0.125rem',
      },
    }
  },
  plugins: []
}
