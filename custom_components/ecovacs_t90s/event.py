"""Event module.

Derived from the Home Assistant core ``ecovacs`` integration (Apache-2.0),
see NOTICE. Changes: added the "problem reported" event (see problems.py).
"""

from typing import Any, override

from deebot_client.capabilities import CapabilityEvent
from deebot_client.device import Device
from deebot_client.events import CleanJobStatus, ReportStatsEvent

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EcovacsConfigEntry
from .entity import EcovacsEntity
from .extras import VALUE_PROBLEM_REPORTED, DeviceExtras
from .problems import DIRTY_WATER_TANK_FULL_CODES, describe
from .util import get_name_key

EVENT_DIRTY_WATER_TANK_FULL = "dirty_water_tank_full"
EVENT_OTHER_PROBLEM = "other_problem"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: EcovacsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add entities for passed config_entry in HA."""
    controller = config_entry.runtime_data
    async_add_entities(
        EcovacsLastJobEventEntity(device) for device in controller.devices
    )
    async_add_entities(
        EcovacsProblemReportedEventEntity(device, controller.get_extras(device))
        for device in controller.devices
    )


class EcovacsLastJobEventEntity(
    EcovacsEntity[CapabilityEvent[ReportStatsEvent]],
    EventEntity,
):
    """Ecovacs last job event entity."""

    entity_description = EventEntityDescription(
        key="stats_report",
        translation_key="last_job",
        entity_category=EntityCategory.DIAGNOSTIC,
        event_types=["finished", "finished_with_warnings", "manually_stopped"],
    )

    def __init__(self, device: Device) -> None:
        """Initialize entity."""
        super().__init__(device, device.capabilities.stats.report)

    @override
    async def async_added_to_hass(self) -> None:
        """Set up the event listeners now that hass is ready."""
        await super().async_added_to_hass()

        async def on_event(event: ReportStatsEvent) -> None:
            """Handle event."""
            if event.status in (CleanJobStatus.NO_STATUS, CleanJobStatus.CLEANING):
                # we trigger only on job done
                return

            event_type = get_name_key(event.status)
            self._trigger_event(event_type)
            self.async_write_ha_state()

        self._subscribe(self._capability.event, on_event)


class EcovacsProblemReportedEventEntity(EcovacsEntity[DeviceExtras], EventEntity):
    """Fired when the robot or its station reports a new problem.

    Unlike the problem sensors it keeps the last problem (with its time) after
    the problem is solved, also across restarts.
    """

    entity_description = EventEntityDescription(
        key="problem_reported",
        translation_key="problem_reported",
        event_types=[EVENT_DIRTY_WATER_TANK_FULL, EVENT_OTHER_PROBLEM],
    )

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the reported problems."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._capability.async_subscribe(VALUE_PROBLEM_REPORTED, self._handle)
        )

    @callback
    def _handle(self) -> None:
        codes = self._capability.problems.reported
        if not codes:
            return
        event_type = (
            EVENT_DIRTY_WATER_TANK_FULL
            if any(code in DIRTY_WATER_TANK_FULL_CODES for code in codes)
            else EVENT_OTHER_PROBLEM
        )
        attributes: dict[str, Any] = {
            "codes": list(codes),
            "descriptions": [describe(code) for code in codes],
        }
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()
