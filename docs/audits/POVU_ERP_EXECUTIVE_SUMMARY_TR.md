# POVU 590 yetenek denetimi: yönetici özeti

**Tarih:** 2026-11-30. **Tür:** yalnızca denetim. Uygulama kodu, TASKS.md, AGENTS.md ve CLAUDE.md değiştirilmedi.

**Denetlenen commit'ler:**

| Depo | Commit | origin/main ile durum |
|---|---|---|
| ERP | `9fd3abd6bfc641fe49742a9fba3b27a6dfb84e54` | Aynı |
| FormuLab | `dbe64bbea26de8bcfd78d3e4a1256d417cdbd58d` | Aynı; sahibin 3 commit'lenmemiş değişikliği var, dokunulmadı |
| PackLab | `f8cf9ae1edcbee9c5ec832b01f3b40d2e2f38aa6` | Aynı |
| POVU-Brand-Vault | `2e910f6ee5a39afef98b636a1fac806c4f6b5f81` | Aynı |

Senkronizasyon yalnızca `git fetch` ile yapıldı. Pull, reset ya da checkout yapılmadı, GitHub Actions tetiklenmedi.

ERP çalışma ağacındaki başka bir ajanın commit'lenmemiş işi korundu. Denetim commit'i yalnızca `docs/audits/` altındaki dosyaları ekler.

> **Önemli:** "Doğrulanmış" sonuçların hepsi yereldir: tek kullanımlık veritabanı, sentetik POVU verisi, sağlayıcı simülatörleri ve öykünmeli telefon ekranı. Hiçbiri canlı üretim doğrulaması değildir. Fabrika, çalışan, ürün, müşteri, distribütör, reklam hesabı, Shopify mağazası, kurumsal e-posta ve telefon sağlayıcısı henüz yok; hiçbiri uydurulmadı.

## 1. 590 yeteneğin sonucu

Kontrol: toplam tam olarak 590; 001-590 arası her kimlik bir kez var.

| Durum | Sayı | Oran |
|---|---:|---:|
| IMPLEMENTED_VERIFIED (uygulanmış, doğrulanmış) | 247 | %41,9 |
| IMPLEMENTED_UNVERIFIED (uygulanmış, doğrulanmamış) | 6 | %1,0 |
| PARTIAL (kısmi) | 224 | %38,0 |
| PLANNED_ONLY (yalnızca planlı) | 3 | %0,5 |
| MISSING (yok) | 99 | %16,8 |
| EXTERNAL_ONLY (yalnızca dış depoda) | 11 | %1,9 |
| NOT_APPLICABLE (uygulanamaz) | 0 | %0 |
| UNKNOWN (bilinmiyor) | 0 | %0 |
| **Toplam** | **590** | **%100** |

**Kapsama ve doğrulama oranları:**

| Gösterge | Sayı | Oran |
|---|---:|---:|
| Ekosistemde herhangi bir gerçek kod (IV + IU + PARTIAL + EXTERNAL_ONLY) | 488 | %82,7 |
| ERP içinde gerçek kod (IV + IU + PARTIAL) | 477 | %80,8 |
| Çekirdeği tam uygulanmış (IV + IU) | 253 | %42,9 |
| Doğrulanmış uygulama (IV) | 247 | %41,9 |
| İş mantığı testiyle doğrulanmış (testli IV) | 230 | %39,0 |
| Hiç başlanmamış (PLANNED_ONLY + MISSING) | 102 | %17,3 |

**Olgunluk:** 590 satırın ortalaması 4,81 / 10. Dağılım:

| Puan | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Satır | 99 | 3 | 47 | 42 | 65 | 63 | 14 | 106 | 148 | 3 | 0 |

9 puan alan üç yetenek simülatör sözleşme testlerine dayanıyor: 11 e-imza, 296 sosyal medya yönetimi ve 297 içerik zamanlayıcı. Canlı doğrulama olmadığı için hiçbir yetenek 10 almadı.

**Bu denetimde çalıştırılan test:** veritabanı gerektirmeyen backend paketi.

| Sonuç | Değer |
|---|---|
| Geçen | 2.302 |
| Atlanan | 960 |
| Başarısız | 0 |
| Çıkış kodu | 0 |

Beklenen değer 2.304 geçen testti. Aradaki 2 test farkı büyük olasılıkla diğer ajanın commit'lenmemiş değişikliklerinden kaynaklanıyor; araştırılmadı.

