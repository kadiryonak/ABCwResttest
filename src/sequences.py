"""Infer response-to-input links and build ordered HTTP test candidates."""

import random
from copy import deepcopy
from dataclasses import dataclass

from .candidates import mutate_candidate, random_sampling


# Reset belongs to the test environment, not to dependency inference.
RESET_PATHS = {"/resources": "/__reset", "/orders": "/__reset",
               "/checkout": "/__reset", "/shipments": "/__reset"}
INPUT_LOCATIONS = {"path": "path_params", "query": "params",
                   "header": "headers", "cookie": "cookies"}


@dataclass(frozen=True)
class Dependency:
    """Copy one producer response field into one consumer input field."""

    producer: tuple[str, str]
    response_path: tuple[str, ...]
    consumer: tuple[str, str]
    input_location: str
    input_path: tuple[str, ...]


def response_reference(action_index, path):
    return {"$response": {"action": action_index, "path": list(path)}}


def _fields(schema, prefix=()):
    """Yield named scalar leaves from a resolved JSON schema."""
    for name, child in schema.get("properties", {}).items():
        path = prefix + (name,)
        if child.get("properties"):
            yield from _fields(child, path)
        elif child.get("type") in {"integer", "number", "string", "boolean"}:
            yield path, child


def _response_fields(operation):
    for schema in operation.get("response_schemas", {}).values():
        result = schema.get("properties", {}).get("result")
        if isinstance(result, dict):
            yield from _fields(result, ("result",))
        else:
            yield from _fields(schema)


def _input_fields(operation):
    for parameter in operation.get("parameters", []):
        if parameter["in"] in INPUT_LOCATIONS:
            yield parameter["in"], (parameter["name"],), parameter["schema"]
    body = operation.get("request_body")
    if body:
        for path, schema in _fields(body["schema"]):
            yield "json", path, schema


def _same_collection_id(producer, consumer, response_path, input_location, input_path):
    """Allow POST /things result.id -> GET /things/{thing_id}."""
    if producer[0] != "POST" or consumer[0] != "GET" or input_location != "path":
        return False
    collection, separator, suffix = consumer[1].rpartition("/")
    if not separator or producer[1] != collection or suffix != "{" + input_path[-1] + "}":
        return False
    resource = collection.rstrip("/").split("/")[-1].replace("-", "_")
    return response_path[-1] == "id" and input_path[-1] in {
        resource.removesuffix("s") + "_id", resource + "_id"
    }


def infer_dependencies(operations):
    """Return candidate response-to-input edges grouped by consumer operation.

    Exact field-name/type matches work across methods and input locations.
    A narrow collection-ID rule supports conventional POST-to-GET resources.
    These edges are schema hypotheses, not verified runtime dependencies.
    """
    operations = list(operations)
    links = {}
    for consumer in operations:
        target = (consumer["method"], consumer["path"])
        for input_location, input_path, input_schema in _input_fields(consumer):
            input_type = input_schema.get("type")
            if input_type not in {"integer", "number", "string", "boolean"}:
                continue
            for producer in operations:
                source = (producer["method"], producer["path"])
                if source == target:
                    continue
                for response_path, response_schema in _response_fields(producer):
                    if response_schema.get("type") != input_type:
                        continue
                    if (response_path[-1].casefold() != input_path[-1].casefold()
                            and not _same_collection_id(source, target, response_path,
                                                        input_location, input_path)):
                        continue
                    link = Dependency(source, response_path, target,
                                      input_location, input_path)
                    bucket = links.setdefault(target, [])
                    if link not in bucket:
                        bucket.append(link)
    return links


def reset_path_for(operation):
    path = operation["path"]
    for collection, reset_path in RESET_PATHS.items():
        if path == collection or path.startswith(collection + "/"):
            return reset_path
    return None


def _input_container(action, link):
    if link.input_location == "json":
        return action.setdefault("json", {})
    return action.setdefault(INPUT_LOCATIONS[link.input_location], {})


def _set_input(action, link, value):
    container = _input_container(action, link)
    for name in link.input_path[:-1]:
        container = container.setdefault(name, {})
    container[link.input_path[-1]] = value


def _get_input(action, link):
    container = _input_container(action, link)
    for name in link.input_path:
        container = container[name]
    return container


