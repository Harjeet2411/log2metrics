"""Prometheus text exposition format (version 0.0.4)."""
from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

from .config import Rule
from .engine import Engine

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def escape_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def fmt(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)


def sample(name: str, labels: Iterable[Tuple[str, str]], value: float) -> str:
    pairs = ",".join(f'{k}="{escape_label(v)}"' for k, v in labels)
    return f"{name}{{{pairs}}} {fmt(value)}" if pairs else f"{name} {fmt(value)}"


def render(engine: Engine) -> str:
    series, lines, errors, overflow = engine.snapshot()
    out: List[str] = []
    for rule in engine.rules:
        out.append(f"# HELP {rule.name} {escape_help(rule.help or rule.name)}")
        out.append(f"# TYPE {rule.name} counter")
        for key in sorted(series[rule.name]):
            out.append(sample(rule.name, zip(rule.labels, key), series[rule.name][key]))
    _own(out, "log2metrics_lines_total", "Log lines read, by file.", [("file", f) for f in sorted(lines)],
         [lines[f] for f in sorted(lines)])
    _own(out, "log2metrics_value_errors_total", "Matches skipped because the value group was not a usable number, by rule.",
         [("rule", r) for r in sorted(errors)], [errors[r] for r in sorted(errors)])
    _own(out, "log2metrics_series_overflow_total", "Matches folded into the 'other' series after max_series was reached, by rule.",
         [("rule", r) for r in sorted(overflow)], [overflow[r] for r in sorted(overflow)])
    return "\n".join(out) + "\n"


def _own(out: List[str], name: str, help_text: str, labels: List[Tuple[str, str]], values: List[float]) -> None:
    out.append(f"# HELP {name} {help_text}")
    out.append(f"# TYPE {name} counter")
    for label, value in zip(labels, values):
        out.append(sample(name, [label], value))
