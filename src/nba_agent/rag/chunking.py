"""Split markdown scouting reports into section-aware chunks with citation metadata.

A report is a markdown file with YAML front matter:

    ---
    player: Nikola Jokic
    report_id: offense
    title: Offensive Profile
    date: 2024-06-01
    sources: [...]
    ---
    ## Section heading
    Body text...

Each ``##`` section becomes one or more chunks. Long sections are split on
paragraph and sentence boundaries up to ``max_words``, with ``overlap_words``
carried over between neighbouring chunks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from nba_agent import config
from nba_agent.players import by_slug, slugify

FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)
SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Report:
    path: Path
    meta: dict
    body: str

    @property
    def player_slug(self) -> str:
        return self.meta.get("slug") or slugify(self.meta["player"])

    @property
    def report_id(self) -> str:
        return self.meta.get("report_id") or self.path.stem


@dataclass
class Chunk:
    chunk_id: str
    text: str  # what gets embedded (includes a short context header)
    metadata: dict = field(default_factory=dict)


def load_report(path: Path) -> Report:
    m = FRONT_MATTER.match(path.read_text())
    if not m:
        raise ValueError(f"{path} has no YAML front matter")
    return Report(path=path, meta=yaml.safe_load(m.group(1)), body=m.group(2))


def split_sections(body: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading, lines = "Summary", []
    for line in body.splitlines():
        if line.startswith("## "):
            if "".join(lines).strip():
                sections.append((heading, "\n".join(lines).strip()))
            heading, lines = line[3:].strip(), []
        elif not line.startswith("# "):
            lines.append(line)
    if "".join(lines).strip():
        sections.append((heading, "\n".join(lines).strip()))
    return sections


def _pieces(text: str, max_words: int) -> list[str]:
    """Paragraphs, with any paragraph over max_words broken into sentences."""
    out = []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if not para:
            continue
        out.extend([para] if len(para.split()) <= max_words else SENTENCE.split(para))
    return out


def window(text: str, max_words: int, overlap_words: int) -> list[str]:
    chunks, current = [], []
    for piece in _pieces(text, max_words):
        words = piece.split()
        if current and len(current) + len(words) > max_words:
            chunks.append(" ".join(current))
            current = current[-overlap_words:] if overlap_words else []
        current.extend(words)
    if current:
        chunks.append(" ".join(current))
    return chunks


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(config.ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def chunk_report(report: Report, max_words: int, overlap_words: int) -> list[Chunk]:
    meta = report.meta
    sources = meta.get("sources") or []
    player = by_slug().get(report.player_slug)
    names = meta["player"] + (f" ({', '.join(player.aliases)})" if player and player.aliases else "")
    out: list[Chunk] = []
    for s_idx, (heading, text) in enumerate(split_sections(report.body)):
        for c_idx, piece in enumerate(window(text, max_words, overlap_words)):
            chunk_id = f"{report.player_slug}/{report.report_id}#{slugify(heading)}-{c_idx}"
            header = f"{names} | {meta.get('title', report.report_id)} | {heading}"
            out.append(Chunk(
                chunk_id=chunk_id,
                text=f"{header}\n{piece}",
                metadata={
                    "player": meta["player"],
                    "player_slug": report.player_slug,
                    "report_id": report.report_id,
                    "report_title": meta.get("title", report.report_id),
                    "section": heading,
                    "section_index": s_idx,
                    "chunk_index": c_idx,
                    "source_path": _display_path(report.path),
                    "sources": "; ".join(sources),
                    "date": str(meta.get("date", "")),
                },
            ))
    return out


def chunk_corpus(reports_dir: Path, max_words: int, overlap_words: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(reports_dir.glob("*/*.md")):
        chunks.extend(chunk_report(load_report(path), max_words, overlap_words))
    ids = [c.chunk_id for c in chunks]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate chunk ids; check for repeated section headings in a report")
    return chunks
