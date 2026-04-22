"""
Projects API Router.

CRUD endpoints for managing registered code projects.
Supports listing, filtering by status, registration,
updating metadata, and manual lifecycle status changes.
"""

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.project import Project
from app.models.snapshot import ProjectSnapshot
from app.schemas.project import (
    IgnoreRulesUpdate,
    ParserConfig,
    ParserConfigItem,
    ParserConfigUpdate,
    ProjectCreate,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdate,
    StatusUpdate,
)
from app.services.log_service import log_service

# ── Default ignore rules pre-populated on project creation ──────────────────
DEFAULT_IGNORE_RULES: list[dict] = [
    {"pattern": "node_modules/**",      "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "dist/**",              "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "build/**",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": ".git/**",              "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/__pycache__/**",    "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.pyc",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.min.js",          "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.min.css",         "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "**/*.lock",            "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "coverage/**",          "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": ".next/**",             "skip_snapshot": True,  "skip_graph": True,  "source": "default"},
    {"pattern": "src/components/ui/**", "skip_snapshot": True,  "skip_graph": False, "source": "default"},
    {"pattern": "**/__generated__/**",  "skip_snapshot": True,  "skip_graph": False, "source": "default"},
]

DEFAULT_PARSER_CONFIG: dict[str, list[str]] = {
    "entry_points": [
        "main.py", "app.py", "index.ts", "index.js", "index.tsx", "index.jsx",
        "server.py", "manage.py", "__main__.py", "wsgi.py", "asgi.py",
        "server.ts", "server.js", "main.ts", "main.js"
    ],
    "core_dirs": ["app", "src", "lib", "core", "pkg", "internal", "backend", "frontend"],
    "test_dirs": ["test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "mocks", "testdata"],
    "ignore_dirs": [
        ".git", "__pycache__", "node_modules", ".venv", "venv",
        "env", ".env", ".tox", ".mypy_cache", ".pytest_cache",
        ".ruff_cache", "dist", "build", ".next", ".nuxt",
        "coverage", ".coverage", "htmlcov", ".idea", ".vscode",
        ".vs", "eggs", "*.egg-info", ".eggs"
    ]
}

router = APIRouter(prefix="/api/projects", tags=["Projects"])


# ── Helpers ─────────────────────────────────────────────


async def _get_project_or_404(
    project_id: uuid.UUID,
    db: AsyncSession,
) -> Project:
    """Fetch a project by ID or raise 404."""
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with id '{project_id}' not found",
        )
    return project


async def _get_snapshot_count(project_id: uuid.UUID, db: AsyncSession) -> int:
    """Count snapshots for a project."""
    result = await db.execute(
        select(func.count(ProjectSnapshot.id)).where(
            ProjectSnapshot.project_id == project_id
        )
    )
    return result.scalar() or 0


def _to_response(project: Project, snapshot_count: int = 0) -> ProjectResponse:
    """Convert ORM Project to API response with snapshot count and augmented parser config."""
    
    # Use DB config or fallback to defaults
    raw_config = project.parser_config or DEFAULT_PARSER_CONFIG
    
    # Augment with disk existence checks
    project_root = Path(project.root_path)
    
    def _augment_list(key: str) -> list[ParserConfigItem]:
        values = raw_config.get(key, DEFAULT_PARSER_CONFIG.get(key, []))
        defaults = DEFAULT_PARSER_CONFIG.get(key, [])
        
        items = []
        for v in values:
            exists = True
            # For directories, check if they exist under root (fast, no glob)
            if key in ("core_dirs", "test_dirs", "ignore_dirs"):
                exists = (project_root / v).is_dir()
            elif key == "entry_points":
                # Only check direct children — no expensive recursive glob
                exists = (project_root / v).is_file()

            items.append(ParserConfigItem(
                value=v,
                source="default" if v in defaults else "custom",
                exists=exists
            ))
        return items

    augmented_config = ParserConfig(
        entry_points=_augment_list("entry_points"),
        core_dirs=_augment_list("core_dirs"),
        test_dirs=_augment_list("test_dirs"),
        ignore_dirs=_augment_list("ignore_dirs"),
    )

    return ProjectResponse(
        id=project.id,
        name=project.name,
        root_path=project.root_path,
        status=project.status,
        tech_stack=project.tech_stack,
        description=project.description,
        dormancy_threshold_days=project.dormancy_threshold_days,
        last_active=project.last_active,
        created_at=project.created_at,
        updated_at=project.updated_at,
        snapshot_count=snapshot_count,
        ignore_rules=project.ignore_rules or [],
        parser_config=augmented_config,
    )


# ── Routes ──────────────────────────────────────────────


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new project",
)
async def create_project(
    payload: ProjectCreate,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """
    Register a local code repository as a tracked project.

    The root_path must be a valid, existing directory on the filesystem.
    Duplicate root_paths are rejected (unique constraint).
    """
    # Validate that the path exists on disk
    path = Path(payload.root_path)
    if not path.exists() or not path.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Directory does not exist: {payload.root_path}",
        )

    # Check for duplicate registration
    existing = await db.execute(
        select(Project).where(Project.root_path == payload.root_path)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Project already registered at: {payload.root_path}",
        )

    project = Project(
        name=payload.name,
        root_path=str(path.resolve()),  # Normalize the path
        description=payload.description,
        tech_stack=payload.tech_stack,
        dormancy_threshold_days=payload.dormancy_threshold_days,
        ignore_rules=DEFAULT_IGNORE_RULES,
        parser_config=DEFAULT_PARSER_CONFIG,
    )
    db.add(project)
    await db.flush()  # Populate id and defaults before response

    await log_service.info(
        db, project.id, "api",
        f"Project registered: {project.name}",
        {"root_path": project.root_path, "tech_stack": project.tech_stack},
    )
    logger.info(f"Project registered: {project.name} at {project.root_path}")
    return _to_response(project, snapshot_count=0)


