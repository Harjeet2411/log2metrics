"""Load and validate the JSON config. Every mistake is reported with the rule it belongs to."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Pattern

METRIC_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
LABEL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
DEFAULT_MAX_SERIES = 100


class ConfigError(Exception):
    pass


@dataclass
class Rule:
    name: str
    pattern: Pattern[str]
    help: str = ""
    labels: List[str] = field(default_factory=list)  # named groups of the pattern, used as label names
    value_group: Optional[str] = None  # named group whose number is added instead of 1
    max_series: int = DEFAULT_MAX_SERIES


@dataclass
class Config:
    files: List[str]
    rules: List[Rule]


def parse_rule(raw: object, index: int) -> Rule:
    where = f"rule #{index + 1}"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be an object")
    name = raw.get("name")
    if not isinstance(name, str) or not METRIC_NAME.match(name):
        raise ConfigError(f"{where}: 'name' must be a Prometheus metric name, got {name!r}")
    where = f"rule '{name}'"
    if not name.endswith("_total"):
        raise ConfigError(f"{where}: counter names must end in _total")
    if name.startswith("log2metrics_"):
        raise ConfigError(f"{where}: the log2metrics_ prefix is reserved for the exporter's own metrics")
    pattern_text = raw.get("pattern")
    if not isinstance(pattern_text, str) or not pattern_text:
        raise ConfigError(f"{where}: 'pattern' must be a non-empty regular expression")
    try:
        pattern = re.compile(pattern_text)
    except re.error as e:
        raise ConfigError(f"{where}: bad pattern: {e}") from None

    labels = raw.get("labels", [])
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        raise ConfigError(f"{where}: 'labels' must be a list of named group names")
    if len(set(labels)) != len(labels):
        raise ConfigError(f"{where}: 'labels' lists a name twice")
    for label in labels:
        if not LABEL_NAME.match(label) or label.startswith("__"):
            raise ConfigError(f"{where}: '{label}' is not a valid label name")
        if label in ("file", "rule"):
            raise ConfigError(f"{where}: label name '{label}' is reserved")
        if label not in pattern.groupindex:
            raise ConfigError(f"{where}: label '{label}' is not a named group (?P<{label}>...) in the pattern")

    value_group = raw.get("value_group")
    if value_group is not None:
        if not isinstance(value_group, str) or value_group not in pattern.groupindex:
            raise ConfigError(f"{where}: value_group {value_group!r} is not a named group in the pattern")

    max_series = raw.get("max_series", DEFAULT_MAX_SERIES)
    if isinstance(max_series, bool) or not isinstance(max_series, int) or max_series < 1:
        raise ConfigError(f"{where}: max_series must be a whole number of at least 1")
    help_text = raw.get("help", "")
    if not isinstance(help_text, str):
        raise ConfigError(f"{where}: 'help' must be text")
    return Rule(name, pattern, help_text, list(labels), value_group, max_series)


def parse_config(data: object) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("the config must be a JSON object with 'files' and 'rules'")
    files = data.get("files")
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
        raise ConfigError("'files' must be a non-empty list of paths or glob patterns")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ConfigError("'rules' must be a non-empty list")
    rules = [parse_rule(r, i) for i, r in enumerate(raw_rules)]
    names = [r.name for r in rules]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ConfigError(f"rule name used twice: {dup[0]}")
    return Config(files, rules)


def load_config(path: str) -> Config:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e.strerror or e}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}") from None
    return parse_config(data)
