# POVU FMCG ERP | Üçüncü bağımsız derin entegratör denetimi

**Tarih:** 17 Aralık 2026 (Türkiye saati).  
**Repository:** Sekiph82/fmcg-erp-system, main.  
**Sabit denetim SHA:** `91672c8153964987c177af1acbdcfe4b9cdfc894` (17 Aralık 2026 11:25:10 UTC / 14:25:10 TRT).  
**Önceki bağımsız denetim SHA:** `64fade6f0e685db797373e608d776d76d30316d0`.  
**Önceki raporun commit'i:** `9ed1bea7bc9a8489639f19bcd85b5a415e75ba62`.  
**Yöntem:** GitHub üzerinden sabit SHA'daki repository ağacı, değişiklik listesi, kritik servislerin kaynak kodları, API, migration/model, test dosyaları, kapanış matrisleri ve ham gate kanıtlarının salt okunur incelenmesi. Test veya canlı sunucu bağımsız çalıştırılmadı; zamanlamaya/ortama bağlı bulgular reproducing test gerektirir. Bu denetim, tüm ERP modüllerinin 590 yeteneğinin ayrı ayrı yeni denetimi değildir. FormuLab, PackLab, Brand Vault'un kendi repository'leri bu turda bağımsız taranmadı.

[Denetlenen commit](https://github.com/Sekiph82/fmcg-erp-system/commit/91672c8153964987c177af1acbdcfe4b9cdfc894) | [Son iki rapor arasındaki değişiklikler](https://github.com/Sekiph82/fmcg-erp-system/compare/9ed1bea7bc9a8489639f19bcd85b5a415e75ba62...91672c8153964987c177af1acbdcfe4b9cdfc894) | [Önceki bağımsız rapor](POVU_INTEGRATOR_SECOND_DEEP_AUDIT_TR.md)

## 1. Yönetici özeti

Main, önceki rapor commit'inden 12 commit ileride, 289 değişen dosya, 9.129 repository ağacı girdisi (önceki denetim 8.832). R001–R030 kapsamında ciddi düzeltmeler yapılmış. Repository'nin kendi final acceptance raporu **26 FIXED_AND_VERIFIED + 4 PARTIALLY_FIXED** bildiriyor. Kısmi olanlar R012/R020/R024/R025. Bu sınıflandırma repository sahibinin/uygulayıcı ajanın kaydıdır; bu rapor onu otomatik bağımsız doğrulama olarak kabul etmez.

Ham DB gate JSON ve no-DB log'u doğrudan okundu. Özellikle process crash için durable batch checkpoint, sync lease, feed ack cursor/epoch, target row lock, Vault streaming ve same-version lock, refund tenant routing, eTIMS gate, stock valuation, edge hardening ve DB pool cancellation guard gerçek kodda görülmektedir. Önceki maddeleri tekrar sıfırdan geliştirmek gerekmiyor.

Bu turda **20 yeni veya önceki düzeltmenin sınırını aşan bulgu/doğrulama işi** ayrıştırıldı. N001, N002, N007 doğrudan kaynak zincirinden çıkan öncelikli veri bütünlüğü/finans riskleri; N003, N008 gerçek transaction/crash testleriyle doğrulanması gereken P0 riskleridir. Diğer maddeler kod eksikleri, protokol semantiği ve kabul gereksinimleridir. Bu 20 satır, 20 çalıştırılarak kanıtlanmış bug anlamına gelmez. Özellikle karantina sonrası yeni batch, refund posting idempotency ve lease final fencing mevcut yeşil gate'in kapsamına rağmen test edilmelidir.

## 2. Doğrulanmış ilerleme ve test kanıtı

| Alan | Önceki R denetimi | Güncel kanıt |
|---|---|---|
| OUT delivery | batch commit öncesi crash riski | run önce commit, per-chunk checkpoint, stable retry batch |
| Partial ack | watermark bütün chunk üzerinden | partial ack karantina, checkpoint'te terminal durum; yeni run koruması N001 |
| Sync concurrency | yalnız scheduled lease | ortak execution lease + heartbeat, outbound fenced checkpoint; final IN/OUT fence N003 |
| Feed | COUNT ve restore epoch'suz ack | pruned-through watermark, cursor epoch, ack limit/reset; lock order ve optional cursor N009/N010 |
| Vault | whole-body download, same-event race | bounded stream, temp file, unique conflict/savepoint, same-version row lock; slot ve event ordering N011–N013 |
| Payments | refund tenant routing ve kısmi reversal eksik | cumulative refund delta; ledger idempotency ve approval crash N007/N008 |
| Stock | adjustment valuation eksik | FIFO consumption, cost layer, journal, QC scrap desteği |
| Edge | sınırlı offline/fault handling | WAL buffer, cap/drop counter, serial/Modbus/OPC-UA hardening, unit conversion |
| Connector status | probe/registry ayrımı yetersiz | internal/simulated/probe durumları, specialist capability kayıtları |
| DB pool | cancellation sonrası idle transaction | checkout guard; repository'de 300 iteration stress kaydı |
| Regression gate | 206 DB dosyası | 413/413 DB dosyası + ayrı ClamAV PASS |
| Frontend | 37 unit | 42/42 unit; ERP/CONNECT build ve tsc kayıtlı |

**Gate ayrıntısı (bağımsız çalıştırma değil):**
- Ham 413 DB dosyası sonucu: `dfb1084a5231be7f93cab0e551c0ef72f7377c4c`; no-DB 2808 passed, 1325 skipped, 20160 warnings, exit 0.
- Repository kabul raporuna göre ClamAV 1/1 (2 test), gerekli yerel servis testleri 25/25, frontend unit 42/42, tsc/build başarılı. DB discovery 414 dosya (413 + ClamAV), 1317 DB skip DB gate'te karşılanıyor; 8 servis skip açıklanmış.
- b4303eb9 ile gate warning'lerinden iki gerçek kusur (journal Decimal response, duplicate OpenAPI operation ID) düzeltilmiş; sonrasında covering tests 8/8 DB, no-DB 2810 passed, service files 18/18. Tam gate bu sonraki backend SHA'da yeniden koşulmuş değil. 91672c8 commit'i dokümantasyon.
- R003 kırmızı test AttributeError ile başlamış; yeşil test önce lease'i tutup ikinci çağrıyı başlatıyor. Gerçek timed overlap / crash/fault injection ile ek güvence gerekebilir. R009 için gerçek 1M/10M ölçümü henüz yok.
- 100 concurrent command ilk gate'de iki 500 bulmuş, command PK conflict düzeltildikten sonra gate PASS. Bu hata yeniden açılmamalı; yeni yarış senaryoları ayrı test edilmelidir.

Kanıtlar: [Final acceptance](POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md), [R001–R030 remediation CSV](POVU_INTEGRATOR_REMEDIATION_R001_R030.csv), [INT closure matrix](POVU_INTEGRATOR_INT_001_165_CLOSURE_MATRIX.csv), [Probe matrix](POVU_INTEGRATOR_PROBE_MATRIX.csv), [ham DB JSON](../../coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/db_results/db_results_20261217_140837.json), [no-DB log](../../coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/nodb_dfb1084a/nodb.log).

## 3. Önceki raporun kapanışına bağımsız yorum

| Önceki ID | Güncel değerlendirme |
|---|---|
| R001–R006 | Durable checkpoint, partial ack karantina, lease ve resume fingerprint geliştirilmiş. N001–N006 yeni run/replay/final fence ve sayaç semantiği nedeniyle koşulsuz kapanış doğru değil. |
| R007 | Target row lock ve feed history olmayan target için fallback geliştirilmiş. Çekirdek düzeltme korunmalı; command payload target ilişkisi ayrıca domain contract kapsamında test edilmeli. |
| R008–R009, R022 | Epoch, pruned watermark, snapshot lock eklenmiş. N009/N010 ve ölçek testleri açık. |
| R010–R011 | Same-event/same-version concurrency ve streaming düzeltilmiş. Farklı slot revizyonları, sırasız olay, request/cursor yaşam döngüsü N011–N013. |
| R012–R013 | Listing read-back, missing/duplicate SKU mevcut; R012 gerçekten kısmi. N014 simülatörle tamamlanabilen read-back alanlarını ayırır. |
| R014–R018, R027–R028 | Registry/probe/console/usage platformu gelişmiş. N015/N019 kalan sağlık ve cost semantiği. |
| R019 | Tenant resolution ve cumulative refund delta gelişmiş; N007/N008 finansal idempotency ve crash recovery ayrı P0 alanı. |
| R020 | Gerçek fiscal acceptance guard gelişmiş; KRA credit note ve duplicate kodları açık. N018 scheduler tarafı. |
| R021 | FIFO/cost/journal geliştirilmiş. Lot bazlı costing/adjustment domain eşdeğerliği mevcut testler ve iş kuralına göre korunmalı. |
| R023–R026 | PII, preview, edge, utility iyileştirmeleri mevcut; N005/N016/N017 kalan uç durumlar. PDF sandbox, gerçek edge hardware açık. |
| R029–R030 | Büyük DB gate ve current-open-work düzeni var. Son SHA, gerçek performans/cihaz/persona gate eksik; N020. |

Kapanış CSV'sindeki 165 önceki INT ve G satırları geçmişi koruyan kayıt olarak kalmalı; sırf yeni audit yapıldı diye kapanmış tüm maddeler tekrar açılmamalı. Yeni bulgu ID'leri **INT-N001–N020** olarak ayrıdır.

## 4. Yeni bulgular ve test planı

**Öncelik açıklaması:** P0 finansal/veri bütünlüğü kritik; P1 önemli güvenilirlik, yetki veya işlev açığı; P2 semantik/raporlama/operasyon. Her madde güncel main'e göre bağımsız yeniden doğrulanmalı. Özellikle risk olarak işaretlenmiş iddialar testle doğrulanmadan kesin kusur diye sayılmamalı.

| ID | Öncelik | Konu |
|---|---|---|
| INT-N001 | P0 | Karantinaya alınan outbound run yeni batch ile yeniden gönderilebilir |
| INT-N002 | P0 | Replay eski hedef fingerprint'ini yeni hedefle değiştiriyor |
| INT-N003 | P0 risk | Inbound commit ve final completion için lease fencing tam değil |
| INT-N004 | P1 | Rollback eski güvenlik sınırları dışında kalıyor |
| INT-N005 | P1 | Durable batch için full payload saklanmadan dış çağrı yapılması mümkün |
| INT-N006 | P1 | sent hâlâ tam onay sayısını değil HTTP delivered sayısını tutuyor |
| INT-N007 | P0 | Bir ödeme için ikinci kısmi iade muhasebe fişini tekrar kullanabilir |
| INT-N008 | P0 risk | Refund approval crash recovery ve payment/refund lock sırası |
| INT-N009 | P1 | Feed maintenance ve snapshot creation ters advisory lock sırasına sahip |
| INT-N010 | P1 | Epoch'suz ack hâlâ eski feed'i kabul edebilir; manifest okuma sayılıyor |
| INT-N011 | P1 risk | Brand Vault farklı revizyonların paralel onayı ve ambalaj slot kimliği |
| INT-N012 | P1 | Vault retire/publish sırasız teslim ve stale request echo |
| INT-N013 | P1 | Vault polling state ve mismatch yaşam döngüsü |
| INT-N014 | P1 | Remote read-back yalnız SKU listing; eşlemeye ait yanlış ve fazla SKU riski |
| INT-N015 | P1 | FormuLab/PackLab konsol HEALTHY okuma zamanına dayanıyor |
| INT-N016 | P1 | Edge collector kimliği ve cihaz yetkilendirmesi server-side doğrulanmıyor |
| INT-N017 | P1 risk | Kümülatif utility ölçümleri parallel ingest ve geç gelen okumalar |
| INT-N018 | P1 | eTIMS retry kuyruğunda head-of-line blocking ve belirsiz remote outcome |
| INT-N019 | P2 | Cost dedup actual/estimated düzeltme yolunu bloke edebilir |
| INT-N020 | P1 | Son SHA üzerinde final acceptance kapsamı |

### INT-N001 | P0 | Karantinaya alınan outbound run yeni batch ile yeniden gönderilebilir

**Kanıt düzeyi:** Koddan doğrudan görülen eksik koruma; mali etkisi hedef davranışına bağlı.

**Gözlem:** R001 düzeltmesi kısmi ack'te QUARANTINED durumunu checkpoint'te kalıcılaştırıyor. Bu önemli ve doğru bir düzeltme. Ancak _pending_out_run yalnız RUNNING/RETRY_PENDING ve next_retry_at != NULL durumlarını arıyor. claim_due da aynı iki statüyü filtreliyor. Örnek: bir chunk 500 satırdan 300'ünü uygular, ERP karantinaya alır ve cursor'u chunk'ın önünde tutar. Sonraki scheduled/manual run eski 500 satırı yeni UUID batch ve yeni idempotency key ile gönderebilir; hedefin yalnız batch key ile dedup yaptığı senaryoda 300 satır tekrar uygulanır. Bu, karantinanın run düzeyinde kalıp sync definition seviyesinde yürütmeyi durdurmamasıdır. R001'in önceki crash testi bu yeni run yolunun güvenliğini kanıtlamaz.

**Düzeltme ve kabul testi:** Çözümlenmemiş karantina varken aynı export aralığına yeni otomatik/manual batch açma; explicit, yetkili reconciliation ile kabul edilen/edilmeyen satırları belirle. Hedef row-level idempotency yoksa güvenli resend şartını belgeleyip zorunlu kıl. Karantina çözümü/iptali denetim izli olsun. Partial ack, 202, ack false ardından tick, manuel run ve replay; hedefin uygulama sayısını ölç. Retry exhausted veya timeout ile belirsiz sonlanan FAILED/PARTIAL_SUCCESS run'lara da aynı belirsizlik kuralını uygula.

**Kaynaklar:** [backend/app/services/data_sync_service.py L796-L840](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L796-L840), [backend/app/services/data_sync_service.py L870-L923](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L870-L923), [backend/app/services/data_sync_service.py L1316-L1343](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L1316-L1343), [backend/tests/test_m60_g3_sync_engine_db.py L1101-L1248](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/tests/test_m60_g3_sync_engine_db.py#L1101-L1248).

### INT-N002 | P0 | Replay eski hedef fingerprint'ini yeni hedefle değiştiriyor

**Kanıt düzeyi:** Doğrudan kod davranışı; yetkisiz hedefe aktarım senaryosu test edilmeli.

**Gözlem:** R005 resume_out için fingerprint kontrolü eklemiş. Fakat replay_out eski input'u okuyup yeni batch üretirken source.mapping_snapshot içindeki target_fp'yi güncel _target_fp(sync) ile üzerine yazıyor; eski fingerprint karşılaştırılmıyor. Replay endpoint'i güncel mapping ile _may_run kontrolü yapıyor. Replay'in kendisi eski payload'ı başka bir hedefe gönderebilir; eski RUNNING/RETRY_PENDING run varken de _pending_out_run korumasını kullanmıyor. Yeni batch ID bir kasıtlı replay için normal olabilir, fakat hedef değişikliği veya hâlâ bekleyen önceki aktarımın yeniden gönderilmesi açık kullanıcı kararı olmadan yapılmamalı.

**Düzeltme ve kabul testi:** Replay için source run'ın orijinal yön/target/mapping/options/config referansını ve destination identity'yi doğrula; legacy fingerprint yoksa açık karara yönlendir. Mevcut batch resume/reconciliation ile yeni kasıtlı aktarımı ayrı API eylemleri yap. Secret rotation ile tenant/account/URL değişikliğini ayır. Hedef değişikliği, yetki daralması ve bekleyen batch ile replay testleri.

**Kaynaklar:** [backend/app/services/data_sync_service.py L1040-L1059](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L1040-L1059), [backend/app/services/data_sync_service.py L927-L961](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L927-L961), [backend/app/api/v1/endpoints/data_sync.py L233-L260](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/api/v1/endpoints/data_sync.py#L233-L260), [backend/app/services/data_sync_service.py L58-L85](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L58-L85).

### INT-N003 | P0 risk | Inbound commit ve final completion için lease fencing tam değil

**Kanıt düzeyi:** Kodda eksik fencing görülüyor; gerçek transaction yarışı testi gerekli.

**Gözlem:** run_in lease context'ine giriyor fakat token'ı _run_in'e iletmiyor. _checkpoint outbound checkpoint'lerinde token eşleşmesini kontrol ediyor. release_sync_lease ve complete_lease koşullu UPDATE çalıştırıyor ama sıfır etkilenen satırı hata olarak ele almıyor. _leased başarılı body sonrası release çağırır; body'nin iş verileri başka bir transaction ile commit edilir. Heartbeat aksar ve worker lease'i kaybederse, özellikle uzun inbound işlem veya son OUT checkpoint'ten final status/watermark commit'ine kadar geçen sürede eski worker'ın sonuçları commit etmesi olasılığı var. Eski token'ın ikinci lease'i silmemesi, eski worker'ın domain verisini commit edemediğini tek başına kanıtlamaz.

**Düzeltme ve kabul testi:** Final IN/OUT, replay, resume, rollback ve scheduled completion için aynı transaction'da token doğrulama/fence. Zero-row release/complete durumunu LeaseLost olarak ele al; stale transaction rollback. Her external chunk'tan önce ownership kontrolü, gerekirse receiver-side fencing. Heartbeat failure, event-loop stall, forced expiry/takeover, stale worker completion ve old/new worker ters commit sırası testleri.

**Kaynaklar:** [backend/app/services/data_sync_service.py L439-L449](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L439-L449), [backend/app/services/data_sync_service.py L1107-L1173](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L1107-L1173), [backend/app/services/data_sync_service.py L1369-L1411](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L1369-L1411), [backend/tests/test_m60_g3_sync_engine_db.py L1249-L1337](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/tests/test_m60_g3_sync_engine_db.py#L1249-L1337).

### INT-N004 | P1 | Rollback eski güvenlik sınırları dışında kalıyor

**Kanıt düzeyi:** Koddan doğrudan görülen davranış; kullanım kapsamı doğrulanmalı.

**Gözlem:** rollback sync lease almıyor; run.before içindeki kayıtları değiştiriyor, tüm SyncState satırlarını siliyor ve ROLLED_BACK yapıyor. OUT run için remote yan etkiyi geri alacak bir işlem yok. Deactivation before kaydı yalnız values.is_active=true içeriyor; rollback'teki after kontrolü boş olduğunda sonradan yapılan aktivasyon değişikliği ayırt edilmiyor. Rollback ile yeni IN run aynı sync üzerinde yarışabilir. OUT rollback SUCCESS/PARTIAL_SUCCESS için yanlışlıkla başarılı rollback izlenimi verebilir.

**Düzeltme ve kabul testi:** OUT için unsupported veya açık compensation flow. IN rollback'i ortak lease ve satır bazlı OCC ile koru; deactivation sonrası fingerprint/after state kaydet; rollback atlanan satırları ve kısmi rollback durumunu dürüst göster. Yeni sync + rollback eşzamanlılığı, reactivation sonrası rollback, outbound rollback testleri.

**Kaynaklar:** [backend/app/services/data_sync_service.py L631-L682](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L631-L682), [backend/app/services/data_sync_service.py L600-L630](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L600-L630), [backend/app/api/v1/endpoints/data_sync.py L218-L231](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/api/v1/endpoints/data_sync.py#L218-L231).

### INT-N005 | P1 | Durable batch için full payload saklanmadan dış çağrı yapılması mümkün

**Kanıt düzeyi:** Kaynakta görülen eksik koşul; boyut sınırı senaryosu.

**Gözlem:** store_input 5000 üstündeki payload'ı gzip olarak tutuyor; row/byte cap aşılırsa input_truncated=true. _make_out_run bu sonucu kontrol etmiyor ve _run_out ilk checkpoint sonrası payload'ı gönderiyor. Crash sonrası load_input truncated run'ı haklı olarak reddeder, ancak dış sistemde bir bölüm uygulanmış olabilir. Mevcut export limitleri bu durumun frekansını düşürür fakat büyük alanlı kayıtlarla byte cap senaryosu ayrıca denenmelidir. Run input retention, çözülmemiş QUARANTINED run'ların girdisini de süresi dolunca silebilir.

**Düzeltme ve kabul testi:** OUT delivery başlamadan exact payload recoverability şartı; bounded chunk/outbox storage; çözülmemiş karantina için korumalı retention veya kanıtlı purge politikası; storage cap ve process kill testleri.

**Kaynaklar:** [backend/app/services/data_sync_service.py L90-L142](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L90-L142), [backend/app/services/data_sync_service.py L796-L825](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L796-L825), [backend/app/services/data_sync_service.py L846-L856](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L846-L856).

### INT-N006 | P1 | sent hâlâ tam onay sayısını değil HTTP delivered sayısını tutuyor

**Kanıt düzeyi:** Doğrudan tutarsız sayaç ve ack semantiği.

**Gözlem:** _tally içinde sent=delivered; delivered başarılı HTTP chunk'ın bütün satırlarıdır, acknowledged daha düşük olabilir. Bu nedenle R006 matrisi 'yalnız onaylı satırlar' derken kod ve docstring farklı semantik kullanıyor. _ack_count ayrıca 202 gövdesindeki accepted=true değerini tüm satırlar uygulanmış şeklinde yorumlayabilir; accepted ile applied aynı değil. 200/201/204 implicit ack sözleşme tercihidir; generic hedefte business-error gövdesi veya yanlış tipte ack verilince silent full acknowledgement oluşabilir.

**Düzeltme ve kabul testi:** Sent'in anlamını açık ve tutarlı kıl; applied ile transport ayrı. Async 202 için explicit applied count veya completion endpoint; malformed ack fail closed. Generic HTTP connector için ack/idempotency contract ve explicit legacy mode. Test: 202 accepted=true, malformed count, 2xx business error, partial ack UI counters.

**Kaynaklar:** [backend/app/services/data_sync_service.py L733-L779](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L733-L779), [backend/app/services/data_sync_service.py L862-L868](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/data_sync_service.py#L862-L868), [docs/audits/POVU_INTEGRATOR_REMEDIATION_R001_R030.csv](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/docs/audits/POVU_INTEGRATOR_REMEDIATION_R001_R030.csv).

### INT-N007 | P0 | Bir ödeme için ikinci kısmi iade muhasebe fişini tekrar kullanabilir

**Kanıt düzeyi:** Kaynak kodu zincirinden güçlü, somut finansal hata.

**Gözlem:** R019/A03 artık Stripe cumulative refunded_amount üzerinden yeni farkı hesaplıyor. Ancak CONFIRMED/RECONCILED CashCollection yolunda her kısmi refund _post_sales_journal(source_event='CUSTOMER_CARD_REFUND', source_id=p.id, source_ref=p.confirmation_code...) çağırıyor. sales_service._post_journal_unchecked aynı operational posting event POSTED ise mevcut JournalEntry'yi geri döndürüyor; finance_service.get_or_create_operational_posting_event idempotency key'i source_module, source_event, source_id ve optional source_line_id üzerinden üretir. Aynı ödeme için ikinci kısmi iade aynı key'i kullanır. Örnek 1000 KES, önce 200 sonra 300 refund: invoice.paid_amount ikinci kez azaltılırken ikinci 300 KES journal oluşmayabilir. Ayrıca rule bulunmadığında invoice paid_amount azalır, ancak bu blokta açık pending posting kaydı oluşturulduğu görünmüyor.

**Düzeltme ve kabul testi:** Provider refund ID veya deterministik cumulative refund transition ile her ayrı finansal hareket için benzersiz, replay-safe posting key. Refund delta, AR, bank/clearing ve payment link toplamı eşit olmalı. Missing posting rule mevcut operasyonel unposted-event politikasına bağlansın. Test: CONFIRMED ve RECONCILED collection, 2–3 kısmi refund, duplicate ve ters sıra callback, iki GL kaydı ve toplam debit/credit, closed period.

**Kaynaklar:** [backend/app/services/card_payment_service.py L617-L672](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/card_payment_service.py#L617-L672), [backend/app/services/sales_service.py L136-L166](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/sales_service.py#L136-L166), [backend/app/services/finance_service.py L325-L374](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/finance_service.py#L325-L374), [backend/tests/test_m60_g5_stripe.py L468](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/tests/test_m60_g5_stripe.py#L468).

### INT-N008 | P0 risk | Refund approval crash recovery ve payment/refund lock sırası

**Kanıt düzeyi:** Dış yan etki ve kilit sırası için test gerektiren kod riski.

**Gözlem:** decide_refund önce CardRefund, sonra CardPayment kilitliyor; refresh önce CardPayment, _reverse sonra CardRefund kilitliyor. Ters sıra gerçek deadlock üretebilir. Ayrıca Stripe.refund dış POST'u explicit idempotency key olmadan yapıyor; decision DB commit öncesi crash olursa refund sağlayıcıda oluşmuş ama ERP'de REQUESTED kalmış olabilir. İkinci approver/retry yeniden provider refund gönderebilir. Checkout adapter'ında idempotency kullanılması refund yolunu otomatik güvenli yapmaz. UNKNOWN durumunun farklı dashboard refund olaylarıyla eşleştirilmesi de refund ID yerine miktar/status temellidir.

**Düzeltme ve kabul testi:** Tutarlı payment→refund lock sırası, durable refund intent + stable provider idempotency key destekleyen adapter'lar, unknown outcome reconciliation ve provider refund ID. İşlem başarılı olup bağlantı kopması/process kill, eşzamanlı webhook + approval, pending refund ile harici başka refund, rollback ve retry testleri.

**Kaynaklar:** [backend/app/services/card_payment_service.py L715-L764](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/card_payment_service.py#L715-L764), [backend/app/services/card_payment_service.py L526-L582](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/card_payment_service.py#L526-L582), [backend/app/services/stripe_adapter.py L131-L144](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/stripe_adapter.py#L131-L144).

### INT-N009 | P1 | Feed maintenance ve snapshot creation ters advisory lock sırasına sahip

**Kanıt düzeyi:** Kaynak kodundan açık lock-order riski.

**Gözlem:** maintain önce sequence_pending, sonra prune çağırıyor. sequence_pending pending event olduğunda sync_feed şirket lock'unu tutuyor; prune _snapshot_lock alıyor. create_snapshot ise önce _snapshot_lock, sonra sequence_pending alıyor. Pending event olduğunda A maintenance feed lock tutarken B snapshot lock tutup feed lock bekleyebilir; A da snapshot lock bekler. PostgreSQL deadlock detector bir transaction'ı iptal edebilir. Önceki snapshot/prune testi yalnız bu iki işlemi kapsıyorsa maintain tam yolu kanıtlanmış değildir.

**Düzeltme ve kabul testi:** Tek global lock sırası (örneğin snapshot→feed her path için veya tasarıma uygun tek lock), transaction scope ve timeout. İki gerçek DB session, pending event, barrier ile maintenance vs create_snapshot; tekrar stres testi ve deadlock recovery.

**Kaynaklar:** [backend/app/services/ecosystem_feed.py L263-L270](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/ecosystem_feed.py#L263-L270), [backend/app/services/ecosystem_feed.py L184-L227](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/ecosystem_feed.py#L184-L227), [backend/app/services/ecosystem_feed.py L314-L339](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/ecosystem_feed.py#L314-L339).

### INT-N010 | P1 | Epoch'suz ack hâlâ eski feed'i kabul edebilir; manifest okuma sayılıyor

**Kanıt düzeyi:** Doğrudan kalan protokol boşluğu.

**Gözlem:** R008 cursor verildiğinde epoch doğrular ve restore'da read/ack sıfırlar. Fakat AckIn.cursor Optional; ack içinde if cursor koşulu nedeniyle cursor olmadan epoch doğrulanmaz. Restore sonrası istemci yeni feed'in bir kısmını okuduğunda, eski sequence-only gecikmiş ack yeni head/handed sınırı içindeyse kabul edilebilir. create_snapshot endpoint'i yalnız manifest döndürüldüğünde last_feed_sequence'i as_of_sequence'e çıkarır; snapshot sayfaları henüz indirilmemiş olabilir. Ayrıca cursor base64 olup imzalı değildir; feed read arbitrary cursor'ı kabul eder. Bu, güvenilir service account'un beyanına dayalı bir protokoldür, uygulanmış verinin kriptografik kanıtı değil.

**Düzeltme ve kabul testi:** Epoch-aware ack'i restore sonrası zorunlu yap veya sürümlü güvenli transition; snapshot completion + cursor ack. Read/handed ve applied'i ayrı tut; intentional fast-forward politikası belgele; scope'ları koru. Sequence-only delayed ack, restore+new read, manifest-only ack, stale feed response vs restore testleri. FormuLab/PackLab contract geriye uyumluluğu ve onayı gerektirir.

**Kaynaklar:** [backend/app/services/ecosystem_feed.py L91-L137](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/ecosystem_feed.py#L91-L137), [backend/app/api/v1/endpoints/ecosystem_sync.py L57-L115](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/api/v1/endpoints/ecosystem_sync.py#L57-L115), [backend/tests/test_m60_g2_feed_db.py L225](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/tests/test_m60_g2_feed_db.py#L225).

### INT-N011 | P1 risk | Brand Vault farklı revizyonların paralel onayı ve ambalaj slot kimliği

**Kanıt düzeyi:** Kaynak kodu ile desteklenen concurrency/ordering açığı.

**Gözlem:** R010 aynı version row'unu retire/approve karşısında kilitliyor. Ancak farklı iki pending version için ayrı row lock alınır; same_slot sorgusu active olanları değiştiriyor fakat slot-level lock yok. İlk active sürüm yoksa iki işlem de active bulmadan kendi sürümünü active yapabilir. same_slot ayrıca sku/kind/slot ile tanımlı; packaging_item_code bu predicate'te yok, farklı ambalajların aynı slot kimliğinde birbirini supersede etme riski var (iş kuralına göre doğrulanmalı). Mevcut 20270115_0200 migration yalnız company_id+vault_version_id uniqueness tanımlıyor; güncel migration chain'de slot unique olup olmadığı ayrıca kontrol edilmelidir.

**Düzeltme ve kabul testi:** Tenant + asset identity/packaging identity + slot bazında serialize ve DB invariant, deterministic revision policy. Aynı slota iki farklı version parallel approve (önceden active yok/var), farklı packaging code ve null SKU/slot testleri.

**Kaynaklar:** [backend/app/services/brand_vault_service.py L378-L399](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L378-L399), [backend/alembic/versions/20270115_0200_brand_vault_connector.py](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/alembic/versions/20270115_0200_brand_vault_connector.py), [backend/app/models/m60_brand_vault.py](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/models/m60_brand_vault.py), [backend/tests/test_m60_brand_vault_db.py L663](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/tests/test_m60_brand_vault_db.py#L663).

### INT-N012 | P1 | Vault retire/publish sırasız teslim ve stale request echo

**Kanıt düzeyi:** Kaynak kodu davranışı; event sıralama testi gerekli.

**Gözlem:** ingest_event unknown version retire için unknown_version dönüyor ve tombstone kaydetmiyor. Daha yeni retire webhook önce, daha eski published webhook sonra gelirse geçici yanlış pending_approval oluşabilir; poller catch-up bunu düzeltse bile arada ERP onayı alınabilir. _ingest_request seq parametresini almıyor; rejected durumunu eski in_progress/delivered echo'su tekrar açabilir, delivered_version_id ve push_pending her echo'da güncelleniyor. decide_request row lock kullanmıyor ve dış PATCH ile yerel commit ayrı. Aynı version duplicate race düzeltmesi bu farklı senaryoları kapsamaz.

**Düzeltme ve kabul testi:** Unknown retire için version tombstone veya authoritative read-back; event sequence/version ile monoton request state; local manager kararları ile remote redelivery'yi ayır; idempotent request updates ve crash reconciliation. Stale publish/retire, rejected→old delivered, aynı request accept/reject concurrency, poller crash testleri.

**Kaynaklar:** [backend/app/services/brand_vault_service.py L241-L316](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L241-L316), [backend/app/services/brand_vault_service.py L514-L535](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L514-L535), [backend/app/services/brand_vault_service.py L328-L358](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L328-L358).

### INT-N013 | P1 | Vault polling state ve mismatch yaşam döngüsü

**Kanıt düzeyi:** Doğrudan görülen durum ve idempotency kapsamı.

**Gözlem:** state() select→insert yapıyor; tenant için unique state row var ancak concurrent first run'da IntegrityError recovery görünmüyor. poll_feed aynı state row'u FOR UPDATE almadan cursor/last_ok_at güncelliyor; iki polling çağrısı farklı cursor seviyelerini ters sırayla commit edebilir. _mismatch yalnız fingerprint arayıp insert yapıyor, daha önce resolved aynı fingerprint'i de sürekli bastırıyor. Aynı farklılık düzelip tekrar meydana geldiğinde yeni alarm çıkmayabilir; concurrency duplicate riskini model/migration ile doğrulamak gerekir. Malformed event park yolunda ev['seq'] try dışında ve ev.get() varsayımı var; eksik seq/array event tüm feed'i engelleyebilir.

**Düzeltme ve kabul testi:** Per-company poll lock/atomic monotonic cursor, state upsert, mismatch dedup + recurrence/reopen policy, malformed event schema/dead-letter. Geçersiz sequence cursor ilerletilemiyorsa açık provider reconciliation, silent skip yok. Test: first-start race, concurrent poll, repeated resolved mismatch, malformed seq, crash.

**Kaynaklar:** [backend/app/services/brand_vault_service.py L104-L153](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L104-L153), [backend/app/services/brand_vault_service.py L328-L358](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L328-L358), [backend/alembic/versions/20270115_0200_brand_vault_connector.py](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/alembic/versions/20270115_0200_brand_vault_connector.py).

### INT-N014 | P1 | Remote read-back yalnız SKU listing; eşlemeye ait yanlış ve fazla SKU riski

**Kanıt düzeyi:** Önceki R012 kısmi kapanışının yazılım kısmı.

**Gözlem:** Shopify variants/Woo stock_keepers okunuyor, sonuç yalnız sku listesi; fields={'listing'}. Kanalın stock, fiyat, media değerleri denetlenmiyor; expected set sadece ERP mapping'ten türetiliyor. ERP'de aktif ve başka kanalda geçerli SKU, bu kanala ait beklenen kümede değilse channel-specific extra listing olarak algılanıyor mu ayrıca kontrol edilmeli. CONNECT sonucu erp_database olarak dürüst etiketlenmiş; gerçek tüketici state/son uygulama sürümü değil. Jumia için kodda read-back bulunmuyor; sağlayıcının hiç API sunmadığı dış kaynakla bağımsız doğrulanmadı.

**Düzeltme ve kabul testi:** Shopify/Woo adapter'ın zaten verdiği alanlarda observed state matrisi; mapping per variant, external SKU alias, inventory location, desteklenen fiyat/media alanları, pagination completeness; unsupported alanları açıkça göster. CONNECT read/consumer delivery evidence. Jumia resmi contract veya alternatif export kanıtı sahibi hesabına bağlı. Bu işlerin simülatörle yapılabilen kısmını commissioning'e erteleme.

**Kaynaklar:** [backend/app/services/brand_vault_service.py L686-L728](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L686-L728), [docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md), [backend/app/services/brand_vault_service.py L605-L685](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/brand_vault_service.py#L605-L685).

### INT-N015 | P1 | FormuLab/PackLab konsol HEALTHY okuma zamanına dayanıyor

**Kanıt düzeyi:** Doğrudan görülen sağlık semantiği.

**Gözlem:** R014 registry'de FORMULAB/PACKLAB/BRAND_VAULT var. Specialist health last_ok=max(last_feed_at) kullanıyor; acked_sequence, applied lag, stale ack, contract version, pending approvals ve reconciliation durumu bu helper'da değerlendirilmemiş. İstemci feed'i sürekli okuyup hiç uygulamasa da konsol olumlu olabilir. Mevcut ayrı ecosystem sync-health endpoint'i varsa veri tekrar üretmek yerine onu kullan.

**Düzeltme ve kabul testi:** Connector health ile transport/read health ve applied health ayrı; ack lag, epoch, SLA, contract pin/reconciliation ve per-service-account failure. İki FormuLab istemcisinden biri durmuş, biri sağlıklı; feed reads but no ack; pending approvals testleri.

**Kaynaklar:** [backend/app/services/integration_console_service.py L170-L184](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/integration_console_service.py#L170-L184), [backend/app/services/ecosystem_feed.py L112-L137](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/ecosystem_feed.py#L112-L137), [backend/app/api/v1/endpoints/ecosystem_sync.py L57-L90](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/api/v1/endpoints/ecosystem_sync.py#L57-L90).

### INT-N016 | P1 | Edge collector kimliği ve cihaz yetkilendirmesi server-side doğrulanmıyor

**Kanıt düzeyi:** Kaynak kodu davranışı; üretim sınırı tasarım kararı.

**Gözlem:** EdgeBatchIn.collector_id tanımlı ancak process_batch yalnız batch.items'i process_message'e geçiriyor. Config endpoint collector_id ile filtreliyor; bu filtre ingest tarafında cihaz sahipliğini doğrulamıyor. process_message unknown device için device=None ile ACCEPTED audit ve kayıt deniyor; payload'ın claimed source/template/device_code bilgileri server binding ile tutarlı mı kontrol edilmeli. Ayrıca aynı device/message ID farklı hash ile geldiğinde duplicate dönülüyor; IntegrityError tüm nedenler için duplicate kabul ediliyor (yalnız dedup uniqueness değil). Bu durum normal operasyonel hataları sessiz veri kaybına çevirebilir.

**Düzeltme ve kabul testi:** Collector credentials/scope ve device assignment doğrula, bilinmeyen/disabled cihazı explicit policy ile reddet veya review'e al. Payload hash mismatch conflict, yalnız ilgili unique violation duplicate, diğer hatalar retry/reject. Collector A→B cihazı, yanlış template, unknown device, same ID/different payload ve unrelated constraint error testleri. Fiziksel cihaz gerekmiyor.

**Kaynaklar:** [backend/app/services/edge_ingest.py L97-L139](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/edge_ingest.py#L97-L139), [backend/app/api/v1/endpoints/iot.py L393-L416](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/api/v1/endpoints/iot.py#L393-L416), [backend/app/services/edge_ingest.py L36-L56](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/edge_ingest.py#L36-L56).

### INT-N017 | P1 risk | Kümülatif utility ölçümleri parallel ingest ve geç gelen okumalar

**Kanıt düzeyi:** Kaynakta eşzamanlı önceki okuma hesap riski.

**Gözlem:** R026 unit conversion ve counter reset koruması ekliyor; A05 _recompute_following tek sonraki okumayı FOR UPDATE alıp delta'yı düzeltir. Fakat başlangıçta device/previous reading okumaları için device-level serialization görünmüyor. İki paralel farklı timestamp aynı prev değerinden tüketim hesaplayıp birbirinin henüz commit edilmemiş kaydını görmeyebilir; sonraki toplam fazla tüketim yazabilir. _recompute_following delta pozitif olduğunda eski SUSPECT/approval/anomaly state'ini yeniden hesaplamıyor; daha önce raporlanmış tüketim/maliyet posting etkileri de ayrı incelenmeli.

**Düzeltme ve kabul testi:** Device-level lock veya transaction-safe interval recalculation; Decimal precision, next reading quality ve approved historical data reconciliation, downstream posted-cost correction. İki concurrent t1/t2, out-of-order t0, reset sonrası backfill, aynı timestamp, onaylanmış utility posting testleri.

**Kaynaklar:** [backend/app/services/utility_reading_service.py L112-L235](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/utility_reading_service.py#L112-L235), [backend/app/services/utility_reading_service.py L237-L255](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/utility_reading_service.py#L237-L255), [backend/app/services/edge_ingest.py L58-L95](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/edge_ingest.py#L58-L95).

### INT-N018 | P1 | eTIMS retry kuyruğunda head-of-line blocking ve belirsiz remote outcome

**Kanıt düzeyi:** Doğrudan scheduler sorgu davranışı; finansal crash riski KRA bağımlı.

**Gözlem:** Retry queue önce tüm RETRY_PENDING satırların oldest ilk limit kadarını seçiyor; due_for_retry ancak sonra kontrol ediliyor. İlk 50 kayıt backoff'taysa daha yeni ama due olanlar işlenmez. FOR UPDATE SKIP LOCKED aynı anda iki worker'ı büyük ölçüde önlüyor; fakat KRA kabulünden sonra yerel commit öncesi process kill durumunda yeniden gönderme güvenliği sağlayıcının duplicate invoice/receipt sözleşmesine bağlı. Mevcut R020 commissioning listesi gerçek duplicate kodlarını ve credit note'u açıkça ayırıyor; yeni bulgu scheduler fairness ve durable unknown state.

**Düzeltme ve kabul testi:** Due filtresini query veya next_retry_at üzerinden uygulama, due backlog fairness, capped retries. Remote result uncertain ise idempotent retry/receipt reconciliation; KRA sözleşmesi bilinmiyorsa canlı onay yok. İlk 50 backoff, 51. due, crash after provider acceptance ve duplicate response simulator testleri.

**Kaynaklar:** [backend/app/services/etims_retry_queue.py L24-L50](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/etims_retry_queue.py#L24-L50), [backend/app/services/etims_oscu.py](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/etims_oscu.py), [docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/docs/audits/POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md).

### INT-N019 | P2 | Cost dedup actual/estimated düzeltme yolunu bloke edebilir

**Kanıt düzeyi:** Kaynak kodu ve rapor semantiği.

**Gözlem:** record_cost unique (company,connector,source,reference) ile ON CONFLICT DO NOTHING. Aynı bill reference önce estimated sonra actual gelirse yeni actual atlanabilir; aynı provider reference farklı iş olaylarına aitse uygun canonical ID gerekebilir. cost_report totals actual+estimated birlikte topluyor; by_source basis ayrımı var ama toplamın anlamı ayrıca gösterilmeli. unmetered_connectors statik cap.status kullanıyor, enable override olan connector'ı liste dışı bırakabilir. record_cost_detached record_cost sonucunu dönmek yerine başarılı transaction için her durumda True döndürüyor.

**Düzeltme ve kabul testi:** Actual correction/upsert veya immutable adjustment ledger, estimated/actual ayrı totals ve açık combined estimate; active effective status; duplicate-result semantiği. Provider actual cost invoice reconciliation için hesap gerektiğini ayrı belirt. Estimate→actual, duplicate, refund/credit, currency, enabled connector testleri.

**Kaynaklar:** [backend/app/services/integration_usage_service.py L67-L152](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/integration_usage_service.py#L67-L152), [backend/app/services/connector_enablement.py](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/backend/app/services/connector_enablement.py).

### INT-N020 | P1 | Son SHA üzerinde final acceptance kapsamı

**Kanıt düzeyi:** Kabul kanıtı ve açıklık; kod hatası olarak sayılmamalı.

**Gözlem:** 413 DB dosyasının ham sonuç JSON'u dfb1084a SHA'sına ait; 2808 passed/1325 skipped no-DB log'u görüldü. Son b4303eb9 üç backend endpoint değişikliği için 8 DB dosyası, 2810 no-DB ve 18 servis testi kaydı var; tam gate tekrarlanmadığı açıkça raporlanmış. R009 1M/10M EXPLAIN/performance, R003 gerçek timed race, M52 persona, M53–55 CONNECT, M57 three-app, gerçek sunucu/cihaz/provider kabulü açık. 100 concurrent command ilk gate'de 2 hata vermiş, düzeltme sonrası gate başarılı. Önceki 206 DB file'dan 413+ClamAV'a geçiş kayda değer. Yeni birleştirilmiş gate tüm düzeltmelerden sonra gerekli.

**Düzeltme ve kabul testi:** Yeni denetimin doğrulanmış kusurlarını kapatıp tek frozen SHA'da tam gate; test discovery manifest, skip mapping, warning sınıflaması, migrations, frontend/CONNECT, actual local service transports ve eşzamanlılık stres testleri. Fiziksel kabulü yazılım gate'i ile eşitleme.

**Kaynaklar:** [docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md), [docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/docs/audits/POVU_INTEGRATOR_FINAL_ACCEPTANCE_TR.md), [coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/db_results/db_results_20261217_140837.json](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/db_results/db_results_20261217_140837.json), [coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/nodb_dfb1084a/nodb.log](https://github.com/Sekiph82/fmcg-erp-system/blob/91672c8153964987c177af1acbdcfe4b9cdfc894/coordination/milestones/M60/evidence/r_audit_20261217/r029_gate/nodb_dfb1084a/nodb.log).

## 5. Sahip kararıyla kapsam dışında kalan ve canlıya bağlı işler

[Commissioning listesi](POVU_INTEGRATOR_REMAINING_COMMISSIONING_TR.md) ve [owner checklist](POVU_OWNER_CHECKLIST_20261216_TR.md) korunmalıdır. Dinamik plugin yükleme, generic OpenAPI generator, visual workflow designer, conditional/chaining engine, field lineage, generic XML/SOAP ve kapsam dışı CRM connector'ları yeniden açılmamalıdır.

Gerçek banka ve KRA eTIMS yolu, hesap bilgileri, KEBS izinleri, fabrika cihaz protokolleri, gerçek telefon/ağ, gerçek specialist sunucuları, canlı ödeme/e-ticaret/mesajlaşma hesapları sahip/commissioning bağımlılıklarıdır. KRA duplicate kodu ve credit note spesifikasyonu gerçek sağlayıcıyla teyit edilmelidir; dış kaynak doğrulaması bu denetimin kapsamında yapılmadı. Jumia read-back kapsamı resmi sözleşme/hesapla doğrulanmalı. PDF iframe sandbox tarayıcı sınırı güvenli download-only veya ayrı origin gibi mevcut mimariye uygun çözümle değerlendirilmelidir.

Bunlar, yerel testle çözülebilecek N001–N019 yazılım görevlerinin beklemesine gerekçe değildir. Gerçek provider idempotency ve physical edge acceptance olmadan end-to-end exactly-once / no-data-loss garantisi verilmemelidir.

## 6. Öncelikli uygulama planı (Claude Code)

**Faz 1: Finansal ve outbound veri bütünlüğü.** N007/N008 refund ledger + durable intent; N001/N002 karantina/replay; N003 stale-worker fencing. Önce kırmızı test, sonra düzeltme. Bu beş madde için güçlü negatif ve eşzamanlılık kanıtı olmadan production-ready demeyin.

**Faz 2: Sync/feed reliability.** N004–N006, N009/N010, N018. Ortak transaction/lease/fencing politikasını mevcut motor içinde tamamla; yeni entegratör oluşturma.

**Faz 3: Vault ve specialist mutabakatı.** N011–N015. Slot idempotency, out-of-order event, request/cursor state, gerçek read-back, applied health.

**Faz 4: Edge, utility ve metering.** N016/N017/N019. Device binding, duplicate hash, interval doğruluğu, cost adjustment. Fiziksel commissioning dışındaki testleri simülatör/yerel DB'de tamamla.

**Faz 5: Final gate (N020).** Tüm doğrulanmış düzeltmeler birleşince tek SHA'da full local gate, 100+ command concurrency, true timed race/fault injection, migration parity, frontend/CONNECT, skip inventory, 1M/10M feed performance (ölçek mümkün değilse gerçekçi sınırı ve ölçüm yöntemini dürüst kaydet). Canlı onaylar ayrı.

### Çalışma kuralları

1. Güncel main ile yerel klasörü güvenli eşitle; repository talimatlarını oku; kullanıcı değişikliklerini koru.
2. N001–N020'yi kaynak ve test bazında bağımsız doğrula. Her maddeye CONFIRMED_BUG / CONFIRMED_RISK / PARTIAL_SCOPE / TEST_GAP / INVALID_FINDING / OWNER_OR_LIVE_REQUIRED gibi doğrulama sınıfı ver. Raporu değişmeden tarihsel kanıt olarak sakla.
3. Önceki yeşil testleri ve R düzeltmelerini geri alma. Mevcut domain services, contract 1.8.0, ERP authoritative stock/price/BOM, Vault brand assets, specialist onay sınırlarını koru. Geriye uyumluluk gerekiyorsa specialist ekipleri bilgilendir.
4. P0 öncelikli, bağımsız işler paralel. Reproducing test, source fix, green test ve exact commit kaydı. Sırf raporda geçiyor diye gereksiz feature geliştirme.
5. GitHub Actions kullanma veya tetikleme. Yerel test ve gate. Simulator/local service kanıtını canlı provider kabulü olarak raporlama.
6. TASKS.md'deki Current Open Work ve yeni görevleri güncelle; tarihsel R matrisi ile yeni N matrisi arasında izlenebilirlik kur. Commit/push, ardından main eşitliğini doğrula. Gerçek owner/live bağımlılığı dışında bütün doğrulanabilir yazılım işleri kapanana kadar devam et.
7. Yeni teslimler: `docs/audits/POVU_INTEGRATOR_REMEDIATION_N001_N020.csv`, `docs/audits/POVU_INTEGRATOR_THIRD_ACCEPTANCE_TR.md`. Her satırda ID, priority, verdict, source SHA/path/lines, reproducer, red/green evidence, fix SHA, remaining, acceptance status. Var olan commissioning listesini sadece doğrulanmış yeni bağımlılıklarla güncelle.
8. Final kabul: N maddelerinin doğrulanmış kusurları ve regresyonları kapanmış, yeni gate başarılı, gerçek dünya kabulü eksikleri ayrı listede. False/abartılı bulgu gerekçeyle kapanabilir; [x] tek başına yeterli değil.

## 7. Teknik olgunluk ve sınırlar

Önceki bağımsız değerlendirme 8,42/10 idi. Uygulayıcı kabul raporu R düzeltmeleri sırasında başka bir salt-okuma ajanının **9,1/10** puanını bildiriyor (üç ek düzeltmeden önce). Bu rapor, yeniden ölçülmemiş bir puanla kesin üretim onayı vermek yerine şu ayrımı yapar:

- **Kaynak kodu ve test olgunluğu:** belirgin ilerleme, geniş DB gate, gerçek yerel servis testleri ve red→green kanıtlar. Mimari korunmalı.
- **Veri bütünlüğü ve finansal güvenilirlik:** N001/N002/N003/N007/N008 öncelikli. Özellikle muhasebe fişi ve invoice paid_amount mutabakatı yapılmadan finansal production gate verilmemeli.
- **Performans ve operasyon:** ölçülmemiş gerçek fabrika yükü, yüksek feed geçmişi ve cihaz kesintileri; ayrı kabul şartları.
- **Canlı operasyon:** henüz doğrulanmadı; registry live_verified=false kaydı doğru korunmalı.

**Nihai karar:** Önceki düzeltmeler büyük oranda işlevsel kod ve yerel test kanıtıyla destekleniyor. Yeni denetim, önceki raporun yalnız tekrarından ibaret değildir: birbirine bağlanan terminal durumlar, yeni batch, transaction fencing, kısmi refund posting ve çoklu worker iş kuralları üzerinden yeni hata senaryoları gösterir. Entegratör yeniden yazılmamalı; doğrulanmış kusurlar kapatılmalı ve kalan commissioning işleri gerçek ortamda kabul edilmelidir. Denetçi uygulama kodunu veya TASKS.md'yi değiştirmemiş, testleri kendi ortamında çalıştırmamıştır.
