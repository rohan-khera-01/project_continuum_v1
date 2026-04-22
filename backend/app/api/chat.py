"""
Chat API Router.

Provides context-aware chat streaming for a project using the latest
completed snapshot as system context. The LLM call streams token-by-token
back to the frontend via a StreamingResponse so the UI can display words
as they arrive.

Chat history is persisted per-project and cleared when the project is deleted.
"""

import json
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.snapshot import ProjectSnapshot
from app.models.chat_message import ChatMessage
from app.services.llm_router import llm_router

router = APIRouter(prefix="/api/projects/{project_id}", tags=["Chat"])

_MAX_FILES_IN_CONTEXT = 30   # top N files by importance_score
_MAX_RELEVANT_FILES = 12
_MAX_SNIPPET_FILES = 8
_MAX_SUMMARY_CHARS = 1000    # allow larger summaries for better context
_MAX_ARCH_CHARS = 1500
_MAX_SNIPPET_CHARS = 6000
_SNIPPET_RADIUS_LINES = 80


# ── Schemas ─────────────────────────────────────────────────────────────────


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []   # [{"role": "user"|"assistant", "content": str}]


class ChatMessageOut(BaseModel):
    id: str
    role: str
    content: str
    created_at: str

    model_config = {"from_attributes": True}


class ChatHistoryResponse(BaseModel):
    messages: list[ChatMessageOut]


# ── Routes ───────────────────────────────────────────────────────────────────


@router.get(
    "/chat/history",
    response_model=ChatHistoryResponse,
    summary="Load persisted chat history for a project",
)
async def get_chat_history(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ChatHistoryResponse:
    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.project_id == project_id)
        .order_by(ChatMessage.created_at.asc())
    )
    rows = result.scalars().all()
    return ChatHistoryResponse(
        messages=[
            ChatMessageOut(
                id=str(r.id),
                role=r.role,
                content=r.content,
                created_at=r.created_at.isoformat(),
            )
            for r in rows
        ]
    )


