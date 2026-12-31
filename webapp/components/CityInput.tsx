/**
 * CityInput — Componente de input com autocompletar de cidades
 * Suporta correspondência exata, substring, sinônimos e fuzzy matching
 * com tolerância a erros de digitação e navegação por teclado
 */
import { useState, useRef, useEffect, useCallback, useMemo, useId } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../i18n';
import type { MessageKey } from '../i18n/pt';

/* P5/PD-2 — rótulos de método de correspondência (chave estática por
   método; o default volta para string vazia como antes). */
const METHOD_KEYS: Record<string, MessageKey> = {
  substring: 'cities.method.substring',
  alias: 'cities.method.alias',
  fuzzy: 'cities.method.fuzzy',
};

interface CitySuggestion {
  name: string;
  state: string;
  score: number;
  method: 'substring' | 'alias' | 'fuzzy';
}

interface CityInputProps {
  label: string;
  value: string;
  onChange: (value: string, city?: CitySuggestion) => void;
  placeholder?: string;
  icon?: ReactNode;
  debounceMs?: number;
}

// Debounce helper
function useDebounce<T>(value: T, delay: number): T {
  const [debouncedValue, setDebouncedValue] = useState<T>(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedValue(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debouncedValue;
}

export function CityInput({
  label,
  value,
  onChange,
  placeholder = 'Digite o nome da cidade...',
  icon,
  debounceMs = 200,
}: CityInputProps) {
  const { t } = useI18n();
  const [suggestions, setSuggestions] = useState<CitySuggestion[]>([]);
  const [isOpen, setIsOpen] = useState(false);
  const [highlightedIndex, setHighlightedIndex] = useState(-1);
  const [portalRect, setPortalRect] = useState<DOMRect | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const listboxId = `${inputId}-sugestoes`;

  const debouncedValue = useDebounce(value, debounceMs);
  // Consulta vazia ⇒ dropdown fechado e sem sugestões: derivado no render
  // (evita setState síncrono no effect, que causaria renders em cascata).
  const hasQuery = debouncedValue.length > 0;
  const activeSuggestions = useMemo(
    () => (hasQuery ? suggestions : []),
    [hasQuery, suggestions]
  );
  const dropdownOpen = isOpen && hasQuery;
  const activeDescendantId =
    dropdownOpen && highlightedIndex >= 0 ? `${listboxId}-opcao-${highlightedIndex}` : undefined;

  // Fetch suggestions when debounced value changes
  useEffect(() => {
    if (!hasQuery) {
      return;
    }

    const controller = new AbortController();
    fetch(`/api/cities/search?q=${encodeURIComponent(debouncedValue)}`, {
      signal: controller.signal,
    })
      .then((res) => res.json())
      .then((data: CitySuggestion[]) => {
        setSuggestions(data);
        setIsOpen(data.length > 0);
        setHighlightedIndex(-1);
      })
      .catch(() => {
        setSuggestions([]);
        setIsOpen(false);
      });

    return () => controller.abort();
  }, [debouncedValue, hasQuery]);

  // Close on outside click
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
        setHighlightedIndex(-1);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Update portal position when input changes
  useEffect(() => {
    if (isOpen && inputRef.current) {
      setPortalRect(inputRef.current.getBoundingClientRect());
    }
  }, [isOpen]);

  const handleSelect = useCallback(
    (suggestion: CitySuggestion) => {
      onChange(suggestion.name, suggestion);
      setIsOpen(false);
      setHighlightedIndex(-1);
      inputRef.current?.blur();
    },
    [onChange]
  );

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLInputElement>) => {
      if (!dropdownOpen) return;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setHighlightedIndex((prev) => Math.min(prev + 1, activeSuggestions.length - 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setHighlightedIndex((prev) => Math.max(prev - 1, -1));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        /* Q13/FE-4 — borbulha até o handler do card de busca dispara a busca
           com o texto NÃO confirmado: bloqueia a propagação. */
        e.stopPropagation();
        if (highlightedIndex >= 0 && highlightedIndex < activeSuggestions.length) {
          handleSelect(activeSuggestions[highlightedIndex]);
        } else if (value.trim()) {
          // If no match, allow the current value
          setIsOpen(false);
        }
      } else if (e.key === 'Escape') {
        /* Q13/FE-4 — idem: sem ESC aqui, o handler global da página
           (janela) limpa estados de busca. */
        e.stopPropagation();
        setIsOpen(false);
        setHighlightedIndex(-1);
      }
    },
    [dropdownOpen, activeSuggestions, highlightedIndex, handleSelect, value]
  );

  const getMethodLabel = (method: string) => {
    const key = METHOD_KEYS[method];
    return key ? t(key) : '';
  };

  /* Q16b — chips por cor de borda/texto (tema-agnóstico em vez de
     bg-*-100 fixos que clareiam no dark). */
  const getMethodColor = (method: string) => {
    switch (method) {
      case 'substring':
        return 'text-emerald-600 border-emerald-500/40';
      case 'alias':
        return 'text-indigo-600 border-indigo-500/40';
      case 'fuzzy':
        return 'text-amber-600 border-amber-500/40';
      default:
        return 'text-[var(--muted)] border-[var(--line)]';
    }
  };

  // Portal para document.body: constante no client; null em SSR (o dropdown
  // só abre após interação, então não há mismatch de hidratação).
  const portalRoot = typeof document === 'undefined' ? null : document.body;

  return (
    <div className="flex flex-col gap-2 w-full" ref={containerRef}>
      <label htmlFor={inputId} className="text-sm font-medium ml-1" style={{ color: 'var(--ink-3)' }}>{label}</label>
      <div className="relative flex items-center">
        {icon && <div className="absolute left-3.5 z-10" style={{ color: 'var(--muted)' }} aria-hidden>{icon}</div>}
        <input
          ref={inputRef}
          type="text"
          id={inputId}
          value={value}
          onChange={(e) => {
            onChange(e.target.value);
            setHighlightedIndex(-1);
          }}
          onFocus={() => { if (activeSuggestions.length > 0) setIsOpen(true); }}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          role="combobox"
          aria-expanded={dropdownOpen}
          aria-controls={listboxId}
          aria-activedescendant={activeDescendantId}
          aria-autocomplete="list"
          autoComplete="off"
          className="w-full border rounded-xl py-3 pl-11 pr-4 focus:outline-none focus:ring-2 focus:ring-[var(--gold-border)] focus:border-[var(--gold-border)] transition-all shadow-sm"
          style={{
            /* Q16b — tokens de tema em vez de bg-white fixa (quebrava o dark). */
            background: 'var(--surface)',
            color: 'var(--ink)',
            borderColor: 'var(--line)',
          }}
        />
      </div>

      {/* Suggestions Dropdown - renderizado via portal para evitar clipping */}
      {dropdownOpen && portalRoot && portalRect && createPortal(
        <div
          className="fixed z-50 mt-1 w-full max-w-sm border rounded-xl shadow-lg overflow-hidden"
          style={{
            left: portalRect.left,
            top: portalRect.bottom,
            width: portalRect.width,
            /* Q16b — tokens de tema (antes bg-white/border-slate-200 fixos). */
            background: 'var(--surface)',
            borderColor: 'var(--line)',
            boxShadow: 'var(--shadow-hover)',
          }}
          // Previne que o handleClickOutside feche o dropdown ao clicar nas sugestões
          onMouseDown={(e) => e.stopPropagation()}
        >
          <div className="max-h-64 overflow-y-auto">
            {activeSuggestions.length > 0 ? (
              <ul role="listbox" id={listboxId} aria-label={`${label}: sugestões`} className="m-0 p-0 list-none">
                {activeSuggestions.map((suggestion, index) => (
                  <li
                    key={`${suggestion.name}-${suggestion.state}`}
                    role="option"
                    id={`${listboxId}-opcao-${index}`}
                    aria-selected={index === highlightedIndex}
                  >
                    <button
                      onClick={() => handleSelect(suggestion)}
                      onMouseEnter={() => setHighlightedIndex(index)}
                      /* Q16b — realce via tokens (antes bg-indigo-50/slate-50 fixas). */
                      style={{
                        color: 'var(--ink)',
                        background: index === highlightedIndex ? 'var(--gold-bg)' : 'transparent',
                      }}
                      className={`w-full flex items-center justify-between px-4 py-3 text-left transition-colors hover:bg-[var(--surface-2)]`}
                    >
                      <div className="flex flex-col">
                        <span className="font-medium" style={{ color: 'var(--ink)' }}>{suggestion.name}</span>
                        <span className="text-xs" style={{ color: 'var(--muted)' }}>{suggestion.state}</span>
                      </div>
                      <span className={`px-2 py-0.5 rounded-full text-xs font-medium border ${getMethodColor(suggestion.method)}`}>
                        {getMethodLabel(suggestion.method)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="px-4 py-3 text-sm" style={{ color: 'var(--muted)' }}>
                {t('cities.notfound')}
              </div>
            )}
          </div>
        </div>,
        portalRoot
      )}
    </div>
  );
}
