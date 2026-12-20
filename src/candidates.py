"""Generate and mutate HTTP calls using OpenAPI input schemas."""

import random
import re
import string
import math
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone


LOCATIONS = {"query": "params", "path": "path_params", "header": "headers", "cookie": "cookies"}
ALPHABET = string.ascii_letters + string.digits
BODY_KEYS = {"json": "json", "form": "form"}
_LITERAL_PATTERN = re.compile(r"\^?([A-Za-z0-9_\-]+)\$?")
_EPOCH = datetime(2020, 1, 1, tzinfo=timezone.utc)


def body_key(operation):
    """Action key holding the request body: ``"json"`` or ``"form"``."""
    body = operation.get("request_body") or {}
    return BODY_KEYS[body.get("media_type", "json")]


def _random_text(minimum, maximum):
    return "".join(random.choices(ALPHABET, k=random.randint(minimum, maximum)))


def _formatted_string(schema):
    """A value of a known ``format`` or a literal ``pattern``; ``None`` otherwise."""
    pattern = schema.get("pattern")
    if pattern is not None:
        literal = _LITERAL_PATTERN.fullmatch(pattern)
        return literal.group(1) if literal else None
    kind = schema.get("format")
    if kind == "email":
        local_length = max(1, min(8, schema.get("maxLength", 64) - len("@example.com")))
        return _random_text(1, local_length).lower() + "@example.com"
    if kind == "uuid":
        return str(uuid.UUID(int=random.getrandbits(128), version=4))
    if kind == "date-time":
        moment = _EPOCH + timedelta(seconds=random.randint(0, 10 * 365 * 86400))
        return moment.isoformat().replace("+00:00", "Z")
    if kind == "date":
        return (_EPOCH + timedelta(days=random.randint(0, 3650))).date().isoformat()
    if kind in ("uri", "url"):
        return "https://example.com/" + _random_text(1, 8)
    return None


def _kind(schema):
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = random.choice([item for item in kind if item != "null"] or ["null"])
    if kind is None:
        if "properties" in schema:
            return "object"
        if "items" in schema:
            return "array"
    return kind


def _bounds(schema, kind, lower_bound, upper_bound):
    width = upper_bound - lower_bound
    low = schema.get("minimum", lower_bound)
    high = schema.get("maximum", upper_bound)
    if "minimum" in schema and "maximum" not in schema:
        high = max(high, low + width)
    if "maximum" in schema and "minimum" not in schema:
        low = min(low, high - width)
    if "exclusiveMinimum" in schema and schema["exclusiveMinimum"] is not False:
        boundary = low if schema["exclusiveMinimum"] is True else schema["exclusiveMinimum"]
        if "minimum" not in schema:
            low = max(low, boundary)
            if "maximum" not in schema:
                high = max(high, boundary + width)
    if "exclusiveMaximum" in schema and schema["exclusiveMaximum"] is not False:
        boundary = high if schema["exclusiveMaximum"] is True else schema["exclusiveMaximum"]
        if "maximum" not in schema:
            high = min(high, boundary)
            if "minimum" not in schema:
                low = min(low, boundary - width)
    if kind == "integer":
        low = math.ceil(low)
        high = math.floor(high)
        if "exclusiveMinimum" in schema and schema["exclusiveMinimum"] is not False:
            exclusive = low if schema["exclusiveMinimum"] is True else schema["exclusiveMinimum"]
            low = max(low, math.floor(exclusive) + 1)
        if "exclusiveMaximum" in schema and schema["exclusiveMaximum"] is not False:
            exclusive = high if schema["exclusiveMaximum"] is True else schema["exclusiveMaximum"]
            high = min(high, math.ceil(exclusive) - 1)
    else:
        low, high = float(low), float(high)
        if "exclusiveMinimum" in schema and schema["exclusiveMinimum"] is not False:
            exclusive = low if schema["exclusiveMinimum"] is True else float(schema["exclusiveMinimum"])
            low = max(low, math.nextafter(exclusive, math.inf))
        if "exclusiveMaximum" in schema and schema["exclusiveMaximum"] is not False:
            exclusive = high if schema["exclusiveMaximum"] is True else float(schema["exclusiveMaximum"])
            high = min(high, math.nextafter(exclusive, -math.inf))
    if low > high:
        raise ValueError(f"Empty numeric range in schema: {schema}")
    return low, high