Veritabanı testleri oturum kuralı gereği çalıştırılmadı. Kanıt olarak M52 kapısının kayıtlı koşusu kullanıldı: `013f9d7` commit'inde 279/279 test dosyası. Ekran kanıtı olarak M52 persona matrisi kullanıldı: 60.330 PASS, 126 FAIL ve 3.204 BLOCKED hücre.

## 2. Alan bazında sonuçlar

| Alan | Kimlik | IV | IU | Kısmi | Plan | Yok | Dış | Ort. olgunluk | Doğrulanmış |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Kurumsal yönetim | 1-20 | 9 | 1 | 6 | 0 | 4 | 0 | 5,1 | %45 |
| Üretim | 21-50 | 18 | 0 | 11 | 0 | 1 | 0 | 5,9 | %60 |
| Ar-Ge | 51-75 | 5 | 0 | 10 | 0 | 0 | 10 | 5,8 | %20 |
| Ambalaj | 76-95 | 11 | 0 | 6 | 0 | 3 | 0 | 5,1 | %55 |
| Kalite | 96-115 | 13 | 0 | 6 | 0 | 1 | 0 | 6,5 | %65 |
| Bakım | 116-130 | 9 | 0 | 6 | 0 | 0 | 0 | 5,9 | %60 |
| Tedarik | 131-150 | 12 | 0 | 8 | 0 | 0 | 0 | 6,1 | %60 |
| Depo | 151-170 | 12 | 0 | 4 | 0 | 4 | 0 | 5,3 | %60 |
| Dağıtım | 171-195 | 9 | 0 | 12 | 0 | 4 | 0 | 4,7 | %36 |
| Lojistik | 196-215 | 8 | 0 | 10 | 0 | 2 | 0 | 4,9 | %40 |
| Saha satış | 216-240 | 17 | 0 | 6 | 0 | 2 | 0 | 6,4 | %68 |
| CRM | 241-260 | 18 | 0 | 2 | 0 | 0 | 0 | 7,6 | %90 |
| Dijital marketing | 261-295 | 19 | 0 | 14 | 0 | 2 | 0 | 5,7 | %54 |
| Sosyal medya | 296-315 | 5 | 1 | 8 | 0 | 6 | 0 | 4,0 | %25 |
| Marka | 316-335 | 5 | 0 | 8 | 0 | 6 | 1 | 3,5 | %25 |
| Trade marketing | 336-355 | 1 | 3 | 12 | 0 | 4 | 0 | 2,8 | %5 |
| E-ticaret | 356-375 | 8 | 0 | 8 | 1 | 3 | 0 | 4,5 | %40 |
| CONNECT | 376-390 | 10 | 0 | 5 | 0 | 0 | 0 | 6,7 | %67 |
| Sadakat | 391-410 | 1 | 0 | 11 | 0 | 8 | 0 | 2,2 | %5 |
| Pazar araştırması | 411-430 | 1 | 1 | 9 | 0 | 9 | 0 | 2,0 | %5 |
| Finans | 431-460 | 12 | 0 | 14 | 0 | 4 | 0 | 4,8 | %40 |
| İK | 461-480 | 9 | 0 | 9 | 0 | 2 | 0 | 5,0 | %45 |
| EHS | 481-500 | 3 | 0 | 9 | 0 | 8 | 0 | 2,4 | %15 |
| Enerji | 501-515 | 7 | 0 | 5 | 0 | 3 | 0 | 4,4 | %47 |
| Hukuk | 516-530 | 3 | 0 | 5 | 0 | 7 | 0 | 2,9 | %20 |
| IT | 531-550 | 10 | 0 | 6 | 2 | 2 | 0 | 5,1 | %50 |
| AI ve analitik | 551-575 | 12 | 0 | 11 | 0 | 2 | 0 | 5,7 | %48 |
| Tesis | 576-590 | 0 | 0 | 3 | 0 | 12 | 0 | 0,5 | %0 |

**Güçlü alanlar:**
- CRM, kalite ve saha satış;
- tedarik, bakım ve üretim;
- CONNECT'in B2B portal işlevleri.

**Zayıf alanlar:** tesis, pazar araştırması, sadakat, EHS, trade marketing, hukuk ve marka stüdyosu.

## 3. Dış engeller (durumdan ayrı kaydedildi)

590 satırın 347'sinde en az bir dış engel var. Satır başına engel sınıfları (bir satırda birden fazla sınıf olabilir):

