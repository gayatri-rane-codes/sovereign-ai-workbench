"""Deterministic, repeatable industrial asset seeding utilities."""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.models.asset import Asset

logger = logging.getLogger(__name__)

# Authoritative industrial asset identifiers established in MASTER_PROJECT_CONTEXT.md,
# docs/ARCHITECTURE.md, and docs/DEVELOPMENT_ROADMAP.md.
# Detailed attributes (machine_name, machine_type, manufacturer, model, location,
# department, operational_status) are intentionally left None rather than invented
# until authoritative specifications are provided by the project owner.
INITIAL_ASSET_IDS: tuple[str, ...] = (
    "CNC-001",
    "CNC-002",
    "PRESS-001",
    "PUMP-001",
    "MOTOR-001",
)


def seed_initial_assets(session: Session) -> dict[str, list[str]]:
    """Idempotently insert the five baseline simulated asset IDs without overwriting rows."""
    existing_ids = set(
        session.scalars(select(Asset.asset_id).where(Asset.asset_id.in_(INITIAL_ASSET_IDS)))
    )

    inserted: list[str] = []
    skipped: list[str] = []

    for asset_code in INITIAL_ASSET_IDS:
        if asset_code in existing_ids:
            skipped.append(asset_code)
            continue
        session.add(Asset(asset_id=asset_code, is_simulated=True))
        inserted.append(asset_code)

    session.flush()
    return {"inserted": inserted, "skipped": skipped}


def run_seed() -> dict[str, list[str]]:
    """Execute transactional asset seeding against the configured PostgreSQL database."""
    settings = get_settings()
    configure_logging(log_level=settings.LOG_LEVEL, app_env=settings.APP_ENV)
    engine = create_db_engine(settings.sqlalchemy_database_url)
    session_factory = create_session_factory(engine)

    try:
        with session_factory() as session:
            with session.begin():
                result = seed_initial_assets(session)
        logger.info(
            "Initial asset seed completed.",
            extra={"inserted": result["inserted"], "skipped": result["skipped"]},
        )
        return result
    finally:
        engine.dispose()


if __name__ == "__main__":
    seed_result = run_seed()
    print(f"Seeded assets: inserted={seed_result['inserted']}, skipped={seed_result['skipped']}")
