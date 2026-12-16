# POVU Entegratör denetimleri — iddia doğrulama kaydı (2026-12-16)

Kaynaklar:
- **G** — ilk dış inceleme (ekran görüntüleri; "POVU INTEGRATOR" önerisi, genel puan 7,4/10).
- **INT** — "Derinlemesine entegratör denetimi" (165 madde, d68d264c, puan 6,35/10).

Yöntem: her iddia HEAD kodunda (d68d264c ile uygulama kodu aynı; arada yalnızca AI günlük limit satırı değişti) salt okuma ile kontrol edildi. Fonksiyonun tamamı, çağıranları, modeller ve `backend/tests` altındaki mevcut testler okundu. Test, servis ya da canlı hesap çalıştırılmadı. Kritik P0 maddeler (INT-001, INT-015, INT-016, INT-157) ikinci kez elle okundu.

Hüküm kodları:
- **DOĞRU** — iddia kodda aynen var.
- **KISMEN** — bir kısmı doğru, bir kısmı yanlış veya abartılı (not sütununda belirtildi).
- **YANLIŞ** — kod iddia edildiği gibi davranmıyor.
- **SAHİP** — kodla doğrulanamaz; gerçek sunucu, hesap, donanım veya sahip kararı gerekiyor.

Tür kodları:
- **HATA** — kod kusuru.
- **EKSİK** — özellik yok.
- **TEST** — test eksik.
- **CANLI** — canlı kabul testi veya devreye alma gerekiyor.
- **KARAR** — sahip kararı gerekiyor.

Faz sütunu (F1–F5) ve "Yapma" değeri, alttaki eylem planına göre.

## Özet

| Kaynak | Toplam | DOĞRU | KISMEN | YANLIŞ | SAHİP |
|---|---|---|---|---|---|
| INT (dış denetim 2) | 163 | 109 | 46 | 1 | 7 |
| G (dış denetim 1) | 17 | 17 | 0 | 0 | 0 |

**Denetçinin yanlış veya abartılı maddeleri:**
- **YANLIŞ**
  - INT-084: PesaPal adaptörü var (`card_payment_service.py`); yalnızca Marketplace kataloğu "coming soon" gösteriyor.

(Sahip kararı 2026-12-16: INT-154 ve INT-092 (HubSpot/Salesforce/Zoho) kayıttan çıkarıldı; INT toplamı 163.)
- **KISMEN**
  - INT-016: Hareket komutlarında lot dikkate alınıyor; yalnızca sayımda yok sayılıyor.
  - INT-017: Bilinçli kapsam kararı; kod hatası değil.
  - INT-025: Varsayılan ayarlarla oluşamıyor.
  - INT-032: Token ile yetkilendirme tasarım gereği.
  - INT-033: Oluşturma ve çalıştırma yetkileri zaten ayrı; "CRM yöneticisi" ifadesi kodla uyuşmuyor.

**Denetçinin görmediği ek bulgular:**
- **YENİ-1:** Komut idempotency unique kısıtı yalnızca `idempotency_key` üzerinde, şirket bazında değil. İki şirket aynı anahtarı kullanırsa 500 dönüyor.
  - Kanıt: `models/ecosystem_sync.py:30`
- **YENİ-2:** Webhook `production_execution_allowed=False` bayrağı hiçbir yerde uygulanmıyor. `can_execute_in_environment` yalnızca BANK_API için çağrılıyor (`bank_api.py:61`), yani bayrak bayat.
- **YENİ-3:** Warehouse export (Snowflake/BigQuery/S3) yalnızca 5 veri setini kapsıyor (`warehouse_export_service.py:36`).
- **YENİ-4:** Marketplace `config_json`'unu başka hiçbir kod okumuyor; kaydedilen ayar ölü veri.

## G — ilk inceleme

