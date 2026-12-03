#!/usr/bin/env python
from __future__ import annotations

from sqlalchemy import select

from hsi_platform.db import get_session_factory, init_db
from hsi_platform.models import ModelAsset, Run
from hsi_platform.services.model_assets import create_asset_for_run


def main() -> int:
    init_db()
    session = get_session_factory()()
    try:
        runs = session.scalars(select(Run).where(Run.status == "completed", Run.kind == "train")).all()
        created = 0
        for run in runs:
            if session.scalar(select(ModelAsset).where(ModelAsset.run_id == run.id)) is None:
                if create_asset_for_run(session, run) is not None:
                    created += 1
        session.commit()
        print(f"created {created} model assets from {len(runs)} completed training runs")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
