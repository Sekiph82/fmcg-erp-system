# POVU Integrator — final kabul (INT-R001–R030, 2026-12-17)

Bu belge, ikinci derin denetimin (`docs/audits/POVU_INTEGRATOR_SECOND_DEEP_AUDIT_TR.md`, 64fade6f üzerinde) 30 bulgusunun nasıl kapandığını ve son gate sonucunu özetler. Denetim raporu tarihsel kanıt olarak değiştirilmeden duruyor.

Ayrıntılı tablolar:
- R001–R030: `docs/audits/POVU_INTEGRATOR_REMEDIATION_R001_R030.csv` (dosya, test, kırmızı→yeşil kanıt, commit, kalan iş);
- önceki INT bulguları ve G maddeleri: `docs/audits/POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv`;
- kodla kapanamayan işler: `docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md`;
- iş kaydı: `TASKS.md`, bölüm M60.S04.

Kanıt klasörü: `coordination/milestones/M60/evidence/r_audit_20261217/`. `*red` klasörleri eski kodda başarısız olan testleri, `*g` klasörleri düzeltilmiş kodda geçen testleri gösterir.

## 1. Sonuç

- 30 bulgunun 26'sı FIXED_AND_VERIFIED, 4'ü PARTIALLY_FIXED (R012, R020, R024, R025). Kısmi olanlarda yazılım tarafı bitti; kalan kısım gerçek hesap, gerçek cihaz ya da tarayıcı sınırı.
- Her doğrulanmış kusur için önce eski kodda başarısız olan bir test yazıldı, sonra düzeltildi.
- Son gate (INT-R029) tek, donmuş backend SHA üzerinde koşuldu: **dfb1084a**. 413 DB dosyasının hepsi ve ClamAV PASS; no-DB suite 0 hata; servis isteyen testler 0 skip; frontend ve CONNECT derlemeleri temiz. Gate beş kez koşuldu; iki koşu gerçek hata buldu, ikisi de düzeltildi.
- Hiçbir connector henüz canlı sağlayıcı hesabıyla kabul edilmedi. "[x]" burada "kodu yazıldı ve simülatörle test edildi" demek; canlı kabul değil.

## 2. Commit'ler

| Commit | İçerik |
|---|---|
| f20114e0 | R001–R017: sync teslimi, lease/fencing, feed ack ve budama, Brand Vault alımı, güvensiz yeniden gönderim |
| 736e6571 | R018–R020: maliyet ölçümü, Stripe iadeleri, eTIMS durumları |
| 4117b7f2 | R021–R028 ve kendi denetimimizin A01/A02 maddeleri |
| 44589e95 | Kendi denetimimiz A03–A11 (iadeler, M-Pesa yeniden deneme, crosswalk, feed, eTIMS kuyruğu, sayaçlar, loglar) |
| 1b46af91 | R029 gate'inin bulduğu hata: aynı komut kimliği çakışması artık 500 değil, 409 veya tekrar cevabı |
| c6f8c11b | R024 ek: STL ve OBJ dosyaları 3B görüntüleyicide gösteriliyor |
| 98b727ce | Bağımsız yeniden puanlamanın bulduğu 2 kusur (R001 kısmi ack sonrası çökme, R007 feed geçmişi olmayan kaydın kilitlenmemesi); runner keşif düzeltmesi; sahte `is_blocked` testi |
| 150fc64c | Yeniden puanlamanın P3 notu (R010): Vault retire ile ERP onayı aynı sürüm satırını kilitleyerek sırayla çalışır |
| dfb1084a | Gate run 4'ün bulduğu takılma: sorgu ortasında iptal edilen görevin bağlantısı havuza açık transaction'la dönüyordu; havuz artık böyle bağlantıyı atıyor |
| b4303eb9 | Gate uyarılarından iki P3: satırsız fişte journal toplamları Decimal; çok metotlu iki route metot başına ayrıldı (OpenAPI kimlikleri tekil) |
| 8b198abc | Bu belge, matrisler, R029 kanıtları, TASKS.md temizliği (R030) |

## 3. Bulgu bulgu durum

