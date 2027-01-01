"""Problems of robot and station (dirty water tank full and others)."""

from datetime import timedelta
import json
from typing import Any

from deebot_client.events import ErrorEvent, StateEvent
from deebot_client.models import State
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import DID, FakeRobot, robot_no_answer, robot_ok, robot_unsupported
from .test_extras import answer_like_t90s, entity_id


def test_parse_codes() -> None:
    """Lists, numbers and texts; "no error" codes are left out."""
    from custom_components.ecovacs_t90s.problems import (
        parse_codes,
        parse_robot_errors,
        parse_station_errors,
    )

    assert parse_codes([302, "318", 0, 100, 302, None, "x"]) == (302, 318)
    assert parse_codes(305) == (305,)
    assert parse_codes("301,302") == (301, 302)
    assert parse_codes("") == ()
    assert parse_codes([]) == ()
    assert parse_codes(None) is None
    assert parse_codes({"code": 1}) is None
    assert parse_robot_errors({"code": [0]}) == ()
    assert parse_robot_errors({}) is None
    assert parse_robot_errors(None) is None
    assert parse_station_errors({"content": {"error": [314]}, "state": 0}) == (314,)
    assert parse_station_errors({"content": {"type": 0}, "state": 0}) is None
    assert parse_station_errors({"state": 0}) is None


def test_tracker() -> None:
    """314 of the station is no problem; history only on changes."""
    from custom_components.ecovacs_t90s.problems import (
        DIRTY_WATER_TANK_FULL_CODES,
        ProblemTracker,
    )

    tracker = ProblemTracker()
    assert tracker.known is False
    assert tracker.has_any(DIRTY_WATER_TANK_FULL_CODES) is None
    assert tracker.update("station", (314,), "getStationState") is True
    assert tracker.active == ()
    assert tracker.has_any(DIRTY_WATER_TANK_FULL_CODES) is False
    assert tracker.update("station", (314,), "onStationState") is False
    assert tracker.update("station", (314, 318), "onStationState") is True
    assert tracker.update("robot", (318, 110), "onError") is True
    assert tracker.active == (318, 110)
    assert tracker.has_any(DIRTY_WATER_TANK_FULL_CODES) is True
    diag = tracker.diagnostics()
    assert [entry["via"] for entry in diag["history"]] == [
        "getStationState",
        "onStationState",
        "onError",
    ]
    assert diag["station"] == [314, 318]


@pytest.mark.parametrize(
    ("code", "full"), [(302, True), (305, True), (318, True), (323, True), (322, False)]
)
def test_dirty_water_tank_codes(code: int, full: bool) -> None:
    """All codes for a full dirty water tank; 322 is the clean water tank."""
    from custom_components.ecovacs_t90s.problems import (
        DIRTY_WATER_TANK_FULL_CODES,
        ProblemTracker,
    )

    tracker = ProblemTracker()
    tracker.update("station", (314, code), "onStationState")
    assert tracker.active == (code,)
    assert tracker.has_any(DIRTY_WATER_TANK_FULL_CODES) is full


def test_real_answers_fw_1_75_1() -> None:
    """body.data read from a T90S (fw 1.75.1) on 2026-12-04 while cleaning."""
    from custom_components.ecovacs_t90s.problems import (
        DIRTY_WATER_TANK_FULL_CODES,
        ProblemTracker,
        parse_robot_errors,
        parse_station_errors,
    )

    get_error = {"code": []}
    get_station_state = {
        "content": {
            "error": [314],
            "motionState": 0,
            "subContent": {
                "handEmpty": {
                    "charging": 0,
                    "connect": 0,
                    "emptying": 0,
                    "powerFull": 0,
                }
            },
            "type": 0,
        },
        "state": 0,
    }
    tracker = ProblemTracker()
    tracker.update("robot", parse_robot_errors(get_error), "getError")
    tracker.update(
        "station", parse_station_errors(get_station_state), "getStationState"
    )
    assert tracker.robot == ()
    assert tracker.station == (314,)
    assert tracker.active == ()
    assert tracker.has_any(DIRTY_WATER_TANK_FULL_CODES) is False


@pytest.fixture
def t90s_robot(robot: FakeRobot) -> FakeRobot:
    """Fake T90S without errors (its station reports 314)."""
    answer_like_t90s(robot)
    robot.answers["getError"] = robot_ok({"code": [0]})
    return robot


