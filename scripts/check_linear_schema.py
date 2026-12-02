#!/usr/bin/env python3
"""Validate literal GraphQL documents against a pinned Linear SDK schema.

This is a CI compatibility check, not a complete runtime contract: operations
constructed dynamically and JSON scalar payloads require separate tests.
"""

from __future__ import annotations

import ast
import re
import sys
import urllib.request
from pathlib import Path

from graphql import build_schema, parse, validate

SCHEMA_COMMIT = "31f4dd9db7020b6c6a472b7cdf58be900115a02d"
SCHEMA_URL = f"https://raw.githubusercontent.com/linear/linear/{SCHEMA_COMMIT}/packages/sdk/src/schema.graphql"
ROOT = Path(__file__).resolve().parents[1] / "hermes_linear_agent"
DOCUMENT = re.compile(r"^\s*(query|mutation)\s+[A-Za-z_][A-Za-z_0-9]*\s*[(\{]")


def main() -> int:
    if len(sys.argv) > 2:
        raise SystemExit("usage: check_linear_schema.py [schema.graphql]")
    source = (
        Path(sys.argv[1]).read_text()
        if len(sys.argv) == 2
        else urllib.request.urlopen(SCHEMA_URL, timeout=30).read().decode()
    )
    schema = build_schema(source, assume_valid=True, assume_valid_sdl=True)
    checked = 0
    failures = []
    for path in sorted(ROOT.glob("*.py")):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        interpolated = {
            id(value) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for value in node.values
        }
        for node in ast.walk(tree):
            if (
                id(node) in interpolated
                or not isinstance(node, ast.Constant)
                or not isinstance(node.value, str)
                or not DOCUMENT.match(node.value)
            ):
                continue
            checked += 1
            try:
                failures.extend(
                    f"{path.name}:{node.lineno}: {error.message}" for error in validate(schema, parse(node.value))
                )
            except Exception as exc:
                failures.append(f"{path.name}:{node.lineno}: {exc}")
    for failure in failures:
        print(failure, file=sys.stderr)
    print(f"Linear schema {SCHEMA_COMMIT[:7]}: {checked} operations, {len(failures)} errors")
    return int(bool(failures) or checked < 70)


if __name__ == "__main__":
    raise SystemExit(main())
