"""Running a test and measuring it.

* ``execution``: sends a test's requests (resolving references), collects
  status codes and the instrumentation's branch and line records.
* ``targets``: the search targets (branch, line, status class).
* ``heuristics``: the h value of a test for each target.
* ``archive``: every executed test, the best test per target, coverage over
  time; the measure all algorithms are compared on.
* ``budget``: the HTTP request counter and limit.
"""
