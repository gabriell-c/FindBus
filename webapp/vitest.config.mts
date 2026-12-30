import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// Infra de teste do front (FE-1): Vitest + @testing-library/react + jsdom.
// Os testes ficam em webapp/test/ e rodam com `npm run test` (vitest run).
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./test/setup.ts'],
    include: ['test/**/*.test.{ts,tsx}'],
  },
});
