/**
 * SW-SSE / SW-4 / SW-QUOTA — regras de cache do service worker (public/sw.js):
 *  - o stream SSE (`GET /api/search/stream`) continua network-first, mas
 *    NUNCA é cacheado — um replay offline exibiria um stream velho;
 *  - os caches têm teto por nome (50 em API_CACHE / 200 em STATIC_CACHE):
 *    excedendo, evicta as entradas mais antigas;
 *  - SW-QUOTA: a gravação de cache (put + trim) é isolada em try/catch
 *    próprio (`putAndTrim`): estouro de quota NÃO derruba a resposta online
 *    (antes, cache.put falhando escapava para o catch de rede e virava 503
 *    / página offline mesmo com a rede funcionando).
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
    /* 3 writes isolados via putAndTrim: branch API (1) + navegação (1) +
       estáticos (1); o trim fica DENTRO do putAndTrim (1 ocorrência aqui). */
    expect(fetchPart.match(/await putAndTrim\(/g)).toHaveLength(3);
    expect(fetchPart).toContain('await putAndTrim(API_CACHE, API_CACHE_MAX, req, net.clone())');
    expect((fetchPart.match(/await putAndTrim\(STATIC_CACHE, STATIC_CACHE_MAX, req, net\.clone\(\)\);/g) ?? []).length).toBe(2);
    expect(src).toMatch(/async function putAndTrim\(cacheName, maxEntries, req, res\)/);
    /* O put/trim é o dono do teto no fetch handler — sem `cache.put`
       solto fora do helper (ele é quem escapava p/ o catch de rede). */
    expect(fetchPart.match(/await cache\.put\(/g) ?? []).toHaveLength(0);
  });

  it('aplica o teto também no activate (limpeza de uma vez)', () => {
    const src = swSource();
    const activate = src.slice(src.indexOf("addEventListener('activate'"));
    expect(activate).toContain('await trimCache(API_CACHE, API_CACHE_MAX)');
    expect(activate).toContain('await trimCache(STATIC_CACHE, STATIC_CACHE_MAX)');
  });
});

describe('SW-QUOTA — estouro de quota não derruba a resposta online', () => {
  it('putAndTrim isola put/trim em try/catch próprio (logado, não silencioso)', () => {
    const src = swSource();
    const helper = src.slice(
      src.indexOf('async function putAndTrim'),
      src.indexOf('const OFFLINE_HTML'),
    );
    expect(helper).toMatch(/await cache\.put\(req, res\);/);
    expect(helper).toMatch(/await trimCache\(cacheName, maxEntries\);/);
    /* try/catch PRÓPRIO, depois do fetch de rede (que continua no catch
       de transporte de cada branch) — a resposta online segue valendo. */
    expect(helper).toMatch(/try\s*\{[\s\S]*cache\.put[\s\S]*trimCache[\s\S]*catch\s*\(\s*err\s*\)\s*\{\s*console\.warn/);
  });

  it('o branch API só chama putAndTrim guardado pelo SSE (stream segue fora do cache)', () => {
    const branch = apiBranch(swSource());
    expect(branch).toMatch(
      /if \(net\.ok\s*&&\s*url\.pathname\s*!==\s*SSE_STREAM_PATH\)\s*\{[\s\S]*?await putAndTrim\(API_CACHE, API_CACHE_MAX, req, net\.clone\(\)\);[\s\S]*?\n\s+\}/,
    );
    /* putAndTrim NUNCA joga: a falha de cache não entra no catch de rede
       (que produz o 503 JSON offline). */
    expect(branch.match(/await putAndTrim\(/g)).toHaveLength(1);
    expect(branch).toContain('return net;');
  });
});