| ID | Önem | Durum | Ne yapıldı | Test |
|---|---|---|---|---|
| R001 | P0 | Kapandı | Sayısız 202 ya da kısmi ack, hedefin saydığından fazlasını onaylamaz; kısmi onaylı parça çalışmayı karantinaya alır, cursor son tam onaylı parçada kalır. Yeniden puanlamadan sonra: kısmi onaylı parçanın checkpoint'inden hemen sonra çökme de çalışmayı karantinada bırakır, devam o parçanın ötesine geçmez (98b727ce). | test_m60_g3_sync_engine_db.py |
| R002 | P0 | Kapandı | OUT çalışması teslimattan önce commit edilir, parça parça checkpoint; çöken worker aynı idempotency anahtarlarıyla devam eder. | aynı |
| R003 | P0 risk | Kapandı | Her sync için tek lease (ayrı oturum, fenced checkpoint, heartbeat); ikinci çalışma 409. | aynı |
| R004 | P0 risk | Kapandı | Devam, tutulan lease'i atlar; kaybedilen lease teslimatı durdurur. | aynı |
| R005 | P1 | Kapandı | Hedef adresi ya da token değişmişse devam karantinaya alınır. | aynı |
| R006 | P1 | Kapandı | "Gönderildi" sayacı yalnız onaylı satırları sayar. | aynı |
| R007 | P0 risk | Kapandı | Komut ve öneri onayı, sürümü okumadan önce hedef satırı kilitler. Yeniden puanlamadan sonra: henüz feed geçmişi olmayan kayıt da kilitlenir (98b727ce). | test_m60_g2_commands_db.py, test_m60_g2_proposals_db.py |
| R008 | P1 | Kapandı | Verilmeyen sıraya ack 422; eski epoch cursor'ı 410; epoch artınca okuma/ack konumları sıfırlanır. | test_m60_g2_feed_db.py |
| R009 | P1 | Kapandı | Her sayfada count(*) yok; budama filigranı cursor_expired'e karar verir. | aynı |
| R010 | P0 risk | Kapandı | Webhook ile poller yarışında kaybeden "duplicate" der; bozuk olay park edilir; her indirme kendi geçici dosyasına. Yeniden puanlamadan sonra: alım sürüm satırını FOR UPDATE ile okur, onay ve red de kilitler; Vault retire ile ERP onayı hangi sırayla gelirse gelsin sonuç "retired" (150fc64c). | test_m60_brand_vault_db.py |
| R011 | P1 | Kapandı | İndirme akışla ve bayt sınırıyla; Content-Length önce kontrol. | test_m60_brand_vault_unit.py |
| R012 | P1 | Kısmi | Shopify ve WooCommerce kartları mağazadan geri okunur. Jumia'nın okuma API'si yok; canlı mağaza okuması sahip hesabı ister. | test_m60_brand_vault_db.py |
| R013 | P1 | Kapandı | card_duplicate_sku ve card_missing farkları üretilir. | aynı |
| R014 | P1 | Kapandı | BRAND_VAULT, FORMULAB, PACKLAB registry'de; konsol sağlığı gerçek durumdan. | test_m60_integration_platform_db.py |
| R015 | P1 | Kapandı | Bağlantı testi şirketin etkin durumunu kullanır. | test_m60_r015_connector_test.py |
| R016 | P1 | Kapandı | Konsol kilidi kendi bağlantısında oturum düzeyi advisory lock. | test_m60_integration_platform_db.py |
| R017 | P1 | Kapandı | POST yalnız hiçbir şey gitmediyse ya da 429'da yeniden gönderilir; yarı açık devre talebi işlemden önce commit. | test_m60_r017_voice_retry.py, test_m56_sms_sender.py |
| R018 | P1 | Kapandı | Her faturalı kalem bir kez kaydedilir (kısmi unique index); actual/estimated ayrımı; ölçülmeyen canlı connector'lar listelenir. | test_m60_integration_platform_db.py, test_m60_g1b_db.py |
| R019 | P1 | Kapandı | charge.refunded onay koduyla çözülür; çözülemeyen olay 503 (tekrar dene); kısmi iade yalnız kendi tutarını geri alır. | test_m60_g5_stripe.py |
| R020 | P0/P1 | Kısmi | OK olmayan resultCd REJECTED; üretimde devreye almadan önce mali kayıt yok; OSCU'da rcptNo+rcptSign olmadan ACCEPTED yok. Kalan: credit note yolu ve gerçek kodlar KRA ile. | test_m60_r020_etims.py |
| R021 | P1 risk | Kapandı | Stok düzeltmesi FIFO maliyet katmanlarını tüketir, yevmiye kaydı atılır ve bağlanır. | test_m60_g2_adjustments_db.py |
| R022 | P1 risk | Kapandı | Restore açık snapshot'ları kapatır; süresi dolanlar silinir; oluşturma ve budama şirket başına sırayla. | test_m60_g2_feed_db.py |
| R023 | P2 | Kapandı | Telefon ve e-posta saklanan yüklerde, uç noktalarda, hatalarda ve loglarda maskelenir; eski sync girdileri 90 günde silinir. | test_m60_r023_pii.py |
| R024 | P2 | Kısmi | Yarım yükleme temizliği canlı yüklemeyle aynı kilidi alır; büyük dosya gösterilmez, indirme önerilir; STL ve OBJ artık 3B görüntüleyicide. Kalan: PDF iframe'i Chromium'da sandbox'lanamıyor (deneme kanıtı), STEP ve DXF yalnız indirme. | test_m60_artifacts_db.py, artifact-view.test.mjs |
| R025 | P1 | Kısmi | Modbus cevap eşleştirme, seri çerçeve, OPC-UA saat kontrolü ve yeniden abonelik, WAL tampon ve sınırı, hata durumu, --test-connections. Kalan: gerçek edge PC'de 24/72 saat kesinti, elektrik kesintisi, dolu disk (sahip donanımı). | test_m60_r025_edge_hardening.py, test_m60_edge_ingest_db.py |
| R026 | P1 | Kapandı | Birim dönüşümü ya da red; geri giden sayaç SUSPECT; araya eklenen okuma yeniden hesaplanır. | test_m60_edge_ingest_db.py |
| R027 | P2 | Kapandı | INTERNAL_OK ve SIMULATED ayrı durumlar; hiçbiri "sağlayıcı cevap verdi" diye gösterilmez. | test_m60_r027_* |
| R028 | P2 | Kapandı | Her yetenekte implementation ve live_verified; KEBS iç kayıt. | test_m60_r028_registry_semantics.py |
| R029 | P1 | Kapandı | Bölüm 4. | tüm DB dosyaları |
| R030 | P1 | Kapandı | TASKS.md'de tek yetkili "Current Open Work" listesi; 32 eski "Open" notu tarihli kapandı/açık etiketiyle korundu; lejant M60 [x]'in anlamını söyler. | — |

