import { useEffect, useId, useRef, useState } from 'react';
import type { FC } from 'react';
import { useI18n } from '../i18n';

interface DateGridProps {
  onDateSelect: (date: string) => void;
  selectedDate: string;
  label?: string;
  disabled?: boolean;
  /** Menor data aceita pelo calendário livre (ex.: a volta não pode ser antes da ida). */
  minDate?: string;
}

const formatDate = (date: Date) => {
  const day = date.getDate().toString().padStart(2, '0');
  const month = (date.getMonth() + 1).toString().padStart(2, '0');
  const year = date.getFullYear();
  return `${day}/${month}/${year}`;
};

const formatDateISO = (d: Date) => {
  const year = d.getFullYear();
  const month = (d.getMonth() + 1).toString().padStart(2, '0');
  const day = d.getDate().toString().padStart(2, '0');
  return `${year}-${month}-${day}`;
};

export const DateGrid: React.FC<DateGridProps> = ({ onDateSelect, selectedDate, label, disabled, minDate }) => {
  const { t } = useI18n();
  const [showGrid, setShowGrid] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const gridId = useId();

  /* 'Hoje' recalcula a cada abertura (a grade fecha no SSR, então não há
     mismatch de hidratação; o atalho nunca fica congelado na data da build). */
  const today = new Date();

  // Q17 — atalhos mantidos + calendário livre (abaixo). Rótulos via i18n.
  const datesToShow = [
    { label: t('date.today'), date: new Date(today), isToday: true },
    { label: t('date.tomorrow'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1), isToday: false },
    { label: t('date.plus7'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7), isToday: false },
    { label: t('date.plus30'), date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 30), isToday: false },
  ];

  const closeGrid = () => setShowGrid(false);

  /* FE-7/Q21 — ESC fecha a grade e devolve o foco ao gatilho. Capture em
     window para não vazar para o handler global da página. */
  useEffect(() => {
    if (!showGrid) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setShowGrid(false);
        triggerRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [showGrid]);

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        onClick={() => { if (!disabled) setShowGrid(!showGrid); }}
        disabled={disabled}
        /* Q21 — trigger anunciava o painel sem ARIA; agora expand/haspopup/controls. */
        aria-expanded={showGrid}
        aria-haspopup="true"
        aria-controls={showGrid ? gridId : undefined}
        className={`w-full border px-4 py-3 rounded-xl text-left font-medium transition-colors flex items-center justify-between focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)] ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`}
        style={{
          /* Q16b — tokens de tema (antes bg-white/text-slate-700 fixos). */
          background: 'var(--surface)',
          borderColor: 'var(--line)',
          color: 'var(--ink)',
        }}
      >
        <span className="flex items-center gap-2">
          <svg aria-hidden className="shrink-0" style={{ color: 'var(--muted)' }} xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
            <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
            <line x1="16" y1="2" x2="16" y2="6" />
            <line x1="8" y1="2" x2="8" y2="6" />
            <line x1="3" y1="10" x2="21" y2="10" />
          </svg>
          {label && <span className="text-sm" style={{ color: 'var(--muted)' }}>{label}: </span>}
          {selectedDate
            ? formatDate(new Date(`${selectedDate}T00:00:00`))
            : t('date.select')}
        </span>
        <svg
          aria-hidden
          className={`w-5 h-5 transition-transform ${showGrid ? 'rotate-180' : ''}`}
          fill="none"
          style={{ color: 'var(--muted)' }}
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {showGrid && (
        <div
          id={gridId}
          role="dialog"
          aria-label={label ? t('date.selectWith', { label }) : t('date.select')}
          className="absolute top-full left-0 right-0 mt-2 border rounded-xl overflow-hidden z-50 animate-[fadeIn_.18s_ease-out]"
          style={{
            background: 'var(--surface)',
            borderColor: 'var(--line)',
            boxShadow: 'var(--shadow-hover)',
          }}
        >
          <div className="grid grid-cols-2 gap-2 p-3">
            {datesToShow.map(({ label: shortcut, date, isToday }) => {
              const dateISO = formatDateISO(date);
              const isSelected = selectedDate === dateISO;
              return (
                <button
                  key={shortcut}
                  onClick={() => {
                    onDateSelect(dateISO);
                    closeGrid();
                  }}
                  aria-pressed={isSelected}
                  className={`px-4 py-3 rounded-lg text-sm font-medium transition-all ${isToday ? 'ring-1 ring-[var(--gold-border)]' : ''}`}
                  style={isSelected
                    ? { background: 'var(--btn-bg)', color: 'var(--btn-text)' }
                    : { background: 'var(--surface-2)', color: 'var(--ink)' }}
                >
                  {shortcut}
                </button>
              );
            })}
          </div>

          {/* Q17 — calendário livre para datas fora dos atalhos. */}
          <div className="px-3 pb-3" style={{ borderTop: '1px solid var(--line)' }}>
            <label className="block text-xs mb-1.5 mt-2" style={{ color: 'var(--muted)' }} htmlFor={`${gridId}-calendario`}>
              {t('date.other')}
            </label>
            <input
              id={`${gridId}-calendario`}
              type="date"
              min={minDate}
              value={selectedDate}
              onChange={(e) => {
                const v = e.target.value;
                if (!v) return;
                onDateSelect(v);
                closeGrid();
              }}
              className="w-full rounded-lg border px-3 py-2 text-[15px] focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)]"
              style={{ background: 'var(--surface-2)', borderColor: 'var(--line)', color: 'var(--ink)' }}
            />
          </div>

          <div className="border-t p-2" style={{ borderColor: 'var(--line)' }}>
            <button
              onClick={() => {
                closeGrid();
                triggerRef.current?.focus();
              }}
              className="w-full px-4 py-2 text-sm rounded-lg transition-colors hover:bg-[var(--surface-2)]"
              style={{ color: 'var(--muted)' }}
            >
              {t('date.close')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
