"""Read REST operations and input schemas from an OpenAPI document."""

import json
from pathlib import Path

import requests


def _resolve(schema, document, seen=frozenset()):
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        reference = schema["$ref"]
        if not reference.startswith("#/") or reference in seen:
            raise ValueError(f"Unsupported or recursive schema reference: {reference}")
        target = document
        for segment in reference[2:].split("/"):
            target = target[segment.replace("~1", "/").replace("~0", "~")]
        return _resolve({**target, **{k: v for k, v in schema.items() if k != "$ref"}},
                        document, seen | {reference})
    return {key: _resolve(value, document, seen) for key, value in schema.items()}


FORM_MEDIA_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


def _is_secured(details, document):
    """True when every security alternative needs credentials.

    Operation-level ``security`` overrides the document's; an empty
    requirement object (``{}``) means anonymous access is also allowed.
    """
    requirements = details.get("security", document.get("security", []))
    return bool(requirements) and all(requirement for requirement in requirements)


def parse_operations(document):
    """Extract operations with query, path, header, cookie, JSON and form inputs."""
    operations = []
    for path, path_item in document.get("paths", {}).items():
        common = path_item.get("parameters", [])
        for method, details in path_item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            parameters = []
            combined = {}
            for raw in [*common, *details.get("parameters", [])]:
                param = _resolve(raw, document)
                combined[(param["in"], param["name"])] = param
            for param in combined.values():
                schema = _resolve(param.get("schema", {}), document)
                parameters.append({
                    "name": param["name"], "in": param["in"],
                    "type": schema.get("type"), "schema": schema,
                    "required": param.get("required", False) or param["in"] == "path",
                })
            operation = {"method": method.upper(), "path": path, "parameters": parameters,
                         "secured": _is_secured(details, document)}
            body = details.get("requestBody")
            if body:
                body = _resolve(body, document)
                content = body.get("content", {})
                form = next((media for media in FORM_MEDIA_TYPES if media in content), None)
                if "application/json" in content:
                    operation["request_body"] = {
                        "schema": _resolve(content["application/json"]["schema"], document),
                        "required": body.get("required", False),
                        "media_type": "json",
                    }
                elif form is not None:
                    operation["request_body"] = {
                        "schema": _resolve(content[form].get("schema", {}), document),
                        "required": body.get("required", False),
                        "media_type": "form",
                    }
                elif body.get("required"):
                    raise ValueError(f"Unsupported request body media type for {method} {path}")
            operation["documented_statuses"] = sorted(map(str, details.get("responses", {})))
            response_schemas = {}
            for status, response in details.get("responses", {}).items():
                if not str(status).startswith("2"):
                    continue
                resolved_response = _resolve(response, document)
                media = resolved_response.get("content", {}).get("application/json", {})
                if "schema" in media:
                    response_schemas[str(status)] = _resolve(media["schema"], document)
            if response_schemas:
                operation["response_schemas"] = response_schemas
            operations.append(operation)
    return operations


def load_operations(source, request_counter=None):
    """Load operations from a base URL, a ``SutConfig`` or a local file.

    A plain string is treated as a base URL serving ``/openapi.json`` (the
    original behaviour). Only HTTP downloads count against the request budget.
    """
    if isinstance(source, str):
        url = source + "/openapi.json"
        kind = "url"
    else:
        kind, url = source.openapi_location()
    if kind == "file":
        return parse_operations(json.loads(Path(url).read_text()))
    if request_counter is not None:
        request_counter.record_attempt()
    response = requests.get(url, timeout=5)
    response.raise_for_status()
    return parse_operations(response.json())
