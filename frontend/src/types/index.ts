/**
 * TypeScript Type Definitions
 *
 * Mirrors the backend Pydantic schemas for type-safe frontend development.
 */

// ── Project Types ──────────────────────────────────────

export type ProjectStatus = 'active' | 'dormant' | 'archived';

export interface IgnoreRule {
    pattern: string;
    skip_snapshot: boolean;
    skip_graph: boolean;
    source: 'default' | 'user';
}

export interface ParserConfigItem {
    value: string;
    source: 'default' | 'custom';
    exists: boolean;
}

export interface ParserConfig {
    entry_points: ParserConfigItem[];
    core_dirs: ParserConfigItem[];
    test_dirs: ParserConfigItem[];
    ignore_dirs: ParserConfigItem[];
}

export interface ParserConfigUpdate {
    entry_points: string[];
    core_dirs: string[];
    test_dirs: string[];
    ignore_dirs: string[];
}

export interface Project {
    id: string;
    name: string;
    root_path: string;
    status: ProjectStatus;
    tech_stack: string | null;
    description: string | null;
    dormancy_threshold_days: number;
    last_active: string;
    created_at: string;
    updated_at: string;
    snapshot_count: number;
    ignore_rules?: IgnoreRule[];
    parser_config?: ParserConfig;
}

export interface ProjectCreate {
    name: string;
    root_path: string;
    description?: string | null;
    tech_stack?: string | null;
    dormancy_threshold_days?: number;
}

export interface ProjectUpdate {
    name?: string;
    description?: string | null;
    tech_stack?: string | null;
    dormancy_threshold_days?: number;
}

export interface ProjectListResponse {
    projects: Project[];
    total: number;
}

// ── Dependency Graph Types ────────────────────────────

/**
 * Metadata for a single node in the import graph.
 * Mirrors the output of backend ImportGraphBuilder.
 */
export interface GraphNodeInfo {
    imports: string[];
    imported_by: string[];
    connection_count: number;
}

/** A directed edge in the import dependency graph. */
export interface GraphEdge {
    source: string;
    target: string;
    kind: 'import' | 'dynamic' | 'side-effect';
}

/**
 * Full dependency graph payload stored in project_snapshots.dependency_list.
 * Produced by ImportGraphBuilder and saved to the DB as JSONB.
 */
export interface DependencyList {
    nodes: Record<string, GraphNodeInfo>;
    edges: GraphEdge[];
    entry_points: string[];
}

// ── Structural Skeleton Types ─────────────────────

export interface SkeletonFunction {
    name: string;
    args: string[];
    is_async: boolean;
    line: number;
    decorators: string[];
}

export interface SkeletonClass {
    name: string;
    bases: string[];
    methods: string[];
    line: number;
}

export interface FileSkeleton {
    functions: SkeletonFunction[];
    classes: SkeletonClass[];
    line_count: number;
    method_used: string;
    has_errors: boolean;
}

// ── Snapshot Types ─────────────────────────────────

export interface SnapshotFile {
    id: string;
    file_path: string;
    summary: string | null;
    last_modified: string | null;
    skeleton: FileSkeleton | null;
    importance_score: number | null;
    token_budget: number | null;
}

export interface Snapshot {
    id: string;
    project_id: string;
    status: 'pending' | 'completed' | 'failed';
    error_message: string | null;
    recovered_at: string | null;
    architecture_summary: string | null;
    file_tree: Record<string, unknown> | null;
    dependency_list: DependencyList | null;
    commit_summary: string | null;
    open_todos: Array<Record<string, unknown>> | null;
    known_issues: string | null;
    next_logical_step: string | null;
    created_at: string;
    files: SnapshotFile[];
}

export interface SnapshotListResponse {
    snapshots: Snapshot[];
    total: number;
}

export interface SnapshotTriggerResponse {
    message: string;
    project_id: string;
    status: string;
}

// ── Health Types ───────────────────────────────────────

export interface ServiceStatus {
    name: string;
    status: 'healthy' | 'degraded' | 'unhealthy' | 'starting' | 'unknown';
    message: string;
    details?: Record<string, unknown> | null;
}

export interface HealthResponse {
    overall: 'healthy' | 'degraded' | 'unhealthy';
    services: ServiceStatus[];
}

export interface OllamaActionResponse {
    success: boolean;
    message: string;
}

// ── Resume Types ───────────────────────────────────────

export interface ResumeResponse {
    message: string;
    project_name: string;
    resume_file: string | null;
    editor_launched: boolean;
}

// ── Directory Types ────────────────────────────────────

export interface DirectoryEntry {
    name: string;
    path: string;
    is_dir: boolean;
    has_children: boolean;
}

export interface DirectoryListResponse {
    current_path: string;
    parent_path: string | null;
    entries: DirectoryEntry[];
}
