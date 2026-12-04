"""Backfill paper text content and CAS partition labels.

Usage:
    PYTHONPATH=backend python scripts/backfill_paper_content.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hsi_platform.db import get_session_factory, init_db
from hsi_platform.models import FileRecord, Paper, PaperContent
from hsi_platform.services.object_store import get_object_store
from hsi_platform.services.paper_rank import cas_partition, normalize_venue
from hsi_platform.services.papers import attach_paper_content, extract_pdf_text, text_fingerprint


def main() -> None:
    init_db()
    session = get_session_factory()()
    store = get_object_store()
    extracted = 0
    skipped = 0
    try:
        papers = session.query(Paper).order_by(Paper.id).all()
        for index, paper in enumerate(papers, start=1):
            normalized = normalize_venue(paper.venue)
            if normalized != paper.venue:
                paper.venue = normalized
            paper.partition = cas_partition(paper.venue)

            existing = session.get(PaperContent, paper.id)
            if existing is not None:
                if not existing.text_hash:
                    existing.text_hash = text_fingerprint(existing.content)
                skipped += 1
                continue
            record = session.get(FileRecord, paper.file_id) if paper.file_id else None
            if record is None:
                skipped += 1
                continue
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
                temp_path = Path(handle.name)
            try:
                store.download_to(record.object_key, temp_path)
                text = extract_pdf_text(temp_path)
            finally:
                temp_path.unlink(missing_ok=True)
            if text:
                attach_paper_content(session, paper, text)
                extracted += 1
            else:
                skipped += 1
            if index % 10 == 0:
                session.commit()
        session.commit()
    finally:
        session.close()
    print(f"papers={len(papers)} extracted={extracted} skipped={skipped}")


if __name__ == "__main__":
    main()
