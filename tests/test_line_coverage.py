import asyncio
import inspect
import json
import unittest

from src.instrumentation import (
    ASGITelemetryMiddleware,
    TELEMETRY_HEADER,
    get_line_catalog,
    get_line_scores,
    instrument_branches,
    reset_branch_distances,
)


def _divide(x):
    return 10 // x


@instrument_branches
def guarded(x):
    if x > 0:
        pass
    try:
        y = _divide(x)
    except ZeroDivisionError:
        y = 0
    if x < 0:
        raise ValueError("negative")
    return y


def _line(offset):
    """Real file line of the statement ``offset`` lines below ``def guarded``."""
    return f"guarded:{inspect.getsourcelines(guarded)[1] + 1 + offset}"


def _run(x):
    reset_branch_distances()
    try:
        guarded(x)
    except ValueError:
        pass
    return get_line_scores()


class LineCoverageTests(unittest.TestCase):
    def test_catalog_uses_real_file_lines_of_statements(self):
        expected = [_line(offset) for offset in range(1, 10)]
        self.assertEqual(list(guarded.__line_ids__), expected)
        self.assertEqual(list(guarded.__branch_ids__),
                         ["guarded:gt:1", "guarded:except:2", "guarded:lt:3"])

    def test_completed_lines_score_one_and_unreached_lines_are_missing(self):
        scores = _run(1)
        self.assertEqual(scores[_line(1)], 1.0)   # if x > 0
        self.assertEqual(scores[_line(2)], 1.0)   # pass
        self.assertEqual(scores[_line(4)], 1.0)   # y = _divide(x)
        self.assertNotIn(_line(5), scores)        # except
        self.assertNotIn(_line(8), scores)        # raise
        self.assertEqual(scores[_line(9)], 1.0)   # return y

    def test_exception_from_callee_interrupts_the_calling_line(self):
        scores = _run(0)
        self.assertEqual(scores[_line(4)], 0.5)   # 10 // 0 raised inside _divide
        self.assertEqual(scores[_line(6)], 1.0)   # y = 0
        self.assertNotIn(_line(2), scores)

    def test_explicit_raise_statement_counts_as_completed(self):
        scores = _run(-1)
        self.assertEqual(scores[_line(8)], 1.0)
        self.assertNotIn(_line(9), scores)

    def test_catalog_lists_all_lines_of_reached_functions_only(self):
        reset_branch_distances()
        self.assertEqual(get_line_catalog(), ())
        guarded(1)
        self.assertEqual(get_line_catalog(), guarded.__line_ids__)

    def test_asgi_header_carries_lines_measured_in_worker_threads(self):
        async def app(scope, receive, send):
            await asyncio.to_thread(guarded, 0)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        messages = []

        async def send(message):
            messages.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        asyncio.run(ASGITelemetryMiddleware(app)({"type": "http"}, receive, send))
        headers = dict(messages[0]["headers"])
        telemetry = json.loads(headers[TELEMETRY_HEADER.encode()])
        self.assertEqual(telemetry["line_catalog"], list(guarded.__line_ids__))
        self.assertEqual(telemetry["line_scores"][_line(4)], 0.5)


if __name__ == "__main__":
    unittest.main()
