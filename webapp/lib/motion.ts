/**
 * T21 — gate de `prefers-reduced-motion` para os efeitos JS de movimento da
 * home (MagneticButton e Spotlight em pages/index.tsx): quando o usuário
 * pediu movimento reduzido no SO, os handlers de mouse deixam de alimentar
 * transforms JS (o restante da UI — transições CSS de cor/sombra — continua).
 *
 * Lê o media query no mount (lazy init, SSR-safe) e acompanha mudanças via
 * o evento `change` do MediaQueryList. Sem dependência nova.
 */
import { useEffect, useState } from 'react';

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(
    () =>
      typeof window !== 'undefined' &&
      window.matchMedia(REDUCED_MOTION_QUERY).matches,
  );

  useEffect(() => {
    const mql = window.matchMedia(REDUCED_MOTION_QUERY);
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    mql.addEventListener('change', onChange);
    return () => mql.removeEventListener('change', onChange);
  }, []);

  return reduced;
}
