import { ReactNode } from 'react';

interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label: string;
  icon?: ReactNode;
}

export const Input = ({ label, icon, ...props }: InputProps) => {
  return (
    <div className="flex flex-col gap-2 w-full">
      <label className="text-sm font-medium text-neutral-600 ml-1">{label}</label>
      <div className="relative flex items-center">
        {icon && <div className="absolute left-3.5 text-neutral-400">{icon}</div>}
        <input
          {...props}
          className={`w-full border border-neutral-200 rounded-card py-3 ${icon ? 'pl-11' : 'pl-4'} pr-4 focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500 transition-all bg-white text-neutral-900 placeholder:text-neutral-400 shadow-card`}
        />
      </div>
    </div>
  );
};
