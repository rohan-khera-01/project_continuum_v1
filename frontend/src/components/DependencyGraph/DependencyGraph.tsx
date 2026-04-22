/**
 * DependencyGraph
 *
 * Interactive dependency graph powered by React Flow + dagre.
 *
 * Features
 * ────────
 * • Layered swimlane layout: UI → Backend → Data → Config → Tests → Other
 * • Translucent swimlane panels with layer labels rendered behind nodes
 * • UI ↔ Backend boundary divider line when both layers are present
 * • Layer visibility toggles and Show Resources toggle
 * • Custom FileNode with extension colouring, hub ring, and entry-point dot
 * • Node selection dims all unrelated nodes to 15 % opacity and highlights
 *   connected edges with animation
 * • Real-time search / filter with per-character node dimming
 * • Zoom controls (zoom in / out / fit view) via GraphControls panel
 * • MiniMap with language-colour coded nodes
 * • File-detail side panel that slides in when a node is clicked
 * • Large-graph warning banner when node count > 200
 * • Graceful empty state when no dependency data exists
 */

import { useCallback, useMemo, useState, useEffect, useRef } from 'react';
import {
    ReactFlow,
    Background,
    BackgroundVariant,
    MiniMap,
    useNodesState,
    useReactFlow,
    useViewport,
    ReactFlowProvider,
} from '@xyflow/react';
import type { Node, NodeMouseHandler } from '@xyflow/react';
import '@xyflow/react/dist/style.css';

import type { DependencyList, SnapshotFile } from '../../types';
import { transformGraphData, getExtColor, LAYER_COLOR, LAYER_LABEL } from './utils/transformGraphData';
import type { FileNodeData } from './utils/transformGraphData';
import type { LayerKind } from './utils/transformGraphData';
import { layoutGraph, computeBandMetrics } from './utils/layoutGraph';
import type { BandMetrics } from './utils/layoutGraph';
import FileNode from './nodes/FileNode';
import DirectoryGroupNode from './nodes/DirectoryGroupNode';
import GraphSearch from './controls/GraphSearch';
import GraphLegend from './controls/GraphLegend';
import GraphControls from './controls/GraphControls';
import styles from './DependencyGraph.module.css';

// ── Node type registry ────────────────────────────────────────────────────────
const NODE_TYPES = { 
    fileNode: FileNode,
    directoryGroup: DirectoryGroupNode,
};

// ── Props ─────────────────────────────────────────────────────────────────────

interface DependencyGraphProps {
    /** Typed dependency list from `Snapshot.dependency_list`. */
    dependencyList: DependencyList;
    /** Per-file records from the snapshot — used for skeleton + summary lookup. */
    files?: SnapshotFile[];
}

// ── Swimlane panels ───────────────────────────────────────────────────────────
// Bug fix: panels are rendered outside the RF node layer, so they don't move
// when the user pans. We fix this by reading the viewport transform via
// useViewport() and applying the same CSS transform to the panel container.
// This makes them pixel-perfect with the RF graph coordinate system.

interface SwimlaneProps {
    bands: BandMetrics[];
    hiddenLayers: Set<LayerKind>;
    /** X extent of all nodes in graph space — panel width derives from this. */
    graphWidth: number;
    graphMinX: number;
}