## 4. Son gate (INT-R029)

Donmuş backend SHA: **dfb1084a**. Tam gate bu SHA'da koşuldu. Sonra yalnız b4303eb9 backend'e dokundu: gate uyarılarındaki iki P3'ü kapatan üç endpoint dosyası. Bu değişiklik tam gate ile değil, kapsadığı testlerle doğrulandı: o endpoint'lere dokunan 8 DB dosyası 8/8, no-DB suite 2810 passed / 0 failed, servis dosyaları 18/18 (`p3_warnings_fix/`). Migration değişmedi. Frontend en son c6f8c11b'de değişti; frontend kontrolleri o SHA'da koşuldu.

| Kontrol | Sonuç | Kanıt (`r029_gate/` altında) |
|---|---|---|
| DB gate (run 5), boş şablondan tek kullanımlık DB'ler, uyarı sayacı açık | 413/413 PASS, 0 skip | `db_results/db_results_20261217_140837.json`, `run5_dfb1084a/run.log`, `run5_dfb1084a/warnings.json` |
| ClamAV taraması (gerçek clamd) | 1/1 PASS (2 test) | `clamav_dfb1084a/run.log` |
| no-DB suite | 2808 passed, 1325 skipped, 0 failed | `nodb_dfb1084a/nodb.log`, `nodb_dfb1084a/skips_warnings.json` |
| Servis isteyen 4 dosya (yerel S3 SigV4, 2 Redis rate limit, gerçek SFTP container) | 25/25 PASS, 0 skip | `service_skips/run_dfb1084a.log` |
| Frontend tsc / eslint / unit / build (c6f8c11b) | 0 / 0 hata (71 uyarı) / 42/42 / OK | `../r024b_mesh/front_checks/` |
| CONNECT tsc / build | 0 / OK | `connect/run.log` |
| Migration: boş kurulum ile eski soy karşılaştırması | 0 fark; head 20270127_0340, T009'dan beri yeni migration yok | `../t009_parity_summary.txt`, `../mk_m73.log` |

