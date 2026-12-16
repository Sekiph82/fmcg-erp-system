// M60 INT-127: which engineering files may be shown in the ERP page, and the SVG passivity check (pure; unit-tested).
export type ViewMode = "image" | "pdf" | "download";

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/svg+xml"];

export function viewMode(mediaType: string | undefined): ViewMode {
  if (mediaType && IMAGE_TYPES.includes(mediaType)) return "image";
  if (mediaType === "application/pdf") return "pdf";
  return "download";
}

// Defense in depth on top of the server-side upload check: an SVG with script, event handlers, foreign content or external refs is not shown.
const ACTIVE_SVG = /<\s*(script|foreignObject|iframe|embed|object)\b|\son[a-z]+\s*=|(?:href|src)\s*=\s*["']\s*(?:https?:|\/\/|javascript:|data:text)|@import|url\(\s*["']?\s*(?:https?:|\/\/)/i;
export const svgIsPassive = (text: string) => !ACTIVE_SVG.test(text);

