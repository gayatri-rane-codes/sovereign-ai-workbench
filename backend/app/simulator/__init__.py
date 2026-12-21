"""Deterministic industrial telemetry simulator package."""

from app.simulator.generator import (
    DATA_ORIGIN_SIMULATED,
    SimulatedReadingPoint,
    ThresholdEvaluation,
    generate_simulated_tick,
)
from app.simulator.profiles import ASSET_SENSOR_PROFILES, FAULT_PROFILES
from app.simulator.service import (
    SimulationRunResult,
    get_asset_simulator_status,
    get_current_fault_scenario,
    get_latest_telemetry,
    inject_fault_scenario,
    query_alerts,
    query_error_logs,
    query_machine_events,
    query_maintenance_records,
    query_telemetry_history,
    simulate_asset_ticks,
)

__all__ = [
    "ASSET_SENSOR_PROFILES",
    "DATA_ORIGIN_SIMULATED",
    "FAULT_PROFILES",
    "SimulatedReadingPoint",
    "SimulationRunResult",
    "ThresholdEvaluation",
    "generate_simulated_tick",
    "get_asset_simulator_status",
    "get_current_fault_scenario",
    "get_latest_telemetry",
    "inject_fault_scenario",
    "query_alerts",
    "query_error_logs",
    "query_machine_events",
    "query_maintenance_records",
    "query_telemetry_history",
    "simulate_asset_ticks",
]
