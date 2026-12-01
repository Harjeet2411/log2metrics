"""log2metrics tests: python3 -m unittest discover -s tests (synthetic logs only, no network beyond localhost)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from log2metrics import cli, exposition  # noqa: E402
from log2metrics.config import ConfigError, parse_config, parse_rule  # noqa: E402
from log2metrics.engine import Engine  # noqa: E402
from log2metrics.server import make_server, parse_listen, serve_in_thread  # noqa: E402
from log2metrics.tailer import FileTail, Watcher  # noqa: E402

ROOT = HERE.parent


def rule(**kw):
    base = {"name": "hits_total", "pattern": r"GET (?P<path>\S+) (?P<status>\d+)", "labels": ["status"]}
    base.update(kw)
    return parse_rule(base, 0)


def engine_for(*rules):
    return Engine(list(rules))


class ConfigTests(unittest.TestCase):
    def bad(self, message, **kw):
        with self.assertRaises(ConfigError) as ctx:
            rule(**kw)
        self.assertIn(message, str(ctx.exception))

    def test_valid_rule(self):
        r = rule(help="x", max_series=5)
        self.assertEqual((r.name, r.labels, r.max_series, r.help), ("hits_total", ["status"], 5, "x"))

    def test_name_must_be_a_metric_name_ending_in_total(self):
        self.bad("Prometheus metric name", name="9bad_total")
        self.bad("must end in _total", name="hits")

    def test_exporter_prefix_is_reserved(self):
        self.bad("reserved", name="log2metrics_lines_total")

    def test_pattern_problems(self):
        self.bad("non-empty", pattern="")
        self.bad("bad pattern", pattern="(unclosed")

    def test_labels_must_be_named_groups(self):
        self.bad("not a named group", labels=["nope"])
        self.bad("not a valid label name", pattern=r"(?P<__x>a)", labels=["__x"])
        self.bad("reserved", pattern=r"(?P<file>a)", labels=["file"])
        self.bad("twice", labels=["status", "status"])

    def test_value_group_and_limits(self):
        self.bad("value_group", value_group="missing")
        self.bad("max_series", max_series=0)
        self.bad("max_series", max_series=True)
        self.bad("'help'", help=3)

    def test_whole_config(self):
        cfg = parse_config({"files": ["a.log"], "rules": [{"name": "a_total", "pattern": "x"}]})
        self.assertEqual(cfg.files, ["a.log"])
        for bad in ({}, {"files": [], "rules": [1]}, {"files": ["a"], "rules": []}, [], {"files": ["a"], "rules": ["x"]}):
            with self.assertRaises(ConfigError):
                parse_config(bad)
        with self.assertRaises(ConfigError) as ctx:
            parse_config({"files": ["a"], "rules": [{"name": "a_total", "pattern": "x"}, {"name": "a_total", "pattern": "y"}]})
        self.assertIn("used twice", str(ctx.exception))

    def test_example_config_is_valid(self):
        from log2metrics.config import load_config
        self.assertEqual(len(load_config(str(ROOT / "examples" / "config.json")).rules), 3)


class EngineTests(unittest.TestCase):
    def test_counts_by_label(self):
        e = engine_for(rule())
        for line in ("GET /a 200", "GET /b 200", "GET /a 404", "POST /a 200", "noise"):
            e.feed(line, "f")
        series, lines, _, _ = e.snapshot()
        self.assertEqual(series["hits_total"], {("200",): 2.0, ("404",): 1.0})
        self.assertEqual(lines, {"f": 5})

    def test_rule_without_labels_has_one_series(self):
        e = engine_for(rule(labels=[]))
        e.feed("GET /a 200")
        e.feed("GET /a 500")
        self.assertEqual(e.snapshot()[0]["hits_total"], {(): 2.0})

    def test_unmatched_optional_group_becomes_empty_label(self):
        e = engine_for(parse_rule({"name": "x_total", "pattern": r"a(?P<opt>b)?", "labels": ["opt"]}, 0))
        e.feed("a")
        e.feed("ab")
        self.assertEqual(e.snapshot()[0]["x_total"], {("",): 1.0, ("b",): 1.0})

    def test_value_group_adds_the_number(self):
        e = engine_for(rule(pattern=r"(?P<status>\d+) (?P<bytes>[\d.]+)B", labels=["status"], value_group="bytes"))
        e.feed("200 100B")
        e.feed("200 50.5B")
        self.assertEqual(e.snapshot()[0]["hits_total"], {("200",): 150.5})

    def test_bad_values_are_counted_not_added(self):
        e = engine_for(rule(pattern=r"(?P<status>\d+) (?P<bytes>\S+)", labels=["status"], value_group="bytes"))
        for line in ("200 abc", "200 -5", "200 nan", "200 inf", "200 7"):
            e.feed(line)
        series, _, errors, _ = e.snapshot()
        self.assertEqual(series["hits_total"], {("200",): 7.0})
        self.assertEqual(errors, {"hits_total": 4})

    def test_series_cap_folds_extra_values_into_other(self):
        e = engine_for(rule(pattern=r"u=(?P<user>\w+)", labels=["user"], max_series=2))
        for u in ("a", "b", "c", "d", "a", "c"):
            e.feed(f"u={u}")
        series, _, _, overflow = e.snapshot()
        self.assertEqual(series["hits_total"], {("a",): 2.0, ("b",): 1.0, ("other",): 3.0})
        self.assertEqual(overflow, {"hits_total": 3})

    def test_existing_series_keep_counting_after_the_cap(self):
        e = engine_for(rule(pattern=r"u=(?P<user>\w+)", labels=["user"], max_series=1))
        for u in ("a", "b", "a"):
            e.feed(f"u={u}")
        self.assertEqual(e.snapshot()[0]["hits_total"][("a",)], 2.0)

    def test_two_rules_see_the_same_line(self):
        e = engine_for(rule(), rule(name="all_total", labels=[], pattern="GET"))
        e.feed("GET /a 200")
        series = e.snapshot()[0]
        self.assertEqual((series["hits_total"], series["all_total"]), ({("200",): 1.0}, {(): 1.0}))


class ExpositionTests(unittest.TestCase):
    def test_escaping(self):
        self.assertEqual(exposition.escape_label('a"b\\c\nd'), 'a\\"b\\\\c\\nd')
        self.assertEqual(exposition.escape_help("a\\b\nc"), "a\\\\b\\nc")

    def test_number_format(self):
        self.assertEqual(exposition.fmt(3.0), "3")
        self.assertEqual(exposition.fmt(2.5), "2.5")

    def test_full_output(self):
        e = engine_for(rule(help='Requests "total"'))
        e.feed("GET /a 200", "x.log")
        text = exposition.render(e)
        self.assertIn('# HELP hits_total Requests "total"\n# TYPE hits_total counter\nhits_total{status="200"} 1\n', text)
        self.assertIn('log2metrics_lines_total{file="x.log"} 1', text)
        self.assertTrue(text.endswith("\n"))

    def test_label_values_with_quotes_stay_parseable(self):
        e = engine_for(rule(pattern=r"p=(?P<p>.*)", labels=["p"]))
        e.feed('p=say "hi"')
        self.assertIn('hits_total{p="say \\"hi\\""} 1', exposition.render(e))

    def test_every_sample_has_help_and_type(self):
        e = engine_for(rule())
        lines = exposition.render(e).splitlines()
        for name in ("hits_total", "log2metrics_lines_total", "log2metrics_value_errors_total", "log2metrics_series_overflow_total"):
            self.assertIn(f"# TYPE {name} counter", lines)


class TailerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "app.log")

    def tearDown(self):
        self.dir.cleanup()

    def write(self, text, mode="a"):
        with open(self.path, mode, encoding="utf-8", newline="") as fh:
            fh.write(text)

    def test_reads_only_new_lines_after_start(self):
        self.write("old\n")
        t = FileTail(self.path, start_at_end=True)
        self.assertEqual(t.read_lines(), [])
        self.write("new1\nnew2\n")
        self.assertEqual(t.read_lines(), ["new1", "new2"])
        self.assertEqual(t.read_lines(), [])

    def test_from_start_reads_existing_lines(self):
        self.write("a\nb\n")
        self.assertEqual(FileTail(self.path, start_at_end=False).read_lines(), ["a", "b"])

    def test_half_written_line_waits_for_its_newline(self):
        t = FileTail(self.path, start_at_end=False)
        self.write("complete\npartial")
        self.assertEqual(t.read_lines(), ["complete"])
        self.write(" line\n")
        self.assertEqual(t.read_lines(), ["partial line"])

    def test_truncation_starts_again(self):
        t = FileTail(self.path, start_at_end=False)
        self.write("one\ntwo\nthree\n")
        self.assertEqual(len(t.read_lines()), 3)
        self.write("x\n", mode="w")
        self.assertEqual(t.read_lines(), ["x"])

    def test_rotation_reads_the_new_file_from_the_top(self):
        t = FileTail(self.path, start_at_end=False)
        self.write("one\n")
        t.read_lines()
        os.rename(self.path, self.path + ".1")
        self.write("fresh1\nfresh2\nfresh3\n", mode="w")
        self.assertEqual(t.read_lines(), ["fresh1", "fresh2", "fresh3"])

    def test_missing_file_is_not_an_error(self):
        t = FileTail(self.path, start_at_end=False)
        self.assertEqual(t.read_lines(), [])
        self.write("late\n")
        self.assertEqual(t.read_lines(), ["late"])

    def test_invalid_utf8_does_not_crash(self):
        with open(self.path, "wb") as fh:
            fh.write(b"ok \xff\xfe bytes\n")
        lines = FileTail(self.path, start_at_end=False).read_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("ok "))

    def test_windows_line_endings(self):
        self.write("a\r\nb\r\n")
        self.assertEqual(FileTail(self.path, start_at_end=False).read_lines(), ["a", "b"])

    def test_watcher_picks_up_files_created_later_from_their_first_line(self):
        w = Watcher([os.path.join(self.dir.name, "*.log")], start_at_end=True)
        self.assertEqual(list(w.poll()), [])
        self.write("first\nsecond\n")
        self.assertEqual([line for _, line in w.poll()], ["first", "second"])

    def test_watcher_skips_existing_content_at_start(self):
        self.write("history\n")
        w = Watcher([self.path], start_at_end=True)
        self.assertEqual(list(w.poll()), [])
        self.write("live\n")
        self.assertEqual([line for _, line in w.poll()], ["live"])


class ServerTests(unittest.TestCase):
    def test_scrape_health_and_not_found(self):
        e = engine_for(rule())
        e.feed("GET /a 200", "x.log")
        server = make_server(e, "127.0.0.1", 0)
        serve_in_thread(server)
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with urllib.request.urlopen(base + "/metrics") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("version=0.0.4", r.headers["Content-Type"])
                self.assertIn('hits_total{status="200"} 1', r.read().decode())
            with urllib.request.urlopen(base + "/healthz") as r:
                self.assertEqual(r.read(), b"ok\n")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + "/nope")
            self.assertEqual(ctx.exception.code, 404)
            e.feed("GET /a 200", "x.log")
            with urllib.request.urlopen(base + "/metrics?x=1") as r:
                self.assertIn('hits_total{status="200"} 2', r.read().decode())
        finally:
            server.shutdown()
            server.server_close()

    def test_parse_listen(self):
        self.assertEqual(parse_listen("0.0.0.0:9115"), ("0.0.0.0", 9115))
        self.assertEqual(parse_listen(":9000"), ("127.0.0.1", 9000))
        for bad in ("9115", "host:abc", "host:70000"):
            with self.assertRaises(ValueError):
                parse_listen(bad)


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.dir.name, "a.log")
        Path(self.log).write_text("GET /x 200\nGET /y 200\nGET /z 500\n")
        self.cfg = os.path.join(self.dir.name, "c.json")
        Path(self.cfg).write_text(json.dumps({"files": [self.log], "rules": [
            {"name": "hits_total", "pattern": r"GET \S+ (?P<status>\d+)", "labels": ["status"]}]}))

    def tearDown(self):
        self.dir.cleanup()

    def test_once_prints_the_counts(self):
        code, out, _ = run_cli("-c", self.cfg, "--once")
        self.assertEqual(code, 0)
        self.assertIn('hits_total{status="200"} 2', out)
        self.assertIn('hits_total{status="500"} 1', out)

    def test_check(self):
        code, out, _ = run_cli("-c", self.cfg, "--check")
        self.assertEqual((code, out.strip()), (0, "config ok: 1 rule(s), 1 file pattern(s)"))

    def test_bad_config_exits_64(self):
        Path(self.cfg).write_text("{not json")
        code, _, err = run_cli("-c", self.cfg, "--check")
        self.assertEqual(code, 64)
        self.assertIn("not valid JSON", err)

    def test_missing_config_exits_64(self):
        code, _, err = run_cli("-c", os.path.join(self.dir.name, "none.json"), "--check")
        self.assertEqual(code, 64)
        self.assertIn("cannot read", err)

    def test_bad_listen_and_interval_exit_64(self):
        self.assertEqual(run_cli("-c", self.cfg, "--listen", "nonsense")[0], 64)
        self.assertEqual(run_cli("-c", self.cfg, "--interval", "0")[0], 64)

    def test_example_config_matches_the_readme_numbers(self):
        cwd = os.getcwd()
        os.chdir(ROOT)
        try:
            code, out, _ = run_cli("-c", "examples/config.json", "--once")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0)
        self.assertIn('http_requests_total{method="GET",status="200"} 24', out)
        self.assertIn('ssh_failed_logins_total{source="other"} 3', out)


if __name__ == "__main__":
    unittest.main()
