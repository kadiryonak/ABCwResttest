# REST API test generator

Run commands from the project root with the virtual environment active. To set
up a fresh checkout:

```bash
python -m venv venv
venv/bin/python -m pip install -r requirements.txt
```

For a complete real HTTP check that starts and stops its own Uvicorn server:

```bash
venv/bin/python scripts/live_check.py
```

This runs an HTTP smoke check and the full ABC search. It writes the complete
search output to `live-check.log` and prints the coverage summary. The execution
environment used for the in-memory tests cannot bind TCP sockets, so this command
must be run in a terminal with local socket access.

Start the API in one terminal:

```bash
uvicorn src.api:app --reload
```

Run the search in another terminal:

```bash
python -m src.main
```

Run the tests:

```bash
python -m unittest discover -s tests -v
```

`src/instrumentation/ast_transform.py` finds supported code constructs and inserts probes.
`src/instrumentation/runtime.py` records measurements during execution.
`src/instrumentation/__init__.py` exposes their public interface.
`src/archive.py` keeps evaluated candidates and covered branch targets.
`src/sequences.py` records response-to-input links inferred from OpenAPI
schemas and provides sequence sampling/mutation.
`src/dependency_validation.py` compares standalone and linked executions for
each inferred link.

The example API exposes `/calculate`, `/transform`, `/process/{item_id}`,
`POST /resources`, `GET /resources/{resource_id}`, `GET /catalog`, and
`POST /orders`, `GET /orders/{order_id}`, and `POST /checkout`.
The search reads the operations from OpenAPI, probes each one, and generates
candidates for the operation that reports the selected branch target.

Input generation supports integer and number ranges, strings, booleans, enums,
nullable values, arrays, nested objects, optional fields, and JSON request bodies.
It resolves local OpenAPI schema references and places query, path, header, and
cookie values in their HTTP locations. ABC mutates one input field at a time,
using the numeric ABC formula for numeric values and schema-aware changes for
other types. The archive keeps the operation where each branch was observed.

A candidate can contain up to three ordered HTTP calls. The resource workflow
creates an item with `POST /resources`, reads its returned ID, and uses that ID in
`GET /resources/{resource_id}`. State is reset before each candidate evaluation.
The catalog example binds `GET /catalog`'s `result.product_id` to the JSON
body of `POST /orders`. `POST /checkout` consumes both the catalog product ID
and the order ID from two earlier actions. A dependency stores the producer operation and response
path plus the consumer operation, input location, and input path. Exact field
name/type matches work across methods; a narrow collection-ID rule supports
POST-to-GET. Feedback from both calls is combined, including telemetry in 404
responses. The demo resource and order stores use the explicit `/__reset` endpoint.
Structural mutation can add, remove, or safely swap calls and repair response
reference indices. It can also release a binding to explore mismatched values.
Inferred links are hypotheses. The runner records status and consumer branch
differences between standalone and linked calls; an invalid link is recorded as
inconclusive instead of stopping the search. One comparison does not prove or
disprove a dependency, and no confidence score is kept yet.

The automated suite includes an in-memory ASGI transport that exercises real
FastAPI routing and validation without a socket. It currently has 56 tests; the
nine-operation ABC run covers 94 of 94 catalogued true/false branch targets
in 689 candidate evaluations. Before these new endpoints were added, the search
was run against a live Uvicorn server through TCP: the HTTP
smoke check passed and ABC recorded 485 candidate evaluations, 86/86 covered
targets, and no uncovered targets. That older output is in `live-check.log`.
This is a result for the demo SUT, not a general benchmark result.

The generator currently targets valid inputs for these common schemas. It does
not generate values for regex patterns, specialized string formats, or non-JSON
request bodies, or general multi-request stateful workflows.

## Instrumentation scope

Add `@instrument_branches` to a function to measure its supported control flow.
The instrumentation covers numeric and discrete comparisons, chained comparisons,
conditional `and`/`or`/`not`, truthiness tests, `if` expressions, assertions,
`for`/`async for`/`while`, comprehensions, `match` case selection, exception handler
selection, and loop and `try` `else` blocks.

Integer comparisons use numeric branch distance. Membership, identity, truthiness,
case selection, exceptions, and loop entry use binary distance (0 or 1). The
current implementation instruments decorated functions only. Pattern internals,
arbitrary exception paths, and Boolean expressions used outside conditional tests
are not independent coverage goals.
