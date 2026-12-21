# POVU Integrator — üçüncü denetim kabulü (INT-N001–N020, 2026-12-17)

Bu belge, üçüncü bağımsız derin denetimin (`docs/audits/POVU_INTEGRATOR_THIRD_DEEP_AUDIT_20261217_TR.md`, 91672c81 üzerinde) 20 bulgusunun nasıl doğrulandığını ve kapandığını, ayrıca son gate'in sonucunu özetler. Denetim raporu tarihsel kanıt olarak değiştirilmedi.

Ayrıntılı tablolar ve kayıtlar:
- N001–N020 durum tablosu: `docs/audits/POVU_INTEGRATOR_REMEDIATION_N001_N020.csv`. Sütunlar: karar, kaynak SHA/dosya/satır, yeniden üretme, kırmızı→yeşil kanıt, düzeltme SHA'sı, kalan iş, kabul durumu.
- Kodla kapanamayan işler: `docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md`. Bölüm 7 ve K5/K6 bu denetimle eklendi.
- İş kaydı: `TASKS.md`, bölüm M60.S05.

Önceki kayıtlar (R001–R030 ve INT-001–165) olduğu gibi duruyor; bu denetim yüzünden yeniden açılmadı.

Kanıt klasörü: `coordination/milestones/M60/evidence/n_audit_20261217/`. Her alt klasörde şunlar var:
- `red_old_code.log`: yeni testlerin eski kodda doğru sebeple düştüğü koşu;
- `green_*`: düzeltilmiş kodda geçen koşular ve 3 tekrar;
- `covering_db_files.log`: değişen modüllere dokunan bütün DB dosyaları;
- `nodb_tail.log`: no-DB suite sonucu.

## 1. Sonuç

- 20 bulgunun 19'u yazılımda kapandı ve kabul edildi (CSV'de ACCEPTED_LOCAL). N010 sahip kararı (OWNER) idi; sahip 2026-12-21'de A seçeneğini seçti ve N010 de kapandı (sözleşme 1.9.0, bölüm 3). Birçok bulgunun bir alt maddesi geçersiz ya da sahip işi; ayrıntı bölüm 3 ve 5'te.
- Son gate (INT-N020) tek, donmuş SHA üzerinde koşuldu: **df4ea414**. Bütün sonuçlar yeşil. İlk DB koşusunda 414 dosyanın 1'i ortam hatasıyla düştü; aynı SHA'da tekrar koşuldu, PASS. Ayrıntı bölüm 4'te.

- **Doğrulama:** Her bulgu kodda yeniden doğrulandı. Önce üç bağımsız salt-okur doğrulayıcı baktı, sonra her kararı ben kontrol ettim (M60.S05.T001). Alt maddeler tek tek sınıflandı: gerçek hata, gerçek risk, kısmi, geçersiz ya da sahip kararı.
- **Düzeltme:** Gerçek her kusur için önce eski kodda düşen bir test yazıldı, sonra kod düzeltildi. Yeni testler taze DB'lerde 3 kez yeşil koşuldu. Değişen modüllere dokunan bütün DB dosyaları ve no-DB suite her aşamada yeniden koşuldu.
- **Sahip kararı:** N010 (FormuLab/PackLab ack sözleşmesi) kodla değiştirilmedi. N018b (KRA duplicate davranışı) ve N016'nın collector kimlik modeli devreye alma listesine yazıldı.
- **Canlı kabul:** Hiçbir connector henüz canlı sağlayıcı hesabıyla kabul edilmedi. Bu belgede "kabul" yazılım gate'i demektir. Fiziksel ya da sağlayıcı kabulü değildir.

## 2. Commit'ler

| Commit | İçerik |
|---|---|
| d53afc86 | N007/N008: kart iadesi muhasebe anahtarı, iade idempotency anahtarı, ödeme→iade kilit sırası, sağlayıcının bildirdiği tutar |
| 1e696d5a | N001–N006: karantina engeli ve çözme ekranı, replay korumaları, lease fencing, rollback sınırları, büyük payload koruması, 202/boolean ack |
| b536d62f | N009/N018: feed bakım kilit sırası, eTIMS yeniden deneme kuyruğunda adalet ve hata izolasyonu |
| df4ea414 | N011–N017, N019: Brand Vault onay/sıra/polling/fark yaşam döngüsü, WooCommerce stok ve fazla ilan geri okuması, FormuLab/PackLab ack sağlığı, edge collector ve şablon, sayaç okuma sırası, maliyet tahmini→gerçek; migration 0350 ve 0360 |
| (bu commit) | Bu belge, N001–N020 CSV, gate kanıtı, TASKS.md |

