"""Follow log files the way `tail -F` does: survive rotation and truncation, pick up new files."""
from __future__ import annotations

import glob
import os
from typing import Dict, Iterator, List, Tuple


class FileTail:
    def __init__(self, path: str, start_at_end: bool):
        self.path = path
        self.start_at_end = start_at_end
        self.offset = 0
        self.inode = None
        self.seen = False

    def read_lines(self) -> List[str]:
        """New complete lines since the last call. A half-written last line waits for its newline."""
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if not self.seen:
            self.seen = True
            self.inode = st.st_ino
            if self.start_at_end:
                self.offset = st.st_size
                return []
        elif st.st_ino != self.inode or st.st_size < self.offset:
            # Rotated (new file under the same name) or truncated: start again from the top
            self.inode = st.st_ino
            self.offset = 0
        if st.st_size == self.offset:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read(st.st_size - self.offset)
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []  # no complete line yet
        self.offset += end + 1
        text = data[: end + 1].decode("utf-8", errors="replace")
        return text.splitlines()


class Watcher:
    def __init__(self, patterns: List[str], start_at_end: bool = True):
        self.patterns = patterns
        self.start_at_end = start_at_end
        self.tails: Dict[str, FileTail] = {}
        self._first_pass = True

    def poll(self) -> Iterator[Tuple[str, str]]:
        """Yield (file, line) for everything new, looking for newly created files each time."""
        for pattern in self.patterns:
            for path in sorted(glob.glob(pattern)):
                if path not in self.tails and os.path.isfile(path):
                    # Files that appear after start-up are read from their first line
                    self.tails[path] = FileTail(path, self.start_at_end and self._first_pass)
        self._first_pass = False
        for path, tail in list(self.tails.items()):
            for line in tail.read_lines():
                yield path, line