def _bind_available_links(candidate, position, dependencies):
    """Bind other fields when their producers already occur in the prefix."""
    action = candidate[position]
    source = (action["method"], action["path"])
    for link in dependencies.get(source, []):
        try:
            value = _get_input(action, link)
        except (KeyError, TypeError):
            continue
        if isinstance(value, dict) and set(value) == {"$response"}:
            continue
        for producer_index in range(position - 1, -1, -1):
            prefix = candidate[producer_index]
            if (prefix["method"], prefix["path"]) == link.producer:
                _set_input(action, link,
                           response_reference(producer_index, link.response_path))
                break


def bind_sequence(link, producer_action, consumer_action, dependencies=None):
    """Append a bound consumer to one producer action or a producer sequence."""
    prefix = deepcopy(producer_action if isinstance(producer_action, list)
                      else [producer_action])
    target = deepcopy(consumer_action)
    _set_input(target, link, response_reference(len(prefix) - 1, link.response_path))
    result = prefix + [target]
    if dependencies is not None:
        _bind_available_links(result, len(result) - 1, dependencies)
    return result


def sample_sequence(operation, operations_by_source, dependencies=None, max_actions=3):
    """Recursively prepend producers, stopping at cycles or the action limit."""
    if max_actions < 1:
        raise ValueError("max_actions must be positive")
    if dependencies is None:
        dependencies = infer_dependencies(operations_by_source.values())

    def build(current, remaining, visited):
        source = (current["method"], current["path"])
        target = random_sampling([current])[0]
        links = [link for link in dependencies.get(source, [])
                 if link.producer not in visited]
        if remaining <= 1 or not links or random.random() >= 0.75:
            return [target]
        link = random.choice(links)
        prefix = build(operations_by_source[link.producer], remaining - 1,
                       visited | {link.producer})
        return bind_sequence(link, prefix, target, dependencies)

    source = (operation["method"], operation["path"])
    return build(operation, max_actions, {source})


def _visit_references(value, callback):
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            callback(value["$response"])
        else:
            for item in value.values():
                _visit_references(item, callback)
    elif isinstance(value, list):
        for item in value:
            _visit_references(item, callback)


def validate_sequence(candidate):
    """References must always point to an earlier action."""
    for position, action in enumerate(candidate):
        def check(reference):
            index = reference.get("action")
            if not isinstance(index, int) or index < 0 or index >= position:
                raise ValueError(f"Invalid response reference at action {position}: {reference}")
        _visit_references(action, check)
    return True


def insert_producer(candidate, position, link, producer_action, dependencies=None):
    """Insert a producer before a consumer and shift existing references."""
    result = deepcopy(candidate)
    result.insert(position, deepcopy(producer_action))
    for action in result[position + 1:]:
        _visit_references(action, lambda reference: reference.__setitem__(
            "action", reference["action"] + 1 if reference["action"] >= position
            else reference["action"]
        ))
    _set_input(result[position + 1], link, response_reference(position, link.response_path))
    if dependencies is not None:
        for index in range(position, len(result)):
            _bind_available_links(result, index, dependencies)
    validate_sequence(result)
    return result


_MISSING = object()


def _repair_removed(value, sampled, removed_index):
    if isinstance(value, dict) and set(value) == {"$response"}:
        index = value["$response"]["action"]
        if index == removed_index:
            if sampled is _MISSING:
                return _MISSING
            return deepcopy(sampled)
        result = deepcopy(value)
        if index > removed_index:
            result["$response"]["action"] -= 1
        return result
    if isinstance(value, dict):
        fixed = {}
        for key, child in value.items():
            replacement = _repair_removed(child,
                                          sampled.get(key, _MISSING)
                                          if isinstance(sampled, dict) else _MISSING,
                                          removed_index)
            if replacement is not _MISSING:
                fixed[key] = replacement
        return fixed
    if isinstance(value, list):
        return [_repair_removed(child,
                                sampled[index] if isinstance(sampled, list)
                                and index < len(sampled) else _MISSING,
                                removed_index)
                for index, child in enumerate(value)]
    return value


