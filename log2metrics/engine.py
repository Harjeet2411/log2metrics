"""Match log lines against the rules and keep the counters."""
from __future__ import annotations

import threading
from typing import Dict, List, Tuple

from .config import Rule

OTHER = "other"
Key = Tuple[str, ...]


class Engine:
    def __init__(self, rules: List[Rule]):
        self.rules = rules
        self._lock = threading.Lock()
        self.series: Dict[str, Dict[Key, float]] = {r.name: {} for r in rules}
        self.lines: Dict[str, int] = {}  # file -> lines read
        self.errors: Dict[str, int] = {}  # rule -> matches whose value group was not a number
        self.overflow: Dict[str, int] = {}  # rule -> matches folded into the "other" series

    def feed(self, line: str, source: str = "") -> None:
        with self._lock:
            self.lines[source] = self.lines.get(source, 0) + 1
            for rule in self.rules:
                m = rule.pattern.search(line)
                if not m:
                    continue
                amount = 1.0
                if rule.value_group:
                    try:
                        amount = float(m.group(rule.value_group))
                    except (TypeError, ValueError):
                        self.errors[rule.name] = self.errors.get(rule.name, 0) + 1
                        continue
                    if amount < 0 or amount != amount or amount == float("inf"):
                        self.errors[rule.name] = self.errors.get(rule.name, 0) + 1
                        continue  # a counter can only go up
                key: Key = tuple((m.group(label) or "") for label in rule.labels)
                bucket = self.series[rule.name]
                if key not in bucket and len(bucket) >= rule.max_series:
                    # Unbounded label values (user ids, URLs) would grow memory and the scrape forever
                    self.overflow[rule.name] = self.overflow.get(rule.name, 0) + 1
                    key = tuple(OTHER for _ in rule.labels)
                bucket[key] = bucket.get(key, 0.0) + amount

    def snapshot(self):
        """A consistent copy of every counter, safe to render while lines keep arriving."""
        with self._lock:
            return (
                {name: dict(b) for name, b in self.series.items()},
                dict(self.lines), dict(self.errors), dict(self.overflow),
            )