def _multiple_range(low, high, step):
    first = math.ceil(low / step)
    last = math.floor(high / step)
    if first > last:
        raise ValueError(f"No multipleOf value between {low} and {high}")
    return first, last


def _merge_allof(schema):
    merged = {key: value for key, value in schema.items() if key != "allOf"}
    for part in schema["allOf"]:
        merged["properties"] = {**merged.get("properties", {}),
                                **part.get("properties", {})}
        merged["required"] = list(dict.fromkeys(
            [*merged.get("required", []), *part.get("required", [])]
        ))
        merged.update({key: value for key, value in part.items()
                       if key not in {"properties", "required"}})
    return merged


def sample_value(schema, lower_bound=0, upper_bound=100):
    if "const" in schema:
        return deepcopy(schema["const"])
    if "enum" in schema:
        return deepcopy(random.choice(schema["enum"]))
    if schema.get("nullable") and random.random() < 0.1:
        return None
    for composition in ("oneOf", "anyOf"):
        if composition in schema:
            return sample_value(random.choice(schema[composition]), lower_bound, upper_bound)
    if "allOf" in schema:
        return sample_value(_merge_allof(schema), lower_bound, upper_bound)

    kind = _kind(schema)
    if kind in ("integer", "number"):
        low, high = _bounds(schema, kind, lower_bound, upper_bound)
        step = schema.get("multipleOf")
        if step:
            first, last = _multiple_range(low, high, step)
            value = random.randint(first, last) * step
            return int(value) if kind == "integer" else value
        if kind == "integer":
            return random.randint(low, high)
        return min(high, max(low, round(random.uniform(low, high), 3)))
    if kind == "boolean":
        return random.choice((False, True))
    if kind == "string":
        formatted = _formatted_string(schema)
        if formatted is not None:
            return formatted
        minimum = schema.get("minLength", 0)
        maximum = schema.get("maxLength", max(minimum, 12))
        return _random_text(minimum, min(maximum, max(minimum, 64)))
    if kind == "array":
        minimum = schema.get("minItems", 0)
        maximum = schema.get("maxItems", max(minimum, 3))
        count = random.randint(minimum, maximum)
        return [sample_value(schema.get("items", {}), lower_bound, upper_bound)
                for _ in range(count)]
    if kind == "object":
        required = set(schema.get("required", []))
        return {
            name: sample_value(property_schema, lower_bound, upper_bound)
            for name, property_schema in schema.get("properties", {}).items()
            if name in required or random.choice((False, True))
        }
    if kind == "null":
        return None
    raise ValueError(f"Unsupported input schema: {schema}")


def random_sampling(operations, lower_bound=0, upper_bound=100):
    operation = random.choice(operations)
    action = {"method": operation["method"], "path": operation["path"], "params": {}}
    for param in operation.get("parameters", []):
        location = LOCATIONS.get(param.get("in", "query"))
        if location is None:
            raise ValueError(f"Unsupported parameter location: {param['in']}")
        if not param.get("required", True) and random.choice((False, True)):
            continue
        schema = param.get("schema") or {"type": param["type"]}
        action.setdefault(location, {})[param["name"]] = sample_value(
            schema, lower_bound, upper_bound
        )
    body = operation.get("request_body")
    if body and (body["required"] or random.choice((False, True))):
        action[body_key(operation)] = sample_value(body["schema"], lower_bound, upper_bound)
    if operation.get("secured"):
        action["auth"] = True
    return [action]


