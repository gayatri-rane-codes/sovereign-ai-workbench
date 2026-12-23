"""ADR-010 evaluation harness comparing native tool-calling vs. structured JSON output."""

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.interfaces import TextGenerationProvider
from app.ai.ollama_provider import OllamaProvider
from app.ai.schemas import TextGenerationRequest
from app.core.config import get_settings


class StructuredToolSelection(BaseModel):
    """Schema used to evaluate constrained JSON tool-selection output."""

    model_config = ConfigDict(extra="forbid")

    tool_name: Literal[
        "get_latest_sensor_data",
        "get_active_alerts",
        "get_maintenance_history",
        "search_knowledge_base",
    ]
    machine_id: str = Field(..., min_length=3, max_length=32)
    query: str | None = None


_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_latest_sensor_data",
            "description": "Retrieve latest sensor readings for an industrial asset.",
            "parameters": {
                "type": "object",
                "properties": {"machine_id": {"type": "string"}},
                "required": ["machine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_active_alerts",
            "description": "Retrieve currently active alerts for an industrial asset.",
            "parameters": {
                "type": "object",
                "properties": {"machine_id": {"type": "string"}},
                "required": ["machine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_maintenance_history",
            "description": "Retrieve maintenance records for an industrial asset.",
            "parameters": {
                "type": "object",
                "properties": {"machine_id": {"type": "string"}},
                "required": ["machine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": "Search troubleshooting manuals and SOPs in the local knowledge base.",
            "parameters": {
                "type": "object",
                "properties": {
                    "machine_id": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["machine_id", "query"],
            },
        },
    },
]


@dataclass(frozen=True)
class BenchmarkCase:
    """Single prompt and expected tool call for ADR-010 reliability testing."""

    prompt: str
    expected_tool: str
    expected_machine_id: str


DEFAULT_BENCHMARK_CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        prompt="Get the latest sensor readings for machine CNC-001.",
        expected_tool="get_latest_sensor_data",
        expected_machine_id="CNC-001",
    ),
    BenchmarkCase(
        prompt="Check if machine PRESS-001 has any active critical alerts.",
        expected_tool="get_active_alerts",
        expected_machine_id="PRESS-001",
    ),
    BenchmarkCase(
        prompt="Show maintenance history records for PUMP-001.",
        expected_tool="get_maintenance_history",
        expected_machine_id="PUMP-001",
    ),
    BenchmarkCase(
        prompt="Search manuals for spindle overheating procedures on CNC-001.",
        expected_tool="search_knowledge_base",
        expected_machine_id="CNC-001",
    ),
)


async def evaluate_adr010_modes(
    provider: TextGenerationProvider,
    *,
    model: str,
    cases: tuple[BenchmarkCase, ...] = DEFAULT_BENCHMARK_CASES,
) -> dict[str, Any]:
    """Run live comparison of native tool calling vs. structured JSON schema output."""
    native_results: list[dict[str, Any]] = []
    json_results: list[dict[str, Any]] = []

    schema = StructuredToolSelection.model_json_schema()

    for case in cases:
        native_resp = await provider.generate(
            TextGenerationRequest(
                model=model,
                system_prompt=(
                    "You are an industrial diagnostic assistant. Select the single best tool "
                    "to answer the user's request by calling one tool."
                ),
                prompt=case.prompt,
                temperature=0.0,
                tools=_TOOL_DEFINITIONS,
            )
        )
        selected_tool = native_resp.tool_calls[0].name if native_resp.tool_calls else None
        selected_args = native_resp.tool_calls[0].arguments if native_resp.tool_calls else {}
        native_ok = (
            selected_tool == case.expected_tool
            and selected_args.get("machine_id") == case.expected_machine_id
        )
        native_results.append(
            {
                "expected_tool": case.expected_tool,
                "actual_tool": selected_tool,
                "actual_machine_id": selected_args.get("machine_id"),
                "valid_and_accurate": native_ok,
                "duration_ms": native_resp.total_duration_ms,
            }
        )

        json_resp = await provider.generate(
            TextGenerationRequest(
                model=model,
                system_prompt=(
                    "Select one tool (`get_latest_sensor_data`, `get_active_alerts`, "
                    "`get_maintenance_history`, or `search_knowledge_base`) and respond ONLY "
                    "with valid JSON matching the schema."
                ),
                prompt=case.prompt,
                temperature=0.0,
                json_schema=schema,
            )
        )
        parsed_valid = False
        accurate = False
        actual_json_tool: str | None = None
        actual_json_machine: str | None = None
        try:
            model_obj = StructuredToolSelection.model_validate_json(json_resp.content)
            parsed_valid = True
            actual_json_tool = model_obj.tool_name
            actual_json_machine = model_obj.machine_id
            accurate = (
                model_obj.tool_name == case.expected_tool
                and model_obj.machine_id == case.expected_machine_id
            )
        except Exception as exc:
            actual_json_tool = f"parse_error:{type(exc).__name__}"
        json_results.append(
            {
                "expected_tool": case.expected_tool,
                "schema_valid": parsed_valid,
                "actual_tool": actual_json_tool,
                "actual_machine_id": actual_json_machine,
                "valid_and_accurate": accurate,
                "duration_ms": json_resp.total_duration_ms,
            }
        )

    return {
        "model": model,
        "total_cases": len(cases),
        "native_tool_calling": {
            "accurate_count": sum(1 for r in native_results if r["valid_and_accurate"]),
            "cases": native_results,
        },
        "structured_json_output": {
            "schema_valid_count": sum(1 for r in json_results if r["schema_valid"]),
            "accurate_count": sum(1 for r in json_results if r["valid_and_accurate"]),
            "cases": json_results,
        },
    }


def main() -> None:
    """Execute ADR-010 empirical evaluation using configured local Ollama settings."""
    settings = get_settings()
    provider = OllamaProvider.from_settings(settings)
    summary = asyncio.run(evaluate_adr010_modes(provider, model=settings.OLLAMA_GENERATION_MODEL))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
