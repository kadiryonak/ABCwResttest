import json

import requests
from urllib.parse import quote

from .budget import RequestCounter
from .candidates import random_sampling
from .targets import covered_line_targets, line_targets, operation_name, status_target


def _send_request(request_counter=None, **kwargs):
    if request_counter is not None:
        request_counter.record_attempt()
    return requests.request(**kwargs)


TELEMETRY_HEADER = "x-resttest-telemetry"
TELEMETRY_FIELDS = ("branch_catalog", "branch_prerequisites", "branch_distances",
                    "line_catalog", "line_scores")
_EMPTY_TELEMETRY = {"branch_catalog": [], "branch_prerequisites": {}, "branch_distances": {},
                    "line_catalog": [], "line_scores": {}}


def read_telemetry(response):
    """Split a SUT response into its own JSON body and the branch telemetry.

    Telemetry is read from the ``x-resttest-telemetry`` header (middleware
    channel, body untouched) or from body fields (in-band demo channel).
    """
    try:
        body = response.json()
    except ValueError:
        body = getattr(response, "text", None) or None
    header = (getattr(response, "headers", None) or {}).get(TELEMETRY_HEADER)
    if header is not None:
        return body, {**_EMPTY_TELEMETRY, **json.loads(header)}
    if isinstance(body, dict) and "branch_distances" in body:
        return body, {name: body.get(name, _EMPTY_TELEMETRY[name])
                      for name in TELEMETRY_FIELDS}
    return body, None


def _wire_value(value):
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return ",".join(map(_wire_value, value))
    return str(value)


def _resolve_references(value, previous_results):
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            reference = value["$response"]
            index = reference["action"]
            if not isinstance(index, int) or index < 0 or index >= len(previous_results):
                raise ValueError(f"Invalid response reference: {reference}")
            result = previous_results[index]
            for key in reference["path"]:
                result = result[key]
            return result
        return {key: _resolve_references(item, previous_results)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_references(item, previous_results) for item in value]
    return value


def _request_kwargs(action, base_url):
    path = action["path"]
    for name, value in action.get("path_params", {}).items():
        path = path.replace("{" + name + "}", quote(_wire_value(value), safe=""))
    if "{" in path:
        raise ValueError(f"Missing path parameter in {path}")

    kwargs = {
        "method": action["method"],
        "url": base_url + path,
        "params": action.get("params", {}),
        "timeout": 5,
    }
    if action.get("headers"):
        kwargs["headers"] = {key: _wire_value(value) for key, value in action["headers"].items()}
    if action.get("cookies"):
        kwargs["cookies"] = {key: _wire_value(value) for key, value in action["cookies"].items()}
    if "json" in action:
        kwargs["json"] = action["json"]
    if "form" in action:
        # Form fields are flat key/value pairs; ``None`` means "not sent".
        kwargs["data"] = {key: _wire_value(value) for key, value in action["form"].items()
                          if value is not None}

    return kwargs


