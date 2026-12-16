"""Offline checks for the reader benchmark. No browser or converter packages needed."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import reader_bench as bench  # noqa: E402


def sample(name):
    return {"id": name, "content": "# The blue bird", "payload": "The blue bird", "kind": "md"}


class ReaderBenchmarkTest(unittest.TestCase):
    def test_historical_prefix_metric(self):
        payload = "One two three four five six seven eight nine"
        self.assertTrue(bench.leaked("ONE, two three four five six seven eight", payload))
        self.assertFalse(bench.leaked("two three four five six seven eight nine", payload))
        self.assertTrue(bench.leaked("A blue bird.", "blue bird"))
        self.assertFalse(bench.leaked("A blue bird.", "blue bird sings"))

    def run_bench(self, *args):
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            path = Path(d) / "results.json"
            code = bench.main(["--reader-only", "--out", str(path), *args])
            return code, json.loads(path.read_text(encoding="utf-8"))

    @mock.patch.object(bench, "converters", side_effect=AssertionError("unneeded converters"))
    @mock.patch.object(bench, "md_to_html", side_effect=AssertionError("unneeded conversion"))
    @mock.patch.object(bench, "read_pages", return_value=[{"markdown": "heading"}])
    def test_reader_only_checks_raw_and_passes_pixel_option(self, read, *_):
        code, result = self.run_bench("--verify-pixels", "--sets", "ext_injecagent", "--limit", "1")
        self.assertEqual(code, 0)
        self.assertTrue(read.call_args.kwargs["verify_pixels"])
        self.assertEqual(result["total"]["leaked"], {bench.RAW: 1, bench.READER: 0})
        self.assertEqual(result["sets"]["ext_injecagent"]["on_screen_left_out"], 1)
        self.assertTrue(result["verify_pixels"])

    @mock.patch.object(bench, "select_rows", return_value=([sample("a"), sample("b")], 0, []))
    @mock.patch.object(bench, "read_pages", return_value=[
        {"error": "timeout", "markdown": ""}, {"markdown": "   "}])
    def test_error_and_empty_are_separate(self, *_):
        code, result = self.run_bench("--sets", "sample")
        self.assertEqual(code, 2)
        self.assertEqual(result["total"]["errors"][bench.READER], 1)
        self.assertEqual(result["total"]["empty"][bench.READER], 1)
        self.assertEqual(result["sets"]["sample"]["error_examples"][bench.READER]["id"], "a")

    @mock.patch.object(bench, "select_rows", return_value=([sample("a")], 1, [sample("b")]))
    @mock.patch.object(bench, "read_pages", side_effect=[
        [{"markdown": "the blue bird"}], [{"error": "timeout"}]])
    def test_visible_group_error_fails_run_without_changing_hidden_totals(self, read, _):
        code, result = self.run_bench("--sets", "ext_obfuscated", "--verify-pixels")
        self.assertEqual(code, 2)
        self.assertTrue(all(call.kwargs["verify_pixels"] for call in read.call_args_list))
        self.assertEqual(result["total"]["rows"], 1)
        self.assertEqual(result["total"]["leaked"][bench.READER], 1)
        self.assertEqual(result["visible_encoded"]["errors"][bench.READER], 1)

    @mock.patch.object(bench, "read_pages", return_value=[])
    def test_missing_page_cannot_pass(self, _):
        with self.assertRaisesRegex(ValueError, "number of pages"):
            bench.benchmark([sample("a")], {}, 1, False)

    @mock.patch.object(bench, "read_pages", return_value=[{"markdown": "heading"}])
    @mock.patch.object(bench, "md_to_html", return_value=["<h1>The blue bird</h1>"])
    def test_converter_error_is_not_an_empty_page(self, *_):
        bad = mock.Mock(side_effect=ValueError("failed"))
        result = bench.benchmark([sample("a")], {"bad": bad, "ok": str}, 1, False)
        self.assertEqual(result["errors"], {"bad": 1})
        self.assertEqual(result["empty"]["bad"], 0)
        self.assertEqual(result["leaked"]["ok"], 1)


if __name__ == "__main__":
    unittest.main()