def _mutate_value(value, peer, schema, lower_bound, upper_bound):
    if "const" in schema:
        return deepcopy(schema["const"])
    if "enum" in schema:
        choices = [item for item in schema["enum"] if item != value]
        return deepcopy(random.choice(choices)) if choices else value
    for composition in ("oneOf", "anyOf"):
        if composition in schema:
            return _mutate_value(value, peer, random.choice(schema[composition]),
                                 lower_bound, upper_bound)
    if "allOf" in schema:
        return _mutate_value(value, peer, _merge_allof(schema),
                             lower_bound, upper_bound)

    kind = _kind(schema)
    if kind in ("integer", "number"):
        low, high = _bounds(schema, kind, lower_bound, upper_bound)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return sample_value(schema, lower_bound, upper_bound)
        other = peer if isinstance(peer, (int, float)) and not isinstance(peer, bool) else value
        result = value + random.uniform(-1, 1) * (value - other)
        result = max(low, min(high, result))
        step = schema.get("multipleOf")
        if step:
            first, last = _multiple_range(low, high, step)
            result = max(first, min(last, round(result / step))) * step
        if kind == "integer":
            return int(round(result))
        return min(high, max(low, round(result, 3))) if not step else result
    if kind == "boolean":
        return not value
    if kind == "string":
        # A response reference or a negative (wrong type) value is not text.
        if not isinstance(value, str):
            return sample_value(schema, lower_bound, upper_bound)
        if _formatted_string(schema) is not None:
            # Editing one character would break the format; draw a new value.
            return sample_value(schema, lower_bound, upper_bound)
        if value and random.choice((False, True)):
            position = random.randrange(len(value))
            return value[:position] + random.choice(ALPHABET) + value[position + 1:]
        return sample_value(schema, lower_bound, upper_bound)
    if kind == "array":
        if not isinstance(value, list):
            return sample_value(schema, lower_bound, upper_bound)
        result = list(value)
        minimum = schema.get("minItems", 0)
        maximum = schema.get("maxItems", max(minimum, 3))
        options = (["change"] if result else [])
        if len(result) < maximum:
            options.append("add")
        if len(result) > minimum:
            options.append("remove")
        if not options:
            return result
        choice = random.choice(options)
        if choice == "add":
            result.append(sample_value(schema.get("items", {}), lower_bound, upper_bound))
        elif choice == "remove":
            result.pop(random.randrange(len(result)))
        else:
            index = random.randrange(len(result))
            peer_item = peer[index] if isinstance(peer, list) and index < len(peer) else None
            result[index] = _mutate_value(result[index], peer_item, schema.get("items", {}),
                                          lower_bound, upper_bound)
        return result
    if kind == "object":
        if not isinstance(value, dict) or set(value) == {"$response"}:
            return sample_value(schema, lower_bound, upper_bound)
        result = dict(value)
        properties = schema.get("properties", {})
        if not properties:
            return result
        name = random.choice(list(properties))
        if name not in result:
            result[name] = sample_value(properties[name], lower_bound, upper_bound)
        elif name not in schema.get("required", []) and random.choice((False, True)):
            del result[name]
        else:
            peer_value = peer.get(name) if isinstance(peer, dict) else None
            result[name] = _mutate_value(result[name], peer_value, properties[name],
                                         lower_bound, upper_bound)
        return result
    if kind == "null":
        return None
    raise ValueError(f"Unsupported input schema: {schema}")


def mutate_candidate(candidate, peer, operation=None, lower_bound=0, upper_bound=100):
    """Change one query/path/header/cookie field or JSON body while preserving shape."""
    result = deepcopy(candidate)
    action = result[0]
    peer_action = peer[0]
    if operation is None:
        parameters = [
            {"name": name, "in": location, "required": True,
             "schema": {"type": "boolean" if isinstance(value, bool) else
                        "integer" if isinstance(value, int) else
                        "number" if isinstance(value, float) else "string"}}
            for location, field in LOCATIONS.items()
            for name, value in action.get(field, {}).items()
        ]
        operation = {"parameters": parameters}
    slots = [(LOCATIONS[param.get("in", "query")], param["name"],
              param.get("schema") or {"type": param["type"]}, param.get("required", True))
             for param in operation.get("parameters", [])]
    if "request_body" in operation:
        slots.append((body_key(operation), None, operation["request_body"]["schema"],
                      operation["request_body"]["required"]))
    if not slots:
        return result
    field, name, schema, required = random.choice(slots)
    if field in BODY_KEYS:
        if field not in action:
            action[field] = sample_value(schema, lower_bound, upper_bound)
        elif not required and random.choice((False, True)):
            del action[field]
        else:
            action[field] = _mutate_value(action[field], peer_action.get(field),
                                          schema, lower_bound, upper_bound)
        return result
    values = action.setdefault(field, {})
    if name not in values:
        values[name] = sample_value(schema, lower_bound, upper_bound)
    elif not required and random.choice((False, True)):
        del values[name]
    else:
        other = peer_action.get(field, {}).get(name)
        values[name] = _mutate_value(values[name], other, schema, lower_bound, upper_bound)
    return result


# Negative testing: deliberately break the input schema of one action, so the
# SUT's validation and error handling (4xx answers, guard clauses) are exercised.

