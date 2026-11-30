// CSV for client-side exports: fields with a comma, quote or line break are quoted (RFC 4180), and text that a spreadsheet would
// run as a formula (=, +, -, @ at the start) gets a leading apostrophe. Plain numbers, negative ones included, stay numbers.
const cell = (v: unknown): string => {
  let s = v == null ? "" : String(v);
  if (/^[=+\-@\t\r]/.test(s) && !/^[+-]?\d+(\.\d+)?$/.test(s)) s = "'" + s;
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export const toCsv = (rows: Record<string, unknown>[]): string => {
  const keys = Object.keys(rows[0] ?? {});
  return [keys, ...rows.map((r) => keys.map((k) => r[k]))].map((line) => line.map(cell).join(",")).join("\r\n");
};
