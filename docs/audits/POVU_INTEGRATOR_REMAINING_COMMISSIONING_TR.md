# POVU Integrator — kalan devreye alma işleri (2026-12-17)

Bu liste, kodla kapanamayan işleri toplar: gerçek hesap, gerçek sunucu, gerçek cihaz ya da sahip kararı gerektirenler. Yazılım tarafı her madde için hazırdır. Bilgi ERP ekranına girildiği anda çalışır ve simülatörlerle test edilmiştir. Hiçbir connector henüz canlı bir sağlayıcı hesabıyla kabul edilmedi. Registry bunu `live_verified=false` ile gösterir (INT-R028).

Kaynaklar:
- sahip listesi: `docs/audits/POVU_OWNER_CHECKLIST_20261216_TR.md`;
- madde durumları: `docs/audits/POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv`;
- connector başına test türü: `docs/audits/POVU_INTEGRATOR_PROBE_MATRIX.csv`.

## 1. Sahip kararı bekleyenler

| # | Karar | Durum | Etkilediği |
|---|---|---|---|
| K1 | Hangi banka API'si (host-to-host) | AÇIK. Banka hesabı açılınca. O zamana kadar ekstre dosyası import'u çalışır. | INT-078, G-11 |
| K2 | KRA eTIMS yolu (OSCU / VSCU / entegratör) | AÇIK. Vergi danışmanıyla teyit edilecek. | INT-077, G-10, INT-R020 |
| K3 | Muhasebecinin yazılımı ve formatı | AÇIK. Varsayılan Kenya standardı altı dosya hazır. | M60.G4 |
| K4 | Bayi/distribütör yazılımı | AÇIK. Excel/CSV ve genel HTTP JSON hazır. | M60.G4 |

## 2. Hesap ve kimlik bilgisi girilince yapılacak canlı kabul

Her satır için yapılacaklar:
1. Bilgileri ERP'de *Entegrasyonlar > Sağlayıcı anahtarları* ekranına (ya da adaptörün kendi ekranına) girin.
2. Konsoldan "Bağlantı testi" çalıştırın. Beklenen sonuç: *Provider answered* (OK). *Works inside the ERP* ya da *Simulation* yazıyorsa, sağlayıcıya henüz gidilmemiştir.
3. Sağlayıcının sandbox ortamında aşağıdaki kabul adımlarını koşun.
4. Ardından canlıya geçin.

| Hesap | Kabul adımları (sandbox, sonra canlı) | Madde |
|---|---|---|
| M-Pesa Daraja | STK push, callback, C2B validation/confirmation, reversal, transaction status; callback URL'nin Safaricom'a kaydı | INT-076 |
| KRA eTIMS | Satış, iade notu (credit note), iptal, durum sorgusu. Gerçek rcptNo/rcptSign ile ACCEPTED; ETIMS_DUPLICATE_CODES listesinin KRA'dan doğrulanması. | INT-077, INT-R020 |
| Banka API | Bakiye, hareket listesi, ödeme talimatı (yalnız sandbox) | INT-078 |
| Shopify | Ürün kartı yazma ve geri okuma, sipariş webhook'u, orders/cancelled, mutabakat | INT-079, 080, INT-R012 |
| WooCommerce | Aynı adımlar (REST + webhook secret) | INT-081 |
| Jumia Seller | Ürün ve stok gönderimi, sipariş çekme. Geri okuma API'si yok (`read_back: not_available`). | INT-082 |
| Stripe | Ödeme linki, webhook imzası, tam ve kısmi iade (`charge.refunded`), şirket çözümleme | INT-083, INT-R019 |
| PesaPal | IPN kaydı (GET ve POST), ödeme, durum sorgusu | INT-084 |
| WhatsApp Cloud | Şablon mesaj, gelen mesaj webhook'u | INT-085 |
| Microsoft 365 | Posta senkronu, takvim senkronu (Graph) | INT-087, 089 |
| Africa's Talking SMS | Gönderim, teslim raporu, maliyetin `actual` olarak düşmesi | INT-090, INT-R018 |
| DocuSign | Zarf gönderimi, imza geri bildirimi | INT-091 |
| Google Sheets / SFTP | Muhasebe paketi teslimi | M60.G4 |
| Nesne deposu (MinIO/S3) | Ambar export'u, teknik dosya depolama, ClamAV taraması | INT-098..100, INT-R024 |

