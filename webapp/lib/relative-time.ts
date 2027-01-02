/**
 * M1 — tempo relativo ("agora / há N min / há N h / há N d") dos painéis
 * da página /monitor (última coleta dos provedores, buscas recentes,
 * eventos de auditoria).
 *
 *  - `relativeBucket` é PURO (fácil de testar, sem React/i18n): devolve o
 *    bucket + o número; a frase traduzida vive nas chaves `monitor.rel.*`
 *    (P5: números/datas NUNCA são traduzidos — só a frase);
 *  - `useRelativeTime` é o hook dos painéis: tick de 1s (padrão
 *    ElapsedClock, Q18 — `window.setInterval` da casa, sem lib de timer)
 *    + cleanup em unmount. O estado parte de 0 (neutro, igual no SSR) e o
 *    effect pós-mount aplica `Date.now()` — sem mismatch de hidratação
 *    (padrão Q14/FE-2 da casa).
 */
import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';

export type RelBucket = 'now' | 'min' | 'hour' | 'day';

/** <90s → "agora"; <60min → min; <24h → h; senão dias (arredondado). */
export function relativeBucket(targetMs: number, nowMs: number): { kind: RelBucket; n: number } {
  const sec = Math.max(0, Math.floor((nowMs - targetMs) / 1000));
  if (sec < 90) return { kind: 'now', n: sec };
  const min = Math.max(1, Math.round(sec / 60));
  if (min < 60) return { kind: 'min', n: min };
  const hour = Math.max(1, Math.round(sec / 3600));
  if (hour < 24) return { kind: 'hour', n: hour };
  return { kind: 'day', n: Math.max(1, Math.round(sec / 86_400)) };
}

/**
 * Devolve { nowMs, label }: `label(targetMs)` converte um instantâneo (ms
 * UTC) na frase i18n do bucket. `nowMs = 0` (pré-mount) clampada → "agora"
 * — a imprecisão de ~1s some quando o effect aplica `Date.now()`.
 */
export function useRelativeTime(): { nowMs: number; label: (targetMs: number) => string } {
  const { t } = useI18n();
  /* Padrão Q14/FE-2 — inicial neutro (0) em ambos os lados da hidratação. */
  const [nowMs, setNowMs] = useState(0);

  useEffect(() => {
    /* eslint-disable react-hooks/set-state-in-effect */
    setNowMs(Date.now());
    /* eslint-enable react-hooks/set-state-in-effect */
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const label = (targetMs: number): string => {
    const b = relativeBucket(targetMs, nowMs);
    switch (b.kind) {
      case 'now':
        return t('monitor.rel.now');
      case 'min':
        return t('monitor.rel.min', { n: b.n });
      case 'hour':
        return t('monitor.rel.hour', { n: b.n });
      case 'day':
        return t('monitor.rel.day', { n: b.n });
    }
  };

  return { nowMs, label };
}
