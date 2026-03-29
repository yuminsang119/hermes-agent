#!/usr/bin/env python3
"""
Setup script for Daily Paper Improver.

Creates the research config, directory structure, and cron job.

Usage:
    python setup_daily_review.py
    python setup_daily_review.py --topics "RL for LLMs,Agent Systems"
    python setup_daily_review.py --cron "0 6 * * *" --platform telegram
"""

import json
import os
import sys
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

# Resolve HERMES_HOME
HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
RESEARCH_DIR = HERMES_HOME / "research"
JOURNAL_DIR = RESEARCH_DIR / "journal"
PAPERS_DIR = RESEARCH_DIR / "papers"
IMPROVEMENTS_DIR = RESEARCH_DIR / "improvements"
CONFIG_FILE = RESEARCH_DIR / "config.yaml"
CRON_JOBS_FILE = HERMES_HOME / "cron" / "jobs.json"

DEFAULT_CONFIG = {
    "topics": [
        {
            "name": "RL for LLMs",
            "categories": ["cs.CL", "cs.LG", "cs.AI"],
            "keywords": ["GRPO", "PPO", "DPO", "RLHF", "reinforcement learning", "reward model"],
            "priority": "high",
        },
        {
            "name": "Agent Systems",
            "categories": ["cs.AI", "cs.CL", "cs.SE"],
            "keywords": ["tool use", "agent", "function calling", "planning", "ReAct", "reflection"],
            "priority": "high",
        },
        {
            "name": "Code Generation",
            "categories": ["cs.SE", "cs.CL", "cs.PL"],
            "keywords": ["code generation", "debugging", "program synthesis", "code repair"],
            "priority": "medium",
        },
    ],
    "schedule": {
        "cron": "0 6 * * *",
        "max_papers": 20,
        "deep_read_threshold": 7,
        "deep_read_max": 3,
    },
    "digest": {
        "platform": "telegram",
        "format": "summary",
    },
    "auto_improve": {
        "enabled": True,
        "require_approval": True,
        "max_changes_per_day": 2,
        "log_all": True,
    },
    "memory": {
        "save_insights": True,
        "max_entries": 5,
    },
}

CRON_JOB = {
    "id": "daily-paper-review",
    "name": "Daily Paper Review",
    "schedule": "0 6 * * *",
    "prompt": (
        "Run the daily paper review pipeline:\n"
        "1. Search arXiv for new papers in my research areas (last 24h)\n"
        "2. Score each paper for relevance against my configured topics\n"
        "3. For papers scoring >= 7, read the full methodology section\n"
        "4. Extract actionable techniques and log to research journal\n"
        "5. If a technique can improve an existing skill, apply the improvement\n"
        "6. Send me a digest summary with key findings"
    ),
    "skills": ["daily-paper-improver", "arxiv"],
    "enabled": True,
}


def create_directories():
    """Create research directory structure."""
    for d in [RESEARCH_DIR, JOURNAL_DIR, PAPERS_DIR, IMPROVEMENTS_DIR]:
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    print(f"  Created: {RESEARCH_DIR}/")
    print(f"  Created: {JOURNAL_DIR}/")
    print(f"  Created: {PAPERS_DIR}/")
    print(f"  Created: {IMPROVEMENTS_DIR}/")


def write_config(config: dict):
    """Write research config."""
    if CONFIG_FILE.exists():
        print(f"  Config already exists: {CONFIG_FILE}")
        print("  Use --force to overwrite")
        return False

    if HAS_YAML:
        with open(CONFIG_FILE, "w") as f:
            yaml.dump(config, f, default_flow_style=False, sort_keys=False)
    else:
        # Fallback: write as JSON with yaml extension
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f, indent=2)

    try:
        os.chmod(CONFIG_FILE, 0o600)
    except OSError:
        pass
    print(f"  Config written: {CONFIG_FILE}")
    return True


def register_cron_job(job: dict):
    """Add cron job to Hermes cron system."""
    cron_dir = HERMES_HOME / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    if CRON_JOBS_FILE.exists():
        try:
            with open(CRON_JOBS_FILE) as f:
                jobs = json.load(f)
        except (json.JSONDecodeError, IOError):
            jobs = []

    # Check if already registered
    existing_ids = {j.get("id") for j in jobs}
    if job["id"] in existing_ids:
        print(f"  Cron job '{job['id']}' already registered — skipping")
        return False

    jobs.append(job)

    with open(CRON_JOBS_FILE, "w") as f:
        json.dump(jobs, f, indent=2)

    try:
        os.chmod(CRON_JOBS_FILE, 0o600)
    except OSError:
        pass
    print(f"  Cron job registered: {job['id']} ({job['schedule']})")
    return True


def main():
    args = sys.argv[1:]
    config = DEFAULT_CONFIG.copy()
    force = "--force" in args

    # Parse simple args
    for i, arg in enumerate(args):
        if arg == "--cron" and i + 1 < len(args):
            config["schedule"]["cron"] = args[i + 1]
            CRON_JOB["schedule"] = args[i + 1]
        elif arg == "--platform" and i + 1 < len(args):
            config["digest"]["platform"] = args[i + 1]
            CRON_JOB["platform"] = args[i + 1]
        elif arg == "--topics" and i + 1 < len(args):
            topic_names = [t.strip() for t in args[i + 1].split(",")]
            config["topics"] = [
                {"name": name, "categories": ["cs.AI", "cs.CL"], "keywords": [name.lower()], "priority": "high"}
                for name in topic_names
            ]

    print("\n=== Daily Paper Improver Setup ===\n")

    print("[1/3] Creating directory structure...")
    create_directories()

    print("\n[2/3] Writing research config...")
    if force and CONFIG_FILE.exists():
        CONFIG_FILE.unlink()
    write_config(config)

    print("\n[3/3] Registering cron job...")
    register_cron_job(CRON_JOB)

    print("\n=== Setup Complete ===\n")
    print("Next steps:")
    print(f"  1. Edit research topics:  {CONFIG_FILE}")
    print("  2. Configure API keys:    hermes setup")
    print("  3. Test manually:         hermes → /daily-paper-improver")
    print("  4. Start cron scheduler:  hermes gateway start")
    print(f"\n  Research journal: {JOURNAL_DIR}/")
    print(f"  Paper notes:      {PAPERS_DIR}/")
    print(f"  Skill changes:    {IMPROVEMENTS_DIR}/\n")


if __name__ == "__main__":
    main()
