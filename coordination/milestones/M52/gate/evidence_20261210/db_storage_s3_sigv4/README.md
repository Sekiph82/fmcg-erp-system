# R23-14 storage S3 tests against a SigV4-enforcing server

Service: moto 5.2.7 `moto_server` with IAM auth enforcement (`INITIAL_NO_AUTH_ACTION_COUNT=3`, so after 3 bootstrap IAM calls
every request is authenticated and its SigV4 signature verified), 127.0.0.1:9011. MinIO images remain unpullable (Docker Hub
denied, quay.io 401). Bootstrap: IAM user + s3:* policy + access key created via boto3 (synthetic; key/secret not recorded).

Enforcement proof: `backend/tests/test_m51_s3_sigv4_enforcement.py` asserts the right secret works and a wrong secret gets
403 `SignatureDoesNotMatch` (and an unknown access key 403). Result: `sigv4_enforcement_pytest.txt` (1 passed).
Control: same test against plain moto (no auth) fails - `control_plain_moto_pytest.txt`, showing the earlier moto run on 9010 did not verify signatures.

Commands:
- `moto_server -H 127.0.0.1 -p 9011` with env INITIAL_NO_AUTH_ACTION_COUNT=3
- env M51_S3_TEST_ENDPOINT/KEY/SECRET, GATE_S3_SERVICE=<description>
- `GATE_OUT_DIR=<this dir> python coordination/milestones/M48/gate/run_all_db_tests.py --template m62_tmpl --only test_m51_s01_t010_storage`
- `pytest backend/tests/test_m51_s3_sigv4_enforcement.py`

Result: test_m51_s01_t010_storage.py 5 passed (s3 flow incl. multipart, none skipped); db_results_*.json/.md record `s3_service`.
Git SHA at run: a68f3229 (+ uncommitted test/runner change in the commit that adds this directory).
