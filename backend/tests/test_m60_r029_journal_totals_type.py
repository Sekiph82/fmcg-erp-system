"""M60 INT-R029 gate warning (Pydantic serializer): a journal entry without lines got int 0 totals, so the API answered a JSON
number for it and a decimal string for every other entry. No database needed."""
import uuid
import warnings
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace


def test_journal_entry_without_lines_has_decimal_totals():
    from app.api.v1.endpoints.finance import _build_journal_detail
    entry = SimpleNamespace(id=uuid.uuid4(), entry_no="JE-POVU-0001", entry_date=date(2026, 12, 17), description="POVU opening entry",
                            source_module=None, source_ref=None, is_posted=False, posted_at=None, created_at=datetime.now(timezone.utc),
                            lines=[])
    r = _build_journal_detail(entry)
    assert isinstance(r.total_debit, Decimal) and isinstance(r.total_credit, Decimal)
    with warnings.catch_warnings():
        warnings.simplefilter("error")                      # the serializer warning is now an error
        out = r.model_dump(mode="json")
    assert out["total_debit"] == out["total_credit"] == "0"
