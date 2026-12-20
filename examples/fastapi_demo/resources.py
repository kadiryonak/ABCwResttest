"""Stateful resource example for multi-request test sequences."""

from pydantic import BaseModel, Field

from src.instrumentation import instrument_branches


class ResourceInput(BaseModel):
    value: int = Field(ge=0, le=20)


_resources = {}


def reset_resources():
    _resources.clear()


@instrument_branches
def create_resource(value):
    resource_id = len(_resources) + 1
    _resources[resource_id] = value
    if value == 7:
        return {"id": resource_id, "special": True}
    return {"id": resource_id, "special": False}


@instrument_branches
def read_resource(resource_id):
    if resource_id in _resources:
        value = _resources[resource_id]
        if value == 7:
            return {"found": True, "value": value, "special": True}
        return {"found": True, "value": value, "special": False}
    return {"found": False}
