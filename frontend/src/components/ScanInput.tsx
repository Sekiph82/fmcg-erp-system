"use client";

import { useState } from "react";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";
import { tx } from "@/lib/i18n/core";

const GS = "\x1d";

/** A keyboard-wedge scanner sends the GS1 field separator (FNC1) as Ctrl+] or a "GroupSeparator" key; browsers
 * insert nothing for it, which would glue a variable-length lot to the next field. Keep it in the scanned code. */
export function isGroupSeparator(e: { key: string; code?: string; ctrlKey: boolean; altKey?: boolean }): boolean {
  return e.key === "GroupSeparator" || (e.ctrlKey && !e.altKey && (e.key === "]" || e.code === "BracketRight"));
}

/**
 * One field for every scanner: hardware keyboard-wedge scanners type the code + Enter,
 * the camera button (where supported) fills it, and people can type it by hand.
 * `onScan` receives the code and the device time of the scan. What the code is (product, lot, GS1, location …) is
 * answered by the one resolver, `resolveBarcode` in lib/barcode.
 * No <form> of its own: screens put it inside their forms (goods receipt, QC), and a scan's Enter must neither submit
 * nor reload the surrounding form.
 */
export function ScanInput({
  onScan, label = tx("Scan barcode"), placeholder = tx("Scan or type barcode"), disabled = false, id = "scan-input",
}: {
  onScan: (code: string, scannedAt: string) => void;
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  id?: string;
}) {
  const [value, setValue] = useState("");
  const submit = (code: string) => {
    const trimmed = code.trim();
    if (!trimmed || disabled) return;
    onScan(trimmed, new Date().toISOString());
    setValue("");
  };
  return (
    <div className="space-y-1" role="group" aria-labelledby={`${id}-label`}>
      <label id={`${id}-label`} htmlFor={id} className="text-xs font-semibold text-gray-700">{label}</label>
      <div className="flex gap-2">
        <input
          id={id}
          data-testid={id}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => {
            if (isGroupSeparator(e)) { e.preventDefault(); setValue((v) => v + GS); return; }
            if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); submit(value); }
          }}
          placeholder={placeholder}
          autoComplete="off"
          autoCapitalize="off"
          enterKeyHint="go"
          disabled={disabled}
          className="min-h-11 flex-1 min-w-0 rounded-lg border border-gray-300 px-3 text-base font-mono"
        />
        <BarcodeScanButton label={tx("Camera")} onScan={submit} />
        <button type="button" onClick={() => submit(value)} disabled={disabled || !value.trim()} className="min-h-11 rounded-lg bg-indigo-700 px-3 text-sm font-semibold text-white disabled:opacity-40">
          OK
        </button>
      </div>
    </div>
  );
}
