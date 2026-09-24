import { ReactNode } from 'react';

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  children: ReactNode;
  loading?: boolean;
}

export const Button = ({ children, loading, type = 'button', ...props }: ButtonProps) => {
  return (
    <button
      type={type}
      {...props}
      disabled={loading || props.disabled}
      className={`w-full bg-indigo-600 hover:bg-indigo-700 active:bg-indigo-800 text-white font-semibold py-3 px-6 rounded-xl transition-all duration-200 flex items-center justify-center gap-2 shadow-md hover:shadow-indigo-500/20 ${loading ? 'opacity-80 cursor-wait' : ''}`}
    >
      {loading ? (
        <span className="animate-pulse">Buscando...</span>
      ) : children}
    </button>
  );
};
