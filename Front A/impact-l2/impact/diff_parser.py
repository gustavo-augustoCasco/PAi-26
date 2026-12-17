"""Parse a unified diff with independent counters for removed and added lines."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .inputs import InputError, relative_path


@dataclass
class DiffSide:
    file_path: str | None
    lines: set[int] = field(default_factory=set)
    snippet: dict[int, bytes] = field(default_factory=dict)

    def verify_source(self, data: bytes):
        source = data.split(b"\n")
        for number, line in self.snippet.items():
            if number < 1 or number > len(source) or source[number - 1].removesuffix(b"\r") != line:
                raise InputError(
                    f"Diff mismatch at {self.file_path}:{number}. Check both snapshots and the diff."
                )


HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: |$)")


def _parse_path(raw: bytes, prefix: str) -> str | None:
    raw = raw.split(b"\t", 1)[0]
    if raw == b"/dev/null":
        return None
    if raw.startswith(b'"') and raw.endswith(b'"'):
        def unescape(m):
            seq = m[1]
            if len(seq) == 3:
                return bytes([int(seq, 8)])
            return {b"n": b"\n", b"r": b"\r", b"t": b"\t"}.get(seq, seq)
        raw = re.sub(rb"\\([0-3][0-7]{2}|.)", unescape, raw[1:-1])
    try:
        return relative_path(raw.decode("utf-8").removeprefix(prefix))
    except UnicodeDecodeError as e:
        raise InputError("A path in the diff is not encoded in UTF-8.") from e


def parse_diff(data: bytes) -> list[tuple[DiffSide, DiffSide]]:
    if not data.strip():
        return []
    lines = [s.removesuffix(b"\r") for s in data.split(b"\n")]
    pairs = []
    current = None
    i = 0
    while i < len(lines):
        s = lines[i]
        i += 1
        if s.startswith(b"diff --git "):
            current = None
        elif s.startswith(b"--- "):
            if i == len(lines) or not lines[i].startswith(b"+++ "):
                raise InputError("The +++ header for the after snapshot is missing.")
            current = (DiffSide(_parse_path(s[4:], "a/")), DiffSide(_parse_path(lines[i][4:], "b/")))
            i += 1
            pairs.append(current)
        elif s.startswith(b"@@"):
            m = HUNK.match(s)
            if not m or current is None:
                raise InputError(f"Invalid hunk header at diff line {i}.")
            pos = [int(m[1]), int(m[3])]
            remaining = [int(m[2] or 1), int(m[4] or 1)]
            while any(remaining):
                if i == len(lines):
                    raise InputError("Truncated diff. The last hunk is missing lines.")
                line = lines[i]
                i += 1
                if line.startswith(b"\\ "):  # Missing newline marker.
                    continue
                action = line[:1]
                if action not in (b" ", b"-", b"+"):
                    raise InputError(f"Invalid content at diff line {i}.")
                for j, symbol in enumerate((b"-", b"+")):
                    if action not in (b" ", symbol):
                        continue
                    side = current[j]
                    if not remaining[j] or not side.file_path or pos[j] < 1:
                        raise InputError(f"Invalid line count at diff line {i}.")
                    side.snippet[pos[j]] = line[1:]
                    if action == symbol:
                        side.lines.add(pos[j])
                    pos[j] += 1
                    remaining[j] -= 1
        elif current and s.startswith((b"+", b"-", b" ")):
            raise InputError(f"Extra lines in the diff hunk at line {i}.")
    if not pairs and not any(l.startswith(b"diff --git ") for l in lines):
        raise InputError("The file does not contain a recognizable unified diff.")
    for pair in pairs:
        if not any(l.lines for l in pair):
            raise InputError("The diff contains no changes after the --- and +++ headers.")
    return pairs
