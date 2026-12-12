"""Per-boot idempotent seeding & retention (plan 20 Phase 4 split).

Not migrations (D6): these are data/maintenance operations every boot
may run — starter rows for task assignments, skills, course types and
error patterns, plus trash and job retention. `run_startup_seeds` is
called from `create_app`; the desktop bootstrap (`app/local.py`) does
not duplicate it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ai.tasks import TASK_DEFS


def _persist_template_scan(data_dir: Path | None, report: dict[str, Any]) -> None:
    """Write the skill-template scan/restore map for the operator (plan 88a).

    The report is intentionally additive: it names every quarantined row and
    the previously active version an operator can restore if a scan is a
    false positive. No secrets or template bodies are written.
    """
    if data_dir is None:
        return
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "skill-template-scan.json"
    payload = {
        "scanned": report.get("scanned", 0),
        "deactivated": report.get("deactivated", []),
        "kept_active": report.get("kept_active", []),
        "restore": report.get("restore", {}),
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def run_startup_seeds(
    session_factory: Any, *, jobs_done_ttl_days: int, data_dir: Path | None = None
) -> None:
    """Seed starter data (idempotent) and run boot-time retention."""
    from .ai.providers import seed_default_task_assignments
    from .domain.models import TaskAssignment
    from .jobs.pruning import prune_done_jobs
    from .services.platform.skills import (
        SkillService,
        seed_course_types,
        seed_error_patterns,
        seed_skills,
    )
    from .services.platform.trash import purge_expired

    with session_factory() as session:
        for task_def in TASK_DEFS:
            if session.get(TaskAssignment, task_def.task) is None:
                session.add(
                    TaskAssignment(task=task_def.task, model_id=None, fallback_model_id=None)
                )
        seed_default_task_assignments(session)
        seed_course_types(session)
        seed_error_patterns(session)
        seed_skills(session)
        scan_report = SkillService(session).scan_active_templates()
        session.commit()
        purge_expired(session)
    _persist_template_scan(data_dir, scan_report)

    prune_done_jobs(session_factory, jobs_done_ttl_days)
