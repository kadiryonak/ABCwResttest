"""Small GET-to-POST dependency example for the demo API."""

from pydantic import BaseModel, Field

from src.instrumentation import instrument_branches


class OrderInput(BaseModel):
    product_id: int = Field(ge=0, le=100)


class CheckoutInput(BaseModel):
    product_id: int = Field(ge=0, le=100)
    order_id: int = Field(ge=0, le=100)


class ShipmentInput(BaseModel):
    receipt_id: int = Field(ge=0, le=100)
    weight: int = Field(ge=0, le=100)


_orders = {}
_receipts = {}


def reset_orders():
    _orders.clear()
    _receipts.clear()


def catalog_product():
    return {"product_id": 7}


@instrument_branches
def create_order(product_id):
    if product_id == 7:
        order_id = len(_orders) + 1
        _orders[order_id] = product_id
        return {"order_id": order_id, "accepted": True}
    return {"order_id": 0, "accepted": False}


@instrument_branches
def read_order(order_id):
    if order_id in _orders:
        return {"found": True, "product_id": _orders[order_id]}
    return {"found": False}


@instrument_branches
def checkout_order(product_id, order_id):
    if order_id in _orders:
        if _orders[order_id] == product_id:
            receipt_id = len(_receipts) + 1
            _receipts[receipt_id] = order_id
            return {"matched": True, "receipt_id": receipt_id}
    return {"matched": False, "receipt_id": 0}


@instrument_branches
def create_shipment(receipt_id, weight):
    """Needs catalog -> orders -> checkout -> shipments, then a value search."""
    if receipt_id in _receipts:
        if weight == 42:
            return {"shipped": True, "order_id": _receipts[receipt_id]}
        return {"shipped": False, "order_id": _receipts[receipt_id]}
    return {"shipped": False, "order_id": 0}
