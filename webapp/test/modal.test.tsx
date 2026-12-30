/**
 * Modal — grupo 4 do plano de teste do front (FE-1):
 * focus trap (Tab/Shift+Tab), fechamento por ESC e restauração de foco.
 * Testado contra a API atual (open/onClose + role="dialog"); se o contrato
 * do componente mudar no front (F3), ajustar aqui.
 */
import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { Modal } from '../components/Modal';

// Harness com estado inicial aberto: serve aos testes de foco/trap.
function OpenedHarness({ onClose }: { onClose?: () => void }) {
  const [open] = useState(true);
  return (
    <div>
      <button type="button" id="trigger">
        abrir
      </button>
      <Modal open={open} onClose={onClose} title="Detalhes da viagem">
        <button type="button" id="b1">
          primeiro
        </button>
        <button type="button" id="b2">
          segundo
        </button>
      </Modal>
    </div>
  );
}

describe('Modal', () => {
  it('não renderiza o diálogo quando fechado', () => {
    function Closed() {
      return (
        <Modal open={false} onClose={() => undefined}>
          <p>conteúdo</p>
        </Modal>
      );
    }
    render(<Closed />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('abre com role=dialog, aria-modal e título acessível', () => {
    render(<OpenedHarness />);
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAccessibleName('Detalhes da viagem');
  });

  it('move o foco para o primeiro elemento focável ao abrir', () => {
    render(<OpenedHarness />);
    // Primeiro focável do painel = botão de fechar (header).
    const closeBtn = screen.getByRole('button', { name: 'Fechar' });
    expect(document.activeElement).toBe(closeBtn);
  });

  it('trava o Tab dentro do diálogo (volta ao primeiro no último item)', () => {
    render(<OpenedHarness />);
    const first = screen.getByRole('button', { name: 'Fechar' });
    const last = screen.getByRole('button', { name: 'segundo' });
    last.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(first);
    first.focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);
  });

  it('fecha com ESC e chama onClose', () => {
    const onClose = vi.fn();
    render(<OpenedHarness onClose={onClose} />);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('restaura o foco no elemento anterior ao fechar', () => {
    // Controle aberto/fechado via estado: o Modal captura o foco anterior
    // quando o efeito (re)executa com open=true — ou seja, o trigger deve
    // estar com o foco antes de abrir, como no uso real (clique).
    function Controlled() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" id="trigger" onClick={() => setOpen(true)}>
            abrir
          </button>
          <Modal open={open} onClose={() => setOpen(false)} title="Detalhes">
            <button type="button">um</button>
          </Modal>
        </div>
      );
    }
    render(<Controlled />);
    const trigger = screen.getByRole('button', { name: 'abrir' });
    // Em browser real, o clique no trigger o foca (mousedown). No jsdom o
    // fireEvent.click não move o foco — foca explicitamente para espelhar.
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it('trava o scroll do body enquanto aberto e restaura ao fechar', () => {
    document.body.style.overflow = 'visible';
    function Harness() {
      const [open, setOpen] = useState(true);
      return (
        <Modal open={open} onClose={() => setOpen(false)} title="Detalhes">
          <button type="button">um</button>
        </Modal>
      );
    }
    render(<Harness />);
    expect(document.body.style.overflow).toBe('hidden');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.body.style.overflow).toBe('visible');
  });
});
