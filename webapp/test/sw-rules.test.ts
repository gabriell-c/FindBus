/**
 * SW-SSE / SW-4 — regras de cache do service worker (public/sw.js):
 *  - o stream SSE (`GET /api/search/stream`) continua network-first, mas
 *    NUNCA é cacheado — um replay offline exibiria um stream velho;
 *  - os caches têm teto por nome (50 em API_CACHE / 200 em STATIC_CACHE):
 *    excedendo, evicta as entradas mais antigas.
 *
 * O sw.js é um script de worker sem sistema de módulos (não faz parte do
 * bundle do Next), então os testes leem o arquivo e asserem as condições
 * da lógica (padrão aprovado para este arquivo — ver docs/ci.md "webapp").
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const repoRoot = process.cwd(); // vitest roda a partir de webapp/

function swSource(): string {
  return readFileSync(join(repoRoot, 'public', 'sw.js'), 'utf8');
}

/** Isola o bloco do branch de API (do `if (isApi) {` até o `return;` dele). */
function apiBranch(src: string): string {
  const start = src.indexOf('if (isApi) {');
  expect(start, 'branch `if (isApi)` ausente do sw.js').toBeGreaterThan(-1);
  const end = src.indexOf('\n  }', start);
  return src.slice(start, end === -1 ? src.length : end);
}

describe('SW-SSE — o service worker não cacheia o stream SSE', () => {
  it('define o pathname do stream como constante', () => {
    expect(swSource()).toMatch(/const SSE_STREAM_PATH = '\/api\/search\/stream';/);
  });

  it('o cache.put do branch API é guardado pela exclusão do stream', () => {
    const branch = apiBranch(swSource());
    expect(branch).toMatch(/net\.ok\s*&&\s*url\.pathname\s*!==\s*SSE_STREAM_PATH/);
  });

  it('o stream segue network-first: fetch antes do fallback de cache', () => {
    const branch = apiBranch(swSource());
    const fetchIdx = branch.indexOf('await fetch(req)');
    const matchIdx = branch.indexOf('cache.match(req)');
    expect(fetchIdx).toBeGreaterThan(-1);
    expect(matchIdx).toBeGreaterThan(fetchIdx);
  });
});

describe('SW-4 — teto por cache com evicção das mais antigas', () => {
  it('define os tetos 50 (API) e 200 (estáticos)', () => {
    const src = swSource();
    expect(src).toMatch(/const API_CACHE_MAX = 50;/);
    expect(src).toMatch(/const STATIC_CACHE_MAX = 200;/);
  });

  it('evicta as mais antigas ao exceder (keys em ordem de inserção, slice das primeiras)', () => {
    const src = swSource();
    expect(src).toMatch(/async function trimCache\(cacheName, maxEntries\)/);
    expect(src).toMatch(/if \(keys\.length <= maxEntries\) return;/);
    expect(src).toMatch(/keys\.slice\(0, keys\.length - maxEntries\)/);
    expect(src).toMatch(/cache\.delete\(k\)/);
  });

  it('aplica o teto a cada put (branch API + navegação + estáticos)', () => {
    const src = swSource();
    const fetchPart = src.slice(src.indexOf("addEventListener('fetch'"));
    /* 3 puts guardados: branch API (1) + navegação offline (1) + estáticos (1). */
    expect(fetchPart.match(/await trimCache\(/g)).toHaveLength(3);
    expect(fetchPart).toContain('await trimCache(API_CACHE, API_CACHE_MAX)');
    expect(fetchPart).toContain('await trimCache(STATIC_CACHE, STATIC_CACHE_MAX)');
  });

  it('aplica o teto também no activate (limpeza de uma vez)', () => {
    const src = swSource();
    const activate = src.slice(src.indexOf("addEventListener('activate'"));
    expect(activate).toContain('await trimCache(API_CACHE, API_CACHE_MAX)');
    expect(activate).toContain('await trimCache(STATIC_CACHE, STATIC_CACHE_MAX)');
  });
});
