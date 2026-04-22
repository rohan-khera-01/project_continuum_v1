/**
 * transformGraphData
 *
 * Converts the backend `DependencyList` structure into React Flow
 * `Node[]` and `Edge[]` arrays ready for layout and rendering.
 *
 * All nodes receive position {x:0, y:0} — call layoutGraph() afterwards
 * to apply dagre positions.
 */

import { MarkerType } from '@xyflow/react';
import type { Node, Edge } from '@xyflow/react';
import type { DependencyList, FileSkeleton, SnapshotFile } from '../../../types';

// ── Layer types ───────────────────────────────────────────────────────────────

/**
 * Architectural layer a file belongs to.
 * Priority order as per the heuristic rules (test > config > data > ui > backend > other).
 */
export type LayerKind = 'test' | 'config' | 'data' | 'ui' | 'backend' | 'other';

/** Display label for each layer. */
export const LAYER_LABEL: Record<LayerKind, string> = {
    test:    'Tests',
    config:  'Config',
    data:    'Data',
    ui:      'UI / Frontend',
    backend: 'Backend / API',
    other:   'Other',
};

/** Accent colour used for swimlane panels and legend. */
export const LAYER_COLOR: Record<LayerKind, string> = {
    test:    '#a3e635', // lime
    config:  '#facc15', // amber
    data:    '#fb923c', // orange
    ui:      '#a78bfa', // violet
    backend: '#38bdf8', // sky
    other:   '#64748b', // slate
};

/** Canonical layer order for top-to-bottom swimlane stacking. */
export const LAYER_ORDER: LayerKind[] = ['ui', 'backend', 'data', 'config', 'test', 'other'];

// ── Layer heuristic ───────────────────────────────────────────────────────────

/** Segment a file path by forward-slash for path-segment matching. */
function pathSegments(filePath: string): string[] {
    return filePath.toLowerCase().split('/');
}

/**
 * Classify a file into an architectural layer using path + extension heuristics.
 *
 * Priority order (first match wins):
 *  1. test    — path contains tests/test/__tests__/spec/e2e/fixtures/mocks
 *  2. config  — known config filenames or .yaml/.toml/.ini/.cfg/.env extensions
 *  3. data    — path contains data/context_data/migrations/db/seeds; or .sql/.csv/.sqlite
 *  4. ui      — .tsx/.jsx/.vue/.svelte/.html/.css/.scss, or path contains frontend/client/web/ui/components/pages/views
 *  5. backend — .py/.go/.rb/.java/.rs/.php, or path contains backend/server/api/routes/controllers/services/models
 *  6. other   — fallback
 */
export function detectLayer(filePath: string): LayerKind {
    const lower   = filePath.toLowerCase();
    const segs    = pathSegments(filePath);
    const name    = lower.split('/').pop() ?? lower;
    const dotIdx  = name.lastIndexOf('.');
    const ext     = dotIdx >= 0 ? name.slice(dotIdx) : '';
    const hasSegs = (...words: string[]) => words.some((w) => segs.includes(w) || segs.some((s) => s.includes(w)));

    // 1. test
    if (hasSegs('tests', 'test', '__tests__', 'spec', 'e2e', 'fixtures', 'mocks')) return 'test';

    // 2. config
    const CONFIG_NAMES = new Set(['package.json', 'tsconfig.json', 'pyproject.toml', 'dockerfile',
        'docker-compose.yml', 'docker-compose.yaml', '.env', '.env.example', 'alembic.ini',
        'requirements.txt', 'setup.py', 'setup.cfg', 'makefile', 'vite.config.ts',
        'vite.config.js', 'eslint.config.js', '.eslintrc.js', '.eslintrc.json']);
    if (CONFIG_NAMES.has(name)) return 'config';
    if (['.yaml', '.yml', '.toml', '.ini', '.cfg', '.env'].includes(ext)) return 'config';

    // 3. data
    if (hasSegs('data', 'context_data', 'migrations', 'db', 'seeds', 'seed', 'fixtures'))
        return 'data';
    if (['.sql', '.csv', '.sqlite', '.db'].includes(ext)) return 'data';

    // 4. ui
    if (['.tsx', '.jsx', '.vue', '.svelte', '.html', '.css', '.scss', '.sass', '.less'].includes(ext))
        return 'ui';
    if (hasSegs('frontend', 'client', 'web', 'ui', 'components', 'pages', 'views', 'styles',
                'assets', 'public', 'static'))
        return 'ui';

    // 5. backend
    if (['.py', '.go', '.rb', '.java', '.rs', '.php', '.cs'].includes(ext)) return 'backend';
    if (hasSegs('backend', 'server', 'api', 'routes', 'controllers', 'services', 'models',
                'agents', 'tasks', 'workers', 'middleware', 'schemas', 'crud', 'db'))
        return 'backend';

    // 6. other
    return 'other';
}

// ── Constants ────────────────────────────────────────────────────────────────

/** Nodes with more connections than this threshold are treated as hubs. */
const HUB_THRESHOLD = 4;

// ── Colour palette ───────────────────────────────────────────────────────────

/** Maps a file extension to its accent colour in the graph. */
export const EXT_COLOR_MAP: Record<string, string> = {
    '.py':   '#38bdf8',
    '.ts':   '#06b6d4',
    '.tsx':  '#a78bfa',
    '.js':   '#fbbf24',
    '.jsx':  '#fb923c',
    '.css':  '#f472b6',
    '.md':   '#94a3b8',
};

/** Fallback colour for extensions not in the map. */
export const DEFAULT_NODE_COLOR = '#64748b';

