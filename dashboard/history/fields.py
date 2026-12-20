"""Only bounded, typed metadata crosses the input boundary."""

import re
from datetime import datetime, timezone


def obj(value):
    return value if isinstance(value, dict) else {}


def items(value):
    return value if isinstance(value, list) else []


def number(value):
    if type(value) is int and 0 <= value < 2**63:
        return value


def percent(value):
    if type(value) in (int, float) and 0 <= value <= 100:
        return value


def flag(value):
    if type(value) is bool or number(value) in (0, 1):
        return int(value)


def identifier(value):
    if number(value) is not None:
        return str(value)
    if not isinstance(value, str) or len(value) > 160:
        return
    if re.search(r"(?i)(?:xox[baprs]-|sk-(?:live|test)?|sk_(?:live|test)_|(?:gh[pousr]_|github_pat_|akia|eyJ))", value):
        return
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*(?:[/:][a-zA-Z0-9_.-]+)*", value):
        return value


def tag(value):
    if isinstance(value, str) and len(value) <= 64 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", value):
        return identifier(value)


def sha(value):
    if isinstance(value, str) and re.fullmatch("[a-fA-F0-9]{7,64}", value):
        return value.lower()


def timestamp(value):
    try:
        if type(value) in (int, float):
            seconds = value / 1000 if value >= 10**12 else value
            dt = datetime.fromtimestamp(seconds, timezone.utc)
        elif isinstance(value, str):
            # Normalize fractional precision for Python <3.11 and lexical sorting.
            match = re.fullmatch(r"(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?", value)
            if not match:
                return
            base, fraction, zone = match.groups()
            dt = datetime.fromisoformat(base + "." + (fraction or "").ljust(6, "0")[:6]
                                        + ("+00:00" if zone in (None, "Z") else zone))
        else:
            return
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OSError, OverflowError):
        return


def first(data, validate, *keys):
    for key in keys:
        value = validate(data.get(key))
        if value is not None:
            return value


def branch_name(value):
    """Accept a bounded Git branch/ref name without path text or control characters."""
    if (isinstance(value, str) and len(value) <= 160
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value)
            and ".." not in value and "//" not in value and not value.endswith(("/", "."))):
        return value
