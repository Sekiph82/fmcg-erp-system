# POVU FMCG ERP – M60 POST-REMEDIATION INDEPENDENT DEEP AUDIT (sahip tarafından iletildi, 2026-12-17)

Kayıt notu: sahibin sohbete yapıştırdığı metin; anlamı değiştirilmeden, kısaltılmış tablo biçiminde saklandı. Doğrulama sonuçları ve
teslim belgeleri: `POVU_INTEGRATOR_SECOND_DEEP_AUDIT_TR.md`, `POVU_INTEGRATOR_REMEDIATION_R001_R030.csv`,
`POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv`, `POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md`, `POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md`.

- Önceki denetim commit: `d68d264c8c3f1813470f3b8743fbfedb1503421f`
- Yeni denetim commit: `64fade6f0e685db797373e608d776d76d30316d0`

## 1. Görev

Her iddiayı en güncel kaynak koduyla bağımsız olarak doğrula. Doğrulanmış hataları düzelt. Risk olarak belirtilen maddeler için önce
hatayı ortaya çıkaran test yaz. İddia yanlışsa kaynak kodu ve test kanıtıyla gerekçelendir. Sırf raporda yazıyor diye gereksiz kod
değişikliği yapma.

## 2. Önceki denetim sonrası doğrulanan ilerlemeler (yeniden geliştirilmeyecek; mimari korunacak)

136 yeni commit; 8.832 ağaç girdisi; 54 M60 test dosyası; G1–G9 tamam; Capability Registry 14 → 55; No-Code Data Sync 27 hedef;
Warehouse Export 20 veri seti; Change Feed 18 entity; Contract 1.8.0; FormuLab/PackLab kabulü kayıtlı; Brand Vault connector;
Shopify/WooCommerce/Jumia; Stripe/PesaPal yönlendirme; merkezi retry, circuit breaker, SLA, kullanım/maliyet; recursive secret masking,
log retention; API key module scopes; stok birim/lot/lokasyon kontrolleri; hammadde stok düzeltme + onay; outbound idempotency,
composite cursor; replay, rollback, scheduler lease; Edge Collector, Modbus, OPC-UA, seri port; bayi ağı ve bayi M-Pesa; GLB görüntüleyici,
resumable upload; FormuLab SDS/CoA/retest/stability/pilot/claim zincirleri.

## 3. Yeni bulgular

