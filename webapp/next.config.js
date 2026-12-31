/** @type {import('next').NextConfig} */

// P04 — base do backend para os rewrites (server-side, NUNCA exposta ao browser).
// Vem de API_BASE_INTERNAL (ver webapp/.env.example); default de dev: 127.0.0.1:8000.
const apiBase = process.env.API_BASE_INTERNAL || 'http://127.0.0.1:8000';

const nextConfig = {
  reactStrictMode: true,
  compress: true,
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
        source: '/api/cities',
        destination: `${apiBase}/api/cities`,
      },
      {
        source: '/api/search',
        destination: `${apiBase}/api/search`,
      },
    ];
  },
}

module.exports = nextConfig
