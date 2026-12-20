from typing import Literal

from fastapi import Cookie, FastAPI, Header, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from src.instrumentation import (
    get_branch_catalog,
    get_branch_distances,
    get_line_catalog,
    get_line_scores,
    get_branch_prerequisites,
    reset_branch_distances,
)
from .calculate import calculate
from .transform import transform
from .process import ProcessPayload, process
from .resources import ResourceInput, create_resource, read_resource, reset_resources
from .orders import (
    CheckoutInput, OrderInput, ShipmentInput, catalog_product, checkout_order,
    create_order, create_shipment, read_order, reset_orders,
)

app = FastAPI()


class CreatedResource(BaseModel):
    id: int
    special: bool


class ResourceCreationResponse(BaseModel):
    result: CreatedResource
    branch_catalog: list[str]
    branch_prerequisites: dict[str, list[tuple[str, bool]]]
    branch_distances: dict[str, dict[str, float]]


class CatalogProduct(BaseModel):
    product_id: int


class CatalogResponse(BaseModel):
    result: CatalogProduct
    branch_catalog: list[str]
    branch_prerequisites: dict[str, list[tuple[str, bool]]]
    branch_distances: dict[str, dict[str, float]]


class CreatedOrder(BaseModel):
    order_id: int
    accepted: bool


class OrderCreationResponse(BaseModel):
    result: CreatedOrder
    branch_catalog: list[str]
    branch_prerequisites: dict[str, list[tuple[str, bool]]]
    branch_distances: dict[str, dict[str, float]]


class CheckoutResult(BaseModel):
    matched: bool
    receipt_id: int


class CheckoutResponse(BaseModel):
    result: CheckoutResult
    branch_catalog: list[str]
    branch_prerequisites: dict[str, list[tuple[str, bool]]]
    branch_distances: dict[str, dict[str, float]]


@app.get("/calculate")
def calculate_endpoint(x: int):
    reset_branch_distances()
    result = calculate(x)

    return _response(result)


@app.get("/transform")
def transform_endpoint(x: int):
    reset_branch_distances()
    result = transform(x)

    return _response(result)


@app.post("/process/{item_id}")
def process_endpoint(
    payload: ProcessPayload,
    item_id: int = Path(ge=1, le=10),
    score: float = Query(ge=0, le=1),
    mode: Literal["basic", "advanced"] = Query(),
    enabled: bool = Query(),
    x_tier: Literal["bronze", "gold"] = Header(),
    session: Literal["cold", "warm"] = Cookie(),
    note: str | None = Query(default=None),
):
    reset_branch_distances()
    result = process(item_id, score, mode, enabled, x_tier, session, note, payload)
    return _response(result)


@app.post("/resources", response_model=ResourceCreationResponse)
def create_resource_endpoint(payload: ResourceInput):
    reset_branch_distances()
    return _response(create_resource(payload.value))


@app.get("/catalog", response_model=CatalogResponse)
def catalog_endpoint():
    reset_branch_distances()
    return _response(catalog_product())


@app.post("/orders", response_model=OrderCreationResponse)
def order_endpoint(payload: OrderInput):
    reset_branch_distances()
    return _response(create_order(payload.product_id))


@app.get("/orders/{order_id}")
def read_order_endpoint(order_id: int):
    reset_branch_distances()
    result = read_order(order_id)
    response = _response(result)
    if not result["found"]:
        return JSONResponse(status_code=404, content=response)
    return response


@app.post("/checkout", response_model=CheckoutResponse)
def checkout_endpoint(payload: CheckoutInput):
    reset_branch_distances()
    return _response(checkout_order(payload.product_id, payload.order_id))


@app.post("/shipments")
def shipment_endpoint(payload: ShipmentInput):
    reset_branch_distances()
    return _response(create_shipment(payload.receipt_id, payload.weight))


@app.get("/resources/{resource_id}")
def read_resource_endpoint(resource_id: int):
    reset_branch_distances()
    result = read_resource(resource_id)
    response = _response(result)
    if not result["found"]:
        return JSONResponse(status_code=404, content=response)
    return response


@app.post("/__reset", include_in_schema=False)
def reset_example_state():
    """Reset this demo SUT before evaluating an independent test sequence."""
    reset_resources()
    reset_orders()
    return {"reset": True}


def _response(result):

    return {
        "result": result,
        "branch_catalog": get_branch_catalog(),
        "branch_prerequisites": get_branch_prerequisites(),
        "branch_distances": get_branch_distances(),
        "line_catalog": get_line_catalog(),
        "line_scores": get_line_scores(),
    }
