#!/usr/bin/env python
"""Assign runs without an owner to the first admin account (historical imports)."""
from __future__ import annotations

from sqlalchemy import select, update

from hsi_platform.db import get_session_factory, init_db
from hsi_platform.models import Run, User


def main() -> int:
    init_db()
    session = get_session_factory()()
    try:
        owner = session.scalar(select(User).where(User.role == "admin").order_by(User.id))
        if owner is None:
            print("no admin user found; nothing to backfill")
            return 0
        result = session.execute(
            update(Run).where(Run.owner_id.is_(None)).values(owner_id=owner.id)
        )
        session.commit()
        print(f"assigned {result.rowcount} unowned runs to {owner.username}")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
