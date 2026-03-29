#!/usr/bin/env python3
"""
Daily Paper Review Runner.

Standalone script that executes the paper review pipeline.
Can be invoked directly or by the Hermes cron scheduler.

Usage:
    python run_daily_review.py                    # Full pipeline
    python run_daily_review.py --discover-only    # Just search, no skill updates
    python run_daily_review.py --days 3           # Look back 3 days
    python run_daily_review.py --dry-run          # Preview without writing
"""

import json
import os
import sys
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

# --- Config ---

HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
RESEARCH_DIR = HERMES_HOME / "research"
CONFIG_FILE = RESEARCH_DIR / "config.yaml"
JOURNAL_DIR = RESEARCH_DIR / "journal"
PAPERS_DIR = RESEARCH_DIR / "papers"

ARXIV_NS = {"a": "http://www.w3.org/2005/Atom"}
ARXIV_API = "https://export.arxiv.org/api/query"


def load_config() -> dict:
    """Load research config, return defaults if missing."""
    if not CONFIG_FILE.exists():
        return {
            "topics": [
                {
                    "name": "Agent Systems",
                    "categories": ["cs.AI", "cs.CL"],
                    "keywords": ["agent", "tool use", "function calling"],
                    "priority": "high",
                }
            ],
            "schedule": {"max_papers": 20, "deep_read_threshold": 7, "deep_read_max": 3},
        }
    with open(CONFIG_FILE) as f:
        if HAS_YAML:
            return yaml.safe_load(f) or {}
        return json.load(f)


def build_query(topics: list) -> str:
    """Build arXiv search query from configured topics."""
    cat_parts = set()
    for topic in topics:
        for cat in topic.get("categories", []):
            cat_parts.add(f"cat:{cat}")

    if cat_parts:
        return "+OR+".join(sorted(cat_parts))
    return "cat:cs.AI+OR+cat:cs.CL"


