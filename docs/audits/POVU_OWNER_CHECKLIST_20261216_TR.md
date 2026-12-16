# Sahipten beklenenler — M60 (2026-12-16)

Kural: Yazılım tarafı, aşağıdaki bilgiler ERP ekranlarına girildiği anda çalışacak şekilde hazırlanıyor (M60, G1–G9). Bilgi gelene kadar her madde BEKLEMEDE.

Bu ilk sürüm. Worker raporları gelince her connector için tam alan listesi ("hangi ekrana hangi değer") eklenecek.

## A. Şimdi verebileceğiniz kararlar

| # | Karar | Seçenekler / not | Etkilediği madde |
|---|---|---|---|
| A1 | Hangi banka(lar)ın API'si bağlanacak? | **2026-12-16: sahip henüz bilmiyor — AÇIK.** Şirketin banka hesabı açılınca, bankadan "corporate API / host-to-host" erişimi istenir. O zamana kadar ekstre dosyası import'u çalışıyor; ERP'de genel banka API arayüzü hazırlanıyor (G9). | INT-078, G-11 |
| A2 | KRA eTIMS yolu | **2026-12-16: sahip henüz bilmiyor — AÇIK.** Claude önerisi: ERP'den doğrudan **OSCU** (ERP/fatura sistemi olan firmalar için çevrimiçi yol). Kesin seçim şirketin vergi danışmanı ya da muhasebecisiyle KRA'ya teyit edilecek. ERP üç yolu da seçilebilir yapıyor (G9). | INT-077, G-10 |
| A3 | SMS sağlayıcısı | **2026-12-16 karar: Africa's Talking** (varsayılan). Twilio adaptörü yedek olarak kalıyor. | INT-090 |
| A4 | E-posta altyapısı | Google Workspace / Microsoft 365 | INT-086..089 |
| A5 | E-imza | DocuSign / Adobe Sign / ERP'nin kendi onay + PDF imzası yeterli | INT-091 |
| A6 | Kart ödemesi | PesaPal + Stripe ikisi de mi; varsayılan hangisi? | INT-083, 084 |
| A7 | Online satış kanalları | Shopify, WooCommerce, Jumia — hangileri gerçekten açılacak (üçü de hazırlanıyor) | INT-079..082 |
| A8 | Muhasebeci | Hangi program ve dosya formatı (Excel, CSV, QuickBooks/Sage/Xero import formatı)? Teslim yolu: e-posta / SFTP / Google Drive | M60.G4 |
| A9 | Bayi/distribütör yazılımı | Ürün adı, API'si var mı, yoksa Excel ile mi çalışıyorlar? | M60.G4 |
| A10 | Veri ambarı | Snowflake / BigQuery / S3: kullanılacak mı, yoksa kapalı mı kalsın? | INT-098..100 |
| A11 | Bayi hesabı iş modeli (CONNECT) | Bayi kendi siparişini mi verir, alt müşterilerine kendisi mi satar, hangi fiyat listesi, kredi limiti kimde? | INT-138 |
| A12 | Harita sağlayıcısı (canlı van/sürücü haritası) | OpenStreetMap tabanlı ücretli sağlayıcı / kendi tile sunucusu | INT-139, M59.S01.T001 |

## B. Sunucular kurulunca girilecek bilgiler

| # | Ne | Nereye | Madde |
|---|---|---|---|
| B1 | ERP sunucusu: alan adı, TLS sertifikası, SMTP, Redis, PostgreSQL, nesne deposu (S3/MinIO) | Sunucu ortam ayarları | genel |
| B2 | Kimlik sunucusu (IdP / Keycloak): gerçek kullanıcılar, PackLab ve FormuLab servis hesapları, onaylayıcı kişiler | IdP + ERP kimlik ayarları | PackLab E3, FormuLab |
| B3 | FormuLab sunucusu: adres, servis hesabı | ERP ekosistem ayarları | INT-116, 117, 119, 162 |
| B4 | PackLab sunucusu: adres, servis hesabı | ERP ekosistem ayarları | INT-124, 128..130, 162 |
| B5 | Brand Vault sunucusu: adres, depolama yolu/S3, servis anahtarı | Vault sunucu ayarı + ERP Brand Vault ayarı | INT-131..137, 163 |
| B6 | CONNECT: public IP, TURN sunucusu, UDP port aralığı, push (FCM/APNs) anahtarları | CONNECT sunucu ayarı | INT-141, 142 |