function SwimlanePanels({ bands, hiddenLayers, graphWidth, graphMinX }: SwimlaneProps) {
    // Mirror the exact RF viewport transform so panels pan/zoom with nodes.
    const { x: vpX, y: vpY, zoom } = useViewport();

    if (bands.length === 0) return null;

    const panelLeft = graphMinX - 80;
    const panelW = Math.max(graphWidth + 160, 1200);

    const uiIdx = bands.findIndex((b) => b.layer === 'ui');
    const backendIdx = bands.findIndex((b) => b.layer === 'backend');
    const showDivider = uiIdx >= 0 && backendIdx >= 0;

    const dividerY = showDivider
        ? bands[uiIdx].y + bands[uiIdx].height
          + (bands[backendIdx].y - (bands[uiIdx].y + bands[uiIdx].height)) / 2
        : 0;

    return (
        // Outer wrapper: matches exactly how RF positions its .react-flow__nodes layer.
        <div
            style={{
                position: 'absolute',
                top: 0,
                left: 0,
                transformOrigin: '0 0',
                transform: `translate(${vpX}px, ${vpY}px) scale(${zoom})`,
                pointerEvents: 'none',
                zIndex: 0,
                // Allow labels to overflow the panel box without being clipped (Bug A fix)
                overflow: 'visible',
            }}
        >
            {bands.map((band) => {
                const color = LAYER_COLOR[band.layer];
                const label = LAYER_LABEL[band.layer];
                const opacity = hiddenLayers.has(band.layer) ? 0.3 : 1;

                return (
                    <div
                        key={band.layer}
                        style={{
                            position: 'absolute',
                            left: panelLeft,
                            top: band.y,
                            width: panelW,
                            height: band.height,
                            background: `${color}09`,
                            border: `1px solid ${color}25`,
                            borderRadius: 12,
                            pointerEvents: 'none',
                            opacity,
                            transition: 'opacity 200ms ease',
                            // overflow visible so the label is never clipped (Bug A)
                            overflow: 'visible',
                        }}
                    >
                        <span
                            style={{
                                position: 'absolute',
                                top: 10,
                                left: 16,
                                fontSize: 11,
                                fontWeight: 600,
                                letterSpacing: '0.06em',
                                color,
                                opacity: 0.75,
                                textTransform: 'uppercase',
                                whiteSpace: 'nowrap',
                                zIndex: 2,
                            }}
                        >
                            {label}
                        </span>
                    </div>
                );
            })}

            {/* UI ↔ Backend boundary divider */}
            {showDivider && (
                <div
                    style={{
                        position: 'absolute',
                        left: panelLeft,
                        top: dividerY,
                        width: panelW,
                        height: 2,
                        background: 'linear-gradient(90deg, transparent, rgba(148,163,184,0.18) 20%, rgba(148,163,184,0.18) 80%, transparent)',
                        pointerEvents: 'none',
                        overflow: 'visible',
                    }}
                >
                    <span
                        style={{
                            position: 'absolute',
                            top: -10,
                            left: '50%',
                            transform: 'translateX(-50%)',
                            fontSize: 10,
                            fontWeight: 600,
                            letterSpacing: '0.08em',
                            color: 'rgba(148,163,184,0.5)',
                            background: 'rgba(8,12,28,0.9)',
                            padding: '1px 10px',
                            borderRadius: 20,
                            textTransform: 'uppercase',
                            whiteSpace: 'nowrap',
                        }}
                    >
                        UI / Frontend ↔ Backend / API
                    </span>
                </div>
            )}
        </div>
    );
}

// ── Inner graph ───────────────────────────────────────────────────────────────

