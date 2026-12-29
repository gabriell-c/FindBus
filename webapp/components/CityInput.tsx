/**
 * CityInput — Componente de input com autocompletar de cidades
 * Suporta correspondência exata, substring, sinônimos e fuzzy matching
 * com tolerância a erros de digitação e navegação por teclado
 */
import { useState, useRef, useEffect, useCallback, useMemo, useId } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { createPortal } from 'react-dom';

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
        if (highlightedIndex >= 0 && highlightedIndex < activeSuggestions.length) {
          handleSelect(activeSuggestions[highlightedIndex]);
        } else if (value.trim()) {
          // If no match, allow the current value
          setIsOpen(false);
        }
      } else if (e.key === 'Escape') {
        setIsOpen(false);
        setHighlightedIndex(-1);
      }
    },
    [dropdownOpen, activeSuggestions, highlightedIndex, handleSelect, value]
  );

  const getMethodLabel = (method: string) => {
    switch (method) {
      case 'substring':
        return 'Correspondência exata';
      case 'alias':
        return 'Correspondência de sinônimo';
      case 'fuzzy':
        return 'Correspondência aproximada';
      default:
        return '';
    }
  };

  const getMethodColor = (method: string) => {
    switch (method) {
      case 'substring':
        return 'bg-green-100 text-green-700';
      case 'alias':
        return 'bg-blue-100 text-blue-700';
      case 'fuzzy':
        return 'bg-yellow-100 text-yellow-700';
      default:
        return 'bg-slate-100 text-slate-600';
    }
  };

  // Portal para document.body: constante no client; null em SSR (o dropdown
  // só abre após interação, então não há mismatch de hidratação).
  const portalRoot = typeof document === 'undefined' ? null : document.body;

  return (
    <div className="flex flex-col gap-2 w-full" ref={containerRef}>
      <label htmlFor={inputId} className="text-sm font-medium text-slate-600 ml-1">{label}</label>
      <div className="relative flex items-center">
        {icon && <div className="absolute left-3.5 text-slate-400 z-10" aria-hidden>{icon}</div>}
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
          className="w-full border border-slate-200 rounded-xl py-3 pl-11 pr-4 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500 transition-all bg-white text-slate-900 placeholder:text-slate-400 shadow-sm"
        />
      </div>

      {/* Suggestions Dropdown - renderizado via portal para evitar clipping */}
      {dropdownOpen && portalRoot && portalRect && createPortal(
        <div
          className="fixed z-50 mt-1 w-full max-w-sm bg-white border border-slate-200 rounded-xl shadow-lg overflow-hidden"
          style={{
            left: portalRect.left,
            top: portalRect.bottom,
            width: portalRect.width,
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
                      className={`w-full flex items-center justify-between px-4 py-3 text-left transition-colors ${
                        index === highlightedIndex
                          ? 'bg-indigo-50'
                          : 'hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex flex-col">
                        <span className="font-medium text-slate-900">{suggestion.name}</span>
                        <span className="text-xs text-slate-500">{suggestion.state}</span>
                      </div>
                      <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${getMethodColor(suggestion.method)}`}>
                        {getMethodLabel(suggestion.method)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="px-4 py-3 text-sm text-slate-500">
                Nenhuma cidade encontrada, tente outra ortografia
              </div>
            )}
          </div>
        </div>,
        portalRoot
      )}
    </div>
  );
}
