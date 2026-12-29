import { useState } from 'react';
import type { FC } from 'react';

interface DateGridProps {
  onDateSelect: (date: string) => void;
  selectedDate: string;
  label?: string;
  disabled?: boolean;
}

const formatDate = (date: Date) => {
  const day = date.getDate().toString().padStart(2, '0');
  const month = (date.getMonth() + 1).toString().padStart(2, '0');
  const year = date.getFullYear();
  return `${day}/${month}/${year}`;
};

export const DateGrid: React.FC<DateGridProps> = ({ onDateSelect, selectedDate, label, disabled }) => {
  const [showGrid, setShowGrid] = useState(false);
  const today = new Date();

  // Dates to show: today, tomorrow, +7 days, +30 days
  const datesToShow = [
    { label: 'Hoje', date: new Date(today), isToday: true },
    { label: 'Amanhã', date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1), isToday: false },
    { label: '+7 dias', date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7), isToday: false },
    { label: '+30 dias', date: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 30), isToday: false },
  ];

  const formatDateISO = (d: Date) => {
    const year = d.getFullYear();
    const month = (d.getMonth() + 1).toString().padStart(2, '0');
    const day = d.getDate().toString().padStart(2, '0');
    return `${year}-${month}-${day}`;
  };

  return (
    <div className="relative">
      <button
        onClick={() => !disabled && setShowGrid(!showGrid)}
        disabled={disabled}
        className={`w-full bg-white border text-slate-700 px-4 py-3 rounded-xl text-left font-medium hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 transition-colors flex items-center justify-between ${disabled ? 'opacity-50 cursor-not-allowed' : 'border-slate-300'}`}
      >
        <span className="flex items-center gap-2">
          <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
            <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
            <line x1="16" y1="2" x2="16" y2="6" />
            <line x1="8" y1="2" x2="8" y2="6" />
            <line x1="3" y1="10" x2="21" y2="10" />
          </svg>
          {label && <span className="text-slate-500 text-sm">{label}: </span>}
          {selectedDate
            ? formatDate(new Date(selectedDate + 'T00:00:00'))
            : 'Selecionar data'}
        </span>
        <svg
          className={`w-5 h-5 text-slate-400 transition-transform ${showGrid ? 'rotate-180' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {showGrid && (
        <div className="absolute top-full left-0 right-0 mt-2 bg-white rounded-xl shadow-lg border border-slate-200 overflow-hidden z-50 animate-in fade-in slide-in-from-top-2">
          <div className="grid grid-cols-2 gap-2 p-3">
            {datesToShow.map(({ label, date, isToday }) => {
              const dateISO = formatDateISO(date);
              return (
                <button
                  key={label}
                  onClick={() => {
                    onDateSelect(dateISO);
                    setShowGrid(false);
                  }}
                  className={`px-4 py-3 rounded-lg text-sm font-medium transition-all ${
                    selectedDate === dateISO
                      ? 'bg-indigo-600 text-white shadow-md'
                      : 'bg-slate-50 text-slate-700 hover:bg-indigo-50 hover:text-indigo-700'
                  } ${isToday ? 'border-2 border-indigo-200' : ''}`}
                >
                  {label}
                </button>
              );
            })}
          </div>
          <div className="border-t border-slate-100 p-2">
            <button
              onClick={() => {
                setShowGrid(false);
              }}
              className="w-full px-4 py-2 text-sm text-slate-500 hover:bg-slate-50 rounded-lg transition-colors"
            >
              Fechar
            </button>
          </div>
        </div>
      )}
    </div>
  );
};