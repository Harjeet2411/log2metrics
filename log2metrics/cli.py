from __future__ import annotations

import argparse
import sys
import time
from typing import List, Optional

from . import __version__, exposition
from .config import ConfigError, load_config
from .engine import Engine
from .server import make_server, parse_listen, serve_in_thread
from .tailer import Watcher


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="log2metrics", description="Turn regex matches in log files into Prometheus counters.")
    p.add_argument("-c", "--config", required=True, help="JSON config with the files and rules")
    p.add_argument("--listen", default="127.0.0.1:9115", help="HOST:PORT for /metrics (default 127.0.0.1:9115)")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between file checks (default 1)")
    p.add_argument("--from-start", action="store_true", help="count lines already in the files at start-up (default: only new lines)")
    p.add_argument("--once", action="store_true", help="read the files from the start, print the metrics and exit")
    p.add_argument("--check", action="store_true", help="only validate the config and exit")
    p.add_argument("--version", action="version", version=f"log2metrics {__version__}")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        host, port = parse_listen(args.listen)
    except (ConfigError, ValueError) as e:
        print(f"log2metrics: {e}", file=sys.stderr)
        return 64
    if args.interval <= 0:
        print("log2metrics: --interval must be above 0", file=sys.stderr)
        return 64
    if args.check:
        print(f"config ok: {len(config.rules)} rule(s), {len(config.files)} file pattern(s)")
        return 0

    engine = Engine(config.rules)
    if args.once:
        watcher = Watcher(config.files, start_at_end=False)
        for path, line in watcher.poll():
            engine.feed(line, path)
        sys.stdout.write(exposition.render(engine))
        return 0

    watcher = Watcher(config.files, start_at_end=not args.from_start)
    try:
        server = make_server(engine, host, port)
    except OSError as e:
        print(f"log2metrics: cannot listen on {args.listen}: {e.strerror or e}", file=sys.stderr)
        return 1
    serve_in_thread(server)
    print(f"serving http://{host}:{server.server_address[1]}/metrics for {len(config.rules)} rule(s)", file=sys.stderr)
    try:
        while True:
            for path, line in watcher.poll():
                engine.feed(line, path)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
    return 0
