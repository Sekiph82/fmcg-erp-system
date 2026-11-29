import { clsx } from "clsx";
import { SelectHTMLAttributes, useId } from "react";

interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  error?: string;
  options: { value: string; label: string }[];
}

export function Select({ label, error, options, className, id, ...props }: SelectProps) {
  const auto = useId();
  const fieldId = id ?? auto;   // the label is always tied to its control (screen readers, getByLabel)
  return (
    <div className="flex flex-col gap-1">
      {label && <label htmlFor={fieldId} className="text-sm font-medium text-gray-700">{label}</label>}
      <select
        id={fieldId}
        className={clsx(
          "block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm neon-focus",
          error && "border-red-500",
          className
        )}
        {...props}
        aria-label={props["aria-label"] ?? (label ? undefined : options[0]?.label)}   // an unlabelled filter is named by its first ("All ...") option
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
      {error && <p className="text-xs text-red-600">{error}</p>}
    </div>
  );
}
