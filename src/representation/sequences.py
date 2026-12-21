"""Infer response-to-input links and build ordered HTTP test candidates."""

import random
from copy import deepcopy
from dataclasses import dataclass

from .candidates import BODY_KEYS, body_key, mutate_candidate, random_sampling, violate_action
from ..sut.sut_config import DEMO_CONFIG

INPUT_LOCATIONS = {"path": "path_params", "query": "params",
                   "header": "headers", "cookie": "cookies"}


@dataclass(frozen=True)
class SequenceOptions:
    """How candidates are sampled and how their structure may change.

    * ``smart_sampling``: probability of a dependency template ending at the
      target's operation (EvoMaster's and DABC-HS's ``Pr``); otherwise a free
      sequence of random operations is sampled.
    * ``negative_rate``: probability that a sampled action, or a mutation,
      deliberately breaks the input schema (negative testing).
    * ``free_structure``: structure mutations may insert or replace any
      operation and touch the last action; otherwise only producers of the
      target action are inserted, as before.
    """

    max_actions: int = 4
    smart_sampling: float = 0.5
    negative_rate: float = 0.1
    free_structure: bool = True


# The behaviour before free sampling: every candidate is a template ending at
# the target's operation. It draws exactly the same random numbers as before.
LEGACY_OPTIONS = SequenceOptions(smart_sampling=1.0, negative_rate=0.0,
                                 free_structure=False)


def _chance(probability):
    """``random.random() < probability`` without drawing for 0 or 1."""
    if probability <= 0:
        return False
    if probability >= 1:
        return True
    return random.random() < probability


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
            yield body_key(operation), path, schema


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


def reset_path_for(operation, config=None):
    """Reset belongs to the test environment (``SutConfig``), not to inference."""
    return (config or DEMO_CONFIG).reset_path_for(operation)


def _input_container(action, link):
    if link.input_location in BODY_KEYS:
        return action.setdefault(link.input_location, {})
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


def sample_free_sequence(operations_by_source, dependencies, max_actions=3):
    """Random operations in random order; inputs bind to earlier producers."""
    if max_actions < 1:
        raise ValueError("max_actions must be positive")
    operations = list(operations_by_source.values())
    result = []
    for position in range(random.randint(1, max_actions)):
        result.append(random_sampling([random.choice(operations)])[0])
        _bind_available_links(result, position, dependencies)
    return result


def apply_negative_testing(candidate, operations_by_source, rate):
    """Break the schema of each action with probability ``rate``."""
    if rate <= 0:
        return candidate
    result = list(candidate)
    for index, action in enumerate(result):
        if _chance(rate):
            source = (action["method"], action["path"])
            result[index], _ = violate_action(action, operations_by_source[source])
    return result


def sample_candidate(operation, operations_by_source, dependencies, options):
    """A template for ``operation`` (probability ``smart_sampling``) or a free sequence."""
    if _chance(options.smart_sampling):
        candidate = sample_sequence(operation, operations_by_source, dependencies,
                                    max_actions=options.max_actions)
    else:
        candidate = sample_free_sequence(operations_by_source, dependencies,
                                         options.max_actions)
    return apply_negative_testing(candidate, operations_by_source, options.negative_rate)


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


def insert_action(candidate, position, action, dependencies):
    """Insert any action; shift later references and bind what can be bound."""
    if position < 0 or position > len(candidate):
        raise ValueError("Insert position out of range")
    result = deepcopy(candidate)
    for later in result[position:]:
        _visit_references(later, lambda reference: reference.__setitem__(
            "action", reference["action"] + 1 if reference["action"] >= position
            else reference["action"]
        ))
    result.insert(position, deepcopy(action))
    for index in range(position, len(result)):
        _bind_available_links(result, index, dependencies)
    validate_sequence(result)
    return result


def replace_action(candidate, position, action, operations_by_source, dependencies):
    """Put another operation at ``position``; repair fields that used the old one."""
    if len(candidate) == 1:
        return [deepcopy(action)]
    removed = remove_action(candidate, position, operations_by_source, allow_last=True)
    return insert_action(removed, position, action, dependencies)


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


