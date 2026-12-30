"""Tests for Alembic migration generation/downgrade SQL and repeatable asset seeding."""

from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command
from app.db.seed import INITIAL_ASSET_IDS, seed_initial_assets
from app.models.asset import Asset

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _make_offline_alembic_config(output_buffer: StringIO) -> Config:
    """Create an isolated Alembic Config targeting PostgreSQL offline SQL output."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), stdout=output_buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+psycopg://test_user:test_pass@127.0.0.1:5432/test_db",
    )
    return cfg


def test_alembic_has_single_initial_head_revision() -> None:
    """Alembic script directory resolves cleanly with 0003_knowledge_base_documents at head."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script_dir = ScriptDirectory.from_config(cfg)
    assert script_dir.get_heads() == ["0003_knowledge_base_documents"]


def test_alembic_offline_upgrade_and_downgrade_sql(capsys: pytest.CaptureFixture[str]) -> None:
    """Offline PostgreSQL SQL generation succeeds for upgrade->head and downgrade->base."""
    up_cfg = _make_offline_alembic_config(StringIO())
    command.upgrade(up_cfg, "head", sql=True)
    upgrade_sql = capsys.readouterr().out

    assert "CREATE EXTENSION IF NOT EXISTS vector" in upgrade_sql
    for table_name in (
        "users",
        "user_machine_scopes",
        "assets",
        "telemetry_readings",
        "alerts",
        "machine_events",
        "error_logs",
        "maintenance_records",
        "audit_logs",
        "diagnostic_sessions",
        "diagnostic_traces",
        "documents",
        "document_chunks",
    ):
        assert f"CREATE TABLE {table_name}" in upgrade_sql
    assert "uq_user_machine_scopes_user_asset" in upgrade_sql
    assert "uq_document_chunks_doc_chunk_idx" in upgrade_sql
    assert "test_pass" not in upgrade_sql

    down_cfg = _make_offline_alembic_config(StringIO())
    command.downgrade(down_cfg, "0003_knowledge_base_documents:base", sql=True)
    downgrade_sql = capsys.readouterr().out

    for table_name in (
        "document_chunks",
        "documents",
        "diagnostic_traces",
        "diagnostic_sessions",
        "audit_logs",
        "maintenance_records",
        "error_logs",
        "machine_events",
        "alerts",
        "telemetry_readings",
        "user_machine_scopes",
        "assets",
        "users",
    ):
        assert f"DROP TABLE {table_name}" in downgrade_sql


def test_seed_initial_assets_is_deterministic_and_repeatable() -> None:
    """Seeding inserts missing CNC-001..MOTOR-001 without fabricating specs or duplicating rows."""
    stored_assets: dict[str, Asset] = {}

    def _mock_scalars(_stmt: object) -> list[str]:
        return list(stored_assets.keys())

    def _mock_add(asset: Asset) -> None:
        if asset.asset_id in stored_assets:
            raise AssertionError("Duplicate insert attempted")
        stored_assets[asset.asset_id] = asset

    mock_session = MagicMock()
    mock_session.scalars.side_effect = _mock_scalars
    mock_session.add.side_effect = _mock_add

    first_run = seed_initial_assets(mock_session)
    assert first_run == {
        "inserted": list(INITIAL_ASSET_IDS),
        "skipped": [],
    }
    assert tuple(stored_assets.keys()) == INITIAL_ASSET_IDS
    for asset in stored_assets.values():
        assert asset.is_simulated is True
        assert asset.manufacturer is None
        assert asset.model is None
        assert asset.location is None
        assert asset.machine_name is None

    second_run = seed_initial_assets(mock_session)
    assert second_run == {
        "inserted": [],
        "skipped": list(INITIAL_ASSET_IDS),
    }


def test_seed_initial_assets_preserves_existing_records_and_inserts_missing() -> None:
    """Partial existing asset records are preserved untouched while missing IDs are inserted."""
    existing = Asset(asset_id="CNC-001", machine_name="Preserved Custom Name", is_simulated=True)
    stored_assets: dict[str, Asset] = {"CNC-001": existing}

    mock_session = MagicMock()
    mock_session.scalars.side_effect = lambda _stmt: list(stored_assets.keys())
    mock_session.add.side_effect = lambda asset: stored_assets.__setitem__(asset.asset_id, asset)

    result = seed_initial_assets(mock_session)
    assert result["skipped"] == ["CNC-001"]
    assert result["inserted"] == ["CNC-002", "PRESS-001", "PUMP-001", "MOTOR-001"]
    assert stored_assets["CNC-001"].machine_name == "Preserved Custom Name"


@pytest.mark.parametrize("expected_id", INITIAL_ASSET_IDS)
def test_initial_asset_ids_match_roadmap(expected_id: str) -> None:
    """Authoritative 5-asset baseline matches CNC-001 through MOTOR-001."""
    assert expected_id in {"CNC-001", "CNC-002", "PRESS-001", "PUMP-001", "MOTOR-001"}
