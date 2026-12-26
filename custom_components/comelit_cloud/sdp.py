"""Turn a browser's trickled WebRTC offer into the single complete offer Comelit wants.

Home Assistant sends the offer first and the network candidates afterwards, one by one.
The Comelit cloud takes one request with every candidate already inside, and answers HTTP
500 if it finds a private `.local` name among them. Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field

QUIET_PERIOD = 0.6  # s without a new candidate once a public one is known
MAX_WAIT = 4.0  # s: send with a public candidate even if more keep arriving
LOCAL_ONLY_WAIT = 6.0  # s: give up on a public candidate, try with local addresses
# A browser's offer is a few KB with some tens of candidates. These stop a made-up one
# from tying up Home Assistant's event loop.
MAX_OFFER = 64 * 1024
MAX_CANDIDATES = 100


@dataclass(frozen=True)
class Candidate:
    """The fields of an ICE candidate line that matter here."""

    line: str
    protocol: str
    address: str
    port: str
    kind: str

    @classmethod
    def parse(cls, value: str) -> Candidate | None:
        """Parse `candidate:...`, with or without the leading `a=`."""
        line = value.strip().removeprefix("a=")
        parts = line.split()
        if not line.startswith("candidate:") or len(parts) < 8 or parts[6] != "typ":
            return None
        return cls(line, parts[2].lower(), parts[4], parts[5], parts[7])

    @property
    def usable(self) -> bool:
        """Comelit rejects browser-generated mDNS names."""
        return not self.address.lower().endswith(".local")

    @property
    def public(self) -> bool:
        return self.kind in ("srflx", "relay") and self.protocol == "udp"


@dataclass
class OfferBuilder:
    """Collects candidates for one offer and says when it is ready to be sent."""

    offer: str
    candidates: list[Candidate] = field(default_factory=list)
    _last_added: float = 0.0

    def __post_init__(self) -> None:
        if len(self.offer) > MAX_OFFER:
            raise ValueError("The offer is too large")
        kept = []
        for line in self.offer.splitlines():
            if line.startswith("a=candidate:"):
                self.add(line, 0.0)
            elif line and line != "a=end-of-candidates":
                kept.append(line)
        self._lines = kept

    def add(self, value: str, now: float) -> None:
        if len(self.candidates) >= MAX_CANDIDATES:
            return
        candidate = Candidate.parse(value)
        if candidate and candidate.usable and candidate not in self.candidates:
            self.candidates.append(candidate)
            self._last_added = now

    @property
    def has_public(self) -> bool:
        return any(candidate.public for candidate in self.candidates)

    def ready(self, elapsed: float) -> bool:
        """`elapsed` and the times given to `add` are seconds since the offer arrived."""
        if self.has_public:
            return elapsed - self._last_added >= QUIET_PERIOD or elapsed >= MAX_WAIT
        return elapsed >= LOCAL_ONLY_WAIT

    def build(self) -> str:
        """The offer with every candidate in its first media section.

        Audio and video share one connection (BUNDLE), which is the first section's.
        """
        sections = [i for i, line in enumerate(self._lines) if line.startswith("m=")]
        if not sections:
            raise ValueError("The offer has no media")
        end = sections[1] if len(sections) > 1 else len(self._lines)
        lines = [
            *self._lines[:end],
            *(f"a={candidate.line}" for candidate in self.candidates),
            *self._lines[end:],
        ]
        return "\r\n".join(lines) + "\r\n"


def media_directions(sdp: str) -> dict[str, str]:
    """{"audio": "sendrecv", ...}: what each side agreed to send. Holds no addresses."""
    result: dict[str, str] = {}
    kind = None
    for line in sdp.splitlines():
        if line.startswith("m="):
            kind = line[2:].split(" ", 1)[0]
            result.setdefault(kind, "sendrecv")
        elif kind and line in ("a=sendrecv", "a=sendonly", "a=recvonly", "a=inactive"):
            result[kind] = line[2:]
    return result