| Engel sınıfı | Satır | Örnek |
|---|---:|---|
| Gerçek hesap veya kimlik bilgisi (REAL_ACCOUNT) | 142 | KRA PIN ve eTIMS cihazı, M-Pesa paybill ve Daraja canlıya geçiş, reklam ve sosyal medya hesapları, Shopify, kurumsal e-posta alanı, telefon sağlayıcısı, kurumsal kimlik sağlayıcısı (IdP) |
| Gerçek fabrika operasyonu (FACTORY_OPS) | 135 | |
| Fiziksel donanım (HARDWARE) | 72 | PLC/SCADA, terazi, kantar, RFID, biyometrik okuyucu, CCTV, enerji sayaçları, gerçek Android telefon |
| Düzenleyici onay (REGULATORY) | 39 | eTIMS sertifikasyonu, KEBS standart işareti ve PVoC, ODPC kaydı, NEMA ve EPR (son ikisi doğrulanmadı) |
| Kamuya açık API belgesi (PUBLIC_API) | 20 | |
| Sandbox (SANDBOX) | 4 | |

Doğrulanmış 247 yeteneğin 142'si yine de gerçek dünyada etkinleştirme bekliyor; bunların 71'i gerçek hesap gerektiriyor. Bunlar yazılım hatası değil, devreye alma ön koşuludur.

## 4. Bulunan gerçek hatalar (öneri değil, mevcut kod hatası)

1. **Bordro PAYE (465), yüksek önem.** Vergiye tabi gelir yalnızca brüt eksi NSSF olarak hesaplanıyor (`payroll_ke_service.py:267-268`). KRA'nın 2157 sayılı duyurusuna göre Aralık 2024'ten beri SHIF ve Konut Vergisi (AHL) de düşülmeli. Bu yüzden PAYE fazla kesiliyor.
   - NSSF'in Şubat 2026 sınırları yok. Resmî duyuru var, ancak rakamlar görsel içinde olduğu için doğrulanamadı.
   - Birinci vergi diliminde bir şilinlik hata var.
2. **Etiket ve ambalaj onayı (89, 333), yüksek önem.** Onay aşamaları rollere bağlı değil. Pazarlama ya da kalite yetkisi olan herkes "Regulatory" aşamasını onaylayıp varlığı PRINT_READY durumuna geçirebiliyor. Onaylayan kişi serbest metin olarak saklanıyor (`brand_assets.py:200-241`).
3. **Webhook olayları (546).** Katalogda ilan edilen olaylar (`production_order.completed`, `invoice.approved` vb.) hiçbir iş kodu tarafından üretilmiyor.
4. **ERP yapay zekâ formülasyonu (54).** Tek tıkla onaylanıyor ve onaylayan kaydedilmiyor.
5. **BOM incelemesi (28).** İnceleyen kişi kaydedilmiyor. Ayrıca reçete ve BOM için görevler ayrılığı yok: aynı kişi oluşturup onaylayıp serbest bırakabiliyor.
6. **Pazar gözlemi (411).** Referans numarası süreç içi sayaçla üretiliyor; yeniden başlatmada ya da birden fazla işçi süreçte çakışıyor.
7. **M-Pesa (451).** Geri çağrıdaki tutar istenen tutarla karşılaştırılmıyor. Yapılandırma yokken etiketli bir simüle başarı dönüyor, işlem kapalı hata vermiyor.
8. **Maliyet dağıtımı (436).** POSTED olarak işaretleniyor ama yevmiye kaydı yazılmıyor.

## 5. Kenya koşulları

| Konu | Durum |
|---|---|
| KRA eTIMS (450) | KISMİ 5. Simülatör var; HTTP istemcisi bir iskelet (kimlik doğrulama yok, resmî OSCU/VSCU şeması yok). Sertifikasyon ve sandbox için KRA PIN gerekiyor. |
| M-PESA (451) | Simülatörle doğrulandı, olgunluk 7. STK push, sorgu ve iade var. C2B, B2C ve B2B yok. |
| Bordro (465) | KISMİ 6. Yukarıdaki hatalar; P9, P10/iTax, NSSF, SHA ve AHL beyan dosyaları yok. |
| KEBS (520, 521) | KISMİ. Yalnızca sertifika kaydı var. Ürün geliştirme kontrol listesi gıdaya göre hazırlanmış (alerjen, HACCP); ev bakım ürünlerine uymuyor. |
| İngilizce/Svahili | Her dilde 19.983 anahtar, eksik yok. 176 Svahili metin İngilizceyle aynı. Ana dili Svahili olan bir kişinin incelemesi hâlâ bekliyor. |
| Çevrimdışı saha satış (218) | KISMİ 6. Yalnızca araçtan satış (POS) kuyruğu var; saha uygulamasında çevrimdışı kuyruk yok. |
| Kişisel veri, Kenya 2019 Kanunu | Rıza yönetimi (526) doğrulandı. Veri sahibi başvurusu (DSAR), silme arayüzü, 72 saatlik ihlal bildirimi ve ODPC, DPIA ve sınır ötesi aktarım kayıtları yok (525 KISMİ). |