| ID | İddia | Hüküm | Kanıt | Tür | Faz |
|---|---|---|---|---|---|
| G-01 | Merkezi konsolda manuel sync yalnızca EMAIL_SYNC / ECOMMERCE_SYNC için var | DOĞRU | integration_console_service.py:41,210 | EKSİK | F3 |
| G-02 | Marketplace "Test" gerçek bağlantı testi değil | DOĞRU | integrations.py:1187-1214 | HATA | F3 |
| G-03 | Marketplace ile registry tutarsız (WooCommerce Marketplace'te Beta, connector'ı yok) | DOĞRU | integrations.py:898; integration_capabilities.py:159 | HATA | F3 |
| G-04 | Dinamik plugin yükleme yok | DOĞRU | integration_service.py:243-310 | KARAR | Yapma |
| G-05 | Katalog: 25 connector'ın 2'si Active, 9'u Beta, 14'ü Coming Soon | DOĞRU | integrations.py:887-919 | bilgi | F3 |
| G-06 | FormuLab uçtan uca bağlı değil (M57.S03.T005 [P]) | DOĞRU | TASKS.md:4633 | CANLI+EKSİK | F4/F5 |
| G-07 | PackLab uçtan uca bağlı değil (M57.S03.T006 [P]) | DOĞRU | TASKS.md:4636 | CANLI+EKSİK | F4/F5 |
| G-08 | Güvenli dosya deposu ve görüntüleyici yarım (M57.S03.T007 [P]) | DOĞRU | TASKS.md:4639 | EKSİK | F4 |
| G-09 | Merkezi Brand Vault connector'ı yok | DOĞRU | grep backend/app | EKSİK | F4 |
| G-10 | KRA eTIMS canlı bağlantısı yok | DOĞRU | etims_connector.py:8-12 | CANLI | F5 |
| G-11 | Banka API'leri simülasyon seviyesinde | DOĞRU | integration_capabilities.py:173 | CANLI | F5 |
| G-12 | MARKETING_SYNC stub | DOĞRU | integration_capabilities.py:198-204 | EKSİK | F4 |
| G-13 | Doğrudan OPC-UA connector'ı yok (yalnızca edge gateway ile MQTT) | DOĞRU | integration_capabilities.py:138 | KARAR | F5 |
| G-14 | Gerçek fabrika makinesiyle kabul testi yapılmadı | DOĞRU | — | CANLI | F5 |
| G-15 | Gerçek servis hesaplarıyla canlı test yapılmadı | DOĞRU | TASKS.md:3085-3089 | CANLI | F5 |
| G-16 | Capability registry yeni adaptörleri içermiyor (ads, social, calendar, ecosystem, data sync, SSO) | DOĞRU | integration_capabilities.py | HATA | F3 |
| G-17 | Webhook üretim izni kapalı görünüyor | DOĞRU (bayat, uygulanmıyor) | integration_capabilities.py:58-66 | HATA | F3 |

## INT-001..040 — kod kusurları, güvenlik

