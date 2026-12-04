from __future__ import annotations

import math
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from typing import Any

import networkx as nx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import Paper, PaperContent, PaperTag

MAX_KEYWORDS_PER_PAPER = 3
MAX_AUTHORS_PER_PAPER = 15
KEYWORD_MAX_DF_RATIO = 0.35
KEYWORD_CONTENT_CHARS = 1800
TOKEN_RE = re.compile(r"[a-z][a-z0-9\-]{3,}")

STOPWORDS = {
    "about", "above", "after", "again", "against", "all", "also", "among", "and",
    "another", "any", "are", "because", "been", "before", "being", "below", "between",
    "both", "but", "can", "could", "did", "does", "doing", "down", "during", "each",
    "few", "for", "from", "further", "had", "has", "have", "having", "here", "hers",
    "herself", "him", "himself", "his", "how", "into", "its", "itself", "just",
    "more", "most", "much", "must", "myself", "nor", "not", "now", "off", "once",
    "only", "other", "others", "our", "ours", "ourselves", "out", "over", "own",
    "same", "she", "should", "some", "such", "than", "that", "the", "their",
    "theirs", "them", "themselves", "then", "there", "these", "they", "this",
    "those", "through", "too", "under", "until", "very", "was", "were", "what",
    "when", "where", "which", "while", "who", "whom", "why", "will", "with",
    "would", "your", "yours", "yourself", "yourselves",
    "paper", "papers", "study", "studies", "propose", "proposed", "method",
    "methods", "approach", "approaches", "result", "results", "experiment",
    "experiments", "experimental", "performance", "model", "models", "based",
    "using", "used", "use", "new", "novel", "two", "three", "four", "first",
    "second", "high", "low", "show", "shows", "shown", "improve", "improves",
    "improved", "significant", "significantly", "respectively", "however",
    "therefore", "thus", "furthermore", "moreover", "additionally", "different",
    "various", "several", "many", "large", "small", "good", "better", "best",
    "state", "art", "deep", "learning", "network", "networks", "image", "images",
    "data", "dataset", "datasets", "classification", "task", "tasks", "problem",
    "problems", "framework", "frameworks", "existing", "prior", "current",
    "recent", "research", "work", "works", "well", "also", "compared", "compare",
    "achieves", "achieved", "accuracy", "overall", "average", "experiments",
}

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"key": None, "payload": None}


def _fingerprint(session: Session) -> tuple:
    paper_row = session.execute(
        select(func.count(Paper.id), func.max(Paper.id), func.max(Paper.updated_at))
    ).one()
    tag_row = session.execute(
        select(func.count(PaperTag.id), func.max(PaperTag.id))
    ).one()
    return (
        str(session.get_bind().url),
        int(paper_row[0] or 0),
        int(paper_row[1] or 0),
        str(paper_row[2] or ""),
        int(tag_row[0] or 0),
        int(tag_row[1] or 0),
    )


def split_authors(value: str | None) -> list[str]:
    text = str(value or "").replace("&", ",")
    text = re.sub(r"\s+等\s*", " ", text)
    parts = re.split(r"[,;，；]|\band\b", text, flags=re.I)
    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        name = re.sub(r"\bet\s+al\.?", "", part, flags=re.I).strip(" .-")
        name = " ".join(name.split())
        if len(name) < 2:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
        if len(result) >= MAX_AUTHORS_PER_PAPER:
            break
    return result


def extract_keywords(session: Session, papers: list[Paper]) -> dict[int, list[str]]:
    if not papers:
        return {}
    contents = dict(
        session.execute(select(PaperContent.paper_id, PaperContent.content)).all()
    )
    docs: list[tuple[int, Counter[str]]] = []
    for paper in papers:
        text = " ".join(filter(None, [
            paper.title,
            paper.abstract,
            (contents.get(paper.id) or "")[:KEYWORD_CONTENT_CHARS],
        ]))
        tokens = [
            token for token in TOKEN_RE.findall(text.lower())
            if token not in STOPWORDS
        ]
        docs.append((paper.id, Counter(tokens)))

    document_frequency: Counter[str] = Counter()
    for _paper_id, counts in docs:
        document_frequency.update(counts.keys())

    total_docs = len(docs)
    min_df = 1 if total_docs < 10 else 2
    max_df = max(min_df, int(total_docs * KEYWORD_MAX_DF_RATIO))
    allowed = {
        term for term, frequency in document_frequency.items()
        if min_df <= frequency <= max_df
    }

    result: dict[int, list[str]] = {}
    for paper_id, counts in docs:
        if not counts:
            continue
        total = sum(counts.values())
        scored = []
        for term, count in counts.items():
            if term not in allowed:
                continue
            tf = count / total
            idf = math.log((total_docs + 1) / (document_frequency[term] + 1)) + 1
            scored.append((tf * idf, term))
        scored.sort(reverse=True)
        if scored:
            result[paper_id] = [term for _score, term in scored[:MAX_KEYWORDS_PER_PAPER]]
    return result