| ID | Öncelik | Konu | Dosya / fonksiyon | İstenen |
|---|---|---|---|---|
| INT-R001 | P0 | Outbound partial acknowledgement veri kaybı: 2xx chunk başarılı; watermark `delivered` üzerinden ilerliyor, `acknowledged` daha düşük olabilir; 202 uygulanmış sayılıyor | `data_sync_service.py` `_ack_count`, `_post_chunk`, `_deliver`, `run_out`, `resume_out` | Teslim/uygulama ayrımı; ack olmayan kayıt cursor dışında kalmasın; kayıt bazlı sonuç veya güvenli yeniden işleme; 202 tamamlanmış değil; ack false / 0 / kısmi testleri; mükerrersiz tamamlama |
| INT-R002 | P0 | Worker crash sonrası outbound batch id kaybı | `_make_out_run`, `_deliver`, `run_out`, `claim_due`, `tick` | Batch, payload, chunk kimlikleri, hedef dış çağrıdan önce kalıcı; restart aynı batch id; durable outbox/ledger; remote commit sonrası process kill testi; ikinci uygulama yok |
| INT-R003 | P0 | Manual/scheduled/retry/replay/console ortak çalışma kilidi | `endpoints/data_sync.py`, `data_sync_service.py` | Definition bazında ortak concurrency; tüm yollar; eşzamanlı testler; fencing token |
| INT-R004 | P0 | Retry lease dolunca çift worker | `resume_pending` | Token, expiry, heartbeat; eski worker yeni işi tamamlayamasın; uzun/kesintili retry testleri |
| INT-R005 | P1 | Replay/resume güncel URL/credential kullanıyor | `data_sync.py`, `data_sync_service.py` | Hedef kimliği + config versiyonu sabit; secret run'da yok; credential reference + fingerprint; hedef değiştiyse otomatik retry yok / onay; replay ve resume'da direction/target/version doğrulaması |
| INT-R006 | P1 | `run.counts["sent"] = run.counts["attempted"]` | `_deliver` | attempted/delivered/acknowledged/failed; frontend ve raporlarda `sent`; başarısızda gönderilmiş gösterme; usage/reconciliation aynı semantik |
| INT-R007 | P0 risk | Expected version kontrolü ile domain update arasında TOCTOU | `ecosystem_commands.py`, `ecosystem_feed.py`, `ecosystem_proposals.py` | TOCTOU analizi; row lock veya atomik optimistic concurrency; UI update + command ve proposal approval + update eşzamanlı testleri; commit edilmemiş/numaralanmamış değişiklikler |
| INT-R008 | P1 | `POST /feed/ack` restore epoch içermiyor | `endpoints/ecosystem_sync.py` | Ack'i epoch/cursor'a bağla; restore sonrası eski ack reddi; ack state reset/reconciliation; okunmamış sequence ack politikası; restore + gecikmeli ack testi |
| INT-R009 | P1 | Feed okumada `sequence_pending` + COUNT | `ecosystem_feed.py` `feed_page` | 1M/10M ölçek, EXPLAIN ANALYZE, polling yükü, gereksiz sayımları azalt, latency/CPU ölçümü |
| INT-R010 | P0 risk | Brand Vault webhook + polling eşzamanlılığı; ortak `.part` dosyası | `brand_vault_service.py` `ingest_event`, `handle_webhook`, `poll_feed`, `_fetch_content` | Eşzamanlı aynı olay testi; atomik upsert/claim; aynı SHA eşzamanlı indirme; benzersiz geçici dosya + atomik rename; mükerrer olay feed ilerlemesini kesmesin |
| INT-R011 | P1 | `_fetch_content` tümüyle bellekte | `_fetch_content` | Streaming; ön boyut kontrolü; byte limit; artımlı SHA-256; yarım indirme temizliği; yanlış Content-Length ve büyük dosya testleri |
| INT-R012 | P1 | Reconciliation dış kanalın gerçek durumunu okumuyor | `connect_cards`, `channel_cards`, `reconcile_published` | Amaçlanan/gözlenen ayrımı; Shopify/WooCommerce/Jumia read-back; CONNECT yayınlanan payload; SKU/listing/fiyat/stok/medya; simülatör read-back testleri |
| INT-R013 | P1 | `reconcile_cards` ters yön yok | `reconcile_cards` | Beklenen/gözlenen SKU: eksik, fazla, mükerrer, varyant, GTIN, revizyon, görsel, stok |
| INT-R014 | P1 | Registry'de BRAND_VAULT yok | `core/integration_capabilities.py` | BRAND_VAULT; FormuLab/PackLab bağımsız sağlık; son senkron, son sequence, credential, probe, contract version, bekleyen onay, SLA/breaker, reconciliation |
| INT-R015 | P1 | `test_connection` `cap.status` kullanıyor | `connector_test_service.py`, `connector_enablement.py` | Her yerde effective status; disabled → enabled → test → disabled; iki şirket |
| INT-R016 | P1 | Advisory xact lock `_op_ecommerce` commit'iyle erken bırakılıyor | `integration_console_service.py` | Çalışma boyunca lock/lease; eşzamanlı console run testi; hata/rollback temizliği |
| INT-R017 | P1 | Circuit breaker tüm adapter çağrılarında mı | `integration_resilience.py`, `integration_console_service.py` | Entrypoint envanteri; kapsam matrisi; console/background tutarlılığı; OPEN → HALF_OPEN → CLOSED eşzamanlılık testi; non-idempotent retry yok |
| INT-R018 | P1 | Kullanım/maliyet her harici çağrıda mı | `integration_usage_service.py` | Call-site taraması; request/business operation ayrımı; actual/estimated; mükerrer maliyet engeli; retry maliyeti; para birimi; fatura mutabakatı; ölçümsüz provider sıfır maliyet gösterilmesin |
| INT-R019 | P1 | Stripe refund çoklu şirket çözümlemesi (TASKS M60.S01.G5 notu) | Stripe webhook | Account/payment intent/charge/refund referansıyla şirket; iki şirket testi; belirlenemeyen olay review queue; yanlış şirkete refund yok |
| INT-R020 | P0/P1 | eTIMS HTTP connector vergi kabulünü yanlış gösterebilir | `etims_connector.py`, `etims_oscu.py` | Legacy HTTP production gate; HTTP başarısı ≠ mali kabul; KRA makbuzu olmadan ACCEPTED yok; mükerrer gönderim kurtarma; credit note; retry/timeout mutabakatı |
| INT-R021 | P1 risk | Stock adjustment finans/üretim yan etkileri | `stock_adjustments.py` | Değerleme, FIFO/ağırlıklı ortalama, write-off muhasebe, dönem kilidi, rezerve stok, lot QC, karantina, hareket denetimi, lab numune, üretim maliyeti; domain servisleriyle aynı sonuç |
| INT-R022 | P1 | Feed retention ve snapshot eşzamanlılığı | `ecosystem_feed.py` | Snapshot create vs prune testi; snapshot boyunca tutarlı sayfalar; expiry sonrası temizlik; restore epoch'ta invalidation |
| INT-R023 | P2 | Log güvenliği tüm hassas veri türleri | `core/secret_masking.py`, `integration_service.py` | URL query credential, serbest metin token, provider PII, M-Pesa telefon, banka, e-posta/adres, replay input saklama, reliability/exception log, export/audit retention |
| INT-R024 | P2 | Teknik dosya viewer kapsamı | viewer, upload | STL/OBJ güvenli; 3D bellek limiti; zararlı geometri; dış referans; SVG/PDF sandbox; tipine göre güvenli preview; chunk upload temizlik eşzamanlılığı; STEP/DXF download-only belgelenebilir |
| INT-R025 | P1 | Edge Collector güvenilirliği | `edge/collector.py`, `edge/buffer.py`, `edge/drivers.py`, `edge_ingest.py` | 24 saat kesinti, 72 saat store-and-forward, elektrik kesintisi, SQLite disk dolu, mükerrer mesaj, sırasız ölçüm, saat kayması, buffer taşması, bozuk seri frame, Modbus timeout, OPC-UA reconnect, aynı cihaz iki collector; simülatör + fault injection |
| INT-R026 | P1 | Utility ölçümlerinin ERP tüketimine yansıması | edge templates | kW/kWh, anlık/kümülatif, sayaç reset/rollover, negatif/bozuk, eksik aralık, birim dönüşümü, üretim emrine maliyet dağıtımı |
| INT-R027 | P2 | Gerçek bağlantı testi olmayan registry kayıtları | `connector_test_service.py` | 55 capability sınıflaması (gerçek probe / internal health / simulator / manuel commissioning / owner disabled / planned); internal OK ≠ provider bağlantısı |
| INT-R028 | P2 | Registry semantik tutarlılığı (ör. "KEBS Standards API" yalnız iç takip) | registry | Implementation / configuration / connection test / operational health / production acceptance ayrı statüleri; Marketplace Active ≠ canlı onay |
| INT-R029 | P1 | Final test gate güncel commit üzerinde | — | Bütünleşik kabul testi yeniden; 1.287 skip sınıflaması (DB gate / gerçek hesap-servis / kapsam eksikliği); 20.161 warning kaynaklara göre |
| INT-R030 | P1 | TASKS.md ile gerçek durum tutarsızlığı | `TASKS.md` | Tek yetkili açık iş statüsü; tarihsel notlar arşiv; kod tamam / test edildi / production kabulü bekliyor / owner ertelemesi ayrımı; M52 persona ve M57 üç uygulama kapılarını yanlışlıkla kapatma |