function GraphInner({ dependencyList, files }: DependencyGraphProps) {
    const reactFlow = useReactFlow();

    // ── File map for skeleton/summary lookup ──────────────────────────
    const fileMap = useMemo(() => {
        const map = new Map<string, SnapshotFile>();
        files?.forEach((f) => map.set(f.file_path, f));
        return map;
    }, [files]);

    // ── Layer visibility state ────────────────────────────────────────────
    const [hiddenLayers, setHiddenLayers] = useState<Set<LayerKind>>(new Set());
    const [showResources, setShowResources] = useState(false);

    const toggleLayer = useCallback((layer: LayerKind) => {
        setHiddenLayers((prev) => {
            const next = new Set(prev);
            if (next.has(layer)) next.delete(layer);
            else next.add(layer);
            return next;
        });
    }, []);

    // ── Build and layout the initial node/edge set ────────────────────────
    const { initialNodes, initialEdges } = useMemo(() => {
        const { nodes: rawNodes, edges } = transformGraphData(dependencyList, fileMap);

        // Filter out resource nodes if toggle is off
        const nodes = showResources
            ? rawNodes
            : rawNodes.filter((n) => !n.data.isResource);

        return {
            initialNodes: layoutGraph(nodes, edges),
            initialEdges: edges,
        };
    }, [dependencyList, showResources]);

    // ── Swimlane band metrics ─────────────────────────────────────────────
    const bands = useMemo<BandMetrics[]>(
        () => computeBandMetrics(initialNodes),
        [initialNodes],
    );

    // `nodes` state holds base positions (updated when user drags nodes).
    const [nodes, setNodes, onNodesChange] = useNodesState<Node<FileNodeData>>(initialNodes);

    useEffect(() => {
        setNodes(initialNodes);
    }, [initialNodes, setNodes]);

    // ── Selection state ───────────────────────────────────────────────────
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [detailData, setDetailData] = useState<FileNodeData | null>(null);

    const connectedIds = useMemo((): Set<string> | null => {
        if (!selectedId) return null;
        const ids = new Set<string>([selectedId]);
        initialEdges.forEach((e) => {
            if (e.source === selectedId) ids.add(e.target);
            if (e.target === selectedId) ids.add(e.source);
        });
        return ids;
    }, [selectedId, initialEdges]);

    // ── Search state ──────────────────────────────────────────────────────
    const [searchTerm, setSearchTerm] = useState('');
    const searchLower = searchTerm.trim().toLowerCase();

    // ── Derived display nodes (visibility + opacity) ──────────────────────
    const displayNodes = useMemo<Node<FileNodeData>[]>(
        () =>
            nodes.map((n) => {
                let opacity = 1;

                if (searchLower) {
                    opacity = n.data.path.toLowerCase().includes(searchLower) ? 1 : 0.1;
                } else if (connectedIds) {
                    opacity = connectedIds.has(n.id) ? 1 : 0.15;
                }

                const isHidden = hiddenLayers.has(n.data.layer as LayerKind);

                return {
                    ...n,
                    hidden: isHidden,
                    selected: n.id === selectedId,
                    style: { ...n.style, opacity, transition: 'opacity 180ms ease' },
                };
            }),
        [nodes, searchLower, connectedIds, selectedId, hiddenLayers],
    );

    // Filter hidden node ids for edge handling
    const hiddenNodeIds = useMemo(() => {
        const set = new Set<string>();
        displayNodes.forEach((n) => {
            if (n.hidden) set.add(n.id);
        });
        return set;
    }, [displayNodes]);

    // ── Derived display edges ─────────────────────────────────────────────
    const displayEdges = useMemo(
        () =>
            initialEdges.map((e) => {
                const isHidden = hiddenNodeIds.has(e.source) || hiddenNodeIds.has(e.target);

                if (searchLower || !selectedId) {
                    return {
                        ...e,
                        hidden: isHidden,
                        animated: false,
                        zIndex: 10,
                        style: { stroke: 'rgba(148,163,184,0.22)', strokeWidth: 1.5, zIndex: 10 },
                    };
                }

                const active = e.source === selectedId || e.target === selectedId;
                return {
                    ...e,
                    hidden: isHidden,
                    animated: active,
                    zIndex: active ? 11 : 10,
                    style: {
                        stroke: active ? 'rgba(99,102,241,0.85)' : 'rgba(148,163,184,0.06)',
                        strokeWidth: active ? 2.5 : 1,
                        zIndex: active ? 11 : 10,
                    },
                };
            }),
        [initialEdges, selectedId, searchLower, hiddenNodeIds],
    );

    // ── Node interaction ──────────────────────────────────────────────────
    const handleNodeClick: NodeMouseHandler<Node<FileNodeData>> = useCallback(
        (_evt, node) => {
            if (selectedId === node.id) {
                setSelectedId(null);
                setDetailData(null);
            } else {
                setSelectedId(node.id);
                setDetailData(node.data);
            }
        },
        [selectedId],
    );

    const handlePaneClick = useCallback(() => {
        setSelectedId(null);
        setDetailData(null);
    }, []);

    // ── Fit view on mount or filter change ───────────────────────────────
    const fitted = useRef(false);
    useEffect(() => {
        if (!fitted.current && nodes.length > 0) {
            fitted.current = true;
            const timer = setTimeout(
                () => reactFlow.fitView({ padding: 0.12, duration: 450 }),
                160,
            );
            return () => clearTimeout(timer);
        }
    }, [nodes.length, reactFlow]);

    useEffect(() => {
        if (fitted.current) {
            const timer = setTimeout(() => {
                reactFlow.fitView({ padding: 0.12, duration: 800, includeHiddenNodes: false });
            }, 50);
            return () => clearTimeout(timer);
        }
    }, [hiddenLayers, showResources, reactFlow]);

    // ── Graph X extent for swimlane panel sizing ──────────────────────────
    // Compute from node positions so panels span exactly the nodes' width.
    const { graphWidth, graphMinX } = useMemo(() => {
        if (nodes.length === 0) return { graphWidth: 1200, graphMinX: 0 };
        let minX = Infinity, maxX = -Infinity;
        for (const n of nodes) {
            minX = Math.min(minX, n.position.x);
            maxX = Math.max(maxX, n.position.x + 180); // 180 = NODE_WIDTH
        }
        return { graphWidth: maxX - minX, graphMinX: minX };
    }, [nodes]);

    // ── MiniMap node colouring ────────────────────────────────────────────
    const miniMapNodeColor = useCallback(
        (node: Node) => getExtColor((node.data as FileNodeData).ext ?? ''),
        [],
    );

    // ── Empty state ───────────────────────────────────────────────────────
    if (nodes.length === 0) {
        return (
            <div className={styles.emptyGraph}>
                <span className={styles.emptyIcon} aria-hidden="true">⬡</span>
                <p>No dependency data for this snapshot.</p>
                <p className={styles.emptyHint}>
                    Trigger a new snapshot to generate the import graph.
                </p>
            </div>
        );
    }

    const isLargeGraph = nodes.length > 200;

    // ── Render ────────────────────────────────────────────────────────────
    return (
        <div className={styles.wrapper}>
            {/* ── Toolbar: search + legend ── */}
            <div className={styles.toolbar}>
                <div className={styles.toolbarLeft}>
                    <GraphSearch value={searchTerm} onChange={setSearchTerm} />
                    <span className={styles.nodeCount}>
                        {displayNodes.length} nodes · {initialEdges.length} edges
                    </span>
                </div>
                <GraphLegend />
            </div>

            {/* ── Large graph warning banner ── */}
            {isLargeGraph && (
                <div className={styles.largeBanner}>
                    ⚠ Large graph ({nodes.length} nodes) — some interactions may be slower.
                </div>
            )}

            {/* ── React Flow canvas ── */}
            <div className={styles.canvas}>
                <ReactFlow
                    nodes={displayNodes}
                    edges={displayEdges}
                    nodeTypes={NODE_TYPES}
                    onNodesChange={onNodesChange}
                    onNodeClick={handleNodeClick}
                    onPaneClick={handlePaneClick}
                    nodesConnectable={false}
                    fitView
                    fitViewOptions={{ padding: 0.12, minZoom: 0.08, maxZoom: 1 }}
                    minZoom={0.05}
                    maxZoom={2.5}
                    style={{ background: 'transparent', width: '100%', height: '100%' }}
                    proOptions={{ hideAttribution: true }}
                >
                    {/* Swimlane panels — rendered inside RF so useViewport() works,
                        but apply their own viewport transform to stay aligned with nodes. */}
                    <SwimlanePanels
                        bands={bands}
                        hiddenLayers={hiddenLayers}
                        graphWidth={graphWidth}
                        graphMinX={graphMinX}
                    />

                    {/* Dot-grid background */}
                    <Background
                        variant={BackgroundVariant.Dots}
                        gap={22}
                        size={1}
                        color="rgba(255,255,255,0.04)"
                    />

                    {/* MiniMap — bottom-right */}
                    <MiniMap
                        nodeColor={miniMapNodeColor}
                        maskColor="rgba(8,12,24,0.72)"
                        style={{
                            background: 'rgba(12,16,32,0.9)',
                            border: '1px solid rgba(255,255,255,0.07)',
                            borderRadius: 8,
                        }}
                    />

                    {/* Zoom + layer controls — bottom-left */}
                    <GraphControls
                        hiddenLayers={hiddenLayers}
                        onToggleLayer={toggleLayer}
                        showResources={showResources}
                        onToggleResources={() => setShowResources((v) => !v)}
                    />
                </ReactFlow>
            </div>

            {/* ── File detail side panel ── */}
            {detailData && (
                <FileDetailPanel
                    data={detailData}
                    onClose={() => {
                        setSelectedId(null);
                        setDetailData(null);
                    }}
                />
            )}
        </div>
    );
}

