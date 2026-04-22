"""
Directories API Router.

Backend-powered directory browser for the frontend.
Browsers cannot access native OS folder pickers that return paths,
so this API provides filesystem traversal capabilities.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

router = APIRouter(prefix="/api/directories", tags=["Directories"])


# ── Response Schemas ────────────────────────────────────


class DirectoryEntry(BaseModel):
    """A single filesystem entry (file or directory)."""

    name: str
    path: str
    is_dir: bool
    has_children: bool = False  # Only for directories


class DirectoryListResponse(BaseModel):
    """Contents of a directory."""

    current_path: str
    parent_path: str | None
    entries: list[DirectoryEntry]


# ── Routes ──────────────────────────────────────────────


@router.get(
    "",
    response_model=DirectoryListResponse,
    summary="Browse directories",
)
async def browse_directories(
    path: str = Query(
        default="",
        description="Absolute path to browse. Empty = list drives (Windows) or root.",
    ),
) -> DirectoryListResponse:
    """
    List directories at a given path for the frontend tree picker.

    Only returns directories (not files) to keep the response focused
    for project registration. Filters out hidden and system directories.

    On Windows with empty path, returns available drive letters.
    """
    # ── Handle empty path (root listing) ────────────────
    if not path:
        return _list_drives()

    target = Path(path)
    if not target.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Path does not exist: {path}",
        )
    if not target.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Path is not a directory: {path}",
        )

    # ── List directory contents ─────────────────────────
    entries: list[DirectoryEntry] = []
    hidden_prefixes = (".", "__", "node_modules", "venv", ".venv")

    try:
        for child in sorted(target.iterdir()):
            # Only show directories
            if not child.is_dir():
                continue

            # Filter out hidden/system directories
            if child.name.startswith(hidden_prefixes):
                continue

            # Check if this directory has subdirectories (for tree expansion)
            has_children = False
            try:
                has_children = any(c.is_dir() for c in child.iterdir())
            except PermissionError:
                pass

            entries.append(
                DirectoryEntry(
                    name=child.name,
                    path=str(child.resolve()),
                    is_dir=True,
                    has_children=has_children,
                )
            )
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission denied: {path}",
        )

    # Determine parent path
    parent = str(target.parent.resolve()) if target.parent != target else None

    return DirectoryListResponse(
        current_path=str(target.resolve()),
        parent_path=parent,
        entries=entries,
    )


# ── Windows Drive Listing ──────────────────────────────


def _list_drives() -> DirectoryListResponse:
    """List available drive letters on Windows."""
    import string

    entries = []
    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:\\")
        if drive.exists():
            entries.append(
                DirectoryEntry(
                    name=f"{letter}:\\",
                    path=f"{letter}:\\",
                    is_dir=True,
                    has_children=True,
                )
            )

    return DirectoryListResponse(
        current_path="",
        parent_path=None,
        entries=entries,
    )