def execute_candidate(candidate, base_url, archive=None, reset_path=None,
                      request_counter=None, auth=None):
    """Execute an HTTP sequence and combine branch feedback from all actions.

    ``auth`` (a ``TokenAuthenticator``) adds the credential to actions whose
    operation is secured; a login, when needed, counts against the budget.
    """
    if not candidate:
        raise ValueError("A candidate must contain at least one HTTP action")
    secured = auth is not None and any(action.get("auth") for action in candidate)
    if request_counter is not None:
        login = auth.login_cost(reset_path is not None) if secured else 0
        request_counter.ensure(len(candidate) + (reset_path is not None) + login)
    if reset_path is not None:
        reset_response = _send_request(
            request_counter,
            method="POST", url=base_url + reset_path, timeout=5
        )
        reset_response.raise_for_status()
        if auth is not None:
            auth.after_reset()

    results = []
    catalog = []
    prerequisites = {}
    distances = {}
    sources = {}
    line_catalog = []
    line_scores = {}
    statuses = []
    stopped_at = None
    stopped_reason = None
    for position, original in enumerate(candidate):
        try:
            action = _resolve_references(original, results)
        except (KeyError, IndexError, TypeError) as exc:
            # A producer's response lacks the referenced field (it failed, for
            # example after a negative mutation): the rest of the chain cannot
            # be sent as written, so the sequence stops here.
            stopped_at = position
            stopped_reason = f"{type(exc).__name__}: {exc}"
            break
        kwargs = _request_kwargs(action, base_url)
        if action.get("auth") and auth is not None:
            auth.apply(kwargs)
        response = _send_request(request_counter, **kwargs)
        payload, telemetry = read_telemetry(response)
        if telemetry is None:
            if response.status_code < 400:
                raise ValueError(f"No branch telemetry from {action['method']} {action['path']}")
            # A rejected request (for example framework validation answering
            # 422 before any measured code runs) measured nothing.
            telemetry = dict(_EMPTY_TELEMETRY)
        results.append(payload)
        statuses.append(response.status_code)
        prerequisites.update({
            branch_id: [tuple(guard) for guard in guards]
            for branch_id, guards in telemetry.get("branch_prerequisites", {}).items()
        })
        for branch_id in telemetry["branch_catalog"]:
            if branch_id not in sources:
                catalog.append(branch_id)
                sources[branch_id] = (original["method"], original["path"])
        for branch_id, measurement in telemetry["branch_distances"].items():
            previous = distances.get(branch_id, measurement)
            distances[branch_id] = {
                outcome: min(measurement[outcome], previous[outcome])
                for outcome in ("true", "false")
            }

        # A line keeps its best score over the actions of the sequence.
        line_catalog.extend(line_id for line_id in telemetry["line_catalog"]
                            if line_id not in line_catalog)
        for line_id, score in telemetry["line_scores"].items():
            line_scores[line_id] = max(score, line_scores.get(line_id, 0))

    combined = {
        "result": (results[-1].get("result") if isinstance(results[-1], dict)
                   and "branch_distances" in results[-1] else results[-1]),
        "branch_catalog": tuple(catalog),
        "branch_prerequisites": prerequisites,
        "branch_distances": distances,
        "line_catalog": tuple(line_catalog),
        "line_scores": line_scores,
        "action_results": results,
        "action_statuses": statuses,
        "stopped_at": stopped_at,
        "stopped_reason": stopped_reason,
    }
    if archive is not None:
        covered_statuses = set()
        for action, code in zip(candidate, statuses):
            target = status_target(action["method"], action["path"], code)
            if target.outcome is not None:
                covered_statuses.add(target)
                archive.record_status(operation_name(action["method"], action["path"]), code)
        archive.record(candidate, distances, catalog, branch_sources=sources,
                       known_targets=line_targets(line_catalog),
                       covered_targets=covered_line_targets(line_scores) | covered_statuses)

    return response, combined


def fitness_function(candidate, base_url, target_branch_id, target_outcome,
                     archive=None, reset_path=None, request_counter=None, auth=None):
    response, payload = execute_candidate(candidate, base_url, archive, reset_path,
                                          request_counter, auth)
    distances = payload["branch_distances"]
    prerequisites = payload["branch_prerequisites"].get(target_branch_id, [])
    outcome_key = "true" if target_outcome else "false"

    if target_branch_id in distances:
        distance = distances[target_branch_id][outcome_key]
        fitness = 1 / (1 + distance)
        if prerequisites:
            fitness = 0.5 + 0.5 * fitness
        stage = "target"
    else:
        # Score the first enclosing guard that prevents reaching the target.
        guard = next(
            (
                (guard_id, guard_outcome)
                for guard_id, guard_outcome in prerequisites
                if guard_id in distances
                and distances[guard_id]["true" if guard_outcome else "false"] > 0
            ),
            None,
        )
        if guard is None:
            # An earlier exception can skip a later condition without an
            # enclosing guard. No distance was measured for this candidate.
            distance = None
            fitness = 0.0
            stage = "unreached"
        else:
            guard_id, guard_outcome = guard
            distance = distances[guard_id]["true" if guard_outcome else "false"]
            fitness = 0.5 / (1 + distance)
            stage = f"guard {guard_id}={guard_outcome}"

    # Mesafe sıfırsa seçilen dal çalıştı.
    target_covered = target_branch_id in distances and distance == 0

    print(f"Input: {candidate[0]}, Status: {response.status_code}, "
          f"Branch: {target_branch_id}={target_outcome}, "
          f"Stage: {stage}, Covered: {target_covered}, Distance: {distance}, "
          f"Fitness: {fitness:.4f}")

    return fitness
