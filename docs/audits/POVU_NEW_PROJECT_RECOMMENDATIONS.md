# POVU new-project recommendations

**Audit date:** 2026-11-30.

**Conclusion: no new independent software project is justified today.**

Every function of the 590-capability inventory already has a natural home in one of these:
- the ERP;
- FormuLab;
- PackLab;
- the Brand Vault;
- a third-party product or device that the ERP integrates with.

The integration work is a set of versioned exchange contracts plus an ERP adapter module. It is built on machinery the ERP already has: bulk import, scoped API keys, signed webhooks with retry and dead-letter, and the document store.

## Decision rule used

A new application is justified only if all of these hold:
1. The function is a separate product with its own users, runtime or lifecycle, for example real-time device control, a consumer app, or CAD/3D.
2. No existing repository fits it without distorting that repository's scope.
3. A third-party product cannot reasonably do it.
4. There is a present business need. POVU has no operating factory or market presence yet.

**An incomplete ERP module is not a reason for a new project** (owner instruction). Of the 99 MISSING and 224 PARTIAL rows, every one is either an extension of an existing module or an external dependency.

## Candidates evaluated

| Candidate | Capabilities | Verdict | Reason | Where instead |
|---|---|---|---|---|
| Consumer loyalty / gamification app | 391-403, 409, 410 | **Not now (conditional future)** | Needs consumers and products on the market; there is no consumer identity yet. The B2B loyalty engine exists in the ERP. | Fold into the already-planned D2C app (358) and POVU CONNECT (M53-M55) when products launch. The ERP keeps the points ledger, rewards and the QR serialisation service. |
| Industrial edge / SCADA gateway | 34, 35, 36, 127, 502-511, 583 | **No new app** | Real-time device protocols belong in a proven edge product. The ERP already ingests MQTT. | Third-party edge gateway (OPC-UA/Modbus → MQTT) plus ERP adapters. Commission it when machines exist. |
| Factory digital twin / simulation | 45, 46 | **Not now** | Needs real line data and layouts. | Revisit after 12 months of MES data; possibly a third-party simulator. |
| Facilities / security suite | 576-590 | **No new app** | Visitor, gate pass, contractor, canteen, transport, parking and pest control are simple records that reuse ERP identity, HR and approvals. CCTV, access control and perimeter are hardware vendors' systems. | ERP module (simple records) plus vendor integrations. |
| EHS suite | 481-500 | **No new app** | Reuses ERP documents, approvals, training, HR and assets. | ERP module. |
| Formulation / lab (LIMS, ELN) | 51-75 | **No new app** | FormuLab already owns this. | FormuLab, plus a release package to the ERP. |
| Packaging CAD / 3D / dielines | 76-95 | **No new app** | PackLab already owns this; the carton designer and container load optimiser are small additions. | PackLab (carton/dieline); ERP logistics (container load, pallet pattern). |
| Integration hub / iPaaS | 545, 546 | **No new app** | The ERP integration platform exists (webhooks, API keys, GraphQL, data sync). | Extend the ERP: domain event outbox, FormuLab/PackLab adapters. |
| Shared contract package | Integration | **Folder, not app** | JSON Schemas for "formulation release v1" and "packaging spec v1" with golden fixtures. | A versioned folder in the ERP repo, tested by both sides. |
| Market research platform | 411-430 | **No new app** | Mostly data-entry and analysis over ERP master data; external panels are services, not code. | ERP module extensions plus external research vendors. |
| Mobile device management, SIEM, EDR | 539, 540, 550 | **Buy, do not build** | Commodity security products. | Third-party, with log export from the ERP. |

## The 7 rows flagged NEW_APP_CANDIDATE in the matrix

398 Gamified Loyalty, 399 Mobile Game Integration, 400 Cross-game Rewards, 401 Consumer Challenges, 402 Digital Collectibles, 403 Mascot Collection System and 409 Home Cleaning Planner.

All seven are **consumer-facing**. They should be scoped together as one later product decision with the D2C app, not as separate projects. None should start before:
- products are on the market;
- there is a consumer privacy basis (ODPC registration, consent);
- the counterfeit-safe QR serialisation exists in the ERP: today one QR is issued per lot, so a copied QR still verifies (404).

## What to do instead (summary)
- **Extend the ERP:** EHS, finance statements, the executable electronic batch record (EBR), offline field app, Kenya statutory exports, the eTIMS OSCU client, the DSAR/breach workflows and facilities basics.
- **Extend FormuLab:** the release package, ERP identifiers, and the home-care regulatory content.
- **Extend PackLab:** the engineering-release state, the spec package, and the carton/dieline work.
- **Integration-only:** the ERP import adapter, the identifier crosswalk and the event outbox.
- **External:** accounts, hardware and approvals, at commissioning.
