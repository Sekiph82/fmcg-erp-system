"""R23-14: proves the S3 test endpoint really enforces SigV4. Runs only with M51_S3_TEST_ENDPOINT; a wrong secret key
must be rejected with 403 SignatureDoesNotMatch and the right one accepted (so the S3 storage flow tests cannot pass
against a server that ignores signatures)."""
import os

import pytest

from app.services.m51_s3 import S3Client, S3Error

pytestmark = pytest.mark.skipif(not os.environ.get("M51_S3_TEST_ENDPOINT"), reason="requires a local S3 server (M51_S3_TEST_ENDPOINT)")


@pytest.mark.asyncio
async def test_sigv4_enforced_wrong_secret_rejected():
    ep, key, secret = os.environ["M51_S3_TEST_ENDPOINT"], os.environ["M51_S3_TEST_KEY"], os.environ["M51_S3_TEST_SECRET"]
    good = S3Client(ep, "m51-sigv4-probe", key, secret, retries=0)
    await good.create_bucket()
    await good.put("probe.bin", b"x")
    bad = S3Client(ep, "m51-sigv4-probe", key, secret + "WRONG", retries=0)
    with pytest.raises(S3Error) as e:
        await bad.put("probe2.bin", b"x")
    assert e.value.status == 403 and e.value.code == "SignatureDoesNotMatch"
    with pytest.raises(S3Error) as e2:
        await S3Client(ep, "m51-sigv4-probe", "AKIANOSUCHKEY0000000", secret, retries=0).head("probe.bin")
    assert e2.value.status == 403
    await good.delete("probe.bin")
