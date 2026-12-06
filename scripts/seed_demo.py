"""Idempotent demo seeder for PostgreSQL 16 (ACL Hybrid RAG + ERP Ledger)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.api.app import AppRuntime


async def _main() -> None:
    runtime = await AppRuntime.create_auto()
    try:
        summary = await runtime.reset_demo_state()
        print(
            json.dumps(
                {
                    "storage_backend": runtime.storage_backend,
                    "execution_mode": runtime.execution_mode,
                    "seeded": summary,
                },
                indent=2,
            )
        )
    finally:
        await runtime.close()


if __name__ == "__main__":
    asyncio.run(_main())