def _remap_references(value, sampled, mapping):
    """Re-point references with ``mapping(old) -> new index or None``.

    A reference whose producer is gone (``None``) takes the schema-sampled
    value instead (or disappears when the field was optional and unsampled).
    """
    if isinstance(value, dict) and set(value) == {"$response"}:
        index = mapping(value["$response"]["action"])
        if index is None:
            return _MISSING if sampled is _MISSING else deepcopy(sampled)
        result = deepcopy(value)
        result["$response"]["action"] = index
        return result
    if isinstance(value, dict):
        fixed = {}
        for key, child in value.items():
            replacement = _remap_references(
                child, sampled.get(key, _MISSING) if isinstance(sampled, dict) else _MISSING,
                mapping)
            if replacement is not _MISSING:
                fixed[key] = replacement
        return fixed
    if isinstance(value, list):
        return [_remap_references(child, sampled[index] if isinstance(sampled, list)
                                  and index < len(sampled) else _MISSING, mapping)
                for index, child in enumerate(value)]
    return value


def crossover(first, second, operations_by_source, max_actions):
    """Single point relative (SPR) crossover of two tests.

    Both parents are cut at the same relative point and their tails swapped
    (the crossover of the DABC-HS authors' basic ABC). References in a moved
    tail are re-pointed; one whose producer stayed behind takes a sampled
    value. Children are cut to ``max_actions`` and are never empty.
    """
    ratio = random.random()

    def cut(test):
        return max(0, min(len(test) - 1, int(round(ratio * len(test)))))

    def child(head_test, head_cut, tail_test, tail_cut):
        head = deepcopy(head_test[:head_cut])
        shift = head_cut - tail_cut
        tail = []
        for action in tail_test[tail_cut:]:
            source = (action["method"], action["path"])
            sampled = random_sampling([operations_by_source[source]])[0]
            tail.append(_remap_references(
                action, sampled, lambda k: k + shift if k >= tail_cut else None))
        result = (head + tail)[:max_actions] or deepcopy(head_test[:1])
        validate_sequence(result)
        return result

    a, b = cut(first), cut(second)
    return child(first, a, second, b), child(second, b, first, a)


def remove_action(candidate, position, operations_by_source, allow_last=False):
    """Remove an action; resample fields that depended on it.

    The last action is the target action of a template and is kept unless
    ``allow_last`` (free structure). A candidate never becomes empty.
    """
    last = len(candidate) - 1
    if len(candidate) < 2 or position < 0 or position > last or (
            position == last and not allow_last):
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


def swap_prefix_actions(candidate, position, allow_last=False):
    """Swap two neighbouring actions when references stay backward pointing.

    Without ``allow_last`` only prefix actions move and the target stays last.
    """
    limit = len(candidate) if allow_last else len(candidate) - 1
    if position < 0 or position + 1 >= limit:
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
                    upper_bound=100, dependencies=None, max_actions=3, options=None):
    """Mutate values or sequence structure while keeping references valid.

    ``options`` (``SequenceOptions``) enables free structure changes and
    negative testing; ``None`` keeps the original target-ending behaviour.
    """
    if max_actions < 1 or len(candidate) > max_actions:
        raise ValueError("Candidate exceeds max_actions")
    if dependencies is None:
        dependencies = infer_dependencies(operations_by_source.values())
    options = options or LEGACY_OPTIONS
    free = options.free_structure
    result = deepcopy(candidate)
    if free:
        operations = list(operations_by_source.values())
        if len(result) < max_actions and random.random() < 0.1:
            action = random_sampling([random.choice(operations)])[0]
            return insert_action(result, random.randint(0, len(result)), action,
                                 dependencies)
        if random.random() < 0.1:
            action = random_sampling([random.choice(operations)])[0]
            return replace_action(result, random.randrange(len(result)), action,
                                  operations_by_source, dependencies)
    if _chance(options.negative_rate):
        index = random.randrange(len(result))
        action = result[index]
        broken, description = violate_action(
            action, operations_by_source[(action["method"], action["path"])])
        if description is not None:
            result[index] = broken
            validate_sequence(result)
            return result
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
        return remove_action(result, random.randrange(len(result) - (0 if free else 1)),
                             operations_by_source, allow_last=free)
    if len(result) > (1 if free else 2) and random.random() < 0.1:
        try:
            return swap_prefix_actions(
                result, random.randrange(len(result) - (1 if free else 2)),
                allow_last=free)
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

    return mutate_values(result, peer, operations_by_source, dependencies,
                         lower_bound, upper_bound)


def mutate_values(candidate, peer, operations_by_source, dependencies,
                  lower_bound=0, upper_bound=100):
    """Change input values of one action; structure and bound fields stay.

    Only actions with inputs can change. A mutation that only touched a
    response-bound field is restored by rebinding and would leave the
    candidate unchanged, wasting HTTP requests, so retry a few times.
    """
    result = deepcopy(candidate)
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
