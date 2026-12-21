"""How a test is represented and changed.

* ``candidates``: one request (action) and its parameter values: schema
  sampling, value mutation, negative (schema-violating) values.
* ``sequences``: a test as a sequence of requests with ``$response``
  references between them: sampling, structural mutation, crossover.
"""
