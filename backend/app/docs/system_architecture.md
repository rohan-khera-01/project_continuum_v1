# Intelligent Project Manager System Architecture

## Overview
The Intelligent Project Manager is an AI-powered cognitive system that helps developers resume work on dormant projects by providing automated snapshots of architecture, state, and next steps.

## Backend Architecture

### Pipeline Orchestrator (`SnapshotPipeline`)
Coordinates the 6-agent AI pipeline from parsing to explanation:
1.  **Smart File Parser**: Scans and parses project files.
2.  **Context Generator**: Summarizes source files via LLM with incremental caching.
3.  **Commit Analyzer**: Analyzes git history to find focus areas.
4.  **File Tree Agent**: Maps codebase dependencies and relationships.
5.  **Context Combiner**: Merges hierarchical summaries.
6.  **Project Explainer**: Produces architecture overview, TODOs, and next steps.

### Persistence Layer (`PersistenceService`)
- Uses SQLAlchemy (Async) with PostgreSQL.
- Implements atomic transactions for the entire pipeline.
- Handles upserts for project files and snapshots.
- Tracks snapshot status (`pending`, `completed`, `failed`).

### Logging & Event-Driven Services
- **`LogService`**: Uses an internal `asyncio.Queue` for non-blocking DB writes.
- **Agent Flow Tracking**: Detailed interaction logs (`AgentFlowLog`) capture prompts, responses, tokens, and processing time.
- **GDPR Anonymization**: Automatic masking of sensitive data (emails, IPs, secrets) in logs.
- **Cleanup Policy**: Automatic archival and deletion of logs older than 30 days.

## Frontend Architecture

### Technology Stack
- React 18+ with Vite
- TypeScript
- Framer Motion for animations
- Lucide React for iconography
- CSS Modules for styling

### Key Components
- **Dashboard**: High-level project overview.
- **Project Detail**: Deep dive into snapshots and activity.
- **Log Explorer**: Structured log viewer with level filtering and search.
- **Agent Flow Tracker**: Timeline visualization of AI decisions and LLM interactions.

## API Specifications

### Projects
- `GET /api/projects`: List all projects.
- `POST /api/projects`: Register a new project.

### Snapshots
- `POST /api/snapshots/trigger/{project_id}`: Start the AI pipeline.
- `GET /api/snapshots/{snapshot_id}`: Get snapshot details.

### Logs
- `GET /api/logs/project/{project_id}`: Fetch project activity logs.
- `GET /api/logs/agent-flow/{project_id}`: Fetch detailed LLM interaction traces.
- `GET /api/logs/api`: Fetch API request history.

## Security & Compliance
- **Anonymization**: PII and secrets are masked before storage.
- **Data Retention**: 30-day rolling window for logs.
- **Atomic Operations**: Full rollback on pipeline failure to prevent data corruption.