**Gate koşuları ve buldukları.** Gate bir kez koşulup bırakılmadı. Her koşunun bulduğu hata düzeltildi ve gate yeniden koşuldu.

| Koşu | SHA | Sonuç | Bulunan ve düzeltilen |
|---|---|---|---|
| 1 | 44589e95 | 409/411 | MQTT test broker'ı yanlış başlatılmıştı (ortam). Ayrıca 100 eşzamanlı aynı komut isteğinden 2'si 500 aldı: komut kimliği primary key çakışması ON CONFLICT kapsamında değildi. Düzeltme 1b46af91; kanıt `../r029_fix/`. |
| 2 | 1b46af91 | 411/411 + ClamAV 1/1 | Runner iki DB dosyasını hiç bulmuyordu, aşağıya bak. |
| 3 | 98b727ce | 413/413 | Bağımsız yeniden puanlamanın iki kusuru düzeltildikten sonra koşuldu. Bu koşu temiz. |
| 4 | 150fc64c | 412/413, 1 TIMEOUT | `test_m50_s01_t013_review_fixes.py` 900 saniyede takıldı (normalde 8 saniye). Aşağıya bak. |
| 5 | dfb1084a | 413/413 PASS + ClamAV 1/1 | Son koşu. |

**Run 4'ün bulduğu takılma (gerçek üretim hatası).**
- Ne oluyordu: `execute_job` bütçe heartbeat görevini iptal ediyor; istek zaman aşımı middleware'i de handler'ı iptal ediyor. İptal bir sorgunun ortasına denk gelirse asyncpg bağlantısı havuza, sunucu tarafında transaction'ı hâlâ açıkken dönüyordu.
- Sonuç: o bağlantıyı alan bir sonraki oturumun BEGIN'i SAVEPOINT'e, COMMIT'i RELEASE SAVEPOINT'e dönüşüyordu. Yazdığı hiçbir şey commit edilmiyor ve satır kilitleri süreç ölene kadar tutuluyordu.
- Kanıt: `pg_stat_activity`'de RELEASE SAVEPOINT'ten sonra "idle in transaction" kalan bağlantı ve onu bekleyen `reserve`.
- Önce yeniden üretildi: 300 iterasyonluk stres betiği 25. iterasyonda takıldı; yeni test eski kodda 2/2 düştü.
- Düzeltme: havuz, checkout'ta sunucu transaction'ı açık kalmış bağlantıyı atıp başka bağlantı veriyor (`backend/app/db/session.py`).
- Sonrası: test 3/3 yeşil, stres betiği 300/300. Kanıt: `pool_guard/`.
- Yalnız heartbeat'i düzeltmek yerine havuza koruma eklendi, çünkü aynı durum zaman aşımına uğrayan her HTTP isteğinde de oluşabiliyordu.

**Runner keşif açığı.** İki DB dosyası (`test_m51_s01_t002_library.py`, `test_m53_sso_stepup.py`) DB işaretini başka bir test dosyasından import ediyordu. Runner bu yüzden onları hiç bulmuyordu, no-DB koşusunda da hep skip görünüyorlardı. Runner düzeltildi (`coordination/milestones/M48/gate/run_all_db_tests.py`, 98b727ce). İkisi de PASS. Keşif artık 414 dosya buluyor: 413 dosya + ClamAV.

**Skip sınıflaması.**
- DB gate: 0 skip.
- no-DB suite'teki 1325 skip'in 1317'si DB isteyen testler; hepsi DB gate'te koştu.
- Kalan 8 skip yerel servis istiyor: 5 Redis, 1 SFTP (modül seviyesi skip), 1 MinIO, 1 S3. MinIO dosyası DB gate'te moto ile koştu; diğerleri servis koşusunda koştu ve geçti.
- Gerçek hesap ya da gerçek dış servis beklediği için atlanan test yok.
- Ayrıntı: `nodb_dfb1084a/skips_warnings.json` (nedene göre sayı ve dosya listesi).

**Uyarılar kaynağa göre.** Uyarı otomatik olarak hata sayılmadı; nadir türlerin her biri tek tek incelendi.