| ID | İddia (kısa) | Hüküm | Kanıt | Not | Boy | Faz |
|---|---|---|---|---|---|---|
| 001 | Log maskeleme sığ, response maskelenmiyor | DOĞRU | integration_service.py:41-52 | İç içe anahtarlar açık kalıyor. response_payload ve error_message ham kaydediliyor. | S | F1 |
| 002 | Marketplace config secret'ı `***` yapıyor, gerçek değer kayboluyor | DOĞRU | integration_service.py:164-173 | Şifreli Provider Keys deposuyla bağlantısı yok (bkz. YENİ-4). | M | F3 |
| 003 | test_connector gerçek test yapmıyor | DOĞRU | integrations.py:1187-1214 | Yalnızca kurulum kaydına bakıp OK dönüyor. | M | F3 |
| 004 | Validasyon hatalı satır, snapshot'ta kaydı pasifleştiriyor | DOĞRU | data_sync_service.py:279-284,336 | `seen.add` yalnızca başarılı satırda çalışıyor. | S | F1 |
| 005 | Replay yönü kontrol etmiyor | DOĞRU | data_sync.py:206-220 | OUT aktarımı run_in ile tekrar çalışıyor. | S | F2 |
| 006 | Replay girdisi 5000 satırda kesiliyor | DOĞRU | data_sync_service.py:46,262,425 | Kesildiğine dair işaret yok. | S | F2 |
| 007 | Outbound retry'da idempotency anahtarı yok | DOĞRU | data_sync_service.py:431-441 | Aynı veri 3 kez gönderilebiliyor, batch id yok. | M | F1 |
| 008 | Export cursor yalnızca updated_at | DOĞRU | m50_sync.py:317-403; data_sync_service.py:446 | 1000 sınırında aynı zaman damgalı kayıtlar atlanıyor. | M | F1 |
| 009 | Aynı kaynak hash'i ERP'deki değişikliği düzeltmiyor | DOĞRU | data_sync_service.py:289-293 | source_wins kuralında bile düzelmiyor. | M | F2 |
| 010 | Rollback, sonradan düzenlenmiş yeni kaydı siliyor | DOĞRU | data_sync_service.py:383-391 | Güncellemelerde kontrol var, oluşturulan kayıtlarda yok. | M | F2 |
| 011 | Replay güncel mapping'i kullanıyor | DOĞRU | data_sync.py:215 | Aktarım yalnızca sürüm numarasını saklıyor. | M | F2 |
| 012 | Hatalı satırlara rağmen durum DONE | DOĞRU | data_sync_service.py:350-351 | PARTIAL durumu yok. | S | F1 |
| 013 | current_version numaralanmamış olayları görmüyor | DOĞRU | ecosystem_commands.py:78-80; ecosystem_feed.py:76 | Numaralama yalnızca feed okunurken yapılıyor, handle() çağırmıyor. | S | F1 |
| 014 | Idempotency check-then-insert yarışı | DOĞRU | ecosystem_commands.py:217-256 | İkinci istek IntegrityError ile 500 alıyor (bkz. YENİ-1). | M | F1 |
| 015 | Stok komutunda birim yok sayılıyor | DOĞRU | ecosystem_commands.py:106 | Product.uom ile karşılaştırma ya da dönüşüm yok. | S | F1 |
| 016 | Lokasyon ve lot eksik | KISMEN | ecosystem_commands.py:108-118 | location_code her yerde yok sayılıyor; lot hareketlerde var, sayımda yok. | M | F1 |
| 017 | Hammadde stoğu komutla yönetilemiyor | KISMEN | ecosystem_commands.py:100-105 | Bilinçli sınır: mal kabul ve üretime yönlendiriliyor. | M-L | F4 (karar) |
| 018 | BOM onayı gerçek BOM oluşturmuyor, sonuç yine "applied" | DOĞRU | ecosystem_proposals.py:122-130 | record_id dönmüyor. | S/M | F1 |
| 019 | Fiyat onayında sürüm tekrar kontrol edilmiyor | DOĞRU | ecosystem_proposals.py:89-101 | expected_version saklanmıyor bile. | M | F1 |
| 020 | Fiyatta miktar normalizasyonu yok | DOĞRU | ecosystem_proposals.py:97-98 | per.value yok sayılıyor: "100 kg için 250" kg başına 250 olarak kaydediliyor. | S | F1 |
| 021 | Geçici hata sonucu kalıcı saklanıyor | DOĞRU | ecosystem_commands.py:244-255 | Aynı anahtarla yeniden gönderimde eski hata dönüyor. | S | F1 |
| 022 | Öneri onayında satır kilidi yok | DOĞRU | ecosystem_proposals.py:109-113 | Çift onay, işlemi iki kez uyguluyor. | S | F1 |
| 023 | Feed sağlığı okumayı ölçüyor, uygulamayı değil | DOĞRU | ecosystem_sync.py:66-69 | Ack endpoint'i yok. | M | F2 |
| 024 | Her okumada numaralama ve retention çalışıyor | DOĞRU | ecosystem_feed.py:76-104 | Yük etkisi ölçülmedi. | S-M | F2 |
| 025 | Retention snapshot kayıtlarını korumuyor | KISMEN | ecosystem_feed.py:93-97,129 | Varsayılanlarla oluşmuyor (TTL 60 dk, retention 30 gün). | S | F2 |
| 026 | Worker çökerse zamanlanmış aralık atlanıyor | DOĞRU | data_sync_service.py:488-509 | next_run_at iş başlamadan ilerletiliyor. | M | F2 |
| 027 | Planlı outbound aktarım MANUAL kaydediliyor | DOĞRU | data_sync_service.py:425,505 | | S | F2 |
| 028 | Retry'da backoff ve Retry-After yok | DOĞRU | data_sync_service.py:401-441 | | S | F1 |
| 029 | Başarısız outbound'da `sent` sayacı yanlış | DOĞRU | data_sync_service.py:426,442 | | S | F1 |
| 030 | Conflict çözümünde OCC yok | DOĞRU | m50_sync.py:713-727 | | S-M | F2 |
| 031 | Zamanlanmış sync'te kullanıcı yetkisi tekrar kontrol edilmiyor | DOĞRU | data_sync_service.py:488-511 | Aktör "scheduler"; created_by'ın yetkisine bakılmıyor. | M | F1 |
| 032 | Webhook sync yalnızca token ile çalışıyor | KISMEN | data_sync.py:232-251 | Tasarım gereği. Token döndürme/kapatma endpoint'i ve iptal testi yok. | S | F1 |
| 033 | Oluşturma ve çalıştırma yetkisi ayrı değil | KISMEN | data_sync.py:39-61,109 | Zaten ayrı (crm.edit_all / hedef yetkisi). Oluştururken hedef yetkisine bakılmıyor. | S | F1 |
| 034 | Öneri listesi products.view ile tüm payload'ı döndürüyor | DOĞRU | ecosystem_proposals.py:47-60 | | S | F1 |
| 035 | API key'lerde yalnızca read/write/admin kapsamı var | DOĞRU | models/api_portal.py:29 | | M | F3 |
| 036 | Config maskeleme iç içe alanlara uygulanmıyor | DOĞRU | integration_service.py:164-172 | | S | F1 |
| 037 | Config API cevabında döndürülüyor | DOĞRU | integrations.py:986 | Okuma yolunda maskeleme yok. | S | F1 |
| 038 | Log retention ve kişisel veri politikası yok | DOĞRU | integration_service.py:41-52 | Purge işi yok. | M | F1 |
| 039 | Connector kilidi şirketler arasında global | DOĞRU | integration_console_service.py:202 | | S | F1 |
| 040 | Teknik dosya yüklemesinde atomik claim yok | DOĞRU | ecosystem_artifacts.py:97-110 | İçerik adresleme hasarı sınırlıyor. | S | F1 |