## 3. Sunucular

| Sunucu | Kabul | Madde |
|---|---|---|
| ERP sunucusu (Kenya) | TLS, SMTP, Redis, PostgreSQL, yedek ve geri yükleme; 300 saha + 50 fabrika + 10 Türkiye eşzamanlı kullanıcı yük testi | genel |
| Kimlik sunucusu (Keycloak) | Gerçek kullanıcılar, PackLab/FormuLab servis hesapları, onaylayıcılar | PackLab E3, FormuLab |
| FormuLab | Formül, SDS ve stabilite akışı; uyuşmazlık eşikleri (500 kayıt / 30 dk) | INT-116, 117, 119, 162 |
| PackLab | Ambalaj BOM önerisi, teknik dosya yükleme, sürekli mutabakat | INT-124, 128..130, 162 |
| Brand Vault | Webhook ve polling birlikte, imzalı indirme, kanal kartı geri okuma | INT-131..137, 163, INT-R010..R013 |
| CONNECT | Public IP, TURN, UDP aralığı, push (FCM/APNs) | INT-141, 142 |

## 4. Fabrika donanımı (INT-R025, INT-R026)

Donanımsız yapılabilen hata enjeksiyonu yapıldı ve test edildi:
- Modbus yanıt eşleşmesi;
- bozuk ya da yarım seri çerçeve;
- OPC-UA bağlantı kaybı ve yeniden abonelik;
- tampon taşması (en eski mesaj atılır ve sayılır);
- disk hatasında cihazın hata durumu;
- WAL kipinde tampon: güç kesintisinde dosya bozulmaz, ama son birkaç mesaj kaybolabilir (synchronous=NORMAL);
- bir cihazın yalnız tek collector'ın ayarına girmesi (iki collector aynı cihazı okumaz).

Ölçümlerde birim dönüşümü ve sayaç geri gitmesi test edildi. Sayaç geri gidince ölçüm şüpheli işaretlenir ve tüketim yazılmaz. Gerçek cihazla yapılacaklar:

| # | Test | Madde |
|---|---|---|
| D1 | Makine listesi ve protokoller; her makineye edge collector yapılandırması | INT-094, 101..115 |
| D2 | Tartı, kantar ve checkweigher çıktısının gerçek cihazdan okunması (seri ayarlar, regex) | INT-104, 105, 114 |
| D3 | MQTT broker ve edge PC; 24 ve 72 saatlik bağlantı kesintisi, ardından tamponun boşalması | INT-095, INT-R025 |
| D4 | Güç kesintisi ve dolu disk testi edge PC üzerinde | INT-R025 |
| D5 | Enerji, su ve buhar sayaçlarının gerçek sayaç değeriyle karşılaştırılması; sayaç sıfırlanması | INT-R026 |
| D6 | GS1 etiket yazıcısı fiziksel baskı | INT-096 |

## 5. Uyumluluk

- KEBS: harici API yok. ERP'deki izin kaydı (S-Mark/D-Mark no, kapsam, tarihler) her SKU için doldurulacak (INT-097). Registry'de adı "KEBS permit register (internal)" (INT-R028).

## 6. Gerçek cihaz kapıları (kod dışı)

- M52 persona kapısı: Kiswahili ve Türkçe metin kontrolü, Kenya sunucusunda performans.
- M53–M55 CONNECT kapıları: gerçek telefonlar, ağ ve push (INT-140..143).
- M57 üç uygulama kapısı: gerçek FormuLab, PackLab ve Brand Vault sunucularıyla uçtan uca akış.

Bu kapılar bu denetimde kapatılmadı. Açık kalırlar.
