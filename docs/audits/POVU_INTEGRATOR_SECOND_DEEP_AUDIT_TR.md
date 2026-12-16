# POVU FMCG ERP — M60 sonrası ikinci bağımsız derin entegratör denetimi

**Denetim kapsamı:** Entegratör, Data Sync, Command API, Change Feed, uzman uygulama entegrasyonları, harici connector'lar, fabrika edge altyapısı ve test/operasyon hazırlığı.  
**İncelenen snapshot:** 16 Aralık 2026, `64fade6f0e685db797373e608d776d76d30316d0`.  
**Önceki denetim snapshot'ı:** `d68d264c8c3f1813470f3b8743fbfedb1503421f`.  
**Raporun repository'ye kaydedilme tarihi:** 17 Aralık 2026.  
**Yöntem:** GitHub repository ağacı, commit karşılaştırması, ilgili kaynak kodları, modeller, API'ler, test dosyaları, TASKS.md ve kayıtlı test kanıtlarının salt okunur incelemesi. Canlı ERP veya testler bağımsız olarak çalıştırılmadı. Diğer specialist repository'lerinin güncel kodu bağımsız olarak denetlenmedi. Bu rapor bütün ERP'nin 590 yeteneğinin yeni kabul denetimi değildir.

- [Sabitlenen commit](https://github.com/Sekiph82/fmcg-erp-system/commit/64fade6f0e685db797373e608d776d76d30316d0)
- [Önceki ve güncel commit karşılaştırması](https://github.com/Sekiph82/fmcg-erp-system/compare/d68d264c8c3f1813470f3b8743fbfedb1503421f...64fade6f0e685db797373e608d776d76d30316d0)
- [Önceki iddiaların doğrulama kaydı](POVU_INTEGRATOR_CLAIM_VERIFICATION_20261216_TR.md)
- [Sahip/commissioning kontrol listesi](POVU_OWNER_CHECKLIST_20261216_TR.md)

## 1. Yönetici özeti

Önceki 165 maddelik denetimden sonra main dalı 136 commit ilerlemiş, repository ağacı 8.381 girdiden 8.832 girdiye ulaşmıştır. M60 isimli 54 backend test dosyası vardır. G1–G9 worker gruplarının tamamı birleştirilmiş ve TASKS.md'de tamamlandı olarak işaretlenmiştir. Bu, M60 kapsamındaki geliştirmelerin ciddi ölçüde ilerlediğinin kanıtıdır; bütün canlı kabul şartlarının tamamlandığı anlamına gelmez.

Yeni denetimde 30 iyileştirme/bulgu maddesi (INT-R001–R030) kaydedilmiştir. Bunların tamamı kesin yazılım hatası değildir: doğrudan kod davranışları, doğrulanması gereken yarış koşulları, kapsam ve kabul testi eksikleri ayrı ele alınmalıdır. Özellikle outbound partial acknowledgement, dış yan etki sonrası worker crash, ortak sync kilidi, versiyon kontrolü ve Brand Vault gerçek kanal mutabakatı önceliklidir.

## 2. Önceki denetime göre gelişmeler

| Özellik | Önceki | M60 sonrası |
|---|---:|---:|
| Capability Registry | 14 | 55 |
| No-Code Data Sync hedefleri | 13 | 27 |
| Warehouse Export veri setleri | 5 | 20 |
| Change Feed veri türleri | 14 | 18 |
| Integration Contract | 1.6.0 | 1.8.0 |
| E-ticaret connector'ları | 1 | 3 |
| Merkezi Brand Vault connector | Yok | Var |
| Circuit breaker, SLA | Yok | Var |
| Kullanım/maliyet takibi | Dağınık | Merkezi altyapı |
| Config versioning | Eksik | Var |
| Endüstriyel Edge Collector | Yok | Var |
| Bayi ağı ve bayi M-Pesa | Eksik | Var |
| Resumable artifact upload | Yok | Var |

Kaynaklar: [TASKS.md](../../TASKS.md), [Capability Registry](../../backend/app/core/integration_capabilities.py), [Data Sync hedefleri](../../docs/M60_DATA_SYNC_TARGETS_AND_CHANNELS.md), [Change Feed](../../backend/app/services/ecosystem_feed.py), [Contract RELEASE](../../contracts/RELEASE.json).

M60 grupları:

- **G1/G1b:** Tek türetilmiş registry, recursive secret masking, log retention, şirket bazında connector lock, şifreli credential store, gerçek probe'lar, console, retry/circuit breaker, SLA, config versioning ve usage/cost/reconciliation.
- **G2:** Şirket bazında atomik command idempotency, bekleyen feed değişikliklerinin versiyon kontrolü, stok birimleri/lot/lokasyon, hammadde adjustment onayı, gerçek DRAFT BOM, fiyat normalizasyonu, feed ack ve restore epoch.
- **G3:** Data Sync durumları, outbound batch id, retry, composite cursor, creator yetkisi, replay, rollback, target hash, scheduler lease ve heartbeat.
- **G4/G4b:** 27 sync hedefi, Excel/CSV/Sheets/SFTP/HTTP, muhasebe export paketi, 20 warehouse veri seti, OPC-UA/Modbus/serial sürücüleri.
- **G5:** Shopify iptal/değişiklik/refund mutabakatı, WooCommerce, Jumia ve Stripe/PesaPal yönlendirmesi.
- **G6:** Brand Vault SKU master push, onaylı görsel revizyonları, checksum, history, mismatch ve request inbox.
- **G7/G7b:** FormuLab SDS, CoA, retest, stability, claim, pilot batch, release spec ve reconciliation zincirleri. Pilot limitleri 250 kg / 2000 adet.
- **G8:** Atomik artifact upload claim, resumable aktarım, GLB/PDF/SVG/PNG/JPEG güvenli preview; diğer formatların bir kısmı download-only.
- **G9:** Edge ingest/collector, OSCU eTIMS, genel OAuth2 bank adapter, KEBS permit tracking, module-scoped API key.
- **T010–T012:** Self-hosted Protomaps, bayi ağı ve bayi M-Pesa, contract 1.8.0. FormuLab ve PackLab pin kabulü ERP kayıtlarında belgelenmiş; gerçek üç uygulama kabul testi açık.

Contract 1.8.0 hash: `b730ae4c286458564ce699a0a0c54e675483cdec0f3dc3784a6bcf10efe452a2`. Registry'deki 55 capability'nin hepsi çalışan veya canlı onaylı connector değildir. Planlanmış, kapalı, simülasyon ve internal capability'ler de sayıya dahildir.

## 3. Kayıtlı test kanıtları

| Test | Kayıtlı sonuç |
|---|---|
| Son contract 1.8.0 no-DB suite | 2769 passed, 1287 skipped, 20161 warnings |
| Birleştirilmiş DB gate | 206 test dosyası: 205 PASS + 1 SERVICE_REQUIRED, ClamAV başlatılınca kalan dosya PASS |
| Contract 1.8.0 DB gate | 21 dosya: ilk tur 20 PASS / 1 FAIL, düzeltme sonrası ilgili dosya PASS; ek migration testleri PASS |
| Frontend unit | 37 PASS, 0 FAIL |
| ERP / CONNECT tsc | 0 hata (birleştirilmiş gate) |
| ERP / CONNECT production builds | Başarılı (birleştirilmiş gate) |
| Aynı timestamp'li kayıtlar | 3000 kayıt testi |
| Büyük veri sync | 100000 satır ölçek testi |
| Aynı command idempotency | 60 eşzamanlı HTTP isteği |

Birleştirilmiş gate, `7e4dc2d9` backend snapshot'ında (frontend-only ek commit ile `aa0127bc`) koşulmuştur. Contract 1.8.0 değişiklikleri sonrasında ilgili testler çalıştırılmıştır; bütün sonuçlar yeni denetim SHA'sında tek bir donmuş gate değildir. Ölçek testinin kaydında dirty tree bilgisi vardır. Testleri denetçi yeniden çalıştırmamıştır.

Kanıtlar: [merge_final](../../coordination/milestones/M60/evidence/merge_final), [contract_180](../../coordination/milestones/M60/evidence/contract_180), [G2 DB tests](../../coordination/milestones/M60/evidence/g2_ecosystem/db_tests_final.md), [100k scale](../../coordination/milestones/M60/evidence/g3_sync_engine/db_run_scale_int146.md), [G3 regression tests](../../backend/tests/test_m60_g3_sync_engine_db.py), [G2 concurrent tests](../../backend/tests/test_m60_g2_commands_db.py).

## 4. Yeni bulgular: INT-R001–R030

P0: kritik veri bütünlüğü/güvenlik riski. P1: yüksek öncelikli hata veya önemli işlev riski. P2: orta öncelikli kapsam, operasyon ve bakım eksikliği. Öncelikler öneridir; en güncel main kodunda bağımsız doğrulama yapılmalıdır. Aşağıdaki satır numaraları denetim SHA'sına aittir.

### INT-R001 | P0 | Outbound partial acknowledgement veri kaybı

**Kod davranışı:** `_ack_count()` partial ack/false değerini tanır; fakat `_post_chunk()` 2xx yanıtı başarılı kabul eder. `_deliver()` delivered sayısını başarılı chunk'ın tüm satırları üzerinden hesaplar; `run_out()` cursor'ı delivered sayısına göre ilerletir. Örneğin 1000 satırdan 600'ü kabul edilse kalan 400 atlanabilir; 202 Accepted da uygulama tamamlanmış sayılabilir.

**Düzeltme:** Transport delivery ile target application'ı ayır; ack olmayan satırlar cursor dışında kalmasın; kayıt kimliği bazlı ack veya güvenli chunk retry, 202 için completion mekanizması. Ack false/0/partial/202 testleri ve duplicate prevention.

[Kaynak: data_sync_service.py L705–875](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/data_sync_service.py#L705-L875)

### INT-R002 | P0 | Worker crash sonrası outbound batch kimliğinin kaybolması

**Kod riski:** `_make_out_run()` yeni UUID batch oluşturur; `_deliver()` dış HTTP çağrısını run kaydı kalıcı commit edilmeden yapabilir. Hedef commit ettikten sonra ERP process kill olursa batch ID kaybolabilir; scheduler yeni ID ile tekrar gönderebilir. Timeout testi aynı ID'yi tekrar kullanmayı, lease testi ise yalnızca slot kurtarmayı kanıtlar.

**Düzeltme:** Batch, payload, chunk IDs, hedef referansları dış çağrıdan önce kalıcılaştırılmalı; durable delivery ledger/outbox; worker restart aynı ID ile devam etmeli. Hedef commit sonrası ERP kill, restart, duplicate kontrolü.

[Kaynak: data_sync_service.py L750–885 ve L1070–1163](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/data_sync_service.py#L750-L885)

### INT-R003 | P0 risk | Manual/scheduled/retry için ortak sync lock

**Kod riski:** Manual /run doğrudan run_in/run_out çağırıyor. Scheduler'ın lease'i ile manual, replay, retry, console, webhook yollarının aynı definition üzerinde ortak fencing mekanizması doğrulanmadı. Eşzamanlı işlemler aynı watermark'tan farklı batch oluşturabilir.

**Düzeltme:** Definition bazında ortak kilit/lease, fencing token, tüm giriş yolları, eşzamanlı manual + scheduled + retry + replay testi.

[Kaynak: data_sync.py L182–217](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/api/v1/endpoints/data_sync.py#L182-L217), [scheduler](../../backend/app/services/data_sync_service.py).

### INT-R004 | P0 risk | Retry lease expiry ve çift worker

**Kod riski:** `resume_pending()` next_retry_at ileri alıp claim commit ediyor; normal scheduler'daki heartbeat/fencing eşdeğeri görünmüyor. Uzun retry sırasında ikinci worker tekrar claim edebilir.

**Düzeltme:** Retry token, expiry, heartbeat, fencing ve eski worker'ın completion'ını engelleme. Uzun retry, expiry ve restart testi.

[Kaynak: data_sync_service.py L885–911](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/data_sync_service.py#L885-L911)

### INT-R005 | P1 | Replay/resume hedef bağlantısının değişmesi

**Kod davranışı:** Replay orijinal mapping/payload'ı saklıyor, ancak `_deliver()` güncel definition source_url ve secret'ı kullanıyor; yön de güncel definition'dan okunuyor.

**Düzeltme:** Run'a hedef kimliği, config versiyonu ve credential reference/fingerprint bağla; secret kopyalama. Hedef değişirse otomatik retry reddedilsin veya güvenli onay gereksin. Direction, target ve config doğrula.

[Kaynak: replay endpoint](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/api/v1/endpoints/data_sync.py#L230-L264), [delivery/resume](../../backend/app/services/data_sync_service.py).

### INT-R006 | P1 | Sent sayacının semantiği

**Kod davranışı:** `run.counts["sent"] = run.counts["attempted"]`. Bu legacy sayaç başarısız gönderimi de sayabilir.

**Düzeltme:** attempted/delivered/acknowledged/failed semantiğini ve UI/rapor kullanımını tutarlı hale getir. Compatibility korunacaksa sent'in anlamı açıkça gösterilsin.

[Kaynak L798–824](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/data_sync_service.py#L798-L824)

### INT-R007 | P0 risk | Expected Version TOCTOU penceresi

**Kod riski:** sequence_pending ile okunmamış eski değişiklikler görünür hale gelmiş. Fakat version check ve domain apply arasındaki normal ERP transaction'ları aynı feed lock ile korunuyor mu doğrulanmadı. Pending proposal onayında benzer risk.

**Düzeltme:** Domain row lock veya atomik OCC; UI update vs external command, proposal approval vs normal update eşzamanlı testleri; commit edilmemiş/henüz sequence almamış değişiklikler.

[Command L280–338](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/ecosystem_commands.py#L280-L338), [proposal](../../backend/app/api/v1/endpoints/ecosystem_proposals.py), [feed](../../backend/app/services/ecosystem_feed.py).

### INT-R008 | P1 | Feed ack restore epoch içermiyor

**Kod davranışı:** AckIn yalnızca sequence kabul ediyor; head sınırı ve monotonluk var, fakat epoch/snapshot kimliği yok. Restore öncesi gecikmiş ack yeni feed için kabul edilebilir.

**Düzeltme:** Epoch/cursor doğrulaması, eski ack reddi, restore sonrası ack reset/reconciliation, okunmamış sequence ack politikası ve delayed ack testi.

[Kaynak L70–100](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/api/v1/endpoints/ecosystem_sync.py#L70-L100)

### INT-R009 | P1 | Feed read performansı

**Kod davranışı:** Her feed_page çağrısında sequence_pending ve cursor sonrası COUNT sorgusu var. Background maintainer, read-path sequencing'i tamamen kaldırmıyor; bu doğruluk için bilinçli olabilir.

**Gereken:** 1M/10M event ölçeği, EXPLAIN ANALYZE, çoklu client polling, latency ve DB CPU. Doğruluğu koruyarak gereksiz sayımı azalt; ölçüm olmadan performans kusuru kesinleştirme.

[Kaynak L114–198](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/ecosystem_feed.py#L114-L198)

### INT-R010 | P0 risk | Brand Vault webhook/polling concurrency

**Kod riski:** ingest_event sorgu sonrası insert yapıyor; atomik event claim/upsert görünmüyor. Aynı event webhook ve polling ile eşzamanlı gelebilir. Blob indirmede ortak .part dosya adı kullanılıyor.

**Düzeltme:** Atomik claim/upsert, aynı event ve SHA için concurrency testi, benzersiz temp dosyası + atomik rename; duplicate event feed'i durdurmamalı.

[Kaynak L150–224](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/brand_vault_service.py#L150-L224)

### INT-R011 | P1 | Brand Vault download bellek/byte limiti

**Kod davranışı:** `r.content` dosyayı bütünüyle belleğe alıyor; checksum ve boyut kontrolü sonradan yapılıyor.

**Düzeltme:** Streaming, ön boyut sınırı, transfer sırasında byte limit, incremental SHA256, cleanup, hatalı Content-Length/oversize testi.

[Kaynak L150–178](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/brand_vault_service.py#L150-L178)

### INT-R012 | P1 | Brand Vault mutabakatı gerçek dış kanal state'ini okumuyor

**Kod davranışı:** connect_cards ERP Product, DealerPriceGuide ve aktif Vault medya kayıtlarından; channel_cards ERP EcommerceProductMapping ve Product kayıtlarından oluşturuluyor. Intended publication kontrolü var; gerçek Shopify/WooCommerce/Jumia/CONNECT tüketici state'i doğrulanmış değil.

**Düzeltme:** Intended vs observed ayrımı, her kanalın gerçek read-back API'si veya consumer payload; SKU, listing, fiyat, stok, medya karşılaştırması desteklenen alanlara göre; simülatör üzerinden connector read-back testi. Gerçek hesap olmadan canlı kabul iddiası yok.

[Kaynak L575–622](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/brand_vault_service.py#L575-L622)

### INT-R013 | P1 | Eksik kartların mutabakat kapsamı

**Kod davranışı:** reconcile_cards gelen kartları dolaşıyor; expected SKU set'te bulunup observed listede olmayan SKU'lar için ters kontrol görünmüyor.

**Düzeltme:** Expected/observed set, missing/extra/duplicate SKU, packaging variants, GTIN, revizyon, görsel ve stok; kanalın beklenen kapsamına göre.

[Kaynak L532–574](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/brand_vault_service.py#L532-L574)

### INT-R014 | P1 | Merkezi registry specialist görünürlüğü

**Kapsam:** 55 provider içinde ayrı BRAND_VAULT kaydı görülmedi. ECOSYSTEM toplu kaydı vardır. Brand Vault, FormuLab ve PackLab için merkezi bağımsız health göstergelerinin tam kapsamı doğrulanmadı.

**Gereken:** Mevcut servisleri tekrar yazmadan capability/health, last success, applied sequence, credentials, probe, contract version, pending approvals, SLA/circuit breaker/reconciliation bağlantıları.

[Registry](../../backend/app/core/integration_capabilities.py)

### INT-R015 | P1 | Enable sonrası connector test tutarsızlığı

**Kod davranışı:** effective_capability_status DISABLED override'ını SANDBOX_READY yapabilir; test_connection ise cap.status doğrudan kontrol ediyor. Etkinleştirilmiş connector yanlış biçimde test dışı kalabilir.

**Düzeltme:** Effective status tutarlılığı, enable/test/disable ve iki şirket context testi.

[Probe L190–213](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/connector_test_service.py#L190-L213), [enablement](../../backend/app/services/connector_enablement.py), [registry](../../backend/app/core/integration_capabilities.py).

### INT-R016 | P1 | Console transaction-scoped lock erken serbest kalabilir

**Kod davranışı:** acquire_run_lock transaction-scoped advisory lock kullanıyor; _op_ecommerce mağazalar arasında db.commit() yapıyor. Commit kilidi bırakabilir.

**Düzeltme:** Run boyunca geçerli lock/lease, transaction sınırları, üç mağaza çalışırken ikinci console run, hata/rollback cleanup.

[Kaynak L245–276](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/integration_console_service.py#L245-L276), [L452–521](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/integration_console_service.py#L452-L521).

### INT-R017 | P1 | Circuit breaker/retry bütün adapter girişlerine uygulanıyor mu?

**Doğrulama gereksinimi:** Merkezi altyapı var; console dışında scheduler, webhook, business service ve provider çağrılarının tümünde tutarlılık kanıtı eksik.

**Gereken:** Call-site envanteri/matris, OPEN/HALF_OPEN/CLOSED concurrency, non-idempotent işlemlerin otomatik tekrar edilmemesi.

[Resilience](../../backend/app/services/integration_resilience.py), [Console](../../backend/app/services/integration_console_service.py).

### INT-R018 | P1 | Kullanım ve maliyet ölçümü kapsamı

**Doğrulama gereksinimi:** Merkezi usage/cost mevcut; her external HTTP ve background operasyonun ölçüldüğü doğrulanmadı.

**Gereken:** Call-site coverage, request vs business operation, actual vs estimated cost, duplicate entries, retry cost, currency bazlı rapor, provider invoice reconciliation, ölçülmemiş maliyeti sıfır göstermeme.

[Usage service](../../backend/app/services/integration_usage_service.py)

### INT-R019 | P1 | Stripe refund şirket çözümlemesi

**Açık kayıt:** TASKS.md M60.S01.G5 tarihsel Open notunda charge.refunded şirket çözümlemesi single-company ile sınırlı. Güncel kodda kapanıp kapanmadığı doğrulanmalı.

**Gereken:** Account/payment intent/charge/refund referanslarıyla şirketi çöz; iki şirket testi; çözülemeyen event review queue; yanlış tenant'a finansal kayıt yazma.

[TASKS.md](../../TASKS.md)

### INT-R020 | P0/P1 | eTIMS gerçek mali kabul durumu

**Kod davranışı:** Legacy HttpETIMSConnector authentication TODO, cancel/status NotImplemented, health unknown; HTTP 2xx doğrudan success olarak yorumlanıyor. OSCU adapter var fakat gerçek KRA endpoint/field mapping doğrulaması ve credit-note yolu açık.

**Düzeltme:** Legacy production gate, HTTP transport vs fiscal acceptance, receipt/CU doğrulama, duplicate recovery, credit note, retry/timeout reconciliation. KRA sandbox/live hesabı olmadan kabul iddiası yok.

[Legacy HTTP L287–403](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/etims_connector.py#L287-L403), [OSCU](../../backend/app/services/etims_oscu.py).

### INT-R021 | P1 risk | Stock adjustment muhasebe/üretim yan etkileri

**Kod riski:** _book bazı hareketleri Stock ve StockMovement'a doğrudan yazıyor. Normal domain servisleriyle bütün yan etkilerin eşdeğerliği doğrulanmadı.

**Gereken:** Inventory valuation/FIFO/weighted average, write-off GL, financial period locks, reserved stock, lot QC/quarantine/rejected, warehouse audit, sample consumption ve üretim maliyet dağıtımı. Gerekirse mevcut domain servislerini kullan; ayrı tutarsız stok motoru oluşturma.

[Kaynak L190–238](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/stock_adjustments.py#L190-L238)

### INT-R022 | P1 risk | Snapshot creation/retention concurrency

**Kod riski:** Retention pinning eklenmiş. Snapshot oluşumu ile prune eşzamanlı iken pin commit edilmeden ihtiyaç duyulan event silinebilir mi doğrulanmadı.

**Gereken:** Create/prune race, bütün snapshot sayfalarının tutarlılığı, expiration cleanup, restore epoch sonrası snapshot invalidation.

[Feed L135–235](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/services/ecosystem_feed.py#L135-L235)

### INT-R023 | P2 | Secret masking dışında kişisel ve hassas veri politikası

**Kapsam:** Önceki recursive secret masking sorunu büyük ölçüde giderildi. URL query secrets, serbest metin, provider response PII, M-Pesa telefon, banka hesabı, müşteri adres/e-posta, replay input, reliability logs, background exception logs, export/audit retention ayrıca değerlendirilmeli.

**Gereken:** Kişisel veri minimizasyonu, yetki ve saklama süresi; regresyon testleri. Credential masking ile PII politikasını karıştırma.

[Masking](../../backend/app/core/secret_masking.py), [Integration service](../../backend/app/services/integration_service.py).

### INT-R024 | P2 | Teknik dosya viewer kapsamı

**Kapsam:** GLB ve PNG/JPEG/SVG/PDF preview var; STEP/DXF/STL/OBJ tam güvenli viewer olarak kabul edilmemeli.

**Gereken:** PackLab'ın gerçekten ihtiyaç duyduğu STL/OBJ preview; büyük geometri, malicious geometry, external resources, SVG/PDF sandbox, chunk cleanup concurrency. STEP/DXF için güvenli download-only kapsamı yeterliyse yeni CAD motoru yazma.

[Artifact upload](../../docs/PACKLAB_ARTIFACT_UPLOAD.md), [Artifact service](../../backend/app/services/ecosystem_artifacts.py).

### INT-R025 | P1 | Edge Collector fault tolerance

**Kapsam/test:** Driver ve SQLite store-and-forward altyapısı var; fiziksel cihaz testi açık.

**Gereken:** 24/72 saat bağlantı kesintisi, power loss, disk full, duplicate/out-of-order, clock drift, overflow, bozuk serial frame, Modbus timeout, OPC-UA reconnect, çift collector config. Donanım gerektirmeyen fault injection'ı şimdi yap.

[Collector](../../backend/app/edge/collector.py), [Buffer](../../backend/app/edge/buffer.py), [Drivers](../../backend/app/edge/drivers.py), [Ingest](../../backend/app/services/edge_ingest.py).

### INT-R026 | P1 | Utility ölçüm doğruluğu

**Doğrulama gereksinimi:** Enerji/solar/su/buhar template'leri mevcut. Gerçek tüketim hesapları için kW/kWh, anlık akış/kümülatif, reset/rollover, negatif/bozuk ölçüm, eksik zaman dilimi, birim dönüşümü ve üretim emrine maliyet dağıtımı test edilmeli.

[Edge templates](../../backend/app/edge/templates.py), [Ingest](../../backend/app/services/edge_ingest.py).

### INT-R027 | P2 | Probe coverage ve yanıltıcı internal OK

**Kod davranışı:** test_connection'da probe yoksa internal OK veya NOT_CONFIGURED fallback mevcut. Registry'nin her kaydı gerçek dış bağlantı testi anlamına gelmiyor.

**Gereken:** 55 capability için real probe/internal check/simulator/manual commissioning/disabled/planned matrisi. Internal OK'yi external connection success olarak göstermeme.

[Connector tests](../../backend/app/services/connector_test_service.py), [Probes](../../backend/app/services/connector_probes.py).

### INT-R028 | P2 | Registry statü semantiği

**Kod davranışı:** KEBS Standards API etiketi altında ERP içi permit tracking var; LIVE_READY/Marketplace Active gerçek harici servis kabulüyle eş anlamlı değil.

**Gereken:** Implementation, configuration, connection test, operational health, production acceptance statülerini ayır; KEBS gibi internal özelliklerin doğru isimlendirilmesi.

[Registry L762–892](https://github.com/Sekiph82/fmcg-erp-system/blob/64fade6f0e685db797373e608d776d76d30316d0/backend/app/core/integration_capabilities.py#L762-L892)

### INT-R029 | P1 | Son commit üzerinde bütünleşik final gate

**Kanıt açığı:** 206 DB dosyası 7e4dc2d9 backend snapshot'ında; contract 1.8.0 sonrasında 21 ilgili dosya koşulmuş. 64fade6f için tek birleşik gate doğrulanmadı.

**Gereken:** Güncel donmuş aday SHA'da full applicable DB/no-DB, migration (boş ve mevcut DB), provider simulators, frontend/CONNECT typecheck/unit/build, persona/security, regression. 1287 skipped ve 20161 warning kayıtlarını gruplandır; skipped'lerin hangilerinin başka gate ile karşılandığını belirt; warning'i otomatik bug sayma.

[Merge final evidence](../../coordination/milestones/M60/evidence/merge_final), [Contract 1.8.0 evidence](../../coordination/milestones/M60/evidence/contract_180).

### INT-R030 | P1 | TASKS.md güncel durum tutarsızlığı

**Kod/doküman davranışı:** M60 grupları [x] olsa da aynı bloklarda tarihsel Open ve daha sonraki Closed notları yan yana. Bazıları çözülmüş, bazıları gerçekten açık.

**Gereken:** Tek authoritative current status, tarihsel notlar korunarak ayrıştırılsın. Implemented/tested/production commissioning/deferred ayrımı. M52 persona gate, M53–55 CONNECT gate ve M57 three-app gate açıklarını yanlışlıkla kapatma.

[TASKS.md](../../TASKS.md)

## 5. Önceki 165 bulgunun kapanış matrisi

İlk denetimde INT-001–165 kapsamı vardı. Repository'nin bağımsız claim verification kaydında INT-092 (HubSpot/Salesforce/Zoho) ve INT-154 sahip kararıyla çıkarılmış, kalan 163 iddia 109 doğru, 46 kısmen doğru, 1 yanlış, 7 sahip bağımlı olarak sınıflandırılmıştır. INT-084 için PesaPal adaptörünün zaten mevcut olduğu, yalnızca katalog statüsünün bayat olduğu kaydedilmiştir. INT-016, 017, 025, 032, 033 gibi abartılı iddiaların ayrımları korunmalıdır.

| Aralık | Güncel genel değerlendirme |
|---|---|
| INT-001–040 | Büyük ölçüde uygulanmış düzeltmeler; R001–R011, R016, R021–R023 kalan doğrulama/düzeltme alanları |
| INT-041–060 | Registry, console, credential, retry, cost, config versioning ve SFTP geliştirilmiş; R014–R018/R027/R028 kapsam kontrolü; bazı özellikler sahip kararıyla ertelendi |
| INT-061–075 | 27 hedef, yetki ve read-only/proposal modları; marka/görsel için ayrı Vault yolu |
| INT-076–100 | Connector kapsamı gelişmiş; gerçek hesap, bank/KRA seçimi, cihaz ve üretim kabulü açık |
| INT-101–115 | Edge ve protocol drivers geliştirilmiş; fiziksel cihazlar, fault tolerance ve utility doğruluğu kabul gerektirir |
| INT-116–143 | FormuLab/PackLab/Brand Vault/CONNECT işlevleri önemli ölçüde gelişmiş; gerçek servis/telefon/ağ kabulü, Vault observed state ve remaining risks açık |
| INT-144–165 | Yeni regresyon testleri mevcut; 60 concurrent command, 3000 same timestamp, 100k scale kanıtları; R001–R030 ve güncel consolidated gate için ek testler |

Bu tablo, 165 satırın tamamının ayrı ayrı tekrar doğrulandığını iddia etmez. Claude Code her eski ID'yi güncel kaynak ve testlerle doğrulayarak aşağıdaki statülerden biriyle kaydetmelidir:

FIXED_AND_VERIFIED / IMPLEMENTED_NOT_VERIFIED / PARTIALLY_FIXED / STILL_OPEN / LIVE_COMMISSIONING_REQUIRED / OWNER_DECISION_REQUIRED / DEFERRED_BY_OWNER / INVALID_FINDING.

## 6. Kapsam dışı ve sahip kararları

M60.S03.T001'de sahip tarafından ertelenen INT-044 dynamic runtime plugin loading, INT-047 OpenAPI connector generator, INT-048 visual workflow designer, INT-049 conditional flows, INT-050 chaining, INT-058 field-level lineage ve INT-059 generic XML/SOAP yeniden geliştirilmemelidir. HubSpot/Salesforce/Zoho kapsam dışıdır.

Gerçek commissioning: Banka seçimi ve erişimi, KRA eTIMS route/onayları, muhasebeci ve bayi yazılım formatı; ERP/IdP/FormuLab/PackLab/Brand Vault/CONNECT gerçek sunucuları; Safaricom, eTIMS, Shopify/WooCommerce/Jumia, Stripe/PesaPal, WhatsApp, Microsoft 365, Africa's Talking, DocuSign, SFTP/MinIO ve diğer gerekli hesaplar; fabrika makinesi protokol/cihaz bilgileri, MQTT, yazıcı ve fiziksel terminal; KEBS izinleri, gerçek telefon ve ağ testleri. [Owner checklist](POVU_OWNER_CHECKLIST_20261216_TR.md) esas alınmalıdır. Snowflake/BigQuery ve Google mail/calendar gibi varsayılan kapalı bağlantıları kendiliğinden açma.

## 7. Claude Code uygulama talimatı

1. Yerel çalışma klasörünü güncel main ile güvenli eşitle; mevcut kullanıcı değişikliklerini koru. Bu rapor tarihsel bir snapshot'a dayanır; daha yeni değişiklikler varsa önce bunları oku.
2. Her R001–R030 maddesini bağımsız doğrula. Kod kusurunu risk veya öneriden ayır. Yanlış/abartılı iddiayı kaynak ve testle kapat; gereksiz kod değişikliği yapma.
3. P0, P1, P2 sırasıyla çalış; bağımsız işleri paralel worker'lara dağıt. Mevcut mimariyi ve iş kurallarını koru. Yeni entegratör sıfırdan yazma.
4. Her doğrulanmış kusur için önce reproducing test, sonra düzeltme ve regresyon. Özellikle partial ack/202/ack false, remote commit sonrası ERP process kill, manual+scheduled+retry race, lease expiry/fencing, destination config drift, ERP update vs command, restore sonrası ack, Vault webhook/polling/blob concurrency, gerçek remote card drift/missing SKU, enable/test/disable, internal commit sonrası lock, multi-company refund, fiscal rejection, stock accounting, snapshot/prune, edge offline/utility ve cost dedup.
5. Aynı command için en az 100 concurrent HTTP isteğiyle test; 60 isteklik mevcut testi ve diğer kapsamları koru. Tekil API/adapter testlerini ve entegre gate'i güncel donmuş SHA üzerinde koş.
6. GitHub Actions kullanma veya tetikleme; testleri yerelde gerçekleştir. Mock-only veya simulator testini gerçek canlı kabul olarak raporlama. Gerçek hesap, cihaz veya sahip kararı bekleyen işleri ayrı commissioning listesinde tut; bunlar diğer doğrulanabilir işleri durdurmasın.
7. 1.8.0 contract ve geriye uyumluluğu koru. Zorunlu değişiklikleri ilgili uzman uygulamalara bildir; mevcut tek veri otoritesi ve onay süreçlerini bozma.
8. Her işin kaynak/test kanıtını ve SHA'sını kaydet, TASKS.md güncelle, commit/push ve doğrula. Bütün doğrulanabilir yazılım işleri kapanana kadar otonom devam et; yalnızca gerçek sahip kararı/commissioning bekleyen maddelerde dur.
9. Çıktı dosyaları: `docs/audits/POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv`, `docs/audits/POVU_INTEGRATOR_REMEDIATION_R001_R030.csv`, `docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md`, `docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md`. Bu denetim raporunu tarihsel bağımsız denetim kanıtı olarak koru. Matrislerde ID, öncelik, doğrulama durumu, dosya/satır, test adı/sonucu, commit, düzeltme ve kalan risk yer alsın.
10. Final koşulu: doğrulanmış P0/P1/P2 hataları kapalı, regresyonlar yeşil, güncel consolidated gate başarılı. Gerçek owner/commissioning işleri açıkça belgelenmiş olmalı; [x] işareti tek başına yeterli değildir.

## 8. Olgunluk ve sonuç

| Aşama | Mühendislik değerlendirmesi |
|---|---:|
| İlk genel inceleme | 7,40/10 |
| İlk derin kod incelemesi | 6,35/10 |
| M60 sonrası ikinci derin denetim | 8,42/10 |
| Yeni doğrulanmış kusurlar kapatıldıktan sonraki hedef | 9,5+/10 |
| Gerçek fabrika ve servis kabulü sonrası hedef | 10/10 |

Bu puanlar denetçinin öznel teknik değerlendirmesi ve hedefleridir; ölçülmüş sertifikasyon sonucu değildir. M60 sonrası gerçek ilerleme teyit edilmiş olsa da üretim hazırlığı yalnızca puanla belirlenemez. R001, R002, R003, R007 ve R012 öncelikle ele alınmalı; R004 ve R010 gibi eşzamanlılık riskleri de gerçek testlerle çözülmeli veya gerekçeli olarak kapatılmalıdır.

**Sonuç:** Entegratör sıfırdan yazılmamalıdır. Mevcut altyapının veri bütünlüğü, gerçek dış sistem mutabakatı ve operasyonel güvenilirliği tamamlanmalıdır. Bu bağımsız inceleme sırasında kod değiştirilmemiş, testler bağımsız çalıştırılmamış ve canlı provider bağlantısı kurulmamıştır. Raporda kesin kusur olmayan riskler özellikle doğrulama şartına bağlanmıştır.
