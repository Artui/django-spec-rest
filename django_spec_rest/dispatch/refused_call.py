from __future__ import annotations

import dataclasses
from typing import Any


@dataclasses.dataclass
class RefusedCall:
    """The call a refusal came out of: its request, and the spec the edge dispatched for it."""

    request: Any = None
    spec: Any = None
