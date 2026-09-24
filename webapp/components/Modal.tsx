import { useEffect, useRef } from 'react';

interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title?: string;
  children: React.ReactNode;
}

// Container único para todos os modais do FindBus
let portalEl: HTMLDivElement | null = null;

function getPortal(): HTMLDivElement {
  if (!portalEl) {
    portalEl = document.createElement('div');
    portalEl.id = 'findbus-modal-portal';
    document.body.appendChild(portalEl);
  }
  return portalEl;
}

function renderModal(container: HTMLDivElement, props: ModalProps & { children: React.ReactNode }) {
  const { isOpen, onClose, title, children } = props;

  if (!isOpen || !container) return;

  // Clear previous content
  container.innerHTML = '';

  const wrapper = document.createElement('div');
  wrapper.style.cssText = 'position:fixed;inset:0;z-index:100;display:flex;align-items:center;justify-content:center;padding:1rem;';
  wrapper.onclick = onClose;

  const backdrop = document.createElement('div');
  backdrop.style.cssText = 'position:absolute;inset:0;background-color:rgba(0,0,0,0.6);backdrop-filter:blur(4px);';

  const content = document.createElement('div');
  content.style.cssText = 'position:relative;background:white;border-radius:1rem;box-shadow:0 25px 50px -12px rgba(0,0,0,0.25);max-width:32rem;width:100%;max-height:90vh;overflow-y:auto;';
  content.onclick = e => e.stopPropagation();

  // Header
  if (title) {
    const header = document.createElement('div');
    header.style.cssText = 'position:sticky;top:0;background:white;border-bottom:1px solid #e2e8f0;padding:1rem 1.5rem;display:flex;align-items:center;justify-content:space-between;z-index:10;';

    const h2 = document.createElement('h2');
    h2.style.cssText = 'font-size:1.125rem;font-weight:700;color:#0f172a;';
    h2.textContent = title;

    const closeBtn = document.createElement('button');
    closeBtn.style.cssText = 'padding:0.5rem;border-radius:0.5rem;border:none;cursor:pointer;background:transparent;';
    closeBtn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>';
    closeBtn.onclick = onClose;
    closeBtn.onmouseenter = e => ((e.target as HTMLElement).style.backgroundColor = '#f1f5f9');
    closeBtn.onmouseleave = e => ((e.target as HTMLElement).style.backgroundColor = 'transparent');

    header.appendChild(h2);
    header.appendChild(closeBtn);
    content.appendChild(header);
  }

  // Body
  const body = document.createElement('div');
  body.style.cssText = 'padding:1.25rem 1.5rem;';
  body.appendChild(children as any);
  content.appendChild(body);

  wrapper.appendChild(backdrop);
  wrapper.appendChild(content);
  container.appendChild(wrapper);
}

export const Modal: React.FC<ModalProps> = ({ isOpen, onClose, title, children }) => {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = getPortal();
    containerRef.current = container;
    renderModal(container, { isOpen, onClose, title, children });
  }, [isOpen, onClose, title, children]);

  return null;
};
