"use client";
// M60 INT-127: 3D view of a GLB artifact with <model-viewer>. The library is loaded only when this component is shown (lazy), comes from the
// app bundle (no third-party CDN), and the model is a blob: URL of bytes the caller already fetched and glbCheck()-ed. If the library cannot
// load, the caller's fallback (the poster image or the download link) is shown instead.
import { createElement, useEffect, useState, type ReactNode } from "react";
import { tx } from "@/lib/i18n/core";

export default function ModelViewer3D({ src, alt, poster, fallback }: { src: string; alt: string; poster?: string | null; fallback?: ReactNode }) {
  const [state, setState] = useState<"loading" | "ready" | "failed">("loading");
  useEffect(() => {
    let live = true;
    import("@google/model-viewer").then(() => { if (live) setState("ready"); }).catch(() => { if (live) setState("failed"); });
    return () => { live = false; };
  }, []);
  if (state === "failed") {
    return (
      <div role="status" className="text-xs text-gray-700 space-y-1" data-testid="model-fallback">
        <p>{tx("The 3D viewer could not load; download the file to open it.")}</p>
        {/* eslint-disable-next-line @next/next/no-img-element -- a blob: or same-origin poster */}
        {poster && <img src={poster} alt={alt} className="max-h-96 max-w-full" />}
        {fallback}
      </div>
    );
  }
  if (state === "loading") return <p role="status" className="text-xs text-gray-600">{tx("Loading the 3D viewer…")}</p>;
  return createElement("model-viewer", {
    src, alt, "camera-controls": "", "touch-action": "pan-y", "shadow-intensity": "0.6", "interaction-prompt": "none",
    ...(poster ? { poster } : {}), loading: "lazy", reveal: "auto",
    style: { width: "100%", height: "24rem", background: "#f3f4f6" }, "data-testid": "model-viewer",
  });
}
