"""Pure deterministic telemetry generator and threshold evaluator."""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from app.models.enums import FaultScenario, SensorType, SeverityLevel
from app.simulator.profiles import (
    ASSET_SENSOR_PROFILES,
    FAULT_PROFILES,
    SensorBaselineProfile,
)

DATA_ORIGIN_SIMULATED = "SIMULATED"


@dataclass(frozen=True)
class ThresholdEvaluation:
    """Result of comparing a generated sensor value against asset threshold bounds."""

    severity: SeverityLevel
    breached: bool
    alert_type: str | None
    error_code: str | None
    description: str | None


@dataclass(frozen=True)
class SimulatedReadingPoint:
    """Deterministic generated measurement for a single sensor channel."""

    asset_id: str
    sensor_type: SensorType
    value: float
    unit: str
    fault_scenario: FaultScenario
    tick_index: int
    recorded_at: datetime
    is_simulated: bool
    data_origin: str
    threshold: ThresholdEvaluation


def _deterministic_unit_noise(
    asset_id: str,
    sensor_type: SensorType,
    fault_scenario: FaultScenario,
    tick_index: int,
) -> float:
    """Compute a deterministic signed float in [-1.0, 1.0] using SHA-256."""
    material = f"{asset_id}:{sensor_type.value}:{fault_scenario.value}:{tick_index}".encode()
    digest = hashlib.sha256(material).digest()
    raw_int = int.from_bytes(digest[:8], byteorder="big", signed=False)
    unit_fraction = raw_int / float((1 << 64) - 1)
    return (unit_fraction * 2.0) - 1.0


def evaluate_sensor_threshold(
    asset_id: str,
    profile: SensorBaselineProfile,
    value: float,
) -> ThresholdEvaluation:
    """Evaluate a reading against warning and critical operating limits."""
    sensor_label = profile.sensor_type.value.upper()

    if profile.max_critical is not None and value >= profile.max_critical:
        return ThresholdEvaluation(
            severity=SeverityLevel.CRITICAL,
            breached=True,
            alert_type=f"SIM_{sensor_label}_CRITICAL_HIGH",
            error_code=f"SIM_ERR_{sensor_label}_CRIT_HIGH",
            description=(
                f"[SIMULATED] {asset_id} {profile.sensor_type.value} reached {value} "
                f"{profile.unit} (critical limit >= {profile.max_critical} {profile.unit})."
            ),
        )
    if profile.min_critical is not None and value <= profile.min_critical:
        return ThresholdEvaluation(
            severity=SeverityLevel.CRITICAL,
            breached=True,
            alert_type=f"SIM_{sensor_label}_CRITICAL_LOW",
            error_code=f"SIM_ERR_{sensor_label}_CRIT_LOW",
            description=(
                f"[SIMULATED] {asset_id} {profile.sensor_type.value} dropped to {value} "
                f"{profile.unit} (critical limit <= {profile.min_critical} {profile.unit})."
            ),
        )
    if profile.max_warning is not None and value >= profile.max_warning:
        return ThresholdEvaluation(
            severity=SeverityLevel.WARNING,
            breached=True,
            alert_type=f"SIM_{sensor_label}_WARNING_HIGH",
            error_code=f"SIM_ERR_{sensor_label}_WARN_HIGH",
            description=(
                f"[SIMULATED] {asset_id} {profile.sensor_type.value} reached {value} "
                f"{profile.unit} (warning limit >= {profile.max_warning} {profile.unit})."
            ),
        )
    if profile.min_warning is not None and value <= profile.min_warning:
        return ThresholdEvaluation(
            severity=SeverityLevel.WARNING,
            breached=True,
            alert_type=f"SIM_{sensor_label}_WARNING_LOW",
            error_code=f"SIM_ERR_{sensor_label}_WARN_LOW",
            description=(
                f"[SIMULATED] {asset_id} {profile.sensor_type.value} dropped to {value} "
                f"{profile.unit} (warning limit <= {profile.min_warning} {profile.unit})."
            ),
        )
    return ThresholdEvaluation(
        severity=SeverityLevel.INFO,
        breached=False,
        alert_type=None,
        error_code=None,
        description=None,
    )


def generate_simulated_tick(
    asset_id: str,
    fault_scenario: FaultScenario = FaultScenario.NORMAL,
    tick_index: int = 0,
    recorded_at: datetime | None = None,
) -> list[SimulatedReadingPoint]:
    """Generate deterministic simulated sensor readings for all 5 sensor channels."""
    if asset_id not in ASSET_SENSOR_PROFILES:
        raise ValueError(f"Unsupported simulated asset identifier: {asset_id}")

    sensor_profiles = ASSET_SENSOR_PROFILES[asset_id]
    fault_profile = FAULT_PROFILES[fault_scenario]
    timestamp = recorded_at or datetime.now(tz=UTC)

    points: list[SimulatedReadingPoint] = []
    for sensor_type in SensorType:
        profile = sensor_profiles[sensor_type]
        delta = fault_profile.sensor_deltas.get(sensor_type)
        noise = _deterministic_unit_noise(asset_id, sensor_type, fault_scenario, tick_index)
        raw_value = profile.baseline
        if delta is not None:
            raw_value = (raw_value * delta.multiplier) + delta.offset
        raw_value += noise * profile.jitter_amplitude
        clamped = round(max(raw_value, 0.0), 3)

        threshold = evaluate_sensor_threshold(asset_id, profile, clamped)
        points.append(
            SimulatedReadingPoint(
                asset_id=asset_id,
                sensor_type=sensor_type,
                value=clamped,
                unit=profile.unit,
                fault_scenario=fault_scenario,
                tick_index=tick_index,
                recorded_at=timestamp,
                is_simulated=True,
                data_origin=DATA_ORIGIN_SIMULATED,
                threshold=threshold,
            )
        )
    return points
