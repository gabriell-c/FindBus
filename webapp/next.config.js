/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Disable Fast Refresh for more stable testing
  // fastRefresh: false,
  async rewrites() {
    return [
      {
        source: '/api/cities/search',
        destination: 'http://127.0.0.1:8000/api/cities/search',
      },
      {
        source: '/api/cities',
        destination: 'http://127.0.0.1:8000/api/cities',
      },
      {
        source: '/api/search',
        destination: 'http://127.0.0.1:8000/api/search',
      },
    ];
  },
}

module.exports = nextConfig