_BROKEN_FORMATS = {"email": "not-an-email", "uuid": "not-a-uuid", "date": "2020-13-45",
                   "date-time": "yesterday", "uri": "::not a uri::", "url": "::not a url::"}


def _wrong_type(kind, in_body):
    """A value of another JSON type (query/path values are strings on the wire)."""
    if kind in ("integer", "number"):
        return "not-a-number"
    if kind == "boolean":
        return "not-a-boolean"
    if kind == "string" and in_body:
        return 12345
    if kind in ("array", "object") and in_body:
        return "not-a-container"
    return None


def schema_violations(schema, in_body):
    """Values that break ``schema``: list of ``(violation_name, value)``."""
    if "const" in schema or "enum" in schema:
        return [("enum", "__not_in_enum__")]
    for composition in ("oneOf", "anyOf"):
        if composition in schema:
            options = [item for item in schema[composition] if item.get("type") != "null"]
            return schema_violations(options[0], in_body) if len(options) == 1 else []
    if "allOf" in schema:
        schema = _merge_allof(schema)
    kind = _kind(schema)
    found = []
    wrong = _wrong_type(kind, in_body)
    if wrong is not None:
        found.append(("type", wrong))
    if kind in ("integer", "number"):
        step = 1 if kind == "integer" else 0.5
        for key in ("minimum", "exclusiveMinimum"):
            if isinstance(schema.get(key), (int, float)) and not isinstance(schema[key], bool):
                found.append(("below_minimum", schema[key] - step))
        for key in ("maximum", "exclusiveMaximum"):
            if isinstance(schema.get(key), (int, float)) and not isinstance(schema[key], bool):
                found.append(("above_maximum", schema[key] + step))
    if kind == "string":
        if schema.get("minLength", 0) > 0:
            found.append(("too_short", "x" * (schema["minLength"] - 1)))
        if "maxLength" in schema:
            found.append(("too_long", "x" * (schema["maxLength"] + 1)))
        if schema.get("format") in _BROKEN_FORMATS:
            found.append(("format", _BROKEN_FORMATS[schema["format"]]))
        elif "pattern" in schema:
            found.append(("pattern", "\u0000!"))
    return found


def _is_reference(value):
    return isinstance(value, dict) and set(value) == {"$response"}


def _violation_slots(action, operation):
    """Every way to break this action: ``(description, apply)`` pairs."""
    slots = []
    for param in operation.get("parameters", []):
        location = LOCATIONS.get(param.get("in", "query"))
        values = action.get(location, {})
        if _is_reference(values.get(param["name"])):
            continue
        schema = param.get("schema") or {"type": param.get("type")}
        for name, value in schema_violations(schema, in_body=False):
            slots.append((f"{param['in']}.{param['name']}:{name}",
                          (location, (param["name"],), value)))
        if param.get("required") and param.get("in") != "path":
            slots.append((f"{param['in']}.{param['name']}:missing",
                          (location, (param["name"],), _MISSING_VALUE)))
    body = operation.get("request_body")
    if body:
        key = body_key(operation)
        schema = body["schema"]
        if body.get("required"):
            slots.append((f"{key}:missing", (key, (), _MISSING_VALUE)))
        current = action.get(key)
        if isinstance(current, dict):
            for name, child in schema.get("properties", {}).items():
                if _is_reference(current.get(name)):
                    continue
                for violation, value in schema_violations(child, in_body=key == "json"):
                    slots.append((f"{key}.{name}:{violation}", (key, (name,), value)))
                if name in schema.get("required", []):
                    slots.append((f"{key}.{name}:missing", (key, (name,), _MISSING_VALUE)))
    if action.get("auth"):
        slots.append(("auth:missing", ("auth", (), False)))
    return slots


_MISSING_VALUE = object()


def violate_action(action, operation):
    """Return ``(broken_action, description)`` or ``(action, None)`` if unbreakable."""
    slots = _violation_slots(action, operation)
    if not slots:
        return action, None
    description, (field, path, value) = random.choice(slots)
    result = deepcopy(action)
    if field == "auth":
        result["auth"] = value
        return result, description
    if not path:
        result.pop(field, None)
        return result, description
    container = result.setdefault(field, {})
    if value is _MISSING_VALUE:
        container.pop(path[0], None)
    else:
        container[path[0]] = value
    return result, description