## INT-041..060 — ortak platform özellikleri

| ID | Eksik özellik | Hüküm | Kanıt / not | Boy | Faz |
|---|---|---|---|---|---|
| 041 | Tek connector registry | KISMEN | İki ayrı liste var (ConnectorRegistry ve CAPABILITIES); ads, social, calendar, ecosystem ve data sync ikisinde de yok. | M | F3 |
| 042 | Ortak sağlık konsolu | KISMEN | Konsol 7 sağlayıcıyı kapsıyor; ads, social, bank, eTIMS ve data sync dışarıda. | M | F3 |
| 043 | Merkezi credential doğrulama | DOĞRU | Test stub; provider-credentials yalnızca "set / not set" dönüyor. | M | F3 |
| 044 | Dinamik plugin yükleme | DOĞRU | Yok. Önerimiz: yapılmasın (çalışma zamanında dışarıdan kod yüklemek güvenlik riski). | L | Yapma |
| 045 | Connector sürüm uyumluluğu | KISMEN | Sürüm alanları var; ERP sürümüyle uyumluluk kontrolü yok. | S | F3 |
| 046 | Config sürümleme ve rollback | KISMEN | Data sync mapping'leri sürümlü; plugin config'i üzerine yazılıyor. | M | F3 |
| 047 | OpenAPI'den connector üretimi | DOĞRU | Yok. | L | Yapma (şimdilik) |
| 048 | Görsel akış tasarımcısı | DOĞRU | Yok. | L | Yapma (şimdilik) |
| 049 | Koşullu akışlar | KISMEN | Yalnızca CRM otomasyonunda var. | L | Yapma (şimdilik) |
| 050 | Entegrasyon zincirleme | KISMEN | Olay → webhook var; bildirimsel zincir yok. | M | Yapma (şimdilik) |
| 051 | Bağımlılık haritası | KISMEN | dependency_codes yalnızca kurulumda kontrol ediliyor. | M | F3 |
| 052 | Ortak retry ve circuit breaker | KISMEN | Retry modül modül ayrı; circuit breaker hiç yok. | M | F3 |
| 053 | Entegrasyon başına kullanım ölçümü | KISMEN | Yalnızca developer API key kullanımı ölçülüyor. | M | F3 |
| 054 | Merkezi API maliyet takibi | KISMEN | Maliyet alanları AI, ads ve görsel modüllerinde dağınık. | M | F3 |
| 055 | SLA ve kesinti alarmı | DOĞRU | Yok. | M | F3 |
| 056 | Hedefle hacim mutabakatı | KISMEN | Data sync ve banka reconcile'ı var; ortak servis yok. | M | F3 |
| 057 | Akış paketlerinin export/import'u | DOĞRU | Yok. | M | F4 |
| 058 | Alan bazında veri kökeni (lineage) | KISMEN | Aktarım başına diff ve import lineage var. | L | Yapma (şimdilik) |
| 059 | Genel XML/SOAP connector | DOĞRU | Yok. | L | İhtiyaç olursa |
| 060 | SFTP/FTP connector | DOĞRU | Yok. | M | F4 |

## INT-061..075 — No-Code Data Sync hedef kapsamı

13 hedef iddiası doğru (`m50_sync_registry.py:19-92` + `data_sync_service.py:31,37`). Modlar:
- **Yazma:** müşteri, CRM kişisi, tedarikçi, ürün, hammadde, deal, ticket, custom object.
- **Onaylı aktarım:** satış siparişi, satın alma siparişi.
- **Salt okuma:** fatura, stok.
- **Associations:** denetçi yalnızca içeri aktarım demiş; aslında bağlantı yazıyor.

| ID | Veri grubu | Hüküm | Başka yol |
|---|---|---|---|
| 061 | Tedarikçi fiyat listesi | DOĞRU | Ekosistem feed (supplier_price) + REST |
| 062 | Ambalaj spesifikasyonu | DOĞRU | Feed (packaging_item) + REST |
| 063 | Üretim reçetesi | DOĞRU | Yalnızca REST |
| 064 | BOM ve satırları | DOĞRU | Feed (bom, bom_line) + REST |
| 065 | Üretim emri | DOĞRU | REST + GraphQL okuma |
| 066 | Makine | DOĞRU | Yalnızca REST |
| 067 | Bakım emri | DOĞRU | Yalnızca REST |
| 068 | QC spesifikasyonu ve sonucu | DOĞRU | Yalnızca REST |
| 069 | Depo ve lokasyon | KISMEN | Depo feed'de var, lokasyon yok |
| 070 | Lot ve seri no | KISMEN | Lot feed'de var, seri no yok |
| 071 | Personel | DOĞRU | Yalnızca REST |
| 072 | Sevkiyat | DOĞRU | Yalnızca REST |
| 073 | Bayi ve distribütör | DOĞRU | Yalnızca REST |
| 074 | Marka ve ürün görselleri | DOĞRU | Yalnızca REST (brand_assets) |
| 075 | Utility (enerji, su) | DOĞRU | Yalnızca REST |

