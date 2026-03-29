---
name: daily-paper-improver
description: Daily automated pipeline that discovers relevant papers on arXiv, reads and summarizes them, extracts actionable techniques, and creates or improves Hermes skills based on findings. Designed for DGX Spark setups with local inference.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [Research, Arxiv, Self-Improvement, Automation, Papers, Skills, Cron]
    related_skills: [arxiv, ml-paper-writing]
---

# Daily Paper Improver

Automated self-improvement loop: discover papers, extract techniques, improve skills.

## Overview

This skill sets up a daily cron job that:

1. **Discovers** new papers in your configured research areas from arXiv
2. **Reads** and summarizes the most relevant ones (abstracts + key sections)
3. **Extracts** actionable techniques, prompting strategies, tool patterns
4. **Logs** findings to a research journal (`~/.hermes/research/journal/`)
5. **Improves** existing skills or creates new ones based on findings
6. **Reports** a daily digest to your preferred platform (Telegram, Discord, etc.)

## Quick Setup

### 1. Configure research topics

Tell Hermes your areas of interest:

```
Set up daily paper reading focused on:
- Reinforcement learning for LLMs (GRPO, PPO, DPO)
- Agent architectures and tool use
- Prompt engineering techniques
- Code generation and debugging
- RAG and retrieval systems
```

Hermes will create a config at `~/.hermes/research/config.yaml`.

### 2. Set up the cron job

```
Schedule a daily paper review at 6am that:
1. Searches arXiv for papers in my research areas from the last 24 hours
2. Reads the top 5 most relevant abstracts
3. For any breakthrough papers, reads the full methodology section
4. Logs findings to the research journal
5. If a paper contains a technique that could improve an existing skill, update that skill
6. Send me a digest summary on Telegram
```

Or use the setup script:

```bash
python skills/research/daily-paper-improver/scripts/setup_daily_review.py
```

### 3. Manual run

```
/daily-paper-improver
```

This runs the full pipeline once immediately.

## How It Works

### Paper Discovery

Uses the arXiv API (via the `arxiv` skill) to search configured categories:

```
search_query=cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.LG&sortBy=submittedDate&sortOrder=descending&max_results=20
```

Papers are filtered by:
- **Recency**: Last 24-48 hours (configurable)
- **Relevance**: Keyword matching against your research topics
- **Novelty**: Not already in the journal (dedup by arXiv ID)

### Analysis Pipeline

For each relevant paper:

1. **Read abstract** via `web_extract(url="https://arxiv.org/abs/{id}")`
2. **Score relevance** (0-10) against your configured topics
3. **If score >= 7**: Read full paper via `web_extract(url="https://arxiv.org/pdf/{id}")`
4. **Extract**:
   - Key technique / algorithm
   - How it could apply to Hermes Agent
   - Specific skill improvement suggestions
   - Code snippets or pseudocode if relevant

### Skill Improvement

When a paper contains an applicable technique:

1. **Identify target skill** — which existing skill could benefit
2. **Draft improvement** — specific changes based on the paper
3. **Apply via `skill_manager`** — patch or edit the skill
4. **Log the change** — what was changed, why, paper reference

Examples of improvements:
- Paper on better code search heuristics → improve `software-development` skill
- Paper on chain-of-thought prompting → improve prompt templates in any skill
- Paper on tool selection strategies → improve `delegate` or planning patterns
- Paper on RAG techniques → improve `domain-intel` or `duckduckgo-search` skills

### Research Journal

All findings are logged to `~/.hermes/research/journal/`:

```
~/.hermes/research/
├── config.yaml           # Research topics and preferences
├── journal/
│   ├── 2026-03-29.md     # Daily entry
│   ├── 2026-03-28.md
│   └── ...
├── papers/
│   ├── 2403.12345.md     # Detailed notes per paper
│   └── ...
└── improvements/
    ├── 2026-03-29-skill-update.md  # Skill change log
    └── ...
```

### Daily Digest Format

The digest sent to your platform includes:

```markdown
## Daily Paper Digest — 2026-03-29

### Papers Reviewed: 5
### Skills Updated: 1

**Top Paper:**
[2403.xxxxx] "Paper Title"
- Key insight: ...
- Applied to: `software-development` skill (improved code review checklist)

**Other Notable Papers:**
1. [2403.xxxxx] "Title" — Relevance: 8/10
2. [2403.xxxxx] "Title" — Relevance: 7/10

**Skipped (already known/low relevance):** 15 papers
```

## Configuration Reference

`~/.hermes/research/config.yaml`:

```yaml
# Research areas — arXiv categories + keywords
topics:
  - name: "RL for LLMs"
    categories: [cs.CL, cs.LG, cs.AI]
    keywords: [GRPO, PPO, DPO, RLHF, reinforcement learning, reward model]
    priority: high

  - name: "Agent Systems"
    categories: [cs.AI, cs.CL, cs.SE]
    keywords: [tool use, agent, function calling, planning, ReAct, reflection]
    priority: high

  - name: "Code Generation"
    categories: [cs.SE, cs.CL, cs.PL]
    keywords: [code generation, debugging, program synthesis, code repair]
    priority: medium

# Schedule
schedule:
  cron: "0 6 * * *"          # 6 AM daily
  max_papers: 20              # Papers to scan per run
  deep_read_threshold: 7      # Relevance score to trigger full read
  deep_read_max: 3            # Max full papers to read per day

# Delivery
digest:
  platform: telegram          # telegram, discord, slack, cli
  format: summary             # summary, detailed, minimal

# Skill improvement
auto_improve:
  enabled: true               # Auto-apply skill improvements
  require_approval: false     # Ask before applying (recommended initially)
  max_changes_per_day: 2      # Limit changes per day
  log_all: true               # Log all improvements

# Memory integration
memory:
  save_insights: true         # Save key insights to MEMORY.md
  max_entries: 5              # Max memory entries per day
```

## Cron Job Setup

The skill registers itself as a cron job:

```bash
# Via Hermes CLI
hermes
> Schedule daily paper review at 6am with the daily-paper-improver skill, deliver digest to Telegram

# The agent creates:
# - Cron job: "0 6 * * *"
# - Skill: daily-paper-improver
# - Delivery: telegram
```

Or manually in `~/.hermes/cron/jobs.json`:

```json
{
  "id": "daily-paper-review",
  "name": "Daily Paper Review",
  "schedule": "0 6 * * *",
  "prompt": "Run the daily paper review pipeline: search arXiv for new papers in my research areas, analyze the top results, update skills if applicable, and send me a digest.",
  "skills": ["daily-paper-improver", "arxiv"],
  "platform": "telegram",
  "enabled": true
}
```

## DGX Spark Optimization

On a DGX Spark setup with local inference:

- **Paper analysis** uses the local vLLM model (no API cost)
- **Deep reads** of full papers leverage the large context window of local 70B models
- **Skill improvements** can be tested immediately against local model
- **Batch processing** — analyze all 20 papers in parallel via subagents

```yaml
# config.yaml optimization for local inference
schedule:
  deep_read_max: 10           # Read more papers with free local inference
  parallel_analysis: true     # Use subagents for parallel paper analysis
```

## Safety

- **Skill changes are logged** — every modification has a paper reference and rationale
- **`require_approval: true`** — recommended initially, asks before modifying skills
- **Security scan** — all skill modifications pass through `skills_guard.py`
- **Rollback** — journal tracks exact diffs, can revert any change
- **Rate limited** — `max_changes_per_day` prevents runaway modifications