## 4. INT-001..165 kapanış matrisi

Her eski madde tek statü alacak: FIXED_AND_VERIFIED, IMPLEMENTED_NOT_VERIFIED, PARTIALLY_FIXED, STILL_OPEN, LIVE_COMMISSIONING_REQUIRED,
OWNER_DECISION_REQUIRED, DEFERRED_BY_OWNER, INVALID_FINDING. Yanlış/abartılı eski iddialar yeniden açılmayacak. INT-084 (PesaPal
önceden vardı), INT-092 ve INT-154 sahip kararları korunacak.

## 5. Sahip kararıyla ertelenenler (kapsam dışı)

Runtime dynamic plugin loading; OpenAPI connector generator; görsel drag-and-drop workflow designer; generic conditional workflow
designer; generic integration chaining; field-level lineage; generic XML/SOAP connector; HubSpot/Salesforce/Zoho.

## 6. Asgari test senaryoları

1. HTTP 200 + partial ack; 2. HTTP 202 + gecikmeli ack; 3. HTTP 200 + ack false; 4. Remote commit sonrası ERP process crash;
5. Manual + scheduled + retry eşzamanlılığı; 6. Retry lease expiry; 7. Config değişikliği sonrası retry; 8. Hedef değişikliği sonrası replay;
9. ERP update + external command eşzamanlılığı; 10. Restore sonrası eski ack; 11. Brand Vault webhook + polling mükerrer olay;
12. Eşzamanlı blob indirme; 13. Uzak ürün kartı sapması; 14. Eksik dış SKU; 15. Disabled connector enable/test/disable;
16. Connector iç commit ve lock; 17. Çok şirketli Stripe refund; 18. Mali HTTP başarı / iş reddi; 19. Stock adjustment muhasebe tutarlılığı;
20. Snapshot oluşturma + retention eşzamanlılığı; 21. Edge offline buffer kurtarma; 22. Utility ölçüm dönüşümü; 23. API maliyet mükerrer engeli;
24. En az 100 eşzamanlı aynı Command API isteği; 25. Final full regression.