def push(extras: Any, name: str, data: dict[str, Any]) -> None:
    """Pass a robot push to the extras runtime."""
    extras.handle_message(name, json.dumps({"body": {"data": data}}).encode())


@pytest.mark.usefixtures("t90s_robot")
async def test_station_errors(hass: HomeAssistant, init_robot: MockConfigEntry) -> None:
    """A full dirty water tank reported by the station."""
    extras = init_robot.runtime_data.extras[DID]
    problem = entity_id(hass, "binary_sensor", "problem")
    dirty = entity_id(hass, "binary_sensor", "dirty_water_tank_full")
    assert problem and dirty
    # Read at setup: no robot error, station 314 only
    assert extras.problems.robot == ()
    assert extras.problems.station == (314,)
    assert hass.states.get(problem).state == STATE_OFF
    assert hass.states.get(dirty).state == STATE_OFF
    assert hass.states.get(problem).attributes["codes"] == []

    push(extras, "onStationState", {"content": {"error": [314, 318]}, "state": 0})
    await hass.async_block_till_done()
    assert hass.states.get(dirty).state == STATE_ON
    state = hass.states.get(problem)
    assert state.state == STATE_ON
    assert state.attributes["codes"] == [318]
    assert state.attributes["descriptions"] == ["Dirty Water Tank is full"]

    # Emptied
    push(extras, "onStationState", {"content": {"error": [314]}, "state": 0})
    await hass.async_block_till_done()
    assert hass.states.get(dirty).state == STATE_OFF
    assert hass.states.get(problem).state == STATE_OFF

    # A station push without error list changes nothing
    push(extras, "onStationState", {"content": {"type": 1, "motionState": 1}})
    await hass.async_block_till_done()
    assert extras.problems.station == (314,)


@pytest.mark.usefixtures("t90s_robot")
async def test_robot_errors(hass: HomeAssistant, init_robot: MockConfigEntry) -> None:
    """Robot errors from pushes and from deebot-client's ErrorEvent."""
    extras = init_robot.runtime_data.extras[DID]
    device = init_robot.runtime_data.devices[0]
    problem = entity_id(hass, "binary_sensor", "problem")
    dirty = entity_id(hass, "binary_sensor", "dirty_water_tank_full")

    # The full list of the push, also when deebot-client passes on the last
    push(extras, "onError", {"code": [301, 302]})
    device.events.notify(ErrorEvent(302, "WasteWaterBox full"))
    await hass.async_block_till_done()
    assert extras.problems.robot == (301, 302)
    assert hass.states.get(problem).attributes["codes"] == [301, 302]
    assert hass.states.get(dirty).state == STATE_ON

    # deebot-client reports "no error"
    device.events.notify(ErrorEvent(0, "NoError: Robot is operational"))
    await hass.async_block_till_done()
    assert hass.states.get(problem).state == STATE_OFF
    assert hass.states.get(dirty).state == STATE_OFF


async def test_error_event_reads_full_list(
    hass: HomeAssistant, t90s_robot: FakeRobot, init_robot: MockConfigEntry
) -> None:
    """An error only known from ErrorEvent: the full list is read again."""
    extras = init_robot.runtime_data.extras[DID]
    device = init_robot.runtime_data.devices[0]
    problem = entity_id(hass, "binary_sensor", "problem")
    t90s_robot.sent.clear()

    t90s_robot.answers["getError"] = robot_ok({"code": [305, 110]})
    device.events.notify(ErrorEvent(305, "Dirty Water Tank is full"))
    await hass.async_block_till_done()
    assert extras.problems.robot == (305,)
    assert hass.states.get(problem).state == STATE_ON

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert t90s_robot.calls("getError")
    assert extras.problems.robot == (305, 110)

    # The robot goes on cleaning; the problem is checked again and gone
    t90s_robot.answers["getError"] = robot_ok({"code": []})
    t90s_robot.sent.clear()
    device.events.notify(StateEvent(State.CLEANING))
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=12))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert t90s_robot.calls("getError")
    assert t90s_robot.calls("getStationState")
    assert hass.states.get(problem).state == STATE_OFF

    # Without a problem, state changes do not read the lists
    t90s_robot.sent.clear()
    device.events.notify(StateEvent(State.RETURNING))
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=18))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not t90s_robot.calls("getError")

    diag = extras.diagnostics()
    assert diag["problems"]["robot"] == []
    assert diag["station_errors_supported"] is True