| Kaynak | no-DB (20160) | DB gate (14486) | Not |
|---|---:|---:|---|
| `datetime.utcnow()` deprecation, app kodu | 20036 | 546 | Python 3.12 uyarısı; davranış doğru. Ayrı temizlik işi. |
| Pydantic V2 deprecation (class config, Field ekstra argüman) | 73 | 11847 | Pydantic V3'e kadar çalışır. DB'de çok çünkü her test app'i yeniden yüklüyor. |
| JWT test anahtarı kısa (InsecureKeyLengthWarning) | 19 | 594 | Yalnız testlerin sentetik anahtarı. |
| `datetime.utcnow()`, SQLAlchemy kolon varsayılanları | 2 | 511 | Model `default=datetime.utcnow`; davranış doğru. |
| SQLAlchemy API deprecation (noload, ARRAY.any, DISTINCT ON) | 1 | 436 | Kütüphane sürüm uyarısı. |
| FastAPI `regex` → `pattern` | 2 | 316 | Kütüphane sürüm uyarısı. |
| `datetime.utcnow()`, test kodu | 11 | 121 | Test kodu. |
| Diğer kütüphane deprecation (Starlette, Alembic, onelogin, pytest-asyncio) | 7 | 88 | Kütüphane sürüm uyarısı. |
| SAWarning: Role oturumda değil | 0 | 26 | Eski test fixture'ları. |
| Bekletilmemiş coroutine | 7 | 0 | Aşağıya bak. |
| FastAPI duplicate operation ID | 2 | 0 | b4303eb9'da kapandı, aşağıya bak. |
| Pydantic serializer | 0 | 1 | b4303eb9'da kapandı, aşağıya bak. |

İncelenen nadir uyarılar:
- **Pydantic serializer (1, DB):** satırı olmayan fişte journal entry cevabının `total_debit` ve `total_credit` alanları `int 0` dönüyordu (`sum()` başlangıç değeri). JSON'da diğer fişlerde decimal string, bunda sayı çıkıyordu. b4303eb9'da kapandı: toplamlar Decimal. Test eski kodda düştü.
- **FastAPI duplicate operation ID (2, no-DB):** tek fonksiyon birden çok HTTP metoduna bağlıydı (`/webhooks/inbound/...` ve public media). Bu yüzden OpenAPI'de iki metot aynı kimliği taşıyordu. b4303eb9'da kapandı: her metot ayrı route. Test eski kodda düştü. no-DB uyarı sayısı 20160'tan 20158'e indi.
- **Bekletilmemiş coroutine (7):** 5'i `test_task017_2_idempotency` içinde AsyncMock ile taklit edilen `db.add`. 2'si test sonunda kapanan bağlantıda asyncpg `Connection._cancel`. Üretim kodu değil.
- **SAWarning "Role not in session" (DB):** eski test fixture'ları rolü oturuma eklemeden izne bağlıyor. Test kodu.

**Bu gate'in kapsamadığı.** Persona tarayıcı hücreleri (M52) ve CONNECT e2e bu gate'in parçası değil. İkisi de açık gate görevi olarak TASKS.md'nin "Current Open Work" listesinde duruyor.

## 5. Geçersiz ya da abartılı bulunan iddialar

- **INT-084 (önceki INT bulgularından):** geçersiz. PesaPal adaptörü zaten vardı; yalnız pazar yeri kataloğu "yakında" gösteriyordu. Katalog artık registry'den türetiliyor. Canlı PesaPal kabulü sahip işi.
- **A01'in ilk yarısı (kendi denetimimiz):** gerçek değil. Engellenmiş satırın kullanılabilir miktarı listener ve trigger ile zaten 0 tutuluyor. İkinci yarısı (karantinadaki stoğun hurdaya ayrılamaması) gerçekti ve düzeltildi.
- **A09'un worker kısmı:** gerçek değil. `app.worker.main`, scrubber'ı kuran `app.main`'i import ediyor. Traceback ve httpx satırlarının maskelenmesi gerçekti ve düzeltildi.
- Denetimin "risk" olarak yazdığı maddeler (R003, R004, R007, R010, R021, R022) testle gerçek kusur olarak gösterildi ve düzeltildi.

## 6. Puanlar

