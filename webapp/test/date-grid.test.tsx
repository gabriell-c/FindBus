/**
 * DateGrid — grupo 5 do plano de teste do front (FE-1):
 * atalhos (Hoje/Amanhã/+7/+30), calendário livre (input date), minDate,
 * disabled e fechamento por ESC. Escrito contra a API atual
 * (onDateSelect/selectedDate/label/disabled/minDate); se mudar no front
 * (F3), ajustar aqui.
 */
import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { DateGrid } from '../components/DateGrid';

const toISO = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const today = new Date();
const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
const inSevenDays = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7);
const todayISO = toISO(today);

function renderGrid(props?: { disabled?: boolean; minDate?: string; selected?: string }) {
  const onDateSelect = vi.fn();
  function Wrapper() {
    const [selected, setSelected] = useState(props?.selected ?? '');
    return (
      <div>
        <DateGrid
          onDateSelect={(d) => {
            onDateSelect(d);
            setSelected(d);
          }}
          selectedDate={selected}
          label="Data de ida"
          disabled={props?.disabled}
          minDate={props?.minDate}
        />
        <div data-testid="date-selected">{selected || 'nenhuma'}</div>
      </div>
    );
  }
  const view = render(<Wrapper />);
  return { ...view, onDateSelect, trigger: () => screen.getByRole('button', { name: /Selecionar data|Data de ida/ }) };
}

describe('DateGrid', () => {
  it('mostra "Selecionar data" no gatilho quando não há data escolhida', () => {
    renderGrid();
    expect(screen.getByRole('button', { name: /Selecionar data/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Selecionar data/ })).toHaveAttribute('aria-expanded', 'false');
  });

  it('abre a grade com os 4 atalhos, o calendário livre e o Fechar', () => {
    renderGrid();
    fireEvent.click(screen.getByRole('button', { name: /Selecionar data/ }));
    const grid = screen.getByRole('dialog');
    expect(grid).toHaveAccessibleName('Selecionar Data de ida');
    expect(screen.getByRole('button', { name: 'Hoje' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Amanhã' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+7 dias' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+30 dias' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fechar' })).toBeInTheDocument();
    expect(screen.getByLabelText('Outra data')).toHaveAttribute('type', 'date');
  });

  it('seleciona "Amanhã" (ISO) e fecha a grade', () => {
    const { onDateSelect, trigger } = renderGrid();
    fireEvent.click(trigger());
    fireEvent.click(screen.getByRole('button', { name: 'Amanhã' }));
    expect(onDateSelect).toHaveBeenCalledWith(toISO(tomorrow));
    expect(screen.getByTestId('date-selected').textContent).toBe(toISO(tomorrow));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('seleciona "+7 dias" com a data certa', () => {
    const { onDateSelect } = renderGrid();
    fireEvent.click(screen.getByRole('button', { name: /Selecionar data/ }));
    fireEvent.click(screen.getByRole('button', { name: '+7 dias' }));
    expect(onDateSelect).toHaveBeenCalledWith(toISO(inSevenDays));
  });

  it('exibe a data selecionada no gatilho após a seleção', () => {
    renderGrid();
    const trigger = screen.getByRole('button', { name: /Selecionar data/ });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('button', { name: 'Hoje' }));
    const expected = `${String(today.getDate()).padStart(2, '0')}/${String(today.getMonth() + 1).padStart(2, '0')}/${today.getFullYear()}`;
    expect(trigger).toHaveTextContent(expected);
    expect(screen.getByTestId('date-selected').textContent).toBe(todayISO);
  });

  it('data livre: o input de data seleciona uma data fora dos atalhos', () => {
    const { onDateSelect } = renderGrid();
    fireEvent.click(screen.getByRole('button', { name: /Selecionar data/ }));
    const freeInput = screen.getByLabelText('Outra data');
    fireEvent.change(freeInput, { target: { value: '2027-05-01' } });
    expect(onDateSelect).toHaveBeenCalledWith('2027-05-01');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('exibe aria-pressed no atalho correspondente à data selecionada', () => {
    renderGrid({ selected: todayISO });
    fireEvent.click(screen.getByRole('button', { name: /Data de ida/ }));
    expect(screen.getByRole('button', { name: 'Hoje' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Amanhã' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('respeita minDate no calendário livre', () => {
    renderGrid({ minDate: '2027-01-15' });
    fireEvent.click(screen.getByRole('button', { name: /Selecionar data/ }));
    expect(screen.getByLabelText('Outra data')).toHaveAttribute('min', '2027-01-15');
  });

  it('fecha com ESC (listener de captura em window) sem selecionar nada', () => {
    const { onDateSelect } = renderGrid();
    const trigger = screen.getByRole('button', { name: /Selecionar data/ });
    fireEvent.click(trigger);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(onDateSelect).not.toHaveBeenCalled();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  it('fecha com o botão "Fechar" sem selecionar nada', () => {
    renderGrid();
    fireEvent.click(screen.getByRole('button', { name: /Selecionar data/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Fechar' }));
    expect(screen.getByTestId('date-selected').textContent).toBe('nenhuma');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('desabilitado: o gatilho fica disabled e a grade não abre', () => {
    renderGrid({ disabled: true });
    const trigger = screen.getByRole('button', { name: /Selecionar data/ });
    expect(trigger).toBeDisabled();
    fireEvent.click(trigger);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