@router.get(
    "",
    response_model=ProjectListResponse,
    summary="List all projects",
)
async def list_projects(
    status_filter: str | None = Query(
        default=None,
        alias="status",
        pattern="^(active|dormant|archived)$",
        description="Filter by project status",
    ),
    db: AsyncSession = Depends(get_db),
) -> ProjectListResponse:
    """
    List all registered projects, optionally filtered by status.

    Returns projects sorted by last_active (most recent first).
    """
    query = select(Project).order_by(Project.last_active.desc())

    if status_filter:
        query = query.where(Project.status == status_filter)

    result = await db.execute(query)
    projects = result.scalars().all()

    # Build response with snapshot counts
    responses = []
    for project in projects:
        count = await _get_snapshot_count(project.id, db)
        responses.append(_to_response(project, snapshot_count=count))

    return ProjectListResponse(projects=responses, total=len(responses))


@router.get(
    "/{project_id}",
    response_model=ProjectResponse,
    summary="Get project detail",
)
async def get_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """Fetch a single project by its ID."""
    project = await _get_project_or_404(project_id, db)
    count = await _get_snapshot_count(project_id, db)
    return _to_response(project, snapshot_count=count)


@router.put(
    "/{project_id}",
    response_model=ProjectResponse,
    summary="Update project metadata",
)
async def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """
    Update project metadata (name, description, tech_stack, dormancy threshold).

    Only provided fields are updated; omitted fields remain unchanged.
    """
    project = await _get_project_or_404(project_id, db)

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(project, field, value)

    await db.flush()
    count = await _get_snapshot_count(project_id, db)

    await log_service.info(
        db, project_id, "api",
        f"Project metadata updated: {project.name}",
        {"updated_fields": list(update_data.keys())},
    )
    logger.info(f"Project updated: {project.name} (fields: {list(update_data.keys())})")
    return _to_response(project, snapshot_count=count)


@router.patch(
    "/{project_id}/status",
    response_model=ProjectResponse,
    summary="Change project status",
)
async def update_status(
    project_id: uuid.UUID,
    payload: StatusUpdate,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """
    Manually change a project's lifecycle status.

    Valid transitions: active ↔ dormant ↔ archived.
    """
    project = await _get_project_or_404(project_id, db)
    old_status = project.status
    project.status = payload.status

    await db.flush()
    count = await _get_snapshot_count(project_id, db)

    await log_service.info(
        db, project_id, "api",
        f"Project status changed: {project.name}",
        {"from": old_status, "to": payload.status},
    )
    logger.info(f"Project status changed: {project.name} ({old_status} → {payload.status})")
    return _to_response(project, snapshot_count=count)


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a project",
)
async def delete_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """
    Remove a project and all its associated data.

    This cascades: snapshots, file summaries, and tasks are all deleted.
    """
    project = await _get_project_or_404(project_id, db)
    project_name = project.name

    # Log before delete (so the project_id FK still exists)
    await log_service.warning(
        db, project_id, "api",
        f"Project removed from tracking: {project_name}",
        {"root_path": project.root_path},
    )

    await db.delete(project)
    await db.flush()

    logger.info(f"Project deleted: {project_name}")


@router.patch(
    "/{project_id}/ignore-rules",
    response_model=ProjectResponse,
    summary="Update project ignore rules",
)
async def update_ignore_rules(
    project_id: uuid.UUID,
    payload: IgnoreRulesUpdate,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """
    Replace the ignore rules for a project.

    Accepts a full list of rules; the existing rules are overwritten.
    Run a new snapshot after updating rules to apply the changes.
    """
    project = await _get_project_or_404(project_id, db)
    project.ignore_rules = [r.model_dump() for r in payload.rules]
    
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(project, "ignore_rules")
    
    await db.commit()
    await db.refresh(project)
    
    count = await _get_snapshot_count(project_id, db)

    await log_service.info(
        db, project_id, "api",
        f"Ignore rules updated: {project.name}",
        {"rule_count": len(payload.rules)},
    )
    logger.info(f"Ignore rules updated: {project.name} ({len(payload.rules)} rules)")
    return _to_response(project, snapshot_count=count)


@router.put(
    "/{project_id}/parser-config",
    response_model=ProjectResponse,
    summary="Update project parser heuristics",
)
async def update_parser_config(
    project_id: uuid.UUID,
    payload: ParserConfigUpdate,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """
    Replace the parser heuristic configuration for a project.

    Accepts lists for entry_points, core_dirs, test_dirs, and ignore_dirs.
    These control how SmartFileParser prioritizes and categorizes files.
    """
    project = await _get_project_or_404(project_id, db)
    
    project.parser_config = payload.model_dump()
    
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(project, "parser_config")
    
    await db.commit()
    await db.refresh(project)
    
    count = await _get_snapshot_count(project_id, db)

    await log_service.info(
        db, project_id, "api",
        f"Parser configuration updated: {project.name}",
        {"config": payload.model_dump()},
    )
    logger.info(f"Parser configuration updated: {project.name}")
    return _to_response(project, snapshot_count=count)
