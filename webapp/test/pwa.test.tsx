/**
 * P5/PD-1 — PWA: regra de registro do service worker (só produção) +
 * validade do manifest.webmanifest.
 *
 * O registro em si acontece em produção via /sw-register.js (tag <script>
 * colocada pelo _document.tsx, que a omite em dev). lib/pwa.ts espelha a
 * decisão como função pura para testar em jsdom:
 *  - 'production' + navigator.serviceWorker presente → registra '/sw.js';
 *  - dev/teste → NÃO registra;
 *  - sem serviceWorker no navegador → NÃO registra.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import {
  shouldRegisterServiceWorker,
  registerServiceWorker,
  SERVICE_WORKER_PATH,
} from '../lib/pwa';

const repoRoot = process.cwd(); // vitest roda a partir de webapp/

function stubServiceWorker(register?: () => void) {
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: register ? { register: vi.fn(register) } : undefined,
  });
}

describe('PD-1 — registro do service worker', () => {
  afterEach(() => {
    delete (navigator as unknown as Record<string, unknown>).serviceWorker;
  });

  it('decide por ambiente: produção registra; dev/teste não', () => {
    const register = vi.fn();
    stubServiceWorker(register);
    expect(shouldRegisterServiceWorker('production')).toBe(true);
    expect(shouldRegisterServiceWorker('development')).toBe(false);
    expect(shouldRegisterServiceWorker('test')).toBe(false);
  });

  it('registra /sw.js quando em produção com suporte do navegador', () => {
    const register = vi.fn().mockResolvedValue({});
    stubServiceWorker(register);
    registerServiceWorker('production');
    expect(register).toHaveBeenCalledTimes(1);
    expect(register).toHaveBeenCalledWith(SERVICE_WORKER_PATH);

    // Em dev nunca registra.
    register.mockClear();
    registerServiceWorker('development');
    expect(register).not.toHaveBeenCalled();
  });

  it('não registra quando o navegador não tem serviceWorker', () => {
    delete (navigator as unknown as Record<string, unknown>).serviceWorker;
    expect(shouldRegisterServiceWorker('production')).toBe(false);
    expect(() => registerServiceWorker('production')).not.toThrow();
  });
});

describe('PD-1 — manifest PWA', () => {
  it('manifest.webmanifest existe, é válido e aponta para ícones 192/512', () => {
    const manifestPath = join(repoRoot, 'public', 'manifest.webmanifest');
    expect(existsSync(manifestPath)).toBe(true);
    const manifest = JSON.parse(readFileSync(manifestPath, 'utf8')) as {
      name: string;
      short_name?: string;
      theme_color?: string;
      start_url?: string;
      display?: string;
      icons?: Array<{ src: string; sizes: string; type: string }>;
    };

    expect(manifest.name).toBe('FindBus');
    expect(manifest.short_name).toBeTruthy();
    expect(manifest.theme_color).toBeTruthy();
    expect(manifest.display).toMatch(/standalone|fullscreen/);
    expect(manifest.start_url ?? '/').toBeTruthy();

    const sizes = (manifest.icons ?? []).map((i) => i.sizes);
    expect(sizes).toContain('192x192');
    expect(sizes).toContain('512x512');
    for (const icon of manifest.icons ?? []) {
      expect(existsSync(join(repoRoot, 'public', icon.src))).toBe(true);
    }
  });

  it('service worker, script de registro e boot de tema existem em public/', () => {
    expect(existsSync(join(repoRoot, 'public', 'sw.js'))).toBe(true);
    expect(existsSync(join(repoRoot, 'public', 'sw-register.js'))).toBe(true);
    expect(existsSync(join(repoRoot, 'public', 'theme-boot.js'))).toBe(true);
  });
});