| Aşama | Puan |
|---|---:|
| İlk genel inceleme | 7,40/10 |
| İlk derin kod incelemesi | 6,35/10 |
| M60 sonrası ikinci derin denetim | 8,42/10 |
| R001–R030 kapandıktan sonra bağımsız yeniden puanlama (1b46af91/c6f8c11b kodu, aşağıdaki düzeltmelerden önce) | 9,1/10 |
| Gerçek fabrika ve servis kabulü sonrası hedef | 10/10 |

Yeniden puanlama, kodu yalnız okuyan bağımsız bir Opus ajanıyla yapıldı. Bulduğu kusurlar:
- **R001:** kısmi onaylı parçanın checkpoint'i commit edildikten sonra, çalışma karantinaya geçmeden çökme olursa devam o parçanın ötesine geçebiliyordu.
- **R007:** henüz feed geçmişi olmayan kayıt, sürüm kontrolünden önce kilitlenmiyordu.
- **R010 (P3):** alım sürüm satırını kilitsiz okuyordu; Vault retire ile ERP onayı araya girebiliyordu.

Üçü de önce eski kodda kırmızı olan bir testle gösterildi, sonra düzeltildi; yeni testler taze DB'lerde 3/3 yeşil (`rescore_fix/`). Puan bu düzeltmelerden önceki koda verildi; düzeltmelerden sonra yeniden puanlama yapılmadı.

Yeniden puanlamanın test notları:
- R003'ün kırmızı koşusu AttributeError ile düştü (lease API'si henüz yoktu). Yeşil test, lease'i önce alıp ikinci çalışmayı sonra başlatıyor; zamanlı bir yarış değil.
- Eşzamanlılık testlerinin çoğu yarışı önceden kuruyor (bir oturum kilidi tutarken ikincisi başlatılıyor); rastgele zamanlama denenmiyor.
- R009 için gerçek ölçekte EXPLAIN ya da süre ölçümü yok.
- R012'nin geri okuması yalnız mağazada hangi SKU'ların listelendiğini karşılaştırıyor; stok, fiyat ve görsel karşılaştırılmıyor.

## 7. Üretime hazırlık

- **Yazılım:** Doğrulanabilir bütün yazılım işleri kapandı. Testler ve tek SHA üzerindeki gate yeşil.
- **Canlı:** Hazır denemez. Hiçbir connector gerçek sağlayıcı hesabıyla kabul edilmedi (registry'de `live_verified=false`). Edge collector gerçek fabrika PC'sinde uzun kesinti testinden geçmedi. eTIMS KRA ile devreye alınmadı.
- **Performans:** Hedef yük (Kenya sunucusu; ~300 saha, 50 fabrika, 10 Türkiye eşzamanlı kullanıcı) gerçek sunucuda ölçülmedi. Dizüstü ölçümleri yalnız alt sınır.

## 8. Açık riskler

1. R012: Jumia kartı geri okunamıyor; Shopify/WooCommerce okuması canlı mağazada denenmedi.
2. R020: eTIMS credit note yolu, gerçek duplicate kodları ve entegratör kimlik doğrulaması KRA devreye almasını bekliyor.
3. R024: PDF iframe'i sandbox'sız (Chromium sınırı); imzalı indirme URL'sinden açılıyor. STEP ve DXF yalnız indirme.
4. R025: Edge PC'de 24/72 saat kesinti, elektrik kesintisi ve dolu disk denenmedi.
5. `datetime.utcnow()` uyarıları: davranış doğru, ama Python'un ileri sürümlerinden önce temizlenmeli.
6. M52 persona gate'i, M53–M55 CONNECT gate'leri ve M57.S04 hâlâ açık.
7. Havuz koruması açık transaction'la dönen bağlantıyı atıyor. Ama iptal edilen görevin kendi yazdığı (ör. o anki heartbeat güncellemesi) kaybolur; bu, iptalin zaten istediği sonuç. Gerçek sunucuda yük altında ölçülmedi.

## 9. Sahip işleri

Hepsi `docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md` içinde:
- kararlar: banka API'si, KRA eTIMS yolu, muhasebe yazılımı, bayi yazılımı, harita;
- canlı hesaplar ve kimlik bilgileri;
- gerçek FormuLab, PackLab ve Brand Vault sunucuları;
- fabrika donanımı;
- telefonla yapılacak gerçek cihaz kapıları.

Sahibin bekletme kararıyla duran 7 madde M60.S03'te. Matriste DEFERRED_BY_OWNER olarak 9 satır var: bu 7 madde, G-04 ve INT-092.