## 3. Bulgu bulgu durum

| ID | Öncelik | Karar | Ne yapıldı | Kalan |
|---|---|---|---|---|
| N001 | P0 | Gerçek hata | Karantinadaki OUT çalışması elle, zamanlanmış ve replay çalışmalarını durdurur. Bir kişi `POST /data-sync/runs/{id}/resolve` ile kapatır (yalnız CRM yöneticisi, audit kaydı). Cevapsız son parça yeni batch ile tekrar gönderilmez, karantinaya alınır. Devam eden çalışma başarısız biterse cursor onaylanan parçaların ötesine geçer. | Hedefin idempotency anahtarını uyguladığı canlı hedefte doğrulanmalı |
| N002 | P0 | Gerçek hata | Replay açık çalışmayı, başka açık çalışması olan senkronu ve hedefi değişmiş kaynağı reddeder. Yetkiyi payload'un kendi eşlemesine göre kontrol eder. | — |
| N003 | P0 risk | Gerçek risk | Lease bırakma ve tamamlama, eski token'da LeaseLost verir. Lease'ini kaybeden işçinin sonuçları geri alınır. | Gerçek çok süreçli zamanlı yarış koşulmadı |
| N004 | P1 | Gerçek hata | Rollback lease tutar, OUT çalışmayı reddeder, sonradan düzenlenmiş deaktivasyonu bırakır. | — |
| N005 | P1 | Kısmi | Saklanamayacak kadar büyük OUT payload gönderilmez. Karantinadaki girdiler saklama süresinden sonra da kalır. | — |
| N006 | P1 | Gerçek hata | 202 + boolean ya da okunamayan ack hiçbir şeyi onaylamaz. | 2xx iş hatası sözleşmesi hedef sistemin kararı |
| N007 | P0 | Gerçek hata | Her iadenin kendi muhasebe anahtarı var. İkinci kısmi iade ilk fişi kullanamaz. | — |
| N008 | P0 risk | Gerçek hata + risk | İade POST'u sabit idempotency anahtarı taşır. Kilit sırası ödeme→iade. Sağlayıcının bildirdiği tutar esas alınır. Reddedilmiş iade yeni iadeyi engellemez. | PesaPal/Flutterwave anahtar almıyor: sağlayıcı tarafında doğrulanmalı |
| N009 | P1 | Gerçek risk | Bakım önce snapshot kilidini alır. Eski kod deadlock veriyordu (testte görüldü). | — |
| N010 | P1 | Kısmi, sahip | Sahip kararı 2026-12-21, seçenek A (sözleşme 1.9.0, geriye uyumlu). Bir kez cursor'lı ack gönderen ya da snapshot'ı "tamamlandı" diye onaylayan servis hesabı katı olur: cursor'suz ack reddedilir, snapshot yalnız `POST /sync/snapshots/{id}/complete` ile teslim sayılır. 1.8 istemcisi aynen çalışır. FormuLab ve PackLab istemcileri cursor gönderir ve snapshot'ı onaylar. Kanıt `coordination/milestones/M60/evidence/n010_20261221/`. | — |
| N011 | P1 risk | Gerçek risk + hata | Aynı slotun onayları sırayla çalışır. Vault'un yeni revizyonu daha sonra onayladığı eski revizyon reddedilir. Vault'un bilerek yeniden etkinleştirdiği eski revizyon ise onaylanabilir. Slot başına tek etkin sürüm, DB'de unique index. | — |
| N012 | P1 | Gerçek hata | Publish'ten önce gelen retire mezar taşı olarak saklanır. Talep yankıları feed sırasıyla uygulanır; eski yankı bir şey değiştirmez. Yerel commit düştükten sonra gelen kabul/ret yankısı benimsenir. | — |
| N013 | P1 | Gerçek hata + risk | Şirket başına tek poll çalışır. Tamsayı `seq` taşımayan olay alımı açıkça durdurur ve kritik fark açar; cursor ilerlemez. Parmak izi başına tek açık fark (unique index). "Kaynakta düzeltilecek" denip hâlâ duran fark yeniden açılır; kabul edilenler sessiz kalır. | — |
| N014 | P1 | Kısmi | WooCommerce geri okuması iki yeni fark üretir: eşlenmemiş aktif ürünün ilanı (`card_unexpected_listing`) ve mağaza stoğunun ERP'nin satışa sunduğundan farklı olması (`card_stock_mismatch`). | Shopify stoğu lokasyon toplamı olduğu için karşılaştırılmıyor; Jumia geri okuma sahip/hesap işi |
| N015 | P1 | Gerçek hata | FormuLab/PackLab sağlığı her istemcinin ack'ine bakar. SLA'dan (30 dk) uzun süre değişiklik uygulamayan istemci, connector'ı adıyla FAILING yapar. | — |
| N016 | P1 | Gerçek hata + risk | Cihaz yalnız kendi collector'ından yazılır. Sayaç iletimine sunucu tarafındaki şablon karar verir. Aynı id ile farklı içerik `conflict` döner. Mesajın kaydı olmayan DB hatası `error` döner. | Bilinmeyen cihaz politika gereği kabul ediliyor; collector başına kimlik hesabı sahip kararı (K6) |
| N017 | P1 risk | Gerçek risk + hata | Aynı sayacın okumaları sırayla işlenir. Sayaç ve zaman başına tek okuma (unique index; eski tekrarlar REJECTED). Araya giren okuma, sonraki okumanın sıçrama kontrolünü yeniden çalıştırır. | Gerçek sayaçla karşılaştırma (D5) |
| N018 | P1 | Gerçek hata; b sahip | Kuyruk yalnız zamanı gelen satırları seçer. Hatalı satır geri alınır ve sayılır, kuyruk devam eder. | KRA duplicate/belirsiz sonuç davranışı canlı eTIMS ile doğrulanmalı |
| N019 | P2 | Doğrulandı | Aynı referansın gerçek maliyeti tahmini değiştirir. Toplamlar türüne göre ayrılır. Ölçülmeyen connector listesi o anki açık/kapalı durumunu izler. Kayıtlı faturada detached kayıt False döner. | Sağlayıcı faturasıyla mutabakat hesap ister |
| N020 | P1 | Kabul kapsamı | Aşağıdaki gate. | Fiziksel ve sağlayıcı kabulü |