## C. Hesaplar ve kimlik bilgileri (ERP ekranından girilecek)

| # | Hesap | Gerekli bilgiler (özet) | Madde |
|---|---|---|---|
| C1 | Safaricom M-Pesa Daraja | Consumer key/secret, shortcode, passkey, callback URL kaydı | INT-076 |
| C2 | KRA eTIMS | KRA PIN (TIN), şube kodu, cihaz seri no; A2'ye göre entegratör bilgisi | INT-077 |
| C3 | Banka API | A1'deki bankanın API anahtarları ve hesap numaraları | INT-078 |
| C4 | Shopify | Mağaza adresi, Admin API token, webhook secret | INT-079, 080 |
| C5 | WooCommerce | Site adresi, consumer key/secret, webhook secret | INT-081 |
| C6 | Jumia Seller Center | User ID, API key, ülke (Kenya) | INT-082 |
| C7 | Stripe | Secret key, webhook signing secret | INT-083 |
| C8 | PesaPal | Consumer key/secret, IPN kaydı | INT-084 |
| C9 | WhatsApp (Meta Cloud API) | Business hesabı, telefon no id, kalıcı token, webhook doğrulama token'ı | INT-085 |
| C10 | Google / Microsoft | OAuth uygulaması (client id/secret, yönlendirme adresi) | INT-086..089 |
| C11 | SMS (Africa's Talking) | Username, API key, onaylı gönderici adı (sender ID) ya da shortcode | INT-090 |
| C12 | E-imza | A5'e göre hesap ve anahtarlar | INT-091 |
| C13 | Google Sheets / SFTP | Servis hesabı JSON'u; SFTP host, kullanıcı, anahtar | M60.G4 |
| C14 | Veri ambarı | A10'a göre hesap bilgileri | INT-098..100 |

## D. Fabrika donanımı

| # | Ne | Not | Madde |
|---|---|---|---|
| D1 | Satın alınacak makinelerin listesi: marka, model, haberleşme protokolü (OPC-UA, Modbus TCP/RTU, seri port, REST, MQTT) | Edge collector bu bilgiyle yapılandırılacak | INT-094, 101..115 |
| D2 | Endüstriyel tartı, kantar, checkweigher: çıktı formatı (seri port ayarları ya da TCP) | Tartı satıcısından istenir | INT-104, 105, 114 |
| D3 | MQTT broker (fabrika) ve edge PC | Sunucu kurulumunda | INT-095 |
| D4 | GS1 etiket yazıcısı (marka/model, IP) | Fiziksel test | INT-096 |
| D5 | El terminalleri (marka/model) | Android, ERP PWA çalıştırır; tarayıcı türü | Hammadde hareketleri |

## E. Uyumluluk (KEBS)

| # | Ne | Madde |
|---|---|---|
| E1 | Her SKU için KEBS izin bilgisi: S-Mark ya da D-Mark izin no, kapsam, veriliş ve bitiş tarihi; ithal hammaddeler için ISM bilgisi | INT-097 |

## F. Gerçek cihaz ve kabul testleri

- **F1:** Gerçek telefonlarda tüm CONNECT persona testleri ve push testi (INT-140, 142).
- **F2:** M53, M54 ve M55 kapılarının kapatılması: telefon ve ağ testleri (INT-143).
- **F3:** Doğal Kiswahili ve Türkçe metin kontrolü; Kenya sunucusunda performans testi (önceki açık maddeler).