Faz F4 — sahip kapsam kararı. Kritik nesneler (üretim emri, stok, finans) doğrudan yazılmasın; okuma ya da onaylı aktarım olsun. Bu konuda denetçiyle aynı görüşteyiz.

## INT-076..100 — harici connector'lar

| ID | Connector | Hüküm | Kodda ne var | Sahip mi |
|---|---|---|---|---|
| 076 | M-Pesa | DOĞRU | Gerçek Daraja STK adaptörü; canlı Safaricom kabul testi yok | E |
| 077 | KRA eTIMS | DOĞRU | Simülasyon; HTTP bağlantısı iskelet, resmi API teyit edilmedi | E |
| 078 | Banka API'leri | DOĞRU | SIMULATED_ONLY; canlı yol ekstre dosyası import'u | E |
| 079 | Shopify canlı | DOĞRU | Gerçek Admin API adaptörü; yalnızca taklit API'ye karşı test edildi | E |
| 080 | Shopify iptal mutabakatı | DOĞRU | shopify_service.py:324 — SYNCED veya iptal edilmiş siparişler atlanıyor; webhook ve reconcile işi yok. **Saf kod açığı.** | H (F2) |
| 081 | WooCommerce | DOĞRU | Yok; katalogda "beta" (yanlış) | H (ihtiyaç) |
| 082 | Jumia | DOĞRU | Yok | H (ihtiyaç) |
| 083 | Stripe | DOĞRU | Yok; kart ödemesi PesaPal ile | H (ihtiyaç) |
| 084 | PesaPal | **YANLIŞ** | Gerçek API 3.0 adaptörü var (card_payment_service.py); yalnızca katalog bayat | E (canlı) |
| 085 | WhatsApp | DOĞRU | Gerçek Meta Cloud gönderimi; varsayılan demo modu, canlı test yok | E |
| 086 | Gmail | DOĞRU | OAuth kodu var, canlı test yok | E |
| 087 | Outlook | DOĞRU | Kod var, canlı test yok | E |
| 088 | Google Calendar | DOĞRU | Kod var; canlı kapı açık | E |
| 089 | Outlook Calendar | DOĞRU | Kod var; canlı kapı açık | E |
| 090 | SMS | DOĞRU | Twilio ve Africa's Talking adaptörleri, simülatöre karşı test edildi | E |
| 091 | E-imza | DOĞRU | DocuSign ve Adobe Sign adaptörleri, canlı hesap testi yok | E |
| 093 | MARKETING_SYNC | DOĞRU | STUB | H (F4) |
| 094 | OPC-UA | DOĞRU | İstemci yok; edge gateway ile MQTT | Karar (F5) |
| 095 | MQTT | DOĞRU | Gerçek paho köprüsü, yalnızca yerel Mosquitto'ya karşı test edildi | E |
| 096 | GS1 yazıcı | DOĞRU | ZPL/TSPL TCP 9100, yalnızca TCP dinleyiciye karşı test edildi | E |
| 097 | KEBS | DOĞRU | Yok; yalnızca sertifika takibi | H (ihtiyaç) |
| 098 | Snowflake | DOĞRU | Gerçek writer var, canlı test yok | E |
| 099 | BigQuery | DOĞRU | Gerçek writer var, canlı test yok | E |
| 100 | S3 | DOĞRU | SigV4 istemcisi MinIO'ya karşı test edildi, AWS ile değil | E |

## INT-101..115 — fabrika donanımı (gereksinim listesi)

Mevcut durum: genel REST/MQTT ingest var. Cihaz + mesaj id ile idempotent; PLC, OPC_UA, SCADA ve MODBUS yalnızca enum etiketi (`models/iot.py`). Utility tarafında elle kayıtlar var: su, atık su, kazan/buhar, sayaç. Hiçbir protokol sürücüsü yok.

| ID | Cihaz | Hüküm | Not |
|---|---|---|---|
| 101 | Modbus | KISMEN | Yalnızca etiket |
| 102 | PLC | KISMEN | Yalnızca kaynak tipi |
| 103 | SCADA | KISMEN | Tag ingest var, istemci yok |
| 104 | Checkweigher | DOĞRU | Yok |
| 105 | Endüstriyel tartı | KISMEN | Elle veya tarama ile tartım (M37); tartı sürücüsü yok |
| 106 | Dolum makinesi | DOĞRU | Yok |
| 107 | Görüntü kontrol | DOĞRU | Yok |
| 108 | Laboratuvar cihazı | DOĞRU | Yok |
| 109 | Enerji sayacı | KISMEN | Utility modülü + genel sayaç ingest'i |
| 110 | Güneş | DOĞRU | Yok |
| 111 | Su / RO | KISMEN | Elle kayıt |
| 112 | Buhar | KISMEN | Elle kayıt |
| 113 | RFID | DOĞRU | Yok |
| 114 | Kantar | DOĞRU | Yok |
| 115 | Edge buffer | KISMEN | Idempotent ingest var; edge ajanı yok |