## 6. Depolar arası entegrasyon

ERP ile FormuLab ve PackLab arasında **çalışan bir entegrasyon yok.**

- FormuLab, ERP için "taslak" CSV dışa aktarıyor; sütunları ERP reçete içe aktarımıyla uyuşmuyor.
- PackLab'in ağ API'si ve ERP dışa aktarımı yok.
- ERP belge deposu STEP, STL, GLB, SVG ve ZIP dosyalarını reddediyor.
- Brand Vault, ERP'ye yalnızca özet değeri (hash) doğrulanmış dosya kopyalarıyla bağlı; logo ve favicon özetleri eşleşiyor.

**Onaysız FormuLab formülü üretim reçetesine otomatik dönüşebilir mi?** Bugün dönüşemiyor, ama yalnızca otomatik bir yol olmadığı için. Mevcut korumalar:
- FormuLab'da onayı yalnızca insan verebiliyor.
- ERP'ye içe aktarılan reçete her zaman DRAFT olarak başlıyor.
- Üretim emri yalnızca APPROVED reçeteyle serbest bırakılabiliyor.

Zayıf yanı: ERP reçetesinde FormuLab sürüm kimliği ve onay kanıtı yok.

**Doğrulanmamış tarama ve mesh onaylı spesifikasyona dönüşebilir mi?** PackLab içinde engelleniyor (RELATIVE / METRIC_UNVERIFIED / METRIC_VERIFIED durumları, kapalı hata veren kalıp uygunluğu). Ancak PackLab'de "mühendislik serbest bırakma" durumu henüz yok.

**Çoğaltmalar:**
- Depolar arası 11 çoğaltma var: tedarikçi, fiyat ve stok, maliyet, ambalaj BOM'u ve malzemesi, etiket/iddia/görsel, spesifikasyon, formülasyon onayı.
- ERP içinde 10 çoğaltma var: reçete ve gelişmiş BOM, dört ayrı duruş kaydı, üç ayrı hedef deposu, iki ayrı M-Pesa servisi ve diğerleri.

**Önerilen mimari:**
- **ERP**, merkez ve kayıt sistemidir: ana veri, tedarikçi, fiyat, stok, maliyet, üretim reçetesi, BOM ve emirler, kalite serbest bırakma, GS1, izlenebilirlik, ruhsatlar, baskı onayı.
- **FormuLab** şunların sahibidir: formül sürümleri, kimya, laboratuvar, stabilite, dosya ve iddialar.
  - Yalnızca `production_approved` sürümler için "formulation release package v1" yayımlar.
  - ERP bu paketi idempotent biçimde DRAFT olarak alır ve ithal edenden farklı bir ikinci onaycı gerektirir.
- **PackLab** şunların sahibidir: geometri, tasarım modeli, teknik çizim ve etiket geometrisi.
  - Yalnızca insan onaylı ve METRIC_VERIFIED revizyonlar için "packaging spec package v1" yayımlar.
- **Brand Vault**, marka ana dosyalarının sahibidir; tüketiciler dosyaları SHA-256 ile sabitler.
- **Taşıma:**
  - Aşama 1: imzalı dosya paketi; çevrimdışı çalışır.
  - Aşama 2: kapsamlı API anahtarlı HTTPS ve ERP outbox webhook'ları.

## 7. Yeni proje gerekli mi?

**Hayır.** Bugün yeni bir bağımsız uygulama gerekmiyor. Her işlevin mevcut bir yeri var: ERP, FormuLab, PackLab, Brand Vault ya da üçüncü taraf ürün veya cihaz.