@router.delete(
    "/chat/history",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Clear chat history for a project",
)
async def clear_chat_history(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    await db.execute(
        delete(ChatMessage).where(ChatMessage.project_id == project_id)
    )
    await db.commit()


@router.post(
    "/chat/stream",
    summary="Stream a context-aware chat response",
    response_class=StreamingResponse,
)
async def chat_stream(
    project_id: uuid.UUID,
    body: ChatRequest,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """
    Stream an LLM response grounded in the latest completed snapshot.
    Persists both the user message and the full assistant response to DB.
    """
    # ── Fetch project ───────────────────────────────────────────────────────
    proj_result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = proj_result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    # ── Fetch latest completed snapshot + files ─────────────────────────────
    snap_result = await db.execute(
        select(ProjectSnapshot)
        .where(
            ProjectSnapshot.project_id == project_id,
            ProjectSnapshot.status == "completed",
        )
        .options(selectinload(ProjectSnapshot.files))
        .order_by(ProjectSnapshot.created_at.desc())
        .limit(1)
    )
    snapshot = snap_result.scalar_one_or_none()

    system_prompt = await _build_system_prompt(db, project, snapshot, body.message)

    # ── Persist user message ────────────────────────────────────────────────
    user_msg = ChatMessage(
        project_id=project_id,
        role="user",
        content=body.message,
    )
    db.add(user_msg)
    await db.commit()

    # ── Build message list (system + history + new user message) ───────────
    messages = [{"role": "system", "content": system_prompt}]
    for msg in body.history[-10:]:
        if msg.get("role") in ("user", "assistant") and msg.get("content"):
            messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": body.message})

    return StreamingResponse(
        _stream_and_persist(messages, project_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── Router streaming helper ──────────────────────────────────────────────────


async def _stream_and_persist(messages: list[dict], project_id: uuid.UUID):
    """
    Yield SSE events while collecting the full response to persist afterward.
    """
    from app.database import async_session_factory

    full_response = []

    try:
        async for event in llm_router.stream_with_meta(messages, max_tokens=1024, temperature=0.3):
            if event["type"] == "provider":
                yield f"data: {json.dumps({'type': 'meta', 'provider': event['provider'], 'model': event['model']})}\n\n"
            elif event["type"] == "booting":
                yield f"data: {json.dumps(event)}\n\n"
            elif event["type"] == "token":
                token = event["content"]
                full_response.append(token)
                yield f"data: {json.dumps({'type': 'token', 'token': token, 'done': False})}\n\n"

        yield f"data: {json.dumps({'type': 'token', 'token': '', 'done': True})}\n\n"

    except RuntimeError as e:
        yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"
        return
    except Exception as e:
        yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"
        return

    # ── Persist assistant response after stream completes ──────────────────
    if full_response:
        try:
            async with async_session_factory() as db:
                assistant_msg = ChatMessage(
                    project_id=project_id,
                    role="assistant",
                    content="".join(full_response),
                )
                db.add(assistant_msg)
                await db.commit()
        except Exception:
            pass  # Don't fail the stream if persistence fails


# ── System prompt builder ────────────────────────────────────────────────────


async def _build_system_prompt(
    db: AsyncSession,
    project: Project,
    snapshot: ProjectSnapshot | None,
    query: str,
) -> str:
    lines = [
        f"You are an expert assistant for the codebase at {project.root_path}.",
        f"Project name: {project.name}",
        "",
    ]

    if not snapshot:
        lines += [
            "No snapshot has been generated for this project yet.",
            "You can answer general programming questions, but you have no specific context about this codebase.",
            "Suggest the user runs a snapshot from the Project Continuum dashboard to enable context-aware answers.",
        ]
        return "\n".join(lines)

    # Architecture summary
    if snapshot.architecture_summary and snapshot.architecture_summary != "Generation in progress...":
        arch = snapshot.architecture_summary[:_MAX_ARCH_CHARS]
        lines += ["## Project Overview", arch, ""]

    relevant_files = _select_relevant_files(project.root_path, snapshot, query)
    snippets = _read_relevant_snippets(project.root_path, relevant_files, query)

    if relevant_files:
        lines.append("## Project Evidence: Query-Relevant Files")
        for item in relevant_files:
            f = item["file"]
            summary = (f.summary or "")[:_MAX_SUMMARY_CHARS]
            lines.append(f"- `{f.file_path}`")
            lines.append(f"  Match reason: {item['reason']}")
            if summary:
                lines.append(f"  Summary: {summary}")

            skeleton = getattr(f, "skeleton", None) or {}
            classes = [c.get("name") for c in skeleton.get("classes", [])[:8] if c.get("name")]
            functions = [fn.get("name") for fn in skeleton.get("functions", [])[:12] if fn.get("name")]
            if classes:
                lines.append(f"  Classes: {', '.join(classes)}")
            if functions:
                lines.append(f"  Functions: {', '.join(functions)}")

            chunks = getattr(f, "chunk_summaries", None) or []
            for chunk in chunks[:4]:
                chunk_summary = str(chunk.get("summary", ""))[:350]
                if chunk_summary:
                    lines.append(
                        f"  Chunk {chunk.get('chunk_id')} L{chunk.get('start_line')}-{chunk.get('end_line')}: {chunk_summary}"
                    )
        lines.append("")

    if snippets:
        lines.append("## Project Evidence: Source Snippets")
        for path, snippet in snippets.items():
            lines.append(f"### `{path}`")
            lines.append("```")
            lines.append(snippet)
            lines.append("```")
        lines.append("")

    # Top files by importance
    sorted_files = sorted(
        snapshot.files,
        key=lambda f: getattr(f, "importance_score", 0) or 0,
        reverse=True,
    )[:_MAX_FILES_IN_CONTEXT]

    if sorted_files:
        lines.append("## Key Files")
        for f in sorted_files:
            summary = (f.summary or "")[:_MAX_SUMMARY_CHARS]
            lines.append(f"- `{f.file_path}`: {summary}")
        lines.append("")

    # Open TODOs
    if snapshot.open_todos:
        lines.append("## Open TODOs")
        for todo in snapshot.open_todos[:15]:
            desc = todo.get("description", str(todo)) if isinstance(todo, dict) else str(todo)
            lines.append(f"- {desc}")
        lines.append("")

    # Suggested next step
    if snapshot.next_logical_step:
        lines += ["## Suggested Next Action", snapshot.next_logical_step, ""]

    lines += [
        "---",
        "CRITICAL INSTRUCTIONS:",
        "1. First use Project Evidence and cite exact file paths from it.",
        "2. If evidence is partial, say what is missing before giving general guidance.",
        "3. Only after project evidence may you use general programming knowledge for suggested fixes or modifications.",
        "4. Do not invent files, libraries, symbols, components, routes, or snippets.",
        "5. If no evidence supports the user's topic, say there is no reference in the available project context and ask for a fresh snapshot or broader search.",
        "6. For 'where/how is X integrated' questions, answer with files involved, flow, exact symbols if known, how to modify, and test points.",
        f"Snapshot taken: {snapshot.created_at.strftime('%Y-%m-%d %H:%M')}",
    ]

    return "\n".join(lines)


def _select_relevant_files(
    project_root: str,
    snapshot: ProjectSnapshot | None,
    query: str,
    limit: int = _MAX_RELEVANT_FILES,
) -> list[dict[str, Any]]:
    """Rank snapshot files by query match, independent of importance top-N."""
    if not snapshot:
        return []

    terms = _query_terms(query)
    if not terms:
        return []

    ranked: list[dict[str, Any]] = []
    root = Path(project_root).resolve()
    for f in snapshot.files:
        haystacks: list[tuple[str, str]] = [
            ("path", f.file_path or ""),
            ("summary", f.summary or ""),
        ]

        skeleton = getattr(f, "skeleton", None) or {}
        symbol_names: list[str] = []
        for cls in skeleton.get("classes", []) or []:
            symbol_names.append(str(cls.get("name", "")))
            symbol_names.extend(str(m) for m in cls.get("methods", []) or [])
        for fn in skeleton.get("functions", []) or []:
            symbol_names.append(str(fn.get("name", "")))
        for imp in skeleton.get("imports", []) or []:
            symbol_names.append(str(imp.get("module", "")))
        haystacks.append(("symbols", " ".join(symbol_names)))

        chunks = getattr(f, "chunk_summaries", None) or []
        haystacks.append(
            ("chunks", " ".join(str(c.get("summary", "")) for c in chunks if isinstance(c, dict)))
        )

        score = 0
        reasons: list[str] = []
        for label, text in haystacks:
            normalized = _normalize(text)
            matches = [term for term in terms if term in normalized]
            if not matches:
                continue
            weight = {"path": 20, "symbols": 16, "summary": 10, "chunks": 8}.get(label, 5)
            score += weight * len(set(matches))
            reasons.append(f"{label}: {', '.join(sorted(set(matches))[:6])}")

        if score:
            score += min(int(getattr(f, "importance_score", 0) or 0), 100) / 100
            ranked.append({"file": f, "score": score, "reason": "; ".join(reasons)})
            continue

        content_match = _source_contains_terms(root, f.file_path, terms)
        if content_match:
            score = 6 + min(int(getattr(f, "importance_score", 0) or 0), 100) / 100
            ranked.append({"file": f, "score": score, "reason": f"source: {content_match}"})

    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[:limit]


def _source_contains_terms(root: Path, rel_path: str, terms: set[str]) -> str | None:
    """Fallback source scan when summaries/symbols missed the feature."""
    try:
        path = (root / rel_path).resolve()
        if root not in path.parents and path != root:
            return None
        if not path.is_file() or path.stat().st_size > 250_000:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None

    normalized = _normalize(text)
    matches = sorted({term for term in terms if term in normalized})
    if not matches:
        return None
    return ", ".join(matches[:6])


def _query_terms(query: str) -> set[str]:
    """Build generic code-search terms plus common integration synonyms."""
    normalized = _normalize(query)
    stop_words = {
        "and", "are", "can", "for", "from", "how", "into", "the", "to",
        "what", "when", "where", "which", "with", "this", "that", "logic",
        "modify", "change", "code", "next", "steps", "want", "need",
        "integrated", "integration",
    }
    terms = {
        token
        for token in re.findall(r"[a-z0-9_./:+-]{3,}", normalized)
        if token not in stop_words
    }

    synonym_groups = [
        {"whatsapp", "whats_app", "wa.me", "api.whatsapp.com"},
        {"phone", "mobile", "tel", "telephone", "number", "contact"},
        {"payment", "stripe", "checkout", "invoice"},
        {"auth", "login", "session", "token", "oauth"},
        {"email", "smtp", "mail", "sendgrid"},
        {"webhook", "callback", "event"},
        {"cron", "scheduler", "job", "worker"},
    ]
    for group in synonym_groups:
        if terms.intersection({_normalize(term) for term in group}):
            terms.update(_normalize(term) for term in group)
    return {term for term in terms if term}


def _normalize(value: str) -> str:
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", value)
    value = value.lower()
    value = value.replace("-", "_")
    return value


def _read_relevant_snippets(
    project_root: str,
    relevant_files: list[dict[str, Any]],
    query: str,
) -> dict[str, str]:
    """Read bounded snippets for files already present in the snapshot."""
    root = Path(project_root).resolve()
    terms = _query_terms(query)
    snippets: dict[str, str] = {}

    for item in relevant_files[:_MAX_SNIPPET_FILES]:
        rel_path = item["file"].file_path
        try:
            path = (root / rel_path).resolve()
            if root not in path.parents and path != root:
                continue
            if not path.is_file():
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        snippets[rel_path] = _extract_snippet(content, terms)

    return snippets


def _extract_snippet(content: str, terms: set[str]) -> str:
    lines = content.splitlines()
    if not lines:
        return ""

    normalized_lines = [_normalize(line) for line in lines]
    hit_indexes = [
        idx for idx, line in enumerate(normalized_lines)
        if any(term in line for term in terms)
    ]

    if hit_indexes:
        center = hit_indexes[0]
        start = max(0, center - _SNIPPET_RADIUS_LINES)
        end = min(len(lines), center + _SNIPPET_RADIUS_LINES + 1)
    else:
        start = 0
        end = min(len(lines), 160)

    snippet = "\n".join(f"{idx + 1}: {lines[idx]}" for idx in range(start, end))
    if len(snippet) > _MAX_SNIPPET_CHARS:
        snippet = snippet[:_MAX_SNIPPET_CHARS] + "\n...[truncated]"
    return snippet
