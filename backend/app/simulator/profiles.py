"""Asset sensor baselines, threshold envelopes, and deterministic fault profiles."""

from dataclasses import dataclass

from app.models.enums import FaultScenario, SensorType


@dataclass(frozen=True)
class SensorBaselineProfile:
    """Baseline operating parameters and warning/critical bounds for a single sensor."""

    sensor_type: SensorType
    unit: str
    baseline: float
    jitter_amplitude: float
    min_warning: float | None = None
    min_critical: float | None = None
    max_warning: float | None = None
    max_critical: float | None = None


@dataclass(frozen=True)
class FaultDelta:
    """Deterministic offset and multiplier applied to a sensor during a fault scenario."""

    offset: float = 0.0
    multiplier: float = 1.0


@dataclass(frozen=True)
class FaultProfile:
    """Fault scenario specification mapping sensor perturbations and alert templates."""

    scenario: FaultScenario
    description: str
    sensor_deltas: dict[SensorType, FaultDelta]


ASSET_SENSOR_PROFILES: dict[str, dict[SensorType, SensorBaselineProfile]] = {
    "CNC-001": {
        SensorType.TEMPERATURE: SensorBaselineProfile(
            SensorType.TEMPERATURE, "°C", 48.0, 1.2, max_warning=75.0, max_critical=88.0
        ),
        SensorType.VIBRATION: SensorBaselineProfile(
            SensorType.VIBRATION, "mm/s", 1.8, 0.25, max_warning=4.5, max_critical=7.2
        ),
        SensorType.PRESSURE: SensorBaselineProfile(
            SensorType.PRESSURE, "bar", 6.2, 0.15, min_warning=4.5, min_critical=3.4
        ),
        SensorType.RPM: SensorBaselineProfile(
            SensorType.RPM, "RPM", 3200.0, 45.0, min_warning=1800.0, max_warning=4800.0
        ),
        SensorType.MOTOR_CURRENT: SensorBaselineProfile(
            SensorType.MOTOR_CURRENT, "A", 18.5, 0.6, max_warning=27.0, max_critical=32.0
        ),
    },
    "CNC-002": {
        SensorType.TEMPERATURE: SensorBaselineProfile(
            SensorType.TEMPERATURE, "°C", 50.5, 1.2, max_warning=75.0, max_critical=88.0
        ),
        SensorType.VIBRATION: SensorBaselineProfile(
            SensorType.VIBRATION, "mm/s", 2.1, 0.25, max_warning=4.5, max_critical=7.2
        ),
        SensorType.PRESSURE: SensorBaselineProfile(
            SensorType.PRESSURE, "bar", 6.0, 0.15, min_warning=4.4, min_critical=3.3
        ),
        SensorType.RPM: SensorBaselineProfile(
            SensorType.RPM, "RPM", 2950.0, 40.0, min_warning=1700.0, max_warning=4600.0
        ),
        SensorType.MOTOR_CURRENT: SensorBaselineProfile(
            SensorType.MOTOR_CURRENT, "A", 19.8, 0.6, max_warning=28.5, max_critical=34.0
        ),
    },
    "PRESS-001": {
        SensorType.TEMPERATURE: SensorBaselineProfile(
            SensorType.TEMPERATURE, "°C", 54.0, 1.4, max_warning=78.0, max_critical=92.0
        ),
        SensorType.VIBRATION: SensorBaselineProfile(
            SensorType.VIBRATION, "mm/s", 2.4, 0.3, max_warning=5.0, max_critical=7.8
        ),
        SensorType.PRESSURE: SensorBaselineProfile(
            SensorType.PRESSURE, "bar", 185.0, 2.5, min_warning=135.0, min_critical=105.0
        ),
        SensorType.RPM: SensorBaselineProfile(
            SensorType.RPM, "RPM", 1450.0, 20.0, min_warning=950.0, max_warning=2100.0
        ),
        SensorType.MOTOR_CURRENT: SensorBaselineProfile(
            SensorType.MOTOR_CURRENT, "A", 34.0, 0.9, max_warning=48.0, max_critical=56.0
        ),
    },
    "PUMP-001": {
        SensorType.TEMPERATURE: SensorBaselineProfile(
            SensorType.TEMPERATURE, "°C", 44.0, 1.1, max_warning=72.0, max_critical=85.0
        ),
        SensorType.VIBRATION: SensorBaselineProfile(
            SensorType.VIBRATION, "mm/s", 1.6, 0.22, max_warning=4.2, max_critical=6.8
        ),
        SensorType.PRESSURE: SensorBaselineProfile(
            SensorType.PRESSURE, "bar", 8.4, 0.2, min_warning=6.0, min_critical=4.5
        ),
        SensorType.RPM: SensorBaselineProfile(
            SensorType.RPM, "RPM", 1780.0, 25.0, min_warning=1100.0, max_warning=2400.0
        ),
        SensorType.MOTOR_CURRENT: SensorBaselineProfile(
            SensorType.MOTOR_CURRENT, "A", 14.2, 0.45, max_warning=21.0, max_critical=25.0
        ),
    },
    "MOTOR-001": {
        SensorType.TEMPERATURE: SensorBaselineProfile(
            SensorType.TEMPERATURE, "°C", 58.0, 1.3, max_warning=82.0, max_critical=96.0
        ),
        SensorType.VIBRATION: SensorBaselineProfile(
            SensorType.VIBRATION, "mm/s", 1.9, 0.24, max_warning=4.6, max_critical=7.4
        ),
        SensorType.PRESSURE: SensorBaselineProfile(
            SensorType.PRESSURE, "bar", 1.05, 0.04, min_warning=0.75, min_critical=0.58
        ),
        SensorType.RPM: SensorBaselineProfile(
            SensorType.RPM, "RPM", 1485.0, 18.0, min_warning=1000.0, max_warning=1950.0
        ),
        SensorType.MOTOR_CURRENT: SensorBaselineProfile(
            SensorType.MOTOR_CURRENT, "A", 26.5, 0.7, max_warning=38.0, max_critical=45.0
        ),
    },
}