def _build_graph(session: Session) -> dict[str, Any]:
    papers = session.scalars(
        select(Paper).options(selectinload(Paper.tags)).order_by(Paper.id)
    ).all()
    keywords = extract_keywords(session, papers)

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    def add_node(node_id: str, node_type: str, label: str, meta: dict | None = None) -> None:
        if node_id not in nodes:
            nodes[node_id] = {
                "id": node_id,
                "type": node_type,
                "label": label,
                "weight": 0,
                "meta": meta or {},
            }

    def add_edge(source: str, target: str, edge_type: str) -> None:
        key = (source, target, edge_type)
        if key in edge_keys:
            return
        edge_keys.add(key)
        edges.append({
            "id": f"{edge_type}:{len(edges)}",
            "source": source,
            "target": target,
            "type": edge_type,
        })

    for paper in papers:
        paper_node = f"paper:{paper.id}"
        add_node(paper_node, "paper", paper.title, {
            "paper_id": paper.id,
            "year": paper.year,
            "venue": paper.venue,
            "partition": paper.partition,
            "status": paper.status,
            "authors": paper.authors,
        })

        for author in split_authors(paper.authors):
            author_key = author.casefold()
            author_node = f"author:{author_key}"
            add_node(author_node, "author", author)
            add_edge(paper_node, author_node, "author")

        if paper.venue:
            venue_key = paper.venue.casefold()
            venue_node = f"venue:{venue_key}"
            add_node(venue_node, "venue", paper.venue)
            add_edge(paper_node, venue_node, "venue")

        for tag in paper.tags:
            tag_key = tag.name.casefold()
            tag_node = f"tag:{tag_key}"
            add_node(tag_node, "tag", tag.name)
            add_edge(paper_node, tag_node, "tag")

        if paper.year is not None:
            year_node = f"year:{paper.year}"
            add_node(year_node, "year", str(paper.year))
            add_edge(paper_node, year_node, "year")

        partition = paper.partition or ""
        partition_node = f"partition:{partition or 'none'}"
        add_node(partition_node, "partition", partition or "未分区")
        add_edge(paper_node, partition_node, "partition")

        for term in keywords.get(paper.id, []):
            keyword_node = f"keyword:{term}"
            add_node(keyword_node, "keyword", term)
            add_edge(paper_node, keyword_node, "keyword")

    degree: Counter[str] = Counter()
    for edge in edges:
        degree[edge["source"]] += 1
        degree[edge["target"]] += 1
    for node_id, node in nodes.items():
        node["weight"] = max(1, degree[node_id])

    graph = nx.Graph()
    for node_id in nodes:
        graph.add_node(node_id)
    for edge in edges:
        graph.add_edge(edge["source"], edge["target"])

    positions: dict[str, tuple[float, float]]
    if graph.number_of_nodes() > 1:
        raw = nx.spring_layout(
            graph,
            seed=42,
            k=1.2 / math.sqrt(graph.number_of_nodes()),
            iterations=50,
        )
    else:
        raw = {node_id: (0.0, 0.0) for node_id in nodes}
    xs = [point[0] for point in raw.values()]
    ys = [point[1] for point in raw.values()]
    cx = (min(xs) + max(xs)) / 2 if xs else 0.0
    cy = (min(ys) + max(ys)) / 2 if ys else 0.0
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6) / 2 if xs else 1.0
    positions = {
        node_id: (
            round(float((point[0] - cx) / scale), 4),
            round(float((point[1] - cy) / scale), 4),
        )
        for node_id, point in raw.items()
    }

    node_list = []
    for node in nodes.values():
        x, y = positions.get(node["id"], (0.0, 0.0))
        node_list.append({**node, "x": x, "y": y})

    type_counts = Counter(node["type"] for node in nodes.values())
    stats = {
        "papers": type_counts.get("paper", 0),
        "authors": type_counts.get("author", 0),
        "venues": type_counts.get("venue", 0),
        "tags": type_counts.get("tag", 0),
        "keywords": type_counts.get("keyword", 0),
        "years": type_counts.get("year", 0),
        "partitions": type_counts.get("partition", 0),
        "nodes": len(nodes),
        "edges": len(edges),
    }
    return {
        "nodes": node_list,
        "edges": edges,
        "stats": stats,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def get_knowledge_graph(session: Session) -> dict[str, Any]:
    """Return the graph, rebuilding it only when papers or tags changed."""
    key = _fingerprint(session)
    with _CACHE_LOCK:
        if _CACHE["key"] == key and _CACHE["payload"] is not None:
            return {**_CACHE["payload"], "cached": True}
    payload = _build_graph(session)
    with _CACHE_LOCK:
        _CACHE["key"] = key
        _CACHE["payload"] = payload
    return {**payload, "cached": False}