## 4. Son gate (INT-N020)

Kod SHA'sı: **df4ea414**. Gate boyunca ağaç temizdi (`tree_dirty=[]`, başta ve sonda). Kanıt: `coordination/milestones/M60/evidence/n_audit_20261217/n020_gate/`.

| Kontrol | Sonuç | Kanıt |
|---|---|---|
| DB gate, bütün dosyalar (şablon `m74_tmpl`, her dosya kendi tek kullanımlık DB'sinde) | 414 dosya. İlk koşu: 413 PASS, 1 FAIL. Tekrar koşu: PASS | `db_run.log`, `db_results/db_results_20261217_182334.*` |
| İlk koşudaki tek hata: `test_m51_s01_t010_storage.py` | S3 403 `InvalidAccessKeyId`. Moto, gate'ten hemen önce yeniden başlatılmıştı; test eski sunucunun anahtarını kullandı. Kod hatası değil. Moto'ya yeni anahtar verildi; bu dosya ve bütün M51 dosyaları aynı SHA'da tekrar koşuldu: 10/10 PASS | `db_rerun_s3.log`, `db_results/db_results_20261217_182725.*` |
| ClamAV (gerçek `clamav/clamav:stable`) | `test_m38_clamav_scan_db.py` 2 passed, DB gate'in içinde | `db_run.log` satır 143 |
| no-DB suite | 2811 passed, 1349 skipped, 0 failed | `nodb/nodb.log` |
| Skip sınıflandırması | DB isteyen testler no-DB koşusunda skip; bunlar DB gate'te koşuyor. Servis isteyen 4 skip aşağıdaki satırda koşuldu | `nodb/skips_warnings.json` |
| Servis isteyen dosyalar (moto SigV4 S3, tek kullanımlık Redis, gerçek SFTP konteyneri) | 25/25 passed | `service_skips/run.log` |
| Frontend: `tsc --noEmit` | exit 0 | `frontend/tsc.txt` |
| Frontend: ESLint | 0 hata, 1 eski uyarı (`react-hooks/exhaustive-deps`) | `frontend/eslint.txt` |
| Frontend: unit testler | 42/42 | `frontend/front_unit.txt` |
| Frontend: `next build` | exit 0 | `frontend/build.txt` |
| CONNECT: tsc ve vite build | tsc exit 0, build exit 0 | `connect/run.log` |
| Migration: up/down/up, taze kurulum ile soy zinciri karşılaştırması | farklar 0 (head `20270129_0360`) | `../n011_n019/migration_up_down_up.log`, `../n011_n019/schema_parity_m74.json` |

Uyarılar:
- no-DB koşusunda 20158 uyarı var. Bunların 20036'sı `datetime.utcnow()` kullanım dışı uyarısı; davranışı etkilemiyor.
- DB gate'te 14595 uyarı var; dağılımı `db_warnings.json` içinde.
- Uyarı türleri R029 gate'iyle aynı. Tek fark: asyncpg'nin `Connection._cancel was never awaited` uyarısı. Bu uyarı çöp toplama sırasında çıkıyor ve bu kez başka bir teste bağlandı. R029'da da vardı.

Gate bir dizüstünde koşuldu. Hedef yük için alt sınırdır.

## 5. Geçersiz ya da abartılı bulunan alt iddialar

- **N003b:** OUT parçaları zaten checkpoint başına fenced idi. Eksik olan bırakma ve tamamlamadaki sıfır satır kontrolüydü; o düzeltildi.
- **N005a:** Bugünkü export sınırı (1000) saklama sınırının (5000) altında, yani kusur bugün tetiklenmiyor. Yine de koruma eklendi.
- **N010c:** İmzasız cursor sorun değil. Cursor şirket ve sınır kontrolünden geçiyor; okuyucu zaten `feed.read` yetkisine sahip.
- **N011b:** `packaging_item_code` Vault varlık kimliğinin parçası değil; kimlik sku/kind/slot.
- **N012c:** Talep kararının eşzamanlılığını Vault'un durum makinesi zaten çözüyor; kaybeden istek reddediliyor.
- **N017c:** Gönderilmiş maliyetin düzeltilmesine giden kod yolu yok (çağıran yok).
- **N014 (takma ad):** Ayrı bir SKU takma adı tablosu gerekmiyor. Eşleme (`ecommerce_product_mappings`) kanal başına dış ürün kimliğini ve dış SKU'yu birlikte saklıyor.

## 6. Açık riskler

1. Canlı sağlayıcı, gerçek sunucu ve gerçek cihaz kabulü yapılmadı. Ayrıntı devreye alma listesinde.
2. Eşzamanlılık testleri yarışı önceden kuruyor: bir oturum kilidi tutarken ikincisi başlıyor ve beklediği doğrulanıyor. Rastgele zamanlı çok süreçli stres bu turda koşulmadı.
3. Hedef yük (Kenya sunucusu; ~300 saha, 50 fabrika, 10 Türkiye eşzamanlı kullanıcı) gerçek sunucuda ölçülmedi.
4. M52 persona gate'i, M53–M55 CONNECT gate'leri ve M57 üç uygulama gate'i açık. M52 kapanış gate'i bu belgeden sonra koşulacak.

## 7. Sahip işleri

Hepsi `docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md` içinde. Bu denetimle eklenenler:
- K5: FormuLab/PackLab ack sözleşmesi;
- K6: edge collector kimliği;
- satır notları: KRA duplicate, PesaPal/Flutterwave iade idempotency, Shopify stoğu, Vault `seq`, SMS maliyet mutabakatı, sayaç eşzamanlılığı.
