import { useCallback, useEffect, useId, useRef, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../i18n';

interface ModalProps {
  open?: boolean;
  isOpen?: boolean;
  onClose?: () => void;
  onOpenChange?: (open: boolean) => void;
  title?: string;
  children: ReactNode;
}

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'textarea:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

// "mounted" sem setState em effect: useSyncExternalStore lê o estado do
// cliente (true) e usa false em SSR, sem renders em cascata.
const noopSubscribe = () => () => {};

export const Modal = ({ open: openProp, isOpen, onClose, onOpenChange, title, children }: ModalProps) => {
  const { t } = useI18n();
  const isOpenState = openProp !== undefined ? openProp : isOpen;
  const mounted = useSyncExternalStore(noopSubscribe, () => true, () => false);
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  // Semântica original: usa onClose se existir; senão, cai para onOpenChange.
  const close = useCallback(() => {
    if (onClose) onClose();
    else onOpenChange?.(false);
  }, [onClose, onOpenChange]);
  const closeRef = useRef(close);
  useEffect(() => {
    closeRef.current = close;
  }, [close]);

  useEffect(() => {
    if (!isOpenState) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;

    const getFocusable = () =>
      panel ? Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)) : [];

    // Foca o primeiro elemento interativo (ou o painel) ao abrir.
    const first = getFocusable()[0];
    (first ?? panel)?.focus();

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        closeRef.current();
        return;
      }
      if (e.key !== 'Tab') return;
      // Focus trap: mantém o Tab/Shift+Tab dentro do diálogo.
      const items = getFocusable();
      if (items.length === 0) {
        e.preventDefault();
        return;
      }
      const current = items.indexOf(document.activeElement as HTMLElement);
      if (e.shiftKey && current <= 0) {
        e.preventDefault();
        items[items.length - 1].focus();
      } else if (!e.shiftKey && current === items.length - 1) {
        e.preventDefault();
        items[0].focus();
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus();
    };
  }, [isOpenState]);

  if (!mounted || !isOpenState) return null;

  return createPortal(
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 100,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '1rem',
      }}
      onClick={close}
    >
      <div
        aria-hidden
        style={{
          position: 'absolute',
          inset: 0,
          backgroundColor: 'rgba(0, 0, 0, 0.6)',
          backdropFilter: 'blur(4px)',
        }}
      />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        tabIndex={-1}
        style={{
          position: 'relative',
          /* Q16b — tokens de tema (antes backgroundColor branco fixo). */
          backgroundColor: 'var(--surface)',
          border: '1px solid var(--line)',
          borderRadius: '1rem',
          boxShadow: 'var(--shadow-card)',
          maxWidth: '32rem',
          width: '100%',
          maxHeight: '90vh',
          overflowY: 'auto',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {title && (
          <div
            style={{
              position: 'sticky',
              top: 0,
              backgroundColor: 'var(--surface)',
              borderBottom: '1px solid var(--line)',
              padding: '1rem 1.5rem',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              zIndex: 10,
            }}
          >
            <h2 id={titleId} style={{ fontSize: '1.125rem', fontWeight: 700, color: 'var(--ink)' }}>
              {title}
            </h2>
            <button
              type="button"
              onClick={close}
              aria-label={t('card.closeAria')}
              className="hover:bg-[var(--surface-2)] transition-colors"
              style={{
                padding: '0.5rem',
                borderRadius: '0.5rem',
                border: 'none',
                cursor: 'pointer',
                backgroundColor: 'transparent',
                color: 'var(--ink)',
              }}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        )}

        <div style={{ padding: '1.25rem 1.5rem' }}>
          {children}
        </div>
      </div>
    </div>,
    document.body
  );
};
