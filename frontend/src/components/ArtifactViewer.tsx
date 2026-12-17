"use client";
// M60 INT-127: safe in-page viewing of PackLab engineering files. Nothing is rendered from the signed download URL directly (that
// response is an attachment under a default-src 'none' CSP); the bytes are fetched, wrapped in a Blob of a FIXED type and shown as
// an <img> (PNG/JPEG/SVG: scripts and external references never run in image mode) or, for PDF, in the browser's own PDF viewer.
// GLB 3D is shown with <model-viewer> (lazy, bundled, no CDN) after glbCheck(). INT-R024: STL/OBJ are parsed and checked by
// meshToGlb() and the generated GLB is shown the same way; STEP/DXF are download-only.
// INT-R024: a file above VIEW_MAX_BYTES is download-only (checked from the size on record before any byte is fetched). The PDF frame
// carries no sandbox attribute on purpose: Chromium refuses to run its PDF viewer in any sandboxed frame (the frame stays blank;
// coordination/milestones/M60/evidence/r_audit_20261217/r024_pdf_sandbox_probe.*). The blob's type is fixed to application/pdf, so
// the browser's own isolated PDF viewer renders it and nothing in the file runs as a page of the ERP origin.
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { tx } from "@/lib/i18n/core";
import { glbCheck, meshKind, meshToGlb, svgIsPassive, tooLargeToView, viewMode } from "@/lib/artifact_view";



const ModelViewer3D = dynamic(() => import("@/components/ModelViewer3D"), { ssr: false });

export type ArtifactRef = { id: string; file_name: string; kind: string | null; media_type?: string };
const localPath = (url: string) => { const u = new URL(url); return `${u.pathname}${u.search}`; };

async function fetchBlob(url: string): Promise<Blob> {
  return (await apiClient.get(localPath(url), { responseType: "blob" })).data as Blob;
}

export function ArtifactViewer({ artifact, onError }: { artifact: ArtifactRef; onError: (e: unknown) => void }) {
  const mode = viewMode(artifact.media_type);
  const [src, setSrc] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  const [modelRefused, setModelRefused] = useState(false);
  const [tooLarge, setTooLarge] = useState(false);
  const [meshRefused, setMeshRefused] = useState(false);
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);

  const download = async () => {
    try {
      const link = await apiClient.get(`/api/v1/packaging-specs/artifacts/${artifact.id}/download-url`);
      window.open(link.data.url, "_blank", "noopener");
    } catch (e) { onError(e); }
  };
  const view = async () => {
    try {
      const link = await apiClient.get(`/api/v1/packaging-specs/artifacts/${artifact.id}/download-url`);
      if (tooLargeToView(mode, link.data.byte_size)) { setTooLarge(true); return; }
      const mediaType = link.data.media_type as string;
      const blob = await fetchBlob(link.data.url);
      if (mediaType === "image/svg+xml" && !svgIsPassive(await blob.text())) { setRefused(true); return; }
      if (mode === "model" && !glbCheck(await blob.arrayBuffer()).ok) { setModelRefused(true); return; }
      if (mode === "mesh") {
        const mesh = meshToGlb(meshKind(mediaType), await blob.arrayBuffer());
        if (!mesh.ok) { if (mesh.reason === "too_large") setTooLarge(true); else setMeshRefused(true); return; }
        setSrc(URL.createObjectURL(new Blob([mesh.glb], { type: "model/gltf-binary" })));
        return;
      }
      setSrc(URL.createObjectURL(new Blob([blob], { type: mediaType })));   // type fixed from the server's record, never from the file
    } catch (e) { onError(e); }
  };

  return (
    <span className="inline-block mr-3 align-top">
      <span className="underline text-indigo-700 cursor-pointer" role="button" tabIndex={0} onClick={download}
        onKeyDown={(e) => { if (e.key === "Enter") void download(); }}>{artifact.file_name}</span>
      {mode !== "download" && !src && !tooLarge && <button className="ml-1 text-xs border rounded px-1" onClick={view}>{tx("View")}</button>}
      {mode === "download" && <span className="ml-1 text-xs text-gray-500">({tx("download only")})</span>}
      {modelRefused && <div className="text-xs text-red-700">{tx("This 3D file is compressed or refers to outside files, so it is not shown; download it instead.")}</div>}
      {meshRefused && <div className="text-xs text-red-700">{tx("This 3D file could not be read (broken or unsupported geometry), so it is not shown; download it instead.")}</div>}
      {tooLarge && <div className="text-xs text-red-700">{tx("This file is too large to open in the page; download it instead.")}</div>}
      {refused && <div className="text-xs text-red-700">{tx("This file contains active content and is not shown; download it instead.")}</div>}
      {src && (
        <div className="mt-1 border rounded p-1 bg-white">
          {/* eslint-disable-next-line @next/next/no-img-element -- a blob: URL, nothing for next/image to optimise */}
          {mode === "image" && <img src={src} alt={artifact.file_name} className="max-h-96 max-w-full" />}
          {mode === "pdf" && <iframe src={src} title={artifact.file_name} referrerPolicy="no-referrer" className="w-full h-96" />}
          {(mode === "model" || mode === "mesh") && <ModelViewer3D src={src} alt={artifact.file_name} fallback={<button className="underline" onClick={download}>{tx("Download")}</button>} />}
          <button className="text-xs underline" onClick={() => setSrc(null)}>{tx("Close")}</button>
        </div>
      )}
    </span>
  );
}
