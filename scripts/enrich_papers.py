#!/usr/bin/env python
"""Fill missing paper metadata from PDFs and Crossref/arXiv.

Usage:
    PYTHONPATH=backend python scripts/enrich_papers.py
    PYTHONPATH=backend python scripts/enrich_papers.py --limit 20 --workers 4
    PYTHONPATH=backend python scripts/enrich_papers.py --offline

The knowledge graph rebuilds automatically because paper.updated_at changes.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import or_, select

from hsi_platform.db import get_session_factory, init_db
from hsi_platform.models import Paper
from hsi_platform.services.agent.literature import enrich_paper

MISSING = or_(
    Paper.authors == "",
    Paper.venue == "",
    Paper.year.is_(None),
    Paper.doi == "",
    Paper.abstract == "",
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich missing paper metadata")
    parser.add_argument("--limit", type=int, default=0, help="0 means all")
    parser.add_argument("--workers", type=int, default=4, help="parallel network workers")
    parser.add_argument("--offline", action="store_true", help="do not call Crossref/arXiv")
    parser.add_argument("--sleep", type=float, default=0.0, help="pause per paper")
    args = parser.parse_args()

    init_db()
    Session = get_session_factory()
    with Session() as session:
        statement = select(Paper.id).where(MISSING).order_by(Paper.id)
        if args.limit > 0:
            statement = statement.limit(args.limit)
        ids = list(session.scalars(statement).all())

    total = len(ids)
    print(f"papers to enrich: {total} workers={args.workers}", flush=True)
    started = time.time()

    def process(paper_id: int) -> tuple[int, list[str], str, str]:
        with Session() as session:
            paper = session.get(Paper, paper_id)
            if paper is None:
                return paper_id, [], "", "missing"
            label = (paper.title or "")[:64]
            try:
                result = enrich_paper(session, paper, online=not args.offline)
                session.commit()
                return (
                    paper_id,
                    list((result.get("changed") or {}).keys()),
                    ",".join(result.get("sources") or []),
                    label,
                )
            except Exception as exc:  # keep the batch going
                session.rollback()
                return paper_id, ["ERROR"], str(exc), label

    changed_count = 0
    field_counts: Counter[str] = Counter()
    errors = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(process, paper_id): paper_id for paper_id in ids}
        for index, future in enumerate(as_completed(futures), start=1):
            paper_id, fields, sources, label = future.result()
            if "ERROR" in fields:
                errors += 1
                print(f"[{index}/{total}] paper#{paper_id} ERROR {sources} {label}", flush=True)
            else:
                if fields:
                    changed_count += 1
                    field_counts.update(fields)
                print(
                    f"[{index}/{total}] paper#{paper_id} "
                    f"changed={','.join(fields) or '-'} sources={sources or '-'} {label}",
                    flush=True,
                )
            if args.sleep:
                time.sleep(args.sleep)

    elapsed = time.time() - started
    print(
        f"done: changed={changed_count}/{total} errors={errors} "
        f"fields={dict(field_counts)} elapsed={elapsed:.1f}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