@pytest.fixture
def robot_without_station_errors(robot: FakeRobot) -> FakeRobot:
    """Fake robot that does not know getStationState."""
    robot.answers["getStationState"] = robot_unsupported()
    robot.answers["getError"] = robot_ok({"code": []})
    return robot


async def test_station_errors_unsupported(
    hass: HomeAssistant,
    robot_without_station_errors: FakeRobot,
    init_robot: MockConfigEntry,
) -> None:
    """A robot that does not know getStationState is not asked again."""
    robot = robot_without_station_errors
    extras = init_robot.runtime_data.extras[DID]
    assert extras.diagnostics()["station_errors_supported"] is False
    assert extras.problems.station is None
    # Known from the robot errors alone
    problem = entity_id(hass, "binary_sensor", "problem")
    assert hass.states.get(problem).state == STATE_OFF
    dirty = entity_id(hass, "binary_sensor", "dirty_water_tank_full")
    assert hass.states.get(dirty).state == STATE_OFF

    robot.sent.clear()
    await extras.async_refresh_problems()
    assert robot.calls("getError")
    assert not robot.calls("getStationState")


async def test_unknown_before_first_answer(
    hass: HomeAssistant, init_robot: MockConfigEntry
) -> None:
    """Without an error list from robot or station the state is unknown."""
    # The default FakeRobot answers getError and getStationState with {}
    problem = entity_id(hass, "binary_sensor", "problem")
    assert hass.states.get(problem).state == STATE_UNKNOWN
    diag = init_robot.runtime_data.extras[DID].diagnostics()
    assert diag["problems"]["history"] == []


async def test_push_path_and_problem_event(
    hass: HomeAssistant, t90s_robot: FakeRobot, init_robot: MockConfigEntry
) -> None:
    """The real path of a push: deebot-client, then the hook, then a re-read.

    The robot answers getError with "no error" 5 s later (it may not list a
    standing condition); the event keeps the reported problem.
    """
    device = init_robot.runtime_data.devices[0]
    problem = entity_id(hass, "binary_sensor", "problem")
    dirty = entity_id(hass, "binary_sensor", "dirty_water_tank_full")
    reported = entity_id(hass, "event", "problem_reported")
    assert hass.states.get(reported).state == STATE_UNKNOWN

    device._handle_message("onError", {"body": {"data": {"code": [302]}}})
    await hass.async_block_till_done()
    assert hass.states.get(dirty).state == STATE_ON
    assert hass.states.get(problem).state == STATE_ON
    event = hass.states.get(reported)
    assert event.state != STATE_UNKNOWN
    assert event.attributes["event_type"] == "dirty_water_tank_full"
    assert event.attributes["codes"] == [302]
    fired_at = event.state

    # deebot-client also reported the error state: the lists are read again
    t90s_robot.sent.clear()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert t90s_robot.calls("getError")
    assert hass.states.get(dirty).state == STATE_OFF
    assert hass.states.get(problem).state == STATE_OFF
    event = hass.states.get(reported)
    assert event.state == fired_at
    assert event.attributes["codes"] == [302]

    # Another problem from the station
    extras = init_robot.runtime_data.extras[DID]
    push(extras, "onStationState", {"content": {"error": [314, 301]}, "state": 0})
    await hass.async_block_till_done()
    event = hass.states.get(reported)
    assert event.attributes["event_type"] == "other_problem"
    assert event.attributes["codes"] == [301]


@pytest.fixture
def robot_station_no_answer(robot: FakeRobot) -> FakeRobot:
    """Fake robot whose station state read times out."""
    robot.answers["getStationState"] = robot_no_answer()
    robot.answers["getError"] = robot_ok({"code": []})
    return robot


async def test_station_read_retried_after_no_answer(
    hass: HomeAssistant,
    robot_station_no_answer: FakeRobot,
    init_robot: MockConfigEntry,
) -> None:
    """No answer does not turn off reading the station errors."""
    extras = init_robot.runtime_data.extras[DID]
    assert extras.diagnostics()["station_errors_supported"] is None
    robot_station_no_answer.answers["getStationState"] = robot_ok(
        {"content": {"error": []}, "state": 0}
    )
    robot_station_no_answer.sent.clear()
    await extras.async_refresh_problems()
    assert robot_station_no_answer.calls("getStationState")
    assert extras.problems.station == ()
    assert extras.diagnostics()["station_errors_supported"] is True