Faz F5 — sahip kararı: satın alınacak makinelerin marka, model ve protokolü belli olunca. Önerimiz: makine başına sürücü yazmak yerine Modbus/OPC-UA'yı MQTT'ye çeviren tek bir edge gateway (hazır açık kaynak).

## INT-116..143 — POVU uygulamaları

| ID | Konu | Hüküm | Not | Faz |
|---|---|---|---|---|
| 116 | FormuLab gerçek sunucu | SAHİP | ERP tarafı taklit sözleşmeyle bitti; S04.T001 BLOCKED | F5 |
| 117 | FormuLab headless işler | DOĞRU | FormuLab sunucu sürümü gerekiyor | F5 |
| 118 | Sürekli mutabakat | KISMEN | Feed ve fiyat revizyonu var; mutabakat işi yok | F4 |
| 119 | Formül → reçete ve BOM | KISMEN | DRAFT reçete + onay + BOM bağı var (taklit sunucu ile) | F5 |
| 120 | SDS | DOĞRU | Yok | F4 (spec gerekli) |
| 121 | Stabilite, raf ömrü, retest | KISMEN | Raf ömrü içeri alınıyor | F4 |
| 122 | Ürün iddiaları → pazarlama ve ambalaj | KISMEN | Saklanıyor, aktarılmıyor | F4 |
| 123 | Pilot parti sonuçları | DOĞRU | Yok | F4 |
| 124 | PackLab gerçek sunucu | SAHİP | Yalnızca taklit | F5 |
| 125 | Ambalaj revizyonu → BOM | KISMEN | Revizyon bağı var; BOM satırı açık | F4 |
| 126 | Devam ettirilebilir yükleme | DOĞRU | Tek parça yükleme | F4 |
| 127 | STEP/STL/GLB görüntüleyici | DOĞRU | Yalnızca indirme | F4 |
| 128 | PackLab depo ↔ WMS kabulü | SAHİP | Gerçek istemci gerekiyor | F5 |
| 129 | Palet optimizasyonu, gerçek veri | KISMEN | Çözücü bitti (T008) | F5 |
| 130 | Fiziksel ambalaj ölçümü | KISMEN | Yazılım kapısı var | F5 |
| 131 | Brand Vault API connector'ı | DOĞRU | Yok | F4 |
| 132 | SKU / ambalaj id eşleme | KISMEN | FormuLab/PackLab crosswalk'ı var; Brand Vault için yok | F4 |
| 133 | Onaylı görselleri içeri alma | DOĞRU | Yok | F4 |
| 134 | Görsel revizyon senkronu | DOĞRU | Yok | F4 |
| 135 | ERP / CONNECT / Brand Vault kart mutabakatı | DOĞRU | Yok | F4 |
| 136 | Marka dosyası dağıtımı | DOĞRU | Yok | F4 |
| 137 | Görsel checksum ve sürüm | KISMEN | SHA-256 yalnızca artefaktlarda | F4 |
| 138 | Bayi iş modeli | DOĞRU | Sahip kararı (M55 C11) | F5 |
| 139 | Canlı sürücü haritası | KISMEN | Yazılım + yerel test var; gerçek telefon GPS'i gerekiyor | F5 |
| 140 | Gerçek telefonlarda persona testleri | SAHİP | M55 C5 | F5 |
| 141 | Üretim ağında sesli/görüntülü arama | SAHİP | M55 C3 (public IP, TURN) | F5 |
| 142 | Cihaz bazında push | SAHİP | M55 C4 | F5 |
| 143 | M53, M54, M55 kapıları kapanmadı | DOĞRU | TASKS [P]; M54 raporu "PARTIAL — not PASS" | F5 |

## INT-144..165 — test senaryoları