def search_arxiv(query: str, max_results: int = 20) -> list:
    """Search arXiv API and return parsed entries."""
    params = {
        "search_query": query,
        "max_results": str(max_results),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    url = f"{ARXIV_API}?" + "&".join(f"{k}={v}" for k, v in params.items())

    req = urllib.request.Request(url, headers={"User-Agent": "HermesAgent/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
    except Exception as e:
        print(f"Error fetching arXiv: {e}", file=sys.stderr)
        return []

    root = ET.fromstring(data)
    entries = []

    for entry in root.findall("a:entry", ARXIV_NS):
        title = entry.find("a:title", ARXIV_NS).text.strip().replace("\n", " ")
        raw_id = entry.find("a:id", ARXIV_NS).text.strip()
        arxiv_id = raw_id.split("/abs/")[-1].split("v")[0] if "/abs/" in raw_id else raw_id
        published = entry.find("a:published", ARXIV_NS).text[:10]
        authors = ", ".join(
            a.find("a:name", ARXIV_NS).text
            for a in entry.findall("a:author", ARXIV_NS)
        )
        summary = entry.find("a:summary", ARXIV_NS).text.strip().replace("\n", " ")
        categories = [c.get("term") for c in entry.findall("a:category", ARXIV_NS)]

        entries.append({
            "id": arxiv_id,
            "title": title,
            "authors": authors,
            "published": published,
            "summary": summary,
            "categories": categories,
            "url": f"https://arxiv.org/abs/{arxiv_id}",
            "pdf": f"https://arxiv.org/pdf/{arxiv_id}",
        })

    return entries


def score_relevance(paper: dict, topics: list) -> tuple:
    """Score paper relevance (0-10) against configured topics. Returns (score, matched_topic)."""
    text = f"{paper['title']} {paper['summary']}".lower()
    best_score = 0
    best_topic = None

    for topic in topics:
        score = 0
        keywords = topic.get("keywords", [])
        priority = topic.get("priority", "medium")

        # Keyword matching
        matched = sum(1 for kw in keywords if kw.lower() in text)
        if keywords:
            score = min(10, int(10 * matched / max(len(keywords) * 0.4, 1)))

        # Category bonus
        topic_cats = set(topic.get("categories", []))
        paper_cats = set(paper.get("categories", []))
        if topic_cats & paper_cats:
            score = min(10, score + 2)

        # Priority multiplier
        if priority == "high":
            score = min(10, int(score * 1.2))

        if score > best_score:
            best_score = score
            best_topic = topic.get("name", "Unknown")

    return best_score, best_topic


def filter_by_date(papers: list, days: int = 1) -> list:
    """Filter papers published within the last N days."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    return [p for p in papers if p["published"] >= cutoff]


def deduplicate(papers: list) -> list:
    """Remove papers already in the journal."""
    known_ids = set()

    # Scan existing paper notes
    if PAPERS_DIR.exists():
        for f in PAPERS_DIR.glob("*.md"):
            # Filename format: 2403.12345.md
            known_ids.add(f.stem)

    return [p for p in papers if p["id"] not in known_ids]


def write_journal_entry(date: str, papers: list, scores: dict):
    """Write daily journal entry."""
    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    journal_file = JOURNAL_DIR / f"{date}.md"

    lines = [
        f"# Daily Paper Review — {date}\n",
        f"\nPapers scanned: {len(papers)}",
        f"Above threshold: {sum(1 for s in scores.values() if s[0] >= 7)}\n",
        "\n## Papers\n",
    ]

    # Sort by score descending
    sorted_papers = sorted(papers, key=lambda p: scores.get(p["id"], (0, ""))[0], reverse=True)

    for p in sorted_papers:
        score, topic = scores.get(p["id"], (0, "N/A"))
        lines.append(f"### [{p['id']}] {p['title']}")
        lines.append(f"- **Score**: {score}/10 | **Topic**: {topic}")
        lines.append(f"- **Authors**: {p['authors']}")
        lines.append(f"- **Published**: {p['published']}")
        lines.append(f"- **Abstract**: {p['summary'][:300]}...")
        lines.append(f"- **Links**: [abs]({p['url']}) | [pdf]({p['pdf']})")
        lines.append("")

    with open(journal_file, "w") as f:
        f.write("\n".join(lines))

    print(f"  Journal: {journal_file}")


def write_paper_note(paper: dict, score: int, topic: str):
    """Write detailed note for a high-scoring paper."""
    PAPERS_DIR.mkdir(parents=True, exist_ok=True)
    note_file = PAPERS_DIR / f"{paper['id']}.md"

    content = f"""# {paper['title']}

- **arXiv ID**: {paper['id']}
- **Authors**: {paper['authors']}
- **Published**: {paper['published']}
- **Categories**: {', '.join(paper['categories'])}
- **Relevance**: {score}/10 ({topic})
- **Links**: [abs]({paper['url']}) | [pdf]({paper['pdf']})

## Abstract

{paper['summary']}

## Key Insights

> To be filled after deep read

## Applicable to Hermes

> To be filled after analysis

## Skill Improvement Ideas

> To be filled after analysis
"""

    with open(note_file, "w") as f:
        f.write(content)

    print(f"  Paper note: {note_file}")


def generate_digest(date: str, papers: list, scores: dict) -> str:
    """Generate digest message for platform delivery."""
    above_threshold = [(p, scores[p["id"]]) for p in papers if scores.get(p["id"], (0,))[0] >= 7]
    above_threshold.sort(key=lambda x: x[1][0], reverse=True)

    lines = [
        f"**Daily Paper Digest — {date}**\n",
        f"Papers scanned: {len(papers)} | Above threshold: {len(above_threshold)}\n",
    ]

    if above_threshold:
        lines.append("**Top Papers:**")
        for i, (p, (score, topic)) in enumerate(above_threshold[:5], 1):
            lines.append(f"{i}. [{p['id']}] {p['title']}")
            lines.append(f"   Score: {score}/10 | Topic: {topic}")
        lines.append("")

        # Papers that need deep read
        deep_read = [p for p, (s, _) in above_threshold if s >= 8]
        if deep_read:
            lines.append(f"**Recommended for deep read:** {len(deep_read)} papers")
            for p in deep_read:
                lines.append(f"  - {p['pdf']}")
    else:
        lines.append("No high-relevance papers found today.")

    return "\n".join(lines)


def main():
    args = sys.argv[1:]
    discover_only = "--discover-only" in args
    dry_run = "--dry-run" in args
    days = 1

    for i, arg in enumerate(args):
        if arg == "--days" and i + 1 < len(args):
            days = int(args[i + 1])

    today = datetime.now().strftime("%Y-%m-%d")
    config = load_config()
    topics = config.get("topics", [])
    schedule = config.get("schedule", {})
    max_papers = schedule.get("max_papers", 20)
    threshold = schedule.get("deep_read_threshold", 7)

    print(f"\n=== Daily Paper Review — {today} ===\n")
    print(f"Topics: {len(topics)} configured")
    print(f"Looking back: {days} day(s)")
    print(f"Max papers: {max_papers}\n")

    # Step 1: Search
    print("[1/4] Searching arXiv...")
    query = build_query(topics)
    all_papers = search_arxiv(query, max_results=max_papers)
    print(f"  Found: {len(all_papers)} papers")

    # Step 2: Filter & dedup
    print("\n[2/4] Filtering...")
    papers = filter_by_date(all_papers, days=days)
    print(f"  After date filter: {len(papers)}")
    papers = deduplicate(papers)
    print(f"  After dedup: {len(papers)}")

    if not papers:
        print("\nNo new papers found. Done.")
        return

    # Step 3: Score
    print("\n[3/4] Scoring relevance...")
    scores = {}
    for p in papers:
        score, topic = score_relevance(p, topics)
        scores[p["id"]] = (score, topic)
        marker = " ***" if score >= threshold else ""
        print(f"  [{p['id']}] {score}/10 — {p['title'][:60]}...{marker}")

    # Step 4: Write outputs
    print("\n[4/4] Writing outputs...")
    if dry_run:
        print("  (dry run — skipping writes)")
    else:
        write_journal_entry(today, papers, scores)

        # Write detailed notes for high-scoring papers
        for p in papers:
            score, topic = scores[p["id"]]
            if score >= threshold:
                write_paper_note(p, score, topic)

    # Generate digest
    digest = generate_digest(today, papers, scores)
    print(f"\n{'='*50}")
    print(digest)
    print(f"{'='*50}")

    if not discover_only and not dry_run:
        high_scoring = [p for p in papers if scores.get(p["id"], (0,))[0] >= 8]
        if high_scoring:
            print(f"\n{len(high_scoring)} paper(s) recommended for deep read + skill improvement.")
            print("Run Hermes with /daily-paper-improver for the full AI-driven analysis.")

    print("\nDone.")


if __name__ == "__main__":
    main()