FAULT_PROFILES: dict[FaultScenario, FaultProfile] = {
    FaultScenario.NORMAL: FaultProfile(
        scenario=FaultScenario.NORMAL,
        description="Nominal operating envelope across all monitored sensor channels.",
        sensor_deltas={},
    ),
    FaultScenario.OVERHEATING: FaultProfile(
        scenario=FaultScenario.OVERHEATING,
        description=(
            "Thermal excursion with elevated bearing/spindle temperature and mild current rise."
        ),
        sensor_deltas={
            SensorType.TEMPERATURE: FaultDelta(offset=44.0, multiplier=1.0),
            SensorType.MOTOR_CURRENT: FaultDelta(offset=0.0, multiplier=1.14),
            SensorType.RPM: FaultDelta(offset=0.0, multiplier=0.96),
        },
    ),
    FaultScenario.HIGH_VIBRATION: FaultProfile(
        scenario=FaultScenario.HIGH_VIBRATION,
        description=(
            "Elevated mechanical vibration indicative of imbalance, looseness, or bearing wear."
        ),
        sensor_deltas={
            SensorType.VIBRATION: FaultDelta(offset=6.8, multiplier=1.0),
            SensorType.TEMPERATURE: FaultDelta(offset=7.5, multiplier=1.0),
        },
    ),
    FaultScenario.LOW_PRESSURE: FaultProfile(
        scenario=FaultScenario.LOW_PRESSURE,
        description=(
            "Significant coolant/hydraulic/air pressure drop below critical minimum limit."
        ),
        sensor_deltas={
            SensorType.PRESSURE: FaultDelta(offset=0.0, multiplier=0.42),
            SensorType.VIBRATION: FaultDelta(offset=1.3, multiplier=1.0),
            SensorType.RPM: FaultDelta(offset=0.0, multiplier=1.05),
        },
    ),
    FaultScenario.MOTOR_OVERCURRENT: FaultProfile(
        scenario=FaultScenario.MOTOR_OVERCURRENT,
        description=("Excessive electrical load drawing motor current well above critical limit."),
        sensor_deltas={
            SensorType.MOTOR_CURRENT: FaultDelta(offset=0.0, multiplier=1.82),
            SensorType.TEMPERATURE: FaultDelta(offset=19.0, multiplier=1.0),
            SensorType.RPM: FaultDelta(offset=0.0, multiplier=0.89),
        },
    ),
    FaultScenario.COMBINED_OVERHEATING_VIBRATION: FaultProfile(
        scenario=FaultScenario.COMBINED_OVERHEATING_VIBRATION,
        description=(
            "Compound thermal and mechanical vibration fault causing concurrent critical trips."
        ),
        sensor_deltas={
            SensorType.TEMPERATURE: FaultDelta(offset=43.0, multiplier=1.0),
            SensorType.VIBRATION: FaultDelta(offset=6.5, multiplier=1.0),
            SensorType.MOTOR_CURRENT: FaultDelta(offset=0.0, multiplier=1.22),
            SensorType.RPM: FaultDelta(offset=0.0, multiplier=0.93),
        },
    ),
}