| ID | Test | Hüküm | Not | Faz |
|---|---|---|---|---|
| 144 | 100 eşzamanlı aynı komut | KISMEN | Yalnızca sıralı replay testi var | F1 |
| 145 | Timeout sonrası hedefte mükerrer kayıt | DOĞRU | Yok | F1 |
| 146 | 100 bin satır sync | DOĞRU | Yok | F2 |
| 147 | Aynı timestamp'li binlerce kayıt | DOĞRU | Yok | F1 |
| 148 | Hatalı snapshot satırı kaydı pasifleştirmemeli | DOĞRU | Yok | F1 |
| 149 | Worker çökmesi | KISMEN | Başka modüllerde var, sync'te yok | F2 |
| 150 | Eşzamanlı güncelleme | KISMEN | Eski sürüm → 409 testi var | F1 |
| 151 | Kesinti sonrası offline komutlar | DOĞRU | Yok | F2 |
| 152 | Yetki iptali sonrası kuyruktaki işler | KISMEN | Alımda yeniden yetkilendirme testi var | F1 |
| 153 | İki şirket aynı connector'ı eşzamanlı kullanıyor | DOĞRU | Yok | F1 |
| 155 | Nested JSON ve response maskeleme | KISMEN | Maskeleme testleri var; nested ve response yok | F1 |
| 156 | Eşzamanlı dosya yükleme | KISMEN | Tek kullanım testi var, eşzamanlı yok | F1 |
| 157 | Birim uyuşmazlığı | DOĞRU | Ajan "var" dedi; elle kontrolde yalnızca PCS ürün kullanıldığı görüldü, uyuşmazlık testi yok | F1 |
| 158 | Farklı depo/raf/lot sayımı | KISMEN | Katmanlı stok testi var | F1 |
| 159 | Eski fiyat önerisinin onayı | KISMEN | Önerme aşamasında 409 var, onay aşamasında yok | F1 |
| 160 | Snapshot açıkken retention | KISMEN | Cursor süresi doluyor testi var | F2 |
| 161 | Eski mapping ile replay | DOĞRU | Yok | F2 |
| 162 | FormuLab + ERP + PackLab gerçek servis | SAHİP | Gerçek sunucular gerekiyor | F5 |
| 163 | ERP + Brand Vault + CONNECT mutabakatı | DOĞRU | 131-135'e bağlı | F4 |
| 164 | DR sonrası tüm cursor'lar | KISMEN | Restore sonrası cursor reddi testi var | F2 |
| 165 | Connector güncelleme ve rollback | KISMEN | Sözleşme sürümleme testi var | F3 |

---

# Eylem planı — sahip onaylı, TASKS.md'de **M60**

**2026-12-16 güncellemesi:** Plan sahip kararlarıyla TASKS.md'de **M60** olarak açıldı (M59 numarası zaten kullanılıyordu). Bu dosyadaki planın yerine geçen yapı TASKS.md'deki M60'tır.
- Bağımsız işler 9 paralel worker grubunda (G1–G9) yürüyor.
- F4'ün ön koşulları sahip cevaplarıyla kalktı, F4 de başladı.
- F5 maddeleri, gerçek bilgi girilince çalışacak hale getiriliyor, sonra beklemeye alınıyor. Sahip listesi: `POVU_OWNER_CHECKLIST_20261216_TR.md`.

Aşağıdaki F1–F5 tabloları ilk önerinin kaydı olarak korunuyor.

