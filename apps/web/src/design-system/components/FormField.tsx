import type { ReactNode } from "react";

export interface FormFieldControl {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
}

interface FormFieldProps {
  id: string;
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
  children: (control: FormFieldControl) => ReactNode;
}

export function FormField({ id, label, hint, error, required = false, children }: FormFieldProps) {
  const describedBy = [
    hint ? `${id}-hint` : null,
    error ? `${id}-error` : null,
  ].filter(Boolean).join(" ") || undefined;

  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="flex items-center gap-1 text-body-sm font-medium text-ink">
        {label}
        {required && <span aria-hidden="true" className="text-danger">*</span>}
      </label>
      {children({
        id,
        "aria-describedby": describedBy,
        "aria-invalid": error ? true : undefined,
      })}
      {hint && <p id={`${id}-hint`} className="text-caption-sm text-mute">{hint}</p>}
      {error && <p id={`${id}-error`} role="alert" className="text-caption-sm font-medium text-danger">{error}</p>}
    </div>
  );
}
