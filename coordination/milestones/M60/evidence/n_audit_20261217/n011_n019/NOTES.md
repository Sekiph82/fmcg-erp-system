# INT-N011..N017, N019 evidence (2026-12-17)

- `red_old_code.log`: the new tests on the code at b536d62f (no new migrations, template m73_tmpl). Every new test fails for its
  reason: second approval did not wait (N011), retire answered `unknown_version` (N012), cursor moved back (N013), nothing raised
  (N014), FormuLab HEALTHY (N015), cost upsert missing (N019), another collector accepted (N016), second meter reading did not
  wait (N017). The first N014 run failed on a missing warehouse in the test itself; the test was fixed and re-run red (same log).
  The last part is the re-run of N011/N013 after their test helpers changed.
- `migration_up_down_up.log`: 20270128_0350 + 20270129_0360 upgrade / downgrade to 20270127_0340 / upgrade, with duplicate rows
  seeded before the second upgrade (three active versions of one slot, three open copies of one difference, two readings of one
  meter at one time): one of each is left, the others superseded / resolved / REJECTED. Then m74_tmpl (fresh) and m74l_tmpl
  (lineage) built at 20270129_0360.
- `schema_parity_m74.json`: fresh vs lineage, 0 differences beyond the 20 accepted unique shapes (same as before).
- `green_files.log`: first part is the first full run of the three changed DB files, where two existing Brand Vault tests failed
  (a deliberate Vault reactivation of an old revision was refused; an `accept_erp` difference was raised again). The rules were
  narrowed (an older revision is refused only when the Vault's last word on a newer approved one came later; only `fix_in_source`
  differences are raised again) and the second part is the re-run: 16/16.
- `green_x3.log`: the eight new tests three times each.
- `covering_db_files.log` + `db_results*/`: 18 covering DB files on m74_tmpl. `test_m17_s02_t005_mqtt_db` failed in the first
  run because the local Mosquitto broker was not running; it passed after the broker was started (second part).