Kural (ilk öneri): her seferinde tek görev; kapsayan testler (yeni DB testleri disposable DB'de, no-DB suite, dokunulursa frontend tsc/eslint/build) yeşil olacak; commit + push; TASKS işaretlenecek; sonra sonraki görev.

## F1 — Veri bütünlüğü ve güvenlik (P0/P1, saf kod, sahip gerekmez)

| Görev | Kapsadığı maddeler | Yeni testler |
|---|---|---|
| T001 Recursive secret maskeleme servisi: log isteği, cevabı ve hatası; marketplace config yazma ve okuma; log retention/purge | 001, 036, 037, 038 | 155 |
| T002 Stok komutu: Product.uom kontrolü (uyuşmazlıkta 422 ya da izinli dönüşüm), location_code çözümü ya da reddi, sayımda lot | 015, 016 | 157, 158 |
| T003 Command API: sürüm kontrolünden önce bekleyen olayları numarala; atomik idempotency claim; şirket bazında unique; geçici hatayı saklama | 013, 014, 021, YENİ-1 | 144, 150 |
| T004 Ekosistem önerileri: expected_version + payload hash sakla, onayda tekrar kontrol et, FOR UPDATE, miktar normalizasyonu, BOM onayında gerçek DRAFT BOM + record_id ya da dürüst durum, liste yetkisi | 018, 019, 020, 022, 034 | 159 |
| T005 Data sync inbound: validasyon hatası varsa otomatik pasifleştirme yok; PARTIAL_SUCCESS / FAILED durumları | 004, 012 | 148 |
| T006 Data sync outbound: batch id + Idempotency-Key header'ı, backoff + Retry-After, attempted / delivered sayaçları | 007, 028, 029 | 145 |
| T007 Export cursor'ı (updated_at, id) | 008 | 147 |
| T008 Yetki: zamanlanmış sync'te oluşturanın yetkisini tekrar kontrol et; webhook token'ı döndürme/kapatma; oluştururken hedef yetkisi | 031, 032, 033 | 152 |
| T009 Şirket bazında connector kilidi; teknik dosya için atomik upload claim | 039, 040 | 153, 156 |

## F2 — Sync motoru güvenilirliği (saf kod)

| Görev | Maddeler | Testler |
|---|---|---|
| T010 Replay: orijinal yön, orijinal mapping sürümü, tam girdi ya da açık kesilme işareti | 005, 006, 011 | 161 |
| T011 Hedef kontrolü: kaynak hash'i + ERP kaydı; rollback'te oluşturulan kayıt için sürüm kontrolü; conflict OCC | 009, 010, 030 | 150 |
| T012 Scheduler: kalıcı lease + kurtarma, gerçek trigger türü | 026, 027 | 149 |
| T013 Feed: ack endpoint'i, arka planda numaralama, snapshot pinleme | 023, 024, 025 | 160, 164 |
| T014 Shopify iptal ve değişiklik mutabakatı (orders/cancelled webhook'u + reconcile) | 080 | — |
| T015 Ölçek testi: 100 bin satır, offline komut kuyruğu | — | 146, 151 |

## F3 — Birleşik POVU Integrator (kod, orta-büyük)

| Görev | Maddeler |
|---|---|
| T016 Tek registry: ConnectorRegistry + CAPABILITIES birleşimi; ads, social, calendar, ecosystem, data sync ve SSO eklensin; WooCommerce/PesaPal durumları ve webhook bayrağı düzeltilsin | 041, G-03, G-05, G-16, G-17, 084 |
| T017 Marketplace config → şifreli credential deposuna referans; connector başına gerçek bağlantı/kimlik/yetki testi | 002, 003, 043, G-02, YENİ-4 |
| T018 Konsol tüm connector'ları kapsasın; anlamlı olanlarda manuel sync | 042, G-01 |
| T019 Ortak retry + circuit breaker politikası; SLA ve kesinti alarmı | 052, 055 |
| T020 Kullanım ve maliyet ölçümü; hacim mutabakatı | 053, 054, 056 |
| T021 Config sürümleme ve rollback; sürüm uyumluluğu; bağımlılık haritası | 045, 046, 051, 165 |
| T022 API key'lerde modül bazlı kapsam | 035 |

## F4 — Ekosistem tamamlama, ERP tarafı (bazıları spec veya sahip kapsam kararı ister)

| Görev | Maddeler | Ön koşul |
|---|---|---|
| T023 PackLab ambalaj BOM satırı | 125 | — |
| T024 Devam ettirilebilir teknik dosya yüklemesi + güvenli STEP/STL/GLB görüntüleyici | 126, 127, G-08 | — |
| T025 Brand Vault connector'ı (id eşleme, onaylı görseller, revizyon, checksum, kart mutabakatı) | 131-137, 163, G-09 | Brand Vault API spec'i |
| T026 FormuLab ekleri: SDS, stabilite/retest, iddiaların aktarımı, pilot parti, sürekli mutabakat | 118, 120-123 | Sözleşmeye alan ekleme kararı |
| T027 Data Sync hedeflerinin genişletilmesi (okuma ya da onaylı aktarım) | 061-075, YENİ-3 | Sahip: hangi nesneler |
| T028 MARKETING_SYNC, SFTP connector'ı, akış export/import | 093, 060, 057, G-12 | — |
| T029 Hammadde stoğu için komut → mal kabul / üretim akışı | 017 | Sahip kararı |

## F5 — Sahip / devreye alma (kodla kapanmaz; BLOCKED olarak izlenir)

- **Canlı hesaplar:** M-Pesa, eTIMS, banka, Shopify, WhatsApp, Gmail/Outlook, takvimler, SMS, e-imza, PesaPal, Snowflake/BigQuery/S3, MQTT broker, GS1 yazıcı.
  - Maddeler: 076-079, 084-091, 095, 096, 098-100, G-10, G-11, G-15.
- **Fabrika:** makine listesi + protokol kararı; edge gateway seçimi.
  - Maddeler: 101-115, 094, G-13, G-14.
- **Gerçek FormuLab / PackLab sunucuları:** 116, 117, 119, 124, 128-130, 162, G-06, G-07.
- **CONNECT:** bayi kararı, gerçek telefonlar, TURN/ağ, push, M53-M55 kapıları.
  - Maddeler: 138-143.

## Önerilmeyen ya da ertelenen maddeler

- **044 dinamik plugin yükleme:** Çalışma zamanında dışarıdan kod yüklemek güvenlik riski; connector'lar kod sürümüyle gelmeli. **Sahip kararı: beklemede.**
- **047, 048, 049, 050, 058, 059:** Büyük platform özellikleri; somut bir ihtiyaç doğana kadar ertele. **Sahip kararı: beklemede.**
- **Sahip kararıyla yapılıyor:**
  - 081-083 (WooCommerce, Jumia, Stripe) ve Shopify: M60.G5.
  - 097 KEBS: API connector'ı yok; izin takibi güçlendiriliyor (M60.G9).