// ── File detail panel ─────────────────────────────────────────────────────────

interface FileDetailPanelProps {
    data: FileNodeData;
    onClose: () => void;
}

function FileDetailPanel({ data, onClose }: FileDetailPanelProps) {
    const color = getExtColor(data.ext);
    const layerColor = LAYER_COLOR[data.layer as LayerKind] ?? '#64748b';

    // Merge classes and functions into one list sorted by line number
    const skeleton = data.skeleton;
    const allItems = useMemo(() => {
        if (!skeleton) return [];
        const fns = (skeleton.functions ?? []).map((f) => ({ kind: 'fn' as const, ...f }));
        const cls = (skeleton.classes ?? []).map((c) => ({ kind: 'cls' as const, ...c }));
        return [...fns, ...cls].sort((a, b) => a.line - b.line);
    }, [skeleton]);

    // Truncate summary to first 2 sentences
    const shortSummary = useMemo(() => {
        if (!data.summary) return null;
        const sentences = data.summary.match(/[^.!?]+[.!?]+/g) ?? [];
        return sentences.slice(0, 2).join(' ').trim() || data.summary.slice(0, 180);
    }, [data.summary]);

    return (
        <div className={styles.detailPanel}>
            {/* Header */}
            <div className={styles.detailHeader}>
                <span
                    className={styles.detailExt}
                    style={{ color, background: `${color}18` }}
                >
                    {data.ext || '?'}
                </span>
                <span className={styles.detailTitle} title={data.path}>
                    {data.label}
                </span>
                <button
                    className={styles.detailClose}
                    onClick={onClose}
                    aria-label="Close detail panel"
                    type="button"
                >
                    ×
                </button>
            </div>

            {/* Full path */}
            <code className={styles.detailPath}>{data.path}</code>

            {/* Layer badge + badges row */}
            <div className={styles.badgeRow}>
                <div
                    className={styles.layerBadge}
                    style={{ color: layerColor, background: `${layerColor}18`, border: `1px solid ${layerColor}30` }}
                >
                    {LAYER_LABEL[data.layer as LayerKind] ?? 'Other'}
                </div>
                {data.isEntryPoint && <div className={styles.entryBadge}>⚡ Entry Point</div>}
                {data.isHub && !data.isEntryPoint && <div className={styles.hubBadge}>★ Hub</div>}
                {data.importanceScore !== null && (
                    <div className={styles.scoreBadge}>score {data.importanceScore}</div>
                )}
            </div>

            {/* Stats row */}
            <div className={styles.detailStats}>
                <StatCell label="Connections" value={data.connectionCount} />
                <StatCell label="Imports" value={data.imports.length} />
                <StatCell label="Imported by" value={data.importedBy.length} />
            </div>

            {/* File AI summary (2 sentences) */}
            {shortSummary && (
                <div className={styles.detailSection}>
                    <p className={styles.detailSectionTitle}>Summary</p>
                    <p className={styles.fileSummaryText}>{shortSummary}</p>
                </div>
            )}

            {/* Functions + Classes — sorted by line number */}
            {allItems.length > 0 && (
                <div className={styles.detailSection}>
                    <p className={styles.detailSectionTitle}>
                        {skeleton?.method_used === 'python_ast' ? 'Python AST' :
                         skeleton?.method_used === 'tree_sitter' ? 'Tree-sitter' : 'Regex'}
                        {' '}&mdash; {allItems.length} symbol{allItems.length !== 1 ? 's' : ''}
                    </p>
                    <ul className={styles.fnList}>
                        {allItems.map((item, idx) =>
                            item.kind === 'fn' ? (
                                <li key={idx} className={styles.fnRow}>
                                    <span className={styles.fnMeta}>
                                        {item.is_async && <span className={styles.asyncBadge}>async</span>}
                                        <span className={styles.fnKindDot} style={{ background: '#6366f1' }} />
                                    </span>
                                    <span className={styles.fnName}>{item.name}</span>
                                    {item.args.length > 0 && (
                                        <span className={styles.fnArgs}>({item.args.join(', ')})</span>
                                    )}
                                    <span className={styles.lineChip}>:{item.line}</span>
                                </li>
                            ) : (
                                <li key={idx} className={`${styles.fnRow} ${styles.fnRowClass}`}>
                                    <span className={styles.fnMeta}>
                                        <span className={styles.fnKindDot} style={{ background: '#f59e0b' }} />
                                    </span>
                                    <span className={styles.fnName}>{item.name}</span>
                                    {item.bases.length > 0 && (
                                        <span className={styles.fnArgs}>extends {item.bases.join(', ')}</span>
                                    )}
                                    <span className={styles.lineChip}>:{item.line}</span>
                                    {item.methods.length > 0 && (
                                        <span className={styles.methodCount}>{item.methods.length} methods</span>
                                    )}
                                </li>
                            )
                        )}
                    </ul>
                </div>
            )}

            {/* Imports list */}
            {data.imports.length > 0 && (
                <PathList title="Imports" paths={data.imports} />
            )}

            {/* Imported-by list */}
            {data.importedBy.length > 0 && (
                <PathList title="Imported by" paths={data.importedBy} />
            )}
        </div>
    );
}

// ── Stat cell ─────────────────────────────────────────────────────────────────

function StatCell({ label, value }: { label: string; value: number }) {
    return (
        <div className={styles.statItem}>
            <span className={styles.statLabel}>{label}</span>
            <span className={styles.statValue}>{value}</span>
        </div>
    );
}

// ── Path list ─────────────────────────────────────────────────────────────────

function PathList({ title, paths }: { title: string; paths: string[] }) {
    return (
        <div className={styles.detailSection}>
            <p className={styles.detailSectionTitle}>{title}</p>
            <ul className={styles.filePathList}>
                {paths.map((p) => (
                    <li key={p} title={p}>{p}</li>
                ))}
            </ul>
        </div>
    );
}

// ── Public export ─────────────────────────────────────────────────────────────

export default function DependencyGraph({ dependencyList, files }: DependencyGraphProps) {
    return (
        <ReactFlowProvider>
            <GraphInner dependencyList={dependencyList} files={files} />
        </ReactFlowProvider>
    );
}
