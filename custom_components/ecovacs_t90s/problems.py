"""Problems reported by the robot and by its station.

deebot-client passes on only the last code of an ``onError`` message (as
``ErrorEvent``) and ignores the error list the station sends in
``onStationState``/``getStationState`` (``content.error``). It turns a robot
error into the ``error`` state of the vacuum, which the next state push
overwrites within a second. A full dirty water tank therefore did not show up
anywhere, while the Ecovacs app does report it.

``ProblemTracker`` keeps both lists as the robot reported them last:

- robot errors: ``onError`` pushes and ``getError`` answers (``code``);
- station errors: ``onStationState`` pushes and ``getStationState`` answers
  (``content.error``).

The codes are those of ``deebot_client.const.ERROR_CODES``. Which code the
T90S uses for a full dirty water tank is not verified yet: the table lists
302, 305, 318 and 323; the diagnostics keep a history of the reported lists.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from typing import Any, Final

from deebot_client.const import ERROR_CODES

from homeassistant.util import dt as dt_util

from .commands.base import _to_int

# Codes that mean "no error"
NO_ERROR_CODES: Final = frozenset({0, 100})

# 302 "WasteWaterBox full", 305 and 318 "Dirty Water Tank is full", 323 "Dirty
# Water Tank is full not installed" (so also on while the tank is taken out)
DIRTY_WATER_TANK_FULL_CODES: Final = frozenset({302, 305, 318, 323})

# Station codes that are no problem. A T90S PRO OMNI lists 314 ("Water Supply
# Module or Silver Ion Sterilization module is not installed") in every
# getStationState answer read so far: fw 1.50.62 while idle, fw 1.75.1 while
# cleaning normally (2026-12-04).
IGNORED_STATION_CODES: Final = frozenset({314})

HISTORY_SIZE: Final = 20

SOURCE_ROBOT: Final = "robot"
SOURCE_STATION: Final = "station"


def parse_codes(value: Any) -> tuple[int, ...] | None:
    """Return the error codes of a ``code``/``error`` field, or None.

    Accepts a list, a single number or a comma separated text. "No error"
    codes are left out, so an empty tuple means no error; None means the
    field is missing or has an unknown format.
    """
    if value is None or isinstance(value, (Mapping, bool)):
        return None
    if isinstance(value, str):
        items: Iterable[Any] = value.split(",") if value.strip() else []
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        items = [value]
    codes: list[int] = []
    for item in items:
        code = _to_int(item)
        if code is not None and code not in NO_ERROR_CODES and code not in codes:
            codes.append(code)
    return tuple(codes)


def parse_robot_errors(data: Any) -> tuple[int, ...] | None:
    """Return the robot errors of ``onError``/``getError`` data, or None."""
    if not isinstance(data, Mapping):
        return None
    return parse_codes(data.get("code"))


def parse_station_errors(data: Any) -> tuple[int, ...] | None:
    """Return the station errors of ``onStationState`` data, or None."""
    if not isinstance(data, Mapping):
        return None
    content = data.get("content")
    if not isinstance(content, Mapping) or "error" not in content:
        return None
    return parse_codes(content.get("error"))


def describe(code: int) -> str | None:
    """Return the deebot-client description of an error code."""
    return ERROR_CODES.get(code)


class ProblemTracker:
    """Error codes of the robot and its station, as reported last."""

    def __init__(self) -> None:
        """Initialize without known errors."""
        self.robot: tuple[int, ...] | None = None
        self.station: tuple[int, ...] | None = None
        # The codes that became active last (for the "problem reported" event)
        self.reported: tuple[int, ...] = ()
        self.history: deque[dict[str, Any]] = deque(maxlen=HISTORY_SIZE)

    @property
    def known(self) -> bool:
        """Return True once the robot or the station reported its errors."""
        return self.robot is not None or self.station is not None

    @property
    def active(self) -> tuple[int, ...]:
        """Return the codes that are a problem, robot errors first."""
        codes = list(self.robot or ())
        codes.extend(
            code
            for code in self.station or ()
            if code not in IGNORED_STATION_CODES and code not in codes
        )
        return tuple(codes)

    def has_any(self, codes: frozenset[int]) -> bool | None:
        """Return True if one of codes is reported (None while unknown)."""
        if not self.known:
            return None
        return any(
            code in codes for code in (*(self.robot or ()), *(self.station or ()))
        )

    def update(self, source: str, codes: tuple[int, ...], via: str) -> bool:
        """Store the codes of robot or station; return True if they changed."""
        current = self.robot if source == SOURCE_ROBOT else self.station
        if current == codes:
            return False
        if source == SOURCE_ROBOT:
            self.robot = codes
        else:
            self.station = codes
        self.history.append(
            {
                "time": dt_util.utcnow().isoformat(),
                "via": via,
                source: list(codes),
            }
        )
        return True

    def diagnostics(self) -> dict[str, Any]:
        """Return the state for diagnostics."""
        return {
            "robot": list(self.robot) if self.robot is not None else None,
            "station": list(self.station) if self.station is not None else None,
            "active": list(self.active),
            "history": list(self.history),
        }
