# PackLab / FormuLab artifact upload protocol (M60, INT-126)

Base: `POST /api/v1/ecosystem/artifacts/upload-requests` with a service token (scope `artifacts.write`) and the contract
`artifact_upload_request` (`content_sha256`, `byte_size`, `media_type`, `file_name`, `kind`). The answer is the grant
`{artifact_id, upload_url, expires_at, already_stored}`. If `already_stored` is true, nothing is uploaded.
The `upload_url` is HMAC-signed (no bearer needed), valid 15 minutes, and is the credential for every call below.
Maximum file size: `ECOSYSTEM_ARTIFACT_MAX_BYTES` (default 1 GB; larger announcements answer 413).

## A. Single PUT (files below about 100 MB)
`PUT <upload_url>` with the whole file as the body, no `Content-Range` header. 200 = stored (size, SHA-256 and type verified);
422 = bytes differ from the announcement; 415 = type check failed; 409 = already stored or another upload to this grant is running
(exactly one concurrent upload succeeds; the link is single use). Unchanged from before.

## B. Resumable chunked upload (recommended above about 100 MB)
The announcement (size + SHA-256) is the session. Then:

1. `GET <upload_url>` -> `{"status":"PENDING","received_bytes":N,"byte_size":T}` (header `Upload-Offset: N`). Start at N (0 for a new file).
2. `PUT <upload_url>` with body = bytes N..M-1 and header `Content-Range: bytes N-(M-1)/T` (T = announced byte_size).
   - Chunks must be sent in order; `N` must equal the server offset, otherwise 409 with header `Upload-Offset: <server offset>`: continue from it.
   - Chunk size at most 64 MB (`ECOSYSTEM_UPLOAD_MAX_CHUNK_BYTES`, 413 above); 8-32 MB is a good choice.
   - 202 = chunk stored (`received_bytes` in the body and `Upload-Offset`). A chunk cut off mid-transfer is not committed: repeat it.
   - The chunk that reaches `T` verifies size, SHA-256 and type and stores the file: 200 with the artifact (`status: READY`).
     A digest/type failure answers 422/415 and discards the partial data: start again from 0.
3. Interrupted or link expired (403): `POST upload-requests` again with the same announcement. The same `artifact_id` comes back with a fresh
   `upload_url`; `GET` it and carry on from `received_bytes`.
4. `POST <upload_url's path>/complete?exp=..&sig=..` (same signed query as the grant, path suffix `/complete`) re-runs the verification when all
   bytes are present but the final answer was lost. 409 + `Upload-Offset` if bytes are still missing. Asking `upload-requests` again after
   success answers `already_stored: true`.

Partial uploads not touched for 24 hours (`ECOSYSTEM_UPLOAD_PART_TTL_SECONDS`) are deleted and restart at offset 0.

## Viewing in the ERP (INT-127)
Staff open files in the packaging specification screen. In page: PNG/JPEG and SVG (SVG only if it has no script, event handler or
external reference; shown as an image, so nothing runs), PDF (browser viewer) and GLB 3D (`@google/model-viewer`, loaded on demand from the app bundle,
no CDN; a GLB with Draco/Meshopt/KTX2 compression or an external buffer/image link is not shown, because their decoders or files would load from outside).
STL (binary or ASCII) and OBJ (INT-R024): the page parses the file itself, checks it (at most 1,000,000 triangles, every coordinate
finite, a binary STL's size must match its triangle count, OBJ face indices must point at existing vertices; OBJ material and texture
links are ignored, so nothing is fetched from outside) and shows a generated GLB in the same viewer; a file that fails a check is
download-only with a message. Files above 50 MB are download-only. STEP and DXF are download-only (no CAD engine in the page).
The download link always carries nosniff and a restrictive CSP.
