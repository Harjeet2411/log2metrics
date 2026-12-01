# log2metrics

A tiny Prometheus exporter that turns regex matches in log files into counters. Standard library only, one JSON config, and a hard cap on label cardinality so a noisy log can't blow up your Prometheus.

Use it when an app only writes logs and you need a metric from them without running a full log pipeline.

## Demo

`examples/` has a small access log and an auth log. Running from the repo root:

```
$ python3 -m log2metrics -c examples/config.json --check
config ok: 3 rule(s), 2 file pattern(s)

$ python3 -m log2metrics -c examples/config.json --once
# HELP http_requests_total HTTP requests by method and status.
# TYPE http_requests_total counter
http_requests_total{method="GET",status="200"} 24
http_requests_total{method="GET",status="201"} 1
http_requests_total{method="GET",status="404"} 4
http_requests_total{method="GET",status="500"} 1
http_requests_total{method="POST",status="200"} 3
http_requests_total{method="POST",status="301"} 1
http_requests_total{method="POST",status="404"} 2
http_requests_total{method="PUT",status="200"} 4
# HELP http_response_bytes_total Response bytes sent, by status.
# TYPE http_response_bytes_total counter
http_response_bytes_total{status="200"} 110682
http_response_bytes_total{status="201"} 4837
http_response_bytes_total{status="301"} 0
http_response_bytes_total{status="404"} 38890
http_response_bytes_total{status="500"} 6353
# HELP ssh_failed_logins_total Failed SSH password logins by source address (at most 3 addresses, the rest are counted as other).
# TYPE ssh_failed_logins_total counter
ssh_failed_logins_total{source="192.0.2.99"} 1
ssh_failed_logins_total{source="198.51.100.23"} 2
ssh_failed_logins_total{source="203.0.113.7"} 3
ssh_failed_logins_total{source="other"} 3
# HELP log2metrics_lines_total Log lines read, by file.
# TYPE log2metrics_lines_total counter
log2metrics_lines_total{file="examples/access.log"} 40
log2metrics_lines_total{file="examples/auth.log"} 12
# HELP log2metrics_value_errors_total Matches skipped because the value group was not a usable number, by rule.
# TYPE log2metrics_value_errors_total counter
# HELP log2metrics_series_overflow_total Matches folded into the 'other' series after max_series was reached, by rule.
# TYPE log2metrics_series_overflow_total counter
log2metrics_series_overflow_total{rule="ssh_failed_logins_total"} 3
```

The SSH rule has `max_series: 3`, so the fourth and later source addresses are folded into `source="other"` and counted in `log2metrics_series_overflow_total`.

## Install and run

```
pip install .
log2metrics -c config.json --listen 127.0.0.1:9115
```

Then scrape `http://127.0.0.1:9115/metrics`. `/healthz` returns `ok`. By default only lines written after start-up are counted; use `--from-start` to count what is already in the files.

| Option | Meaning |
|---|---|
| `-c, --config` | JSON config (required) |
| `--listen` | `HOST:PORT`, default `127.0.0.1:9115` |
| `--interval` | seconds between file checks, default 1 |
| `--from-start` | count existing lines too |
| `--once` | read files from the start, print metrics, exit |
| `--check` | validate the config and exit |

Exit code 64 means a usage or config error.

## Config

```
{
  "files": ["/var/log/nginx/access.log", "/var/log/app/*.log"],
  "rules": [
    {
      "name": "http_requests_total",
      "help": "HTTP requests by method and status.",
      "pattern": "\"(?P<method>[A-Z]+) \\S+ HTTP/[0-9.]+\" (?P<status>\\d{3}) ",
      "labels": ["method", "status"]
    }
  ]
}
```

- `name` must be a valid metric name ending in `_total`. The `log2metrics_` prefix is reserved.
- `labels` must be named groups in `pattern`. `file` and `rule` are reserved label names.
- `value_group` (optional) names a numeric group to add instead of 1. Non-numeric or negative values are counted in `log2metrics_value_errors_total`.
- `max_series` (optional, default 100) caps distinct label combinations per rule.
- Files are followed like `tail -F`: rotation and truncation are handled, partial lines wait for their newline, files that appear later are read from the start.

## Tests

```
python3 -W error -m unittest discover -s tests -v
```

## Roadmap

- Gauges and histograms from numeric groups
- Optional JSON-lines mode
- Reload the config on SIGHUP

MIT licensed.
