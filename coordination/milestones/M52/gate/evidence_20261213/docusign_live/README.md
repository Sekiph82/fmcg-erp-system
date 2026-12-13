# Live DocuSign e-signature (demo account) — 2026-12-13

What ran: `backend/scripts/m52_docusign_live_check.py` (test only; refuses non-`m52_` databases and any auth host other than
`https://account-d.docusign.com`). It uses the ERP's own `esign_provider_service`: JWT grant with the owner's integration key
"POVU ERP Test" (developer account, owner consent given in Chrome), envelope create from the quotation snapshot PDF, then
`reconcile` (status, signed document and certificate download).

- Quote: M52-Q-ES-hzpfqxn (synthetic POVU, customer Baraka Minimart), company POVU Demo Kenya Ltd, walk DB m52_walk.
- Envelope: c8602e5c-81f1-843f-81f8-c0ce1ecd0cf6, mode LIVE. CLAIMED 07:27:58Z -> SENT 07:28:04Z -> owner signed by e-mail ->
  COMPLETED 07:30:18Z. `provider_certified: true`; ERP applied "Quotation accepted from the signed DocuSign eSignature copy."
  (quote status in the DB: ACCEPTED).
- `reconcile.json`: the envelope ledger read back after reconcile.
- `signed.pdf`: the signed copy the ERP downloaded (sha256 620daef2…5754, matches `signed_sha256`). Its first line carries the
  DocuSign envelope id. The owner's own download of the same document from the e-mail has the same size (116517 bytes) and the
  quote number; its hash differs because DocuSign renders each download afresh.
- The completion certificate (sha256 5a11aa64…752a, matches `evidence_sha256`) is NOT committed: it holds the signer's e-mail
  address and IP. It stays on the owner's machine and in the DocuSign account.
- Afterwards the walk's previous DOCUSIGN provider row (local simulator, live off) was restored by `restore`.
- No private key, token or HMAC value is in any file here.
