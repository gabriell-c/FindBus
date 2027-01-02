/** @type {import('next').NextConfig} */

// P04 — base do backend para os rewrites (server-side, NUNCA exposta ao browser).
// Vem de API_BASE_INTERNAL (ver webapp/.env.example); default de dev: 127.0.0.1:8000.
const apiBase = process.env.API_BASE_INTERNAL || 'http://127.0.0.1:8000';

// P5/DE-1 — CSP restrita, aplicada apenas em produção (next build / next start).
// No dev (next dev) o Next injeta scripts inline (fast-refresh/dev overlay);
// puxar 'self' de script-src lá quebraria o fluxo atual de dev, então o
// headers() abaixo devolve [] quando NODE_ENV=development.
//   * script-src 'self' — o boot do tema vira /theme-boot.js (arquivo em
//     public/) em produção; sem 'unsafe-inline'.
//   * style-src 'unsafe-inline' — o app usa style attributes e o next/font
//     injeta <style> crítico; mantido.
//   * connect-src libera 127.0.0.1/localhost:8000 — fetch direto ao backend
//     sem passar pelo proxy (o padrão de hoje é URL relativa /api/*).
// DE-1/INTEG — o build de produção é OBRIGATORIAMENTE webpack (`npm run
// build` = `next build --webpack`): o Turbopack injeta um bootstrap INLINE
// (<script>(globalThis["TURBOPACK"]...), impossível de hash/nonce em
// headers() estáticos) que viola script-src 'self' e quebra a hidratação
// no browser real (ache: e2e_browser, 2026-12-31). O build webpack do
// Pages Router tem TODOS os scripts executáveis externos (src=) + só o
// __NEXT_DATA__ JSON inline (não executável) — CSP íntegra sem 'unsafe-inline'.
const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  "img-src 'self' data:",
  "connect-src 'self' http://127.0.0.1:8000 http://localhost:8000",
  "frame-ancestors 'none'",
  "base-uri 'self'",
].join('; ');

const nextConfig = {
  reactStrictMode: true,
  compress: true,
  async headers() {
    // Dev: nenhum header extra — o behavior de dev atual (sem CSP) é mantido.
    if (process.env.NODE_ENV === 'development') return [];
    return [
      {
        source: '/:path*',
        headers: [{ key: 'Content-Security-Policy', value: CSP }],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: '/api/health',
        destination: `${apiBase}/api/health`,
      },
      {
        source: '/api/cities/search',
        destination: `${apiBase}/api/cities/search`,
      },
      {
        source: '/api/search',
        destination: `${apiBase}/api/search`,
      },
      // P5/ST-2 — SSE de busca (GET; eventos partial/done/error do P4).
      // EventSource só suporta GET, por isso o endpoint é um GET à parte do
      // POST /api/search (que continua como fallback).
      {
        source: '/api/search/stream',
        destination: `${apiBase}/api/search/stream`,
      },
      // P5/SRC-PAINEL — saúde das 7 fontes.
      {
        source: '/api/sources',
        destination: `${apiBase}/api/sources`,
      },
      // T20 — barra de min-preço por dia da grade de datas (fan-out
      // cache-first no backend; teto de 14 dias). Aditivo: endpoint novo
      // (backend antigo sem ele → a barra se oculta silenciosamente).
      {
        source: '/api/prices/calendar',
        destination: `${apiBase}/api/prices/calendar`,
      },
      // DASHBOARD — histórico de preço local (GET /api/prices/history, T7):
      // SO leitura do SQLite do cache (dado de observação, postura
      // documentada). Sem este rewrite o fetch relativo do painel 404 no
      // servidor Next e o dashboard ficaria oculto para sempre mesmo com o
      // backend no ar (o fallback silencioso esconde o sintoma).
      {
        source: '/api/prices/history',
        destination: `${apiBase}/api/prices/history`,
      },
      // M1/MONITOR — GET /api/searches (M2: ring buffer em memória das
      // buscas finalizadas, POST /api/search e SSE /api/search/stream;
      // 200 sempre, [] honesto quando vazio/restart). Mesmo padrão D1:
      // sem o rewrite o fetch relativo 404 no servidor Next e o painel
      // "Buscas recentes" ficaria oculto para sempre (o fallback
      // silencioso esconderia o sintoma).
      {
        source: '/api/searches',
        destination: `${apiBase}/api/searches`,
      },
      // M1/MONITOR — GET /api/events (M3: cauda do
      // data/stealth_state/rotation_events.jsonl via o leitor existente
      // RotationAudit.tail; arquivo ausente → []; 200 sempre). Mesma
      // lição D1 acima (sem rewrite = painel "Eventos ao vivo" oculto
      // para sempre).
      {
        source: '/api/events',
        destination: `${apiBase}/api/events`,
      },
    ];
  },
}

module.exports = nextConfig