## 7. Çalışma kuralları

Mimari ve iş kuralları korunur; sıfırdan entegratör yazılmaz; önce P0, sonra P1, P2; bağımsız işler paralel; her doğrulanmış hataya
regresyon testi; mock-only sonuç canlı kabul olarak raporlanmaz; GitHub Actions kullanılmaz, testler yerelde; owner bilgisi/cihaz/hesap
gerektirenler ayrı commissioning listesine; bunlar diğer işleri durdurmaz; kullanıcı değişiklikleri silinmez; FormuLab/PackLab/Brand Vault/
CONNECT sözleşmesi bozulmaz; 1.8.0 korunur (zorunlu değişiklik geriye uyumlu ve bildirilerek); her görev sonrası kanıt, TASKS.md, commit,
push; doğrulanabilir yazılım görevi kalmayana kadar otonom devam; yalnız gerçek owner kararı veya canlı commissioning'de dur.

## 8. Teslim edilecek raporlar

`docs/audits/POVU_INTEGRATOR_SECOND_DEEP_AUDIT_TR.md`, `docs/audits/POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv`,
`docs/audits/POVU_INTEGRATOR_REMEDIATION_R001_R030.csv`, `docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md`,
`docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md` — doğrulanan hatalar, yanlış/abartılı iddialar, düzeltilen kod, dosya/satır,
test isimleri ve sonuçları, commit SHA, kalan yazılım açıkları, sahipten gereken bilgiler, önceki ve güncel olgunluk puanları, production
readiness, açık riskler.

## 9. Nihai kabul koşulu

Yalnızca TASKS.md işareti yetmez: doğrulanmış bütün P0/P1/P2 yazılım hataları giderilmiş, regresyon testleri başarılı, bütünleşik test gate
güncel commit üzerinde tamamlanmış, kalanlar yalnızca belgelenmiş owner/commissioning gereksinimleri olmalı.
