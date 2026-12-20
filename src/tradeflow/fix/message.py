"""FIX tag=value encoding and decoding with BodyLength (9) and CheckSum (10) handling."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from tradeflow.fix import tags as T


class FixParseError(ValueError):
    pass


def checksum(data: bytes) -> str:
    return f"{sum(data) % 256:03d}"


class FixMessage:
    """An ordered list of (tag, value) pairs. Header tags 8/9 and trailer tag 10 are computed."""

    def __init__(self, msg_type: str, fields: Iterable[tuple[int, object]] = ()):
        self.msg_type = msg_type
        self.fields: list[tuple[int, str]] = []
        for tag, value in fields:
            self.append(tag, value)

    # ---- building -------------------------------------------------------------------------
    def append(self, tag: int, value: object) -> FixMessage:
        if value is None:
            return self
        if isinstance(value, float):
            # shortest exact decimal form, never scientific notation (1e-05 -> 0.00001)
            value = format(Decimal(repr(value)), "f")
            if "." in value:
                value = value.rstrip("0").rstrip(".")
        text = str(value)
        if T.SOH in text:
            raise ValueError(f"illegal SOH character in value for tag {tag}")
        self.fields.append((tag, text))
        return self

    def encode(self, sep: str = T.SOH) -> str:
        body = f"{T.MsgType}={self.msg_type}{T.SOH}" + "".join(f"{t}={v}{T.SOH}" for t, v in self.fields)
        head = f"{T.BeginString}={T.BEGIN_STRING}{T.SOH}{T.BodyLength}={len(body.encode())}{T.SOH}"
        msg = head + body
        msg += f"{T.CheckSum}={checksum(msg.encode())}{T.SOH}"
        return msg.replace(T.SOH, sep) if sep != T.SOH else msg

    # ---- reading --------------------------------------------------------------------------
    def get(self, tag: int, default: str | None = None) -> str | None:
        for t, v in self.fields:
            if t == tag:
                return v
        return default

    def require(self, tag: int) -> str:
        value = self.get(tag)
        if value is None:
            raise FixParseError(f"missing required tag {tag} ({T.TAG_NAMES.get(tag, '?')})")
        return value

    def get_all(self, tag: int) -> list[str]:
        return [v for t, v in self.fields if t == tag]

    def as_dict(self) -> dict[str, str]:
        """Human-readable view (last value wins for repeated tags)."""
        out = {"MsgType": self.msg_type}
        for t, v in self.fields:
            out[T.TAG_NAMES.get(t, str(t))] = v
        return out

    def pretty(self) -> str:
        return " | ".join(
            f"{T.TAG_NAMES.get(t, t)}({t})={v}" for t, v in [(T.MsgType, self.msg_type), *self.fields]
        )

    @classmethod
    def decode(cls, raw: str, sep: str | None = None) -> FixMessage:
        """Parse and validate a raw message. ``sep`` defaults to SOH, falling back to ``|``."""
        if sep is None:
            sep = T.SOH if T.SOH in raw else "|"
        raw = raw.strip()
        if sep != T.SOH:
            raw = raw.replace(sep, T.SOH)
        if not raw.endswith(T.SOH):
            raw += T.SOH

        pairs: list[tuple[int, str]] = []
        for chunk in raw.split(T.SOH)[:-1]:
            tag, eq, value = chunk.partition("=")
            if not eq or not tag.isdigit():
                raise FixParseError(f"malformed field {chunk!r}")
            pairs.append((int(tag), value))

        if len(pairs) < 4 or pairs[0][0] != T.BeginString or pairs[1][0] != T.BodyLength:
            raise FixParseError("message must start with 8=... and 9=...")
        if pairs[0][1] != T.BEGIN_STRING:
            raise FixParseError(f"unsupported BeginString {pairs[0][1]}")
        if pairs[2][0] != T.MsgType:
            raise FixParseError("MsgType (35) must be the third field")
        if pairs[-1][0] != T.CheckSum:
            raise FixParseError("CheckSum (10) must be the last field")

        trailer = f"{T.CheckSum}={pairs[-1][1]}{T.SOH}"
        without_trailer = raw[: -len(trailer)]
        expected_cs = checksum(without_trailer.encode())
        if expected_cs != pairs[-1][1]:
            raise FixParseError(f"bad checksum: got {pairs[-1][1]}, expected {expected_cs}")

        header = f"{T.BeginString}={pairs[0][1]}{T.SOH}{T.BodyLength}={pairs[1][1]}{T.SOH}"
        body_len = len(without_trailer.encode()) - len(header.encode())
        if str(body_len) != pairs[1][1]:
            raise FixParseError(f"bad BodyLength: got {pairs[1][1]}, expected {body_len}")

        msg = cls(pairs[2][1])
        msg.fields = pairs[3:-1]
        return msg
