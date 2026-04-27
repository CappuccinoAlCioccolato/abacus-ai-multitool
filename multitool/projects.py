"""
ChatllmProject folder name resolution.

listDeploymentConversations returns chatllmProjectId on each conversation stub
directly — no per-project API calls needed.

We optionally map those IDs to human-readable folder names via CHATLLM_PROJECTS.
If no mapping is set, the raw chatllmProjectId is used as the folder name,
so the tool works out of the box for any account with any number of folders.
"""

import json
import logging
import os

logger = logging.getLogger(__name__)

NO_PROJECT_FOLDER = "_no_project"


def load_name_map() -> dict[str, str]:
    """Return optional chatllmProjectId -> folder name mapping from env var.

    Set CHATLLM_PROJECTS to a JSON string like:
        {"abc123": "My Folder", "def456": "Another Folder"}
    If not set, raw project IDs are used as folder names.
    """
    raw = os.environ.get("CHATLLM_PROJECTS")
    if raw:
        try:
            mapping = json.loads(raw)
            logger.info("Loaded %d project name mappings from CHATLLM_PROJECTS", len(mapping))
            return mapping
        except json.JSONDecodeError as exc:
            logger.warning(
                "CHATLLM_PROJECTS is not valid JSON: %s — using raw IDs as folder names", exc
            )
    return {}


def resolve_folder(chatllm_project_id: str | None, name_map: dict[str, str]) -> str:
    """Return the folder name for a given chatllmProjectId.

    Priority:
        1. name_map lookup (human-readable name from CHATLLM_PROJECTS)
        2. raw chatllmProjectId (if no mapping provided)
        3. NO_PROJECT_FOLDER (if chatllmProjectId is absent from the stub)
    """
    if not chatllm_project_id:
        return NO_PROJECT_FOLDER
    return name_map.get(chatllm_project_id, chatllm_project_id)
