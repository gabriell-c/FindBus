import { ReactNode } from 'react';

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  children: ReactNode;
  loading?: boolean;
  /**
   * variant: 'primary' (ação principal) | 'ghost' (ação secundária)
   * Usa os tokens semânticos do tailwind.config.js — não usar cores
   * "de memória" (indigo/slate soltos) em componentes base.
   */
  variant?: 'primary' | 'ghost';
}

export const Button = ({
  children,
  loading,
  type = 'button',
  variant = 'primary',
  ...props
}: ButtonProps) => {
  const base = 'w-full font-semibold py-3 px-6 rounded-card transition-all duration-200 flex items-center justify-center gap-2 disabled:cursor-wait';
  const styles = variant === 'primary'
    ? 'bg-primary-600 hover:bg-primary-700 active:bg-primary-800 text-white shadow-card hover:shadow-glow-primary'
    : 'bg-white border border-neutral-200 text-neutral-700 hover:bg-neutral-50 active:bg-neutral-100';

  return (
    <button
      type={type}
      {...props}
      disabled={loading || props.disabled}
      className={`${base} ${styles} ${loading ? 'opacity-80 cursor-wait' : ''}`}
    >
      {loading ? (
        <span className="animate-pulse">Buscando...</span>
      ) : children}
    </button>
  );
};
