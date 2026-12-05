from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.pos import POSSessionStatus, POSPaymentMethod, POSSaleStatus


class POSSaleLineCreate(BaseModel):
    product_id:  uuid.UUID
    qty:         Decimal
    unit_price:  Decimal
    discount_pct: Decimal = Field(Decimal("0"), ge=0, le=100)
    discount_amount: Decimal = Field(Decimal("0"), ge=0)   # M56.S02.T001 fixed discount for the whole line
    tax_rate:    Decimal = Decimal("16")


class POSSaleLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id:           uuid.UUID
    line_no:      int
    product_id:   uuid.UUID
    product_name: Optional[str] = None
    product_sku:  Optional[str] = None
    qty:          Decimal
    unit_price:   Decimal
    discount_pct: Decimal
    discount_amount: Decimal = Decimal("0")
    returned_qty: Decimal = Decimal("0")
    tax_rate:     Decimal
    line_total:   Decimal


class POSPaymentIn(BaseModel):
    method: Literal["CASH", "MPESA", "CARD"]
    amount: Decimal = Field(gt=0)
    reference: Optional[str] = Field(None, max_length=100)
    mpesa_transaction_id: Optional[uuid.UUID] = None   # a SUCCESS STK push started with POST /pos/mpesa/stk


class POSPaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    method: str
    amount: Decimal
    reference: Optional[str] = None


class POSSaleCreate(BaseModel):
    customer_id:    Optional[uuid.UUID]   = None
    payment_method: POSPaymentMethod      = POSPaymentMethod.CASH
    amount_paid:    Optional[Decimal]     = None
    mpesa_ref:      Optional[str]         = None
    notes:          Optional[str]         = None
    lines:          List[POSSaleLineCreate]
    payments:       Optional[List[POSPaymentIn]] = None   # M56.S02.T001 tenders; several = SPLIT
    held_sale_id:   Optional[uuid.UUID]   = None          # completing a held cart keeps its prices


class POSHoldCreate(BaseModel):
    customer_id: Optional[uuid.UUID] = None
    notes:       Optional[str] = None
    lines:       List[POSSaleLineCreate]


class POSReturnLine(BaseModel):
    line_id: uuid.UUID
    qty:     Decimal = Field(gt=0)


class POSReturnCreate(BaseModel):
    lines:  Optional[List[POSReturnLine]] = None   # None = everything not yet returned
    refund_method: Literal["CASH", "MPESA", "CARD"] = "CASH"
    notes:  Optional[str] = None


class POSStkIn(BaseModel):
    phone:  str = Field(min_length=9, max_length=15)
    amount: Decimal = Field(gt=0)


class POSScanRead(BaseModel):
    product_id: uuid.UUID
    name:       str
    sku:        str
    unit_price: Decimal
    tax_rate:   Decimal
    lot_number: Optional[str] = None
    expiry:     Optional[str] = None


class POSSaleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id:             uuid.UUID
    sale_no:        str
    session_id:     uuid.UUID
    cashier_id:     Optional[uuid.UUID]
    cashier_name:   Optional[str] = None
    customer_id:    Optional[uuid.UUID]
    customer_name:  Optional[str] = None
    payment_method: POSPaymentMethod
    status:         POSSaleStatus
    subtotal:       Decimal
    discount_total: Decimal
    tax_total:      Decimal
    sale_total:     Decimal
    amount_paid:    Optional[Decimal]
    change_given:   Optional[Decimal]
    mpesa_ref:      Optional[str]
    notes:          Optional[str]
    created_at:     datetime
    sale_type:      str = "SALE"
    original_sale_id: Optional[uuid.UUID] = None
    register_id:    Optional[str] = None
    held_until:     Optional[datetime] = None
    etims_status:   Optional[str] = None
    etims_receipt_no: Optional[str] = None
    lines:          List[POSSaleLineRead] = []
    payments:       List[POSPaymentRead] = []


class OpenSessionRequest(BaseModel):
    register_id:   str = "REGISTER-1"
    opening_float: Decimal = Decimal("0")
    warehouse_id:  Optional[uuid.UUID] = None   # M56.S02.T001 stock leaves (and returns to) this warehouse


class CloseSessionRequest(BaseModel):
    """Counted amounts only (blind count); any totals a client sends are ignored, the server computes them."""
    closing_cash: Decimal = Field(ge=0)
    counted_mpesa: Optional[Decimal] = Field(None, ge=0)   # None = not counted
    counted_card:  Optional[Decimal] = Field(None, ge=0)
    notes:        Optional[str] = None


class CashMovementIn(BaseModel):
    kind:   Literal["DROP", "PAYOUT"]
    amount: Decimal = Field(gt=0)
    reason: Optional[str] = Field(None, max_length=200)


class ReceiptEmailIn(BaseModel):
    to:     str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    locale: Literal["en", "sw", "tr"] = "en"


class POSSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id:                uuid.UUID
    session_no:        str
    cashier_id:        Optional[uuid.UUID]
    cashier_name:      Optional[str] = None
    register_id:       str
    warehouse_id:      Optional[uuid.UUID] = None
    status:            POSSessionStatus
    opened_at:         datetime
    closed_at:         Optional[datetime]
    opening_float:     Decimal
    closing_cash:      Optional[Decimal]
    expected_cash:     Optional[Decimal]
    cash_difference:   Optional[Decimal]
    total_sales:       Decimal
    total_transactions: int
    notes:             Optional[str]
    created_at:        datetime


class POSDashboard(BaseModel):
    today_sales_count:  int
    today_sales_total:  Decimal
    today_cash_total:   Decimal
    today_mpesa_total:  Decimal
    today_card_total:   Decimal
    open_sessions:      int
    avg_basket_value:   Optional[Decimal]
