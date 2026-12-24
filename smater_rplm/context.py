"""Deterministic, bounded handoffs for recursive jobs."""

import json
import math
from collections.abc import Callable


class ContextOverflow(ValueError):
    """The frame, mandatory evidence and response reserve exceed capacity."""

    def __init__(self, needed: int, limit: int):
        self.needed = needed
        self.limit = limit
        super().__init__(f"Mandatory context and reserve need {needed}, limit is {limit}")


def _encode(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class ContextBuilder:
    """Use UTF-8 bytes by default or inject a full-packet token counter."""

    def __init__(self, counter: Callable[[str], int] | None = None):
        self.counter = counter

    def _count(self, text: str) -> int:
        n = len(text.encode()) if self.counter is None else self.counter(text)
        if type(n) is not int or n < 0:
            raise ValueError("Expected a nonnegative integer from the context counter")
        return n

    def build(
        self, *, frame: dict, required: list[dict], optional: list[dict],
        limit: int, reserve: int,
    ) -> dict:
        """Pack whole records. Remaining capacity excludes the response reserve."""
        if type(limit) is not int or type(reserve) is not int or limit <= 0 or not 0 <= reserve <= limit:
            raise ValueError("Expected a positive integer limit and reserve between zero and limit")
        if not isinstance(frame, dict):
            raise ValueError("Expected a frame object")

        records = {}
        priorities = {}
        mandatory = set()
        for items, pinned in ((required, True), (optional, False)):
            for record in items:
                key = record.get("key") if isinstance(record, dict) else None
                if not isinstance(key, str) or not key.strip():
                    raise ValueError("Each record requires a nonempty string key")
                priority = record.get("priority", 0)
                if type(priority) is not int and not (type(priority) is float and math.isfinite(priority)):
                    raise ValueError(f"Invalid priority for {key!r}")
                encoded = _encode(record)
                if records.setdefault(key, encoded) != encoded:
                    raise ValueError(f"Conflicting evidence for {key!r}")
                priorities[key] = priority
                if pinned:
                    mandatory.add(key)

        parts = [records[key] for key in sorted(mandatory)]

        def packet() -> str:
            return '{"evidence":[' + ",".join(parts) + '],"frame":' + frame_json + "}"

        frame_json = _encode(frame)
        used = self._count(packet())
        capacity = limit - reserve
        if used > capacity:
            raise ContextOverflow(used + reserve, limit)

        omitted = []
        for key in sorted(records.keys() - mandatory, key=lambda k: (-priorities[k], k)):
            parts.append(records[key])
            if self.counter is None:
                # Byte counts are additive, including the comma. Model tokens need not be.
                cost = used + len(records[key].encode()) + int(len(parts) > 1)
            else:
                cost = self._count(packet())
            if cost > capacity:
                parts.pop()
                omitted.append(key)
            else:
                used = cost
        return {"text": packet(), "used": used, "omitted": omitted, "remaining": capacity - used}
