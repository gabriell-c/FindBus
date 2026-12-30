/**
 * SkeletonCard - Componente de loading com animação shimmer
 * Substitui o indicador de carregamento genérico por cards skeleton
 * no formato dos ResultCards.
 * Q16b — cores por tokens de tema (antes 'dark:bg-zinc-90/70' — shade
 * inexistente no TW4 — e dark: pelo prefers-color-scheme do SO, que não
 * acompanha o data-theme da página).
 */
import { useEffect, useState } from 'react'

const SKELETON_STEPS = 3

function SkeletonPulse() {
  const [step, setStep] = useState(0)

  useEffect(() => {
    const interval = setInterval(() => {
      setStep(s => (s + 1) % SKELETON_STEPS)
    }, 600)
    return () => clearInterval(interval)
  }, [])

  const opacity = step === 0 ? 0.3 : step === 1 ? 0.6 : 0.3
  return <span className="block rounded-md animate-pulse" style={{ opacity, background: 'var(--surface-2)' }} />
}

export default function SkeletonCard() {
  return (
    <div className="rounded-xl border bg-[var(--surface)] p-5" style={{ borderColor: 'var(--line)' }}>
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-3">
          <SkeletonPulse />
          <div className="space-y-2">
            <SkeletonPulse />
            <SkeletonPulse />
          </div>
        </div>
        <SkeletonPulse />
      </div>

      {/* Route info */}
      <div className="space-y-3 mb-4">
        <div className="flex items-center gap-2">
          <SkeletonPulse />
          <SkeletonPulse />
          <SkeletonPulse />
        </div>
        <div className="flex items-center gap-2">
          <SkeletonPulse />
          <SkeletonPulse />
        </div>
      </div>

      {/* Price & CTA */}
      <div className="flex items-center justify-between pt-4" style={{ borderTop: '1px solid var(--line)' }}>
        <SkeletonPulse />
        <SkeletonPulse />
      </div>
    </div>
  )
}