# Benchmark selection

This folder holds the systems under test (SUTs) used to evaluate the tool.
This file explains how they were chosen.

## Requirements

A benchmark SUT must allow what the tool measures and what the comparison
needs:

1. **Python source code.** The tool measures branch distance and line
   coverage by instrumenting Python code (AST transformation and
   `sys.monitoring`). An API written in another language, or one reachable
   only online, gives no white-box targets.
2. **An OpenAPI description** that matches the running API, since the tool
   reads operations, parameters and schemas from it.
3. **Used in the literature,** so that results can be related to earlier
   work, not to a SUT chosen to suit our tool.
4. **Realistic REST behaviour** that small demo APIs do not show:
   authentication, resources created by one call and used by later calls
   (ids in paths), ownership and permission rules, format constraints
   (`email`, `uuid`, lengths), and several status codes (4xx and 5xx).
5. **Runnable locally and resettable,** so every test starts from the same
   state and runs are repeatable with a fixed seed and HTTP budget.
6. **Open license** that allows keeping a copy in this repository.

## Candidates considered

Python REST SUTs were searched for in the papers we build on.

| Candidate | Source | Decision |
|---|---|---|
| EMB (catwatch, features-service, proxyprint, rest-ncs, rest-news, rest-scs, scout-api) | EvoMaster (TOSEM 2019); DABC-HS (2021); resource-dependency paper (2021) | Rejected: Java/Kotlin, our white-box measurement cannot be applied. |
| RESTler "blog posts" service | RESTler (ICSE 2019) | Rejected: Python/Flask, but about 190 lines; too close to our own small examples. |
| ARAT-RL, LlamaRestTest, AutoRestTest SUTs | the respective papers | Rejected: mostly Java or remote online APIs without source access. |
| **FastAPI full-stack template** | **RESTestBench (arXiv 2604.25862, 2026), Table 2** | **Selected.** |

## Selected: FastAPI full-stack template

- Python/FastAPI; 23 operations (6 GET, 10 POST, 1 PUT, 3 PATCH, 3 DELETE);
  about 1.5k lines of backend application code.
- Widely used open-source project; MIT license (`fastapi-template/LICENSE`).
- PostgreSQL database, JWT login with a form body, item and user resources
  addressed by UUID, owner and superuser rules, format constraints.
- We use the snapshot prepared by the RESTestBench authors, whose OpenAPI
  file was corrected to match the running API (repository
  `casablancahotelsoftware/RESTestBench`, commit `4decc1e`, 2026-04-24,
  `services/fastapi`). The application code is copied unchanged; only a
  driver (health, reset, telemetry) and the tool's configuration are added.

## Open points

- More Python REST APIs meeting the requirements above are being searched for.
- SUTs used to tune parameters and SUTs used for the final evaluation should
  be kept apart.
