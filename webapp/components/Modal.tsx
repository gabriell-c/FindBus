import { useEffect, useRef, Fragment } from 'react';
import { createRoot } from 'react-dom/client';

interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title?: string;
  children: React.ReactNode;
}

// Singleton container no body
let portalEl: HTMLDivElement | null = null;
let root: ReturnType<typeof createRoot> | null = null;

function ensureContainer() {
  if (!portalEl) {
    portalEl = document.createElement('div');
    portalEl.id = 'findbus-modal-portal';
    document.body.appendChild(portalEl);
    root = createRoot(portalEl);
  }
  return { portalEl, root };
}

function ModalContent({ isOpen, onClose, title, children }: ModalProps) {
  if (!isOpen) return null;

  return (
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
      onClick={onClose}
    >
      {/* Backdrop */}
      <div
        style={{
          position: 'absolute',
          inset: 0,
          backgroundColor: 'rgba(0, 0, 0, 0.6)',
          backdropFilter: 'blur(4px)',
        }}
      />

      {/* Modal content */}
      <div
        style={{
          position: 'relative',
          backgroundColor: 'white',
          borderRadius: '1rem',
          boxShadow: '0 25px 50px -12px rgba(0, 0, 0, 0.25)',
          maxWidth: '32rem',
          width: '100%',
          maxHeight: '90vh',
          overflowY: 'auto',
        }}
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        {title && (
          <div
            style={{
              position: 'sticky',
              top: 0,
              backgroundColor: 'white',
              borderBottom: '1px solid #e2e8f0',
              padding: '1rem 1.5rem',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              zIndex: 10,
            }}
          >
            <h2 style={{ fontSize: '1.125rem', fontWeight: '700', color: '#0f172a' }}>
              {title}
            </h2>
            <button
              onClick={onClose}
              style={{
                padding: '0.5rem',
                borderRadius: '0.5rem',
                border: 'none',
                cursor: 'pointer',
                backgroundColor: 'transparent',
              }}
              onMouseEnter={e => ((e.target as HTMLElement).style.backgroundColor = '#f1f5f9')}
              onMouseLeave={e => ((e.target as HTMLElement).style.backgroundColor = 'transparent')}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        )}

        {/* Body */}
        <div style={{ padding: '1.25rem 1.5rem' }}>
          {children}
        </div>
      </div>
    </div>
  );
}

export const Modal: React.FC<ModalProps> = ({ isOpen, onClose, title, children }) => {
  const { portalEl: _, root: initialRoot } = ensureContainer();

  useEffect(() => {
    const { root } = ensureContainer();
    root.render(<ModalContent isOpen={isOpen} onClose={onClose} title={title} children={children} />);

    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    if (isOpen) {
      window.addEventListener('keydown', handleEsc);
    }
    return () => {
      window.removeEventListener('keydown', handleEsc);
      if (!isOpen) {
        root.unmount();
      }
    };
  }, [isOpen, onClose, title, children]);

  return null;
};
