from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Paper
from .knowledge import extract_keywords, split_authors

TYPE_FOLDERS = {
    "author": "Authors",
    "venue": "Venues",
    "keyword": "Keywords",
    "tag": "Tags",
    "year": "Years",
    "partition": "Partitions",
}
TYPE_LABELS = {
    "author": "作者",
    "venue": "期刊 / 会议",
    "keyword": "关键词",
    "tag": "标签",
    "year": "年份",
    "partition": "分区",
}


def _safe_name(value: str, fallback: str = "未命名", max_length: int = 100) -> str:
    text = str(value or "").strip()
    text = re.sub(r'[\\/:*?"<>|#^\[\]\n\r\t]', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    if len(text) > max_length:
        text = text[:max_length].rstrip(" .")
    return text or fallback


def _inline_tag(value: str) -> str:
    text = re.sub(r"\s+", "-", str(value or "").strip())
    text = re.sub(r"[#\[\]|,，]", "", text)
    return text or "tag"


def _wikilink(path: str, label: str) -> str:
    target = path[:-3] if path.lower().endswith(".md") else path
    clean = str(label).replace("|", "/").replace("[", "").replace("]", "").strip()
    if not clean or clean == Path(target).stem:
        return f"[[{target}]]"
    return f"[[{target}|{clean}]]"


def _frontmatter(values: dict) -> str:
    return "---\n" + yaml.safe_dump(
        values, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).strip() + "\n---\n"


class _Paths:
    def __init__(self) -> None:
        self.used: set[str] = set()

    def add(self, folder: str, name: str) -> str:
        base = _safe_name(name)
        path = f"{folder}/{base}.md"
        index = 2
        while path.casefold() in self.used:
            path = f"{folder}/{base} ({index}).md"
            index += 1
        self.used.add(path.casefold())
        return path


def _paper_note(
    paper: Paper,
    *,
    authors: list[str],
    keywords: list[str],
    author_paths: dict[str, str],
    venue_path: str | None,
    keyword_paths: dict[str, str],
    tag_paths: dict[str, str],
    year_path: str | None,
    partition_path: str | None,
) -> str:
    tags = [tag.name for tag in paper.tags]
    frontmatter = {
        "title": paper.title,
        "type": "paper",
        "paper_id": paper.id,
        "authors": authors,
        "venue": paper.venue,
        "year": paper.year,
        "doi": paper.doi,
        "partition": paper.partition,
        "status": paper.status,
        "tags": tags,
        "created_at": paper.created_at.isoformat() if paper.created_at else None,
    }
    lines = [_frontmatter(frontmatter), f"# {paper.title}", ""]

    if authors:
        lines.append(
            "**作者**: " + "、".join(
                _wikilink(author_paths[author.casefold()], author) for author in authors
            )
        )
    if paper.venue and venue_path:
        lines.append(f"**期刊 / 会议**: {_wikilink(venue_path, paper.venue)}")
    meta = []
    if paper.year is not None and year_path:
        meta.append(f"年份: {_wikilink(year_path, str(paper.year))}")
    if partition_path:
        meta.append(f"分区: {_wikilink(partition_path, paper.partition or '未分区')}")
    if paper.doi:
        meta.append(f"DOI: [{paper.doi}](https://doi.org/{paper.doi})")
    if meta:
        lines.append(" · ".join(meta))

    inline_tags = ["#论文库", f"#状态/{_inline_tag(paper.status)}"]
    inline_tags.extend(f"#{_inline_tag(tag)}" for tag in tags)
    lines.append("**标签**: " + " ".join(inline_tags))
    if keywords:
        lines.append(
            "**关键词**: " + "、".join(
                _wikilink(keyword_paths[term.casefold()], term) for term in keywords
            )
        )
    lines += ["", "## 摘要", paper.abstract or "—", "", "## 阅读笔记", paper.notes or "—"]

    related = []
    if authors:
        related.append(
            "- 作者: " + "、".join(
                _wikilink(author_paths[author.casefold()], author) for author in authors
            )
        )
    if paper.venue and venue_path:
        related.append(f"- 期刊 / 会议: {_wikilink(venue_path, paper.venue)}")
    if tags:
        related.append(
            "- 标签: " + "、".join(
                _wikilink(tag_paths[tag.casefold()], tag) for tag in tags
            )
        )
    if keywords:
        related.append(
            "- 关键词: " + "、".join(
                _wikilink(keyword_paths[term.casefold()], term) for term in keywords
            )
        )
    if paper.year is not None and year_path:
        related.append(f"- 年份: {_wikilink(year_path, str(paper.year))}")
    if partition_path:
        related.append(f"- 分区: {_wikilink(partition_path, paper.partition or '未分区')}")
    if related:
        lines += ["", "## 关联"] + related
    lines.append("")
    return "\n".join(lines)


def _entity_note(
    kind: str,
    label: str,
    papers: list[Paper],
    paper_paths: dict[int, str],
) -> str:
    frontmatter = {
        "type": kind,
        "name": label,
        "paper_count": len(papers),
    }
    lines = [
        _frontmatter(frontmatter),
        f"# {label}",
        "",
        f"{TYPE_LABELS[kind]} · 关联 {len(papers)} 篇论文。",
        "",
        "## 论文",
    ]
    lines.extend(f"- {_wikilink(paper_paths[paper.id], paper.title)}" for paper in papers)
    lines.append("")
    return "\n".join(lines)


def build_obsidian_vault(session: Session) -> bytes:
    papers = session.scalars(
        select(Paper).options(selectinload(Paper.tags)).order_by(Paper.year.desc(), Paper.id.desc())
    ).all()
    keywords = extract_keywords(session, papers)

    paths = _Paths()
    paper_paths: dict[int, str] = {}
    entity_paths: dict[str, dict[str, str]] = {kind: {} for kind in TYPE_FOLDERS}
    entity_labels: dict[str, dict[str, str]] = {kind: {} for kind in TYPE_FOLDERS}
    entity_papers: dict[str, dict[str, list[Paper]]] = {
        kind: defaultdict(list) for kind in TYPE_FOLDERS
    }

    def register(kind: str, key: str, label: str) -> None:
        if key not in entity_paths[kind]:
            entity_paths[kind][key] = paths.add(TYPE_FOLDERS[kind], label)
            entity_labels[kind][key] = label

    for paper in papers:
        paper_paths[paper.id] = paths.add("Papers", paper.title)
        authors = split_authors(paper.authors)
        for author in authors:
            key = author.casefold()
            register("author", key, author)
            entity_papers["author"][key].append(paper)
        if paper.venue:
            key = paper.venue.casefold()
            register("venue", key, paper.venue)
            entity_papers["venue"][key].append(paper)
        for tag in paper.tags:
            key = tag.name.casefold()
            register("tag", key, tag.name)
            entity_papers["tag"][key].append(paper)
        if paper.year is not None:
            key = str(paper.year)
            register("year", key, key)
            entity_papers["year"][key].append(paper)
        partition_label = paper.partition or "未分区"
        partition_key = partition_label.casefold()
        register("partition", partition_key, partition_label)
        entity_papers["partition"][partition_key].append(paper)
        for term in keywords.get(paper.id, []):
            key = term.casefold()
            register("keyword", key, term)
            entity_papers["keyword"][key].append(paper)

    files: dict[str, str] = {}
    for paper in papers:
        author_paths = {
            author.casefold(): entity_paths["author"][author.casefold()]
            for author in split_authors(paper.authors)
        }
        venue_path = entity_paths["venue"].get(paper.venue.casefold()) if paper.venue else None
        tag_paths = {tag.name.casefold(): entity_paths["tag"][tag.name.casefold()] for tag in paper.tags}
        year_path = entity_paths["year"].get(str(paper.year)) if paper.year is not None else None
        partition_label = paper.partition or "未分区"
        partition_path = entity_paths["partition"].get(partition_label.casefold())
        keyword_paths = {
            term.casefold(): entity_paths["keyword"][term.casefold()]
            for term in keywords.get(paper.id, [])
        }
        files[paper_paths[paper.id]] = _paper_note(
            paper,
            authors=split_authors(paper.authors),
            keywords=keywords.get(paper.id, []),
            author_paths=author_paths,
            venue_path=venue_path,
            keyword_paths=keyword_paths,
            tag_paths=tag_paths,
            year_path=year_path,
            partition_path=partition_path,
        )

    for kind, mapping in entity_paths.items():
        for key, path in mapping.items():
            files[path] = _entity_note(
                kind,
                entity_labels[kind][key],
                entity_papers[kind][key],
                paper_paths,
            )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    index = [
        "# 论文知识库",
        "",
        f"导出时间：{now}",
        "",
        f"- 论文：{len(papers)}",
        f"- 作者：{len(entity_paths['author'])}",
        f"- 期刊 / 会议：{len(entity_paths['venue'])}",
        f"- 关键词：{len(entity_paths['keyword'])}",
        f"- 标签：{len(entity_paths['tag'])}",
        "",
        "## 论文",
    ]
    index.extend(f"- {_wikilink(paper_paths[paper.id], paper.title)}" for paper in papers)
    files["知识库.md"] = "\n".join(index) + "\n"

    readme = [
        "# HISplatform 论文知识库",
        "",
        "这个文件夹是 Obsidian 兼容的 Markdown 库。",
        "",
        "## 使用",
        "",
        "1. 解压 ZIP；",
        "2. 在 Obsidian 选择「打开文件夹作为仓库」；",
        "3. 打开「知识库.md」或 Graph View，即可看到论文—作者—期刊—关键词—标签的关系。",
        "",
        f"- 论文笔记在 `Papers/`；",
        "- 作者、期刊、关键词、标签、年份、分区分别在对应文件夹；",
        "- 笔记之间使用 `[[wikilink]]`，与平台知识图谱同源。",
        "",
        "PDF 文件仍保存在平台对象存储中，本导出不包含 PDF 附件。",
    ]
    files["README.md"] = "\n".join(readme) + "\n"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.writestr(path, files[path])
    return buffer.getvalue()
