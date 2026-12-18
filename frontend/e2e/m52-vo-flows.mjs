/**
 * M52 gate (R23-18): proof flows for the controls the persona matrix found visible and enabled but could not click for the persona
 * (ACTION_VISIBLE_ONLY: the click sends a write directly, or the label is destructive/external). Each flow clicks the REAL control as the
 * persona, waits for the real backend write and reads the effect back through the API. persona-matrix.mjs links a control's cell to the
 * flow of the same persona (`ROW_FLOW`, cell `${id}@${persona}`).
 *
 * m52-actions.mjs calls addVoFlows(flow, { SIM_BASE }) once, before `export const FLOWS = F;`. The steps are the vocabulary of Run.step().
 * Fixtures (backend/scripts, disposable DATABASE_URL only): m52_fixture_posting_rules.py, m52_fixture_esign.py (starts the local
 * e-signature simulator on :9450). The CBK flow needs the walk's backend started with CBK_RATES_URL pointing at the /cbk simulator.
 */
export function addVoFlows(flow, C = {}) {
  // ------------------------------------------------------------ finance: posting rules (configure, approve)
  const CAT = "/api/v1/finance/accounting/posting-rules/catalog";
  const RULE = (i) => `rules.${i}.status`;   // catalogue row 11 = van_sales / VAN_CASH_DIFFERENCE, row 0 = sales / SALES_INVOICE_ISSUED
  flow("VO-PRP", "fin", "Posting rules: the missing rule is proposed from the screen and listed as a proposed draft", [
    ["fixtureKeep", ["co", "m52_fixture_posting_rules.py", "missing"]],
    ["apiAt", `GET ${CAT}`, RULE(11), "missing"],
    ["goto", "/dashboard/finance/posting-rules"], ["act", "Propose the missing", { expect: "POST /api/v1/finance/accounting/posting-rules/propose" }],
    ["apiAt", `GET ${CAT}`, "rules.11.event", "VAN_CASH_DIFFERENCE"], ["apiAt", `GET ${CAT}`, RULE(11), "proposed"],
  ], { personas: ["owner", "cfo", "finance_manager"] });
  flow("VO-PRV", "fin", "Posting rules: the proposed set is approved after the browser confirmation; the rules turn active and mandatory (then put back as drafts)", [
    ["fixtureKeep", ["co", "m52_fixture_posting_rules.py", "proposed"]],
    ["apiAt", `GET ${CAT}`, RULE(0), "proposed"], ["apiAt", `GET ${CAT}`, "mandatory", "false"],
    ["goto", "/dashboard/finance/posting-rules"], ["act", "Approve the rule set (", { expect: "POST /api/v1/finance/accounting/posting-rules/approve" }],
    ["apiAt", `GET ${CAT}`, RULE(0), "active"], ["apiAt", `GET ${CAT}`, "mandatory", "true"],
    ["fixtureKeep", ["co2", "m52_fixture_posting_rules.py", "proposed"]],   // the walk's company stays as the seed left it
  ], { personas: ["owner", "ceo", "cfo", "finance_manager"], lock: "posting-rules" });   // one shared rule set per company: one cell at a time

  // ------------------------------------------------------------ finance: exchange rates (CBK fetch against the /cbk simulator)
  flow("VO-FX", "fin", "Exchange rates: today's CBK rates fetched from the screen (simulated CBK page) and listed with source CBK", [
    ["goto", "/dashboard/finance/exchange-rates"], ["act", "Fetch CBK rates now", { expect: "POST /api/v1/finance/exchange-rates/fetch-cbk" }],
    ["expectLast", "\"rate_date\""], ["expectLast", "\"USD\""],
    ["api", "GET", "/api/v1/finance/exchange-rates/latest", { contains: "\"source\":\"CBK\"" }],
  ], { personas: ["owner", "cfo", "finance_manager", "accountant"] });

  // ------------------------------------------------------------ documents: provider e-signature (simulated DocuSign on :9450)
  // each cell gets its own SENT quotation and its own envelope, made through the real send API
  const ES_SETUP = [
    ["fixtureKeep", ["q", "m52_fixture_esign.py", "setup", "{u}"]],
    ["apiKeep", "env", "POST /api/v1/esign/providers/send", { provider: "DOCUSIGN", source_type: "QUOTATION", source_id: "{k:q}", signer_name: "Mama Njeri", signer_email: "signer@povu-demo.example.com", expire_days: 30 }],
  ];
  const ES_TAB = [["goto", "/dashboard/documents?tab=esign"], ["click", "DocuSign / Adobe Sign", { ui: true }]];
  flow("VO-ER", "data", "E-signature: the open request is reconciled from its card; the status read back from the (simulated) provider is COMPLETED", [
    ["apiRow", "/api/v1/esign/providers/envelopes", "id", "{k:env}", { status: "SENT" }],
    ...ES_TAB, ["expectText", "M52-Q-ES-{u}"],
    ["fixtureKeep", ["tk", "m52_fixture_esign.py", "tick", "M52-Q-ES-{u}"]],   // the provider completes the envelope after the page listed it as open: the click reads that back
    ["clickRow", "M52-Q-ES-{u}", "Refresh / reconcile", { expect: "POST /api/v1/esign/providers/envelopes/[^/]+/reconcile" }],
    ["expectLast", "{k:env}"], ["apiRow", "/api/v1/esign/providers/envelopes", "id", "{k:env}", { status: "COMPLETED" }],
  ], { personas: ["owner", "admin", "cto"], setup: ES_SETUP });
  flow("VO-EC", "data", "E-signature: the open request is cancelled from its card with a reason; the envelope is VOIDED at the (simulated) provider", [
    ["apiRow", "/api/v1/esign/providers/envelopes", "id", "{k:env}", { status: "SENT" }],
    ...ES_TAB, ["rowFill", "M52-Q-ES-{u}", "Cancel reason", "M52 {u} POVU quote withdrawn"], ["clickRow", "M52-Q-ES-{u}", "Cancel request", { expect: "POST /api/v1/esign/providers/envelopes/[^/]+/cancel" }], ["expectLast", "{k:env}"],
    ["apiRow", "/api/v1/esign/providers/envelopes", "id", "{k:env}", { status: "VOIDED", provider_status: "voided" }],
  ], { personas: ["owner", "admin", "cto"], setup: ES_SETUP });

  // ------------------------------------------------------------ documents: template approval (four eyes: not the drafter)
  // approving a SALES_INVOICE/en layout retires the one approved before it, so cells take turns: approve, then read back APPROVED
  const DT_SETUP = [["apiKeep", "tpl", "POST /api/v1/document-templates", { doc_type: "SALES_INVOICE", locale: "en", name: "M52 {u} POVU invoice layout", template_json: { basePdf: { width: 210, height: 297, padding: [10, 10, 10, 10] }, schemas: [[]] } }]];
  const DT_STEPS = [
    ["goto", "/dashboard/documents/templates"], ["clickRow", "M52 {u} POVU invoice layout", "Approve", { expect: "POST /api/v1/document-templates/[^/]+/approve" }],
    ["apiRow", "/api/v1/document-templates", "id", "{k:tpl}", { status: "APPROVED" }],
  ];
  flow("VO-DT", "data", "Document template drafted by someone else approved on the templates page", DT_STEPS, { personas: ["admin"], setup: DT_SETUP, lock: "dt-approve" });
  flow("VO-DT", "data", "Document template drafted by someone else approved on the templates page", DT_STEPS, { personas: ["owner"], setup: DT_SETUP, setupAs: "admin", lock: "dt-approve" });

  // ------------------------------------------------------------ stock: receive / issue / transfer from the three forms (owner)
  const PRODWH = [["apiFind", "prod", "/api/v1/products?limit=200", "M52-DS-750"], ["apiFind", "wh", "/api/v1/warehouses?limit=200", "M52-WH-1"]];
  const STOCK_IN = ["apiKeep", "rcv", "POST /api/v1/inventory/stock/entry", { product_id: "{k:prod}", warehouse_id: "{k:wh}", quantity: 5, reference: "M52-SI-{u}", notes: "M52 {u} stock to move" }];
  flow("VO-IR", "stock", "Stock received through the Stock Entry form; the movement is in the ledger", [
    ["goto", "/dashboard/inventory"], ["click", "Stock Entry (IN)"], ["type", "Product", "M52-DS-750"], ["pickFirstOption"], ["select", "Warehouse *", "first"],
    ["fill", "Quantity *", "3"], ["fill", "Reference # *", "M52-RC-{u}"], ["submit", "Receive Stock", { expect: "POST /api/v1/inventory" }],
    ["api", "GET", "/api/v1/inventory/movements?limit=200", { contains: "M52-RC-{u}" }],
  ], { personas: ["owner"] });
  flow("VO-II", "stock", "Stock issued through the Stock Issue form; the movement is in the ledger", [
    ["goto", "/dashboard/inventory"], ["click", "Stock Issue (OUT)"], ["type", "Product", "M52-DS-750"], ["pickFirstOption"], ["select", "Warehouse *", "first"],
    ["fill", "Quantity *", "1"], ["fill", "Reference # *", "M52-IS-{u}"], ["submit", "Issue Stock", { expect: "POST /api/v1/inventory" }],
    ["api", "GET", "/api/v1/inventory/movements?limit=200", { contains: "M52-IS-{u}" }],
  ], { personas: ["owner"], setup: [...PRODWH, STOCK_IN] });
  flow("VO-IT", "stock", "Stock transferred between two warehouses through the Transfer form; the movement is in the ledger", [
    ["goto", "/dashboard/inventory"], ["clickTid", "inventory-tab-transfer", { ui: true }], ["type", "Product", "M52-DS-750"], ["pickFirstOption"],
    ["select", "From Warehouse *", "M52-WH-1"], ["select", "To Warehouse *", "M52-WT-{u}"], ["fill", "Quantity *", "1"], ["fill", "Reference # *", "M52-TR-{u}"],
    ["submit", "Transfer Stock", { expect: "POST /api/v1/inventory/stock/transfer" }], ["api", "GET", "/api/v1/inventory/movements?limit=200", { contains: "M52-TR-{u}" }],
  ], { personas: ["owner"], setup: [...PRODWH, STOCK_IN, ["apiKeep", "wh2", "POST /api/v1/warehouses/", { code: "M52-WT-{u}", name: "M52 {u} POVU transfer depot", warehouse_type: "FINISHED_GOODS" }]] });

  // ------------------------------------------------------------ admin runs the same recipe / BOM controls as the flows of m52-actions.mjs (VO-RI, VO-RO, VO-BA)
  const PROD = ["apiFind", "prod", "/api/v1/products?limit=200", "M52-DS-750"];
  const RECIPE = [PROD, ["apiKeep", "rec", "POST /api/v1/recipes/", { product_id: "{k:prod}", version: "{u}", name: "M52 {u} POVU dish liquid recipe" }]];
  const WITH_ITEM = [...RECIPE, ["apiKeep", "ma", "POST /api/v1/materials", { code: "M52-M-{u}", name: "M52 {u} POVU surfactant", material_type: "RAW" }],
    ["apiKeep", "item", "POST /api/v1/recipes/{k:rec}/items", { material_id: "{k:ma}", line_no: 1, quantity: 1, unit: "KG" }]];
  flow("VO-RI", "mfg", "Draft recipe item removed on the recipe page after the browser confirmation", [
    ["goto", "/dashboard/recipes/{k:rec}"], ["clickRow", "{u}", "Remove", { expect: "DELETE /api/v1/recipes/[^/]+/items/" }],
    ["api", "GET", "/api/v1/recipes/{k:rec}", { absent: "{k:item}" }],
  ], { personas: ["admin"], setup: WITH_ITEM });
  flow("VO-RO", "mfg", "Approved recipe marked obsolete after the browser confirmation", [
    ["goto", "/dashboard/recipes/{k:rec}"], ["act", "Mark Obsolete", { expect: "POST /api/v1/recipes/[^/]+/obsolete" }],
    ["api", "GET", "/api/v1/recipes/{k:rec}", { contains: "\"status\":\"OBSOLETE\"" }],
  ], { personas: ["admin"], setup: [...WITH_ITEM, ["api", "POST", "/api/v1/recipes/{k:rec}/approve"]] });
  flow("VO-BA", "mfg", "BOM archived after the browser confirmation", [
    ["goto", "/dashboard/bom/{k:bom}"], ["act", "Archive", { expect: "POST /api/v1/bom/[^/]+/archive" }],
    ["api", "GET", "/api/v1/bom/{k:bom}", { contains: "ARCHIVED" }],
  ], { personas: ["admin"], setup: [["apiKeep", "bom", "POST /api/v1/bom", { bom_name: "M52 {u} POVU BOM to archive" }]] });

  // ------------------------------------------------------------ quality: SDS review reminders (each cell makes its own SDS due today)
  // the sweep reminds every holder of the plain quality.edit right once per record (quality.edit_own_scope does not open the sweep), so a parallel cell may have sent this record's reminder already:
  // the readback is the persona's own notification, which exists either way
  flow("VO-SDS", "quality", "Safety data sheets: the review check reminds quality of an SDS due today (in-app notification)", [
    ["goto", "/dashboard/quality/sds"], ["act", "Send review reminders", { expect: "POST /api/v1/shelf-life/sds/review-sweep" }],
    ["expectLast", "\"notified\":"],
    ["api", "GET", "/api/v1/notifications/me?limit=100", { contains: "M52 {u} POVU SDS.pdf" }],
  ], { personas: ["owner"], setup: [["fixtureKeep", ["sds", "m52_fixture_sds_due.py", "{u}"]]] });

  // ------------------------------------------------------------ marketing: Brand Vault sync (local Brand Vault server, see run_stack.md)
  flow("VO-BV", "mkt", "Brand Vault: Sync now runs one cycle against the local Brand Vault server and pushes the ERP's SKUs", [
    ["goto", "/dashboard/marketing/brand-vault"], ["click", "Connection"], ["act", "Sync now", { expect: "POST /api/v1/brand-vault/sync" }],
    ["expectLast", "\"configured\":true"], ["expectLast", "\"sku_push\""],
    ["api", "GET", "/api/v1/brand-vault/status", { absent: "\"last_sku_push_at\":null" }],
  ], { personas: ["owner", "cmo", "marketing_manager", "brand_manager", "trade_marketing_manager", "digital_marketing_manager"], lock: "brand-vault" });

  // ------------------------------------------------------------ FormuLab reconciliation: the check reads ERP records only and stores findings (no business data changes)
  flow("VO-RCN", "data", "FormuLab reconciliation: Run check now stores the findings and reports open, new and cleared counts", [
    ["goto", "/dashboard/recipes/reconciliation"], ["act", "Run check now", { expect: "POST /api/v1/recipes/reconciliation/run" }],
    ["expectLast", "\"new_alarms\":"],
    ["api", "GET", "/api/v1/recipes/reconciliation?status=open", { status: 200 }],
  ], { personas: ["owner", "cto", "cmo"], lock: "reconciliation" });

  // ------------------------------------------------------------ FormuLab pilot batches (each cell gets its own running PILOT order)
  flow("VO-PLE", "mfg", "Pilot batch: measurements with units and limits are saved on a running pilot order and read back", [
    ["goto", "/dashboard/recipes/pilot"], ["clickRow", "M52-PIL-{u}", "Measurements and result", { expect: "GET /api/v1/recipes/pilot/[0-9a-f-]+$" }],
    ["fill", "Attribute 1", "ph"], ["fill", "Value 1", "6.8"], ["fill", "Unit 1", "pH"], ["fill", "Minimum 1", "6.0"], ["fill", "Maximum 1", "7.5"],
    ["act", "Save measurements", { expect: "PUT /api/v1/recipes/pilot/[^/]+/measurements" }],
    ["api", "GET", "/api/v1/recipes/pilot/{k:pil}", { contains: "\"attribute\":\"ph\"" }],
  ], { personas: ["owner", "coo", "production_supervisor"], setup: [["fixtureKeep", ["pil", "m52_fixture_pilot_order.py", "{u}"]]] });
  // the order detail is a read: everyone with plain production.view opens it (the section shows inline, no dialog)
  flow("VO-PLV", "mfg", "Pilot batch: the order's measurements and result open for a production viewer (read from the API)", [
    ["goto", "/dashboard/recipes/pilot"], ["clickRow", "M52-PIL-{u}", "Measurements and result", { expect: "GET /api/v1/recipes/pilot/[0-9a-f-]+$" }],
    ["api", "GET", "/api/v1/recipes/pilot/{k:pil}", { contains: "\"record\":" }],
  ], { personas: ["owner", "ceo", "coo", "cto", "data_manager", "production_supervisor", "quality_officer", "company_admin", "factory_manager", "production_manager", "planner"],
       setup: [["fixtureKeep", ["pil", "m52_fixture_pilot_order.py", "{u}"]]] });

  // ------------------------------------------------------------ FormuLab claims: the brand manager resolves an open claim-use flag (each cell gets its own flag)
  flow("VO-CLR", "mkt", "Claims: an open withdrawn-claim flag is resolved and leaves the open list", [
    ["goto", "/dashboard/recipes/claims"], ["clickRow", "M52 {u} synthetic", "Resolve", { expect: "POST /api/v1/recipes/claims/flags/[^/]+/resolve" }],
    ["api", "GET", "/api/v1/recipes/claims/flags?status=resolved", { contains: "{k:flag}" }],
  ], { personas: ["owner"], setup: [["fixtureKeep", ["flag", "m52_fixture_claim_flag.py", "{u}"]]] });
  // the company's largest pilot batch: a setting of the whole company, so one cell at a time
  flow("VO-PLQ", "mfg", "Pilot batch limits: QA saves the largest pilot batch and the limits read back", [
    ["goto", "/dashboard/recipes/pilot"], ["fill", "Maximum kg", "260"], ["fill", "Maximum pieces", "2000"],
    ["clickTid", "m52-quality-approve", { expect: "PUT /api/v1/recipes/pilot/limits" }],
    ["api", "GET", "/api/v1/recipes/pilot/limits", { contains: "260" }],
  ], { personas: ["owner", "ceo", "coo", "quality_officer"], lock: "pilot-limits" });
}
