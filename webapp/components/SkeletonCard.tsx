/**
 * SkeletonCard - Componente de loading com animação shimmer
 * Substitui o indicador de carregamento genérico por cards skeleton
 * no formato dos ResultCards.
 */
import React, { useEffect, useState } from 'react'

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
  return <span className="block rounded-md bg-zinc-200 dark:bg-zinc-700 animate-pulse" style={{ opacity }} />
}

export default function SkeletonCard() {
  return (
    <div className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white/70 dark:bg-zinc-90/70 p-5">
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
      <div className="flex items-center justify-between pt-4 border-t border-zinc-100 dark:border-zinc-800">
        <SkeletonPulse />
        <SkeletonPulse />
      </div>
    </div>
  )
}