def remove_action(candidate, position, operations_by_source):
    """Remove a non-target action; resample fields that depended on it."""
    if position >= len(candidate) - 1:
        raise ValueError("Cannot remove the target action")
    result = deepcopy(candidate)
    result.pop(position)
    for index in range(position, len(result)):
        action = result[index]
        source = (action["method"], action["path"])
        sampled = random_sampling([operations_by_source[source]])[0]
        result[index] = _repair_removed(action, sampled, position)
    validate_sequence(result)
    return result


def swap_prefix_actions(candidate, position):
    """Swap two prefix actions only when references stay backward pointing."""
    if position < 0 or position + 1 >= len(candidate) - 1:
        raise ValueError("Only prefix actions can be swapped")
    result = deepcopy(candidate)
    result[position], result[position + 1] = result[position + 1], result[position]
    for action in result:
        def shift(reference):
            if reference["action"] == position:
                reference["action"] = position + 1
            elif reference["action"] == position + 1:
                reference["action"] = position
        _visit_references(action, shift)
    validate_sequence(result)
    return result


VALUE_MUTATION_ATTEMPTS = 10


def _has_inputs(operation):
    return bool(operation.get("parameters")) or "request_body" in operation


def _mutate_action_value(candidate, index, peer, operations_by_source, dependencies,
                         lower_bound, upper_bound):
    """Mutate one action's values, keeping its response-bound inputs bound."""
    action = candidate[index]
    source = (action["method"], action["path"])
    operation = operations_by_source[source]
    matching_peer = next(
        (other for other in peer if (other["method"], other["path"]) == source),
        action,
    )
    mutated = mutate_candidate(
        [action], [matching_peer], operation, lower_bound, upper_bound
    )[0]
    for link in dependencies.get(source, []):
        try:
            original = _get_input(action, link)
        except (KeyError, TypeError):
            continue
        if isinstance(original, dict) and set(original) == {"$response"}:
            _set_input(mutated, link, deepcopy(original))
    return mutated


def mutate_sequence(candidate, peer, operations_by_source, lower_bound=0,
                    upper_bound=100, dependencies=None, max_actions=3):
    """Mutate values or sequence structure while keeping references valid."""
    if max_actions < 1 or len(candidate) > max_actions:
        raise ValueError("Candidate exceeds max_actions")
    if dependencies is None:
        dependencies = infer_dependencies(operations_by_source.values())
    result = deepcopy(candidate)
    if len(result) < max_actions and random.random() < 0.15:
        choices = [(index, link) for index, action in enumerate(result)
                   for link in dependencies.get((action["method"], action["path"]), [])
                   if link.producer not in {
                       (item["method"], item["path"]) for item in result
                   }]
        if choices:
            index, link = random.choice(choices)
            producer = random_sampling([operations_by_source[link.producer]])[0]
            return insert_producer(result, index, link, producer, dependencies)
    if len(result) > 1 and random.random() < 0.15:
        return remove_action(result, random.randrange(len(result) - 1),
                             operations_by_source)
    if len(result) > 2 and random.random() < 0.1:
        try:
            return swap_prefix_actions(result, random.randrange(len(result) - 2))
        except ValueError:
            pass

    if random.random() < 0.15:
        bound = []
        for index, action in enumerate(result):
            source = (action["method"], action["path"])
            for link in dependencies.get(source, []):
                try:
                    value = _get_input(action, link)
                except (KeyError, TypeError):
                    continue
                if isinstance(value, dict) and set(value) == {"$response"}:
                    bound.append((index, link))
        if bound:
            index, link = random.choice(bound)
            sampled = random_sampling([operations_by_source[link.consumer]])[0]
            _set_input(result[index], link, _get_input(sampled, link))
            validate_sequence(result)
            return result

    # Value mutation: only actions with inputs can change. A mutation that only
    # touched a response-bound field is restored by rebinding and would leave the
    # candidate unchanged, wasting HTTP requests, so retry a few times.
    mutable = [index for index, action in enumerate(result)
               if _has_inputs(operations_by_source[(action["method"], action["path"])])]
    if not mutable:
        return result
    for _ in range(VALUE_MUTATION_ATTEMPTS):
        index = random.choice(mutable)
        mutated = _mutate_action_value(result, index, peer, operations_by_source,
                                       dependencies, lower_bound, upper_bound)
        if mutated != result[index]:
            break
    result[index] = mutated
    validate_sequence(result)
    return result