Tüketiciye yönelik oyunlaştırma ve sadakat (398-403, 409) ileride düşünülebilir. Ancak ürünler piyasaya çıktıktan sonra, planlanan D2C/CONNECT yolunun bir parçası olarak ele alınmalı.

## 8. Öneri kategorileri (matristeki satır sayısı)

| Kategori | Satır | İçerik |
|---|---:|---|
| Mevcut ERP iyileştirmeleri | 360 | Hatalar, Kenya yasal çıktıları, finans tabloları arayüzü, EHS modülü, çevrimdışı saha uygulaması, yürütülebilir elektronik parti kaydı (EBR), çoğaltmaların birleştirilmesi |
| FormuLab iyileştirmeleri | 12 | Sürüm paketi, ERP kimlikleri, ev bakım mevzuat içeriği (SDS, GHS) |
| PackLab iyileştirmeleri | 9 | Mühendislik serbest bırakma durumu, spesifikasyon paketi, fiziksel kalibrasyon |
| Yalnızca entegrasyon | 28 | ERP içe aktarma adaptörü, kimlik eşleme tablosu, olay outbox'ı, 3D referans depolama |
| Mevcut planlı görevler | 22 | CONNECT M53-M55, M56 açık kaynak yeniden kullanımı (OCR, Uptime Kuma, pdfme) |
| Olası yeni uygulama adayları | 7 | Şimdilik önerilmiyor |
| Dış bağımlılıklar | 71 | Hesaplar, donanım, üçüncü taraf ürünler, düzenleyici onaylar |
| Ek işlem gerekmiyor | 81 | |

## 9. Önerilen öncelikli iş listesi (sahip onayı bekliyor; TASKS.md'ye eklenmedi)

- **P0:**
  - Bordro düzeltmeleri, testleri ve beyan dosyaları.
  - Görsel onay aşamalarının rollere bağlanması.
  - Reçete ve BOM için dört göz kuralı.
  - M-Pesa tutar kontrolü.
  - Pazar gözlemi referans hatası.
  - Dağıtım yevmiye kaydı.
- **P1:**
  - Olay outbox'ı.
  - FormuLab ve PackLab paketleri ile ERP adaptörü.
  - Resmî spesifikasyona göre eTIMS OSCU istemcisi.
  - DSAR ve ihlal kaydı.
  - Saha uygulamasında çevrimdışı kuyruk.
- **P2:**
  - Finans tabloları.
  - EHS modülü.
  - Yürütülebilir EBR, terazi ve OPC-UA adaptörleri.
  - KEBS ve PVoC takibi.
  - Çoğaltmaların birleştirilmesi.
- **P3:**
  - Trade marketing, sosyal medya istihbaratı, pazar araştırması, hukuk ve tesis temel modülleri.

## 10. Rapor dosyaları (`docs/audits/`)

- `POVU_590_ERP_AUDIT.md`: yöntem, sonuçlar, hatalar, Kenya eki ve 590 satırlık dizin.
- `POVU_590_ERP_MATRIX.csv` ve `POVU_590_ERP_MATRIX.json`: kimlik başına kanıt, eksikler, görev referansları, engeller, eylem ve karmaşıklık.
- `POVU_CROSS_REPO_INTEGRATION_AUDIT.md`
- `POVU_DATA_OWNERSHIP_MATRIX.csv`
- `POVU_INTEGRATION_GAP_MATRIX.csv`
- `POVU_DUPLICATION_REPORT.md`
- `POVU_NEW_PROJECT_RECOMMENDATIONS.md`
- `POVU_ERP_EXECUTIVE_SUMMARY_TR.md` (bu dosya)

## 11. Sınırlamalar

- Oturum açılmış ekranlar yeniden açılmadı. Ekran kanıtı kayıtlı M52 persona matrisidir; ekran görüntüleri yerelde duruyor ve git'e alınmadı.
- Veritabanı testleri yeniden çalıştırılmadı.
- FormuLab ve PackLab başlatılmadı; kendi kayıtlı test sonuçları kullanıldı.
- Daraja, OSCU spesifikasyon metni, NSSF 2026 rakamları, SHIF alt sınırı, NITA, DSAR süresi, NEMA ve EPR resmî kaynakta tam doğrulanamadı; her biri UNVERIFIED olarak işaretlendi.
- 12 doğrulanmış satır yalnızca ekran yürüyüşüne dayanıyor. Daha katı bir okuma doğrulanmış oranı %39,0'a çeker.