/** Return the accent colour for a given file extension (e.g. ".py"). */
export function getExtColor(ext: string): string {
    return EXT_COLOR_MAP[ext.toLowerCase()] ?? DEFAULT_NODE_COLOR;
}

// ── Node data payload ────────────────────────────────────────────────────────

/**
 * Custom data attached to each React Flow `fileNode`.
 * The `extends Record<string, unknown>` satisfies the React Flow constraint
 * that node data must be indexable.
 */
export interface FileNodeData extends Record<string, unknown> {
    /** Basename of the file, e.g. "main.py". */
    label: string;
    /** Full relative path, e.g. "app/main.py". */
    path: string;
    /** File extension including dot, e.g. ".py". */
    ext: string;
    /** Architectural layer this file belongs to. */
    layer: LayerKind;
    /** Whether this node is a synthesised resource (config/data file added via toggle). */
    isResource: boolean;
    /** Total number of import connections (imports + imported_by). */
    connectionCount: number;
    /** True when connectionCount > HUB_THRESHOLD. */
    isHub: boolean;
    /** True when this file is a declared entry point. */
    isEntryPoint: boolean;
    /** Files imported by this file. */
    imports: string[];
    /** Files that import this file. */
    importedBy: string[];
    /** Set to true during search to indicate a text match. */
    searchMatch: boolean;
    /** AST/structural skeleton — classes, functions, exports. Null if not extracted. */
    skeleton: FileSkeleton | null;
    /** AI-generated per-file summary from the snapshot. Null if not available. */
    summary: string | null;
    /** Importance score 0-100. */
    importanceScore: number | null;
}

// ── Path helpers (no Node.js dependency) ─────────────────────────────────────

function basename(filePath: string): string {
    return filePath.split('/').pop() ?? filePath;
}

function extname(filePath: string): string {
    const name = basename(filePath);
    const idx = name.lastIndexOf('.');
    return idx >= 0 ? name.slice(idx) : '';
}

function getParentDir(filePath: string): string | null {
    const parts = filePath.split('/');
    if (parts.length <= 1) return null;
    parts.pop(); // remove file name
    return parts.join('/');
}

// ── Main transform ───────────────────────────────────────────────────────────

/**
 * Transform a raw `DependencyList` into React Flow nodes and edges.
 *
 * - Node positions are all set to `{x:0, y:0}`.  Call `layoutGraph()` to
 *   compute real positions with dagre.
 * - Edges are typed as `smoothstep` with an arrow marker.
 * - Pass `fileMap` (keyed by file_path) to enrich nodes with skeleton / summary.
 */
export function transformGraphData(
    raw: DependencyList,
    fileMap?: Map<string, SnapshotFile>,
): {
    nodes: Node<FileNodeData>[];
    edges: Edge[];
} {
    const entrySet = new Set<string>(raw.entry_points ?? []);
    
    // First pass: group nodes by parent dir to create dir nodes
    const dirNodesMap = new Map<string, Node<FileNodeData>>();
    const allFileNodes: Node<FileNodeData>[] = [];

    Object.entries(raw.nodes ?? {}).forEach(([filePath, info]) => {
        const ext = extname(filePath);
        const fileRecord = fileMap?.get(filePath);
        const layer = detectLayer(filePath);
        const parentDir = getParentDir(filePath);

        const data: FileNodeData = {
            label:           basename(filePath),
            path:            filePath,
            ext,
            layer,
            isResource:      false,
            connectionCount: info.connection_count ?? 0,
            isHub:           (info.connection_count ?? 0) > HUB_THRESHOLD,
            isEntryPoint:    entrySet.has(filePath),
            imports:         info.imports ?? [],
            importedBy:      info.imported_by ?? [],
            searchMatch:     false,
            skeleton:        fileRecord?.skeleton ?? null,
            summary:         fileRecord?.summary ?? null,
            importanceScore: fileRecord?.importanceScore ?? null,
        };

        const fileNode: Node<FileNodeData> = {
            id:       filePath,
            type:     'fileNode',
            position: { x: 0, y: 0 },
            data,
        };

        if (parentDir) {
            fileNode.parentId = `dir::${parentDir}`;
            fileNode.extent = 'parent';

            if (!dirNodesMap.has(parentDir)) {
                // Ensure layer falls back properly
                dirNodesMap.set(parentDir, {
                    id: `dir::${parentDir}`,
                    type: 'directoryGroup',
                    position: { x: 0, y: 0 },
                    style: { 
                        backgroundColor: 'rgba(255, 255, 255, 0.03)', 
                        border: '1px dashed rgba(148, 163, 184, 0.3)',
                        borderRadius: 8
                    },
                    data: {
                        label: parentDir,
                        path: parentDir,
                        ext: '',
                        layer,
                        isResource: false,
                        connectionCount: 0,
                        isHub: false,
                        isEntryPoint: false,
                        imports: [],
                        importedBy: [],
                        searchMatch: false,
                        skeleton: null,
                        summary: null,
                        importanceScore: null,
                    }
                });
            }
        }
        allFileNodes.push(fileNode);
    });

    const nodes: Node<FileNodeData>[] = [...dirNodesMap.values(), ...allFileNodes];

    const edges: Edge[] = (raw.edges ?? []).map((e, i) => ({
        id:        `e${i}__${e.source}__${e.target}`,
        source:    e.source,
        target:    e.target,
        type:      'smoothstep',
        animated:  false,
        zIndex:    10,
        data:      { kind: e.kind },
        style:     { stroke: 'rgba(148,163,184,0.22)', strokeWidth: 1.5, zIndex: 10 },
        markerEnd: { type: MarkerType.ArrowClosed, color: 'rgba(148,163,184,0.35)' },
    }));

    return { nodes, edges };
}
