/**
 * layoutGraph
 *
 * Applies a layer-aware banded layout to React Flow nodes.
 *
 * Strategy:
 *   1. Group nodes by their `layer` value (ui / backend / data / config / test / other).
 *   2. Run a separate dagre pass per layer to sort nodes within each group.
 *   3. Stack the resulting groups top-to-bottom with a configurable band gap.
 *   4. Falls back to a grid arrangement within a band when dagre yields NaN.
 *
 * The layer ordering follows LAYER_ORDER (ui → backend → data → config → test → other).
 */

import dagre from 'dagre';
import type { Node, Edge } from '@xyflow/react';
import type { FileNodeData } from './transformGraphData';
import { LAYER_ORDER } from './transformGraphData';
import type { LayerKind } from './transformGraphData';

// ── Node dimensions ───────────────────────────────────────────────────────────

/** Fixed node width used for dagre sizing and position correction. */
const NODE_WIDTH = 180;
/** Fixed node height used for dagre sizing and position correction. */
const NODE_HEIGHT = 60;

/** Vertical gap between swimlane bands (px). */
const BAND_GAP = 120;
/** Horizontal padding within each band. */
const BAND_PAD_X = 60;
/** Vertical padding within each band. */
const BAND_PAD_Y = 40;

/** Node horizontal spacing within a grid row. */
const GRID_H_GAP = 50;
/** Node vertical spacing between grid rows. */
const GRID_V_GAP = 60;

/**
 * Wide-grid layout for large bands.
 *
 * Arranges nodes in a rectangle with a ~4:1 width-to-height aspect ratio,
 * avoiding the extreme vertical stacking that dagre creates for star-topology
 * layers (e.g. 80 shadcn/ui components all connecting to one utils.ts node).
 *
 * Nodes are sorted so hub / entry-point files come first.
 */
function layoutBandGrid(
    bandNodes: Node<FileNodeData>[],
): Node<FileNodeData>[] {
    // Sort: hubs first, then entry points, then by connection count desc
    const sorted = [...bandNodes].sort((a, b) => {
        if (a.data.isHub && !b.data.isHub) return -1;
        if (!a.data.isHub && b.data.isHub) return 1;
        if (a.data.isEntryPoint && !b.data.isEntryPoint) return -1;
        if (!a.data.isEntryPoint && b.data.isEntryPoint) return 1;
        return (b.data.connectionCount ?? 0) - (a.data.connectionCount ?? 0);
    });

    // Aim for a 4:1 width-to-height ratio so the swimlane stays horizontal
    const cols = Math.max(3, Math.ceil(Math.sqrt(sorted.length * 4)));

    return sorted.map((node, idx) => ({
        ...node,
        position: {
            x: BAND_PAD_X + (idx % cols) * (NODE_WIDTH + GRID_H_GAP),
            y: BAND_PAD_Y + Math.floor(idx / cols) * (NODE_HEIGHT + GRID_V_GAP),
        },
    }));
}

function layoutDirectoryGroup(
    parent: Node<FileNodeData>,
    children: Node<FileNodeData>[]
) {
    // Sort children
    const sorted = [...children].sort((a, b) => {
        if (a.data.isHub && !b.data.isHub) return -1;
        if (!a.data.isHub && b.data.isHub) return 1;
        return (b.data.connectionCount ?? 0) - (a.data.connectionCount ?? 0);
    });

    const cols = Math.max(2, Math.ceil(Math.sqrt(sorted.length * 2)));
    let maxX = 0;
    let maxY = 0;

    const PAD_X = 20;
    const PAD_Y = 40; // Larger top pad for label

    sorted.forEach((child, idx) => {
        const x = PAD_X + (idx % cols) * (NODE_WIDTH + 20);
        const y = PAD_Y + Math.floor(idx / cols) * (NODE_HEIGHT + 20);
        child.position = { x, y };
        maxX = Math.max(maxX, x + NODE_WIDTH);
        maxY = Math.max(maxY, y + NODE_HEIGHT);
    });

    parent.style = { 
        ...parent.style, 
        width: maxX + PAD_X, 
        height: Math.max(maxY + 20, 80)
    };
}

/** Run dagre on a subset of root nodes + edges and return nodes with positions. */
function layoutBand(
    bandNodes: Node<FileNodeData>[],
    allEdges: Edge[],
): Node<FileNodeData>[] {
    if (bandNodes.length === 0) return bandNodes;

    // Detect hierarchy
    const childrenByParent = new Map<string, Node<FileNodeData>[]>();
    const roots: Node<FileNodeData>[] = [];
    const nodeMap = new Map<string, Node<FileNodeData>>();
    
    for (const node of bandNodes) {
        nodeMap.set(node.id, node);
        if (node.parentId) {
            let arr = childrenByParent.get(node.parentId);
            if (!arr) { arr = []; childrenByParent.set(node.parentId, arr); }
            arr.push(node);
        } else {
            roots.push(node);
        }
    }

    // Size inner groups
    for (const root of roots) {
        const kids = childrenByParent.get(root.id);
        if (kids && kids.length > 0) {
            layoutDirectoryGroup(root, kids);
        }
    }

    if (roots.length > 25) {
        // Fallback grid for massive root counts in single band
        const laidRoots = layoutBandGrid(roots);
        return bandNodes; // Layout mutated positions inline
    }

    const rankdir = roots.length > 10 ? 'TB' : 'LR';

    const g = new dagre.graphlib.Graph({ compound: true });
    g.setGraph({
        rankdir,
        nodesep: rankdir === 'TB' ? 60 : 70,
        ranksep: rankdir === 'TB' ? 100 : 120,
        marginx: BAND_PAD_X,
        marginy: BAND_PAD_Y,
    });
    g.setDefaultEdgeLabel(() => ({}));

    const rootIdSet = new Set(roots.map((n) => n.id));

    roots.forEach((n) => {
        const w = (n.style?.width as number) || NODE_WIDTH;
        const h = (n.style?.height as number) || NODE_HEIGHT;
        g.setNode(n.id, { width: w, height: h });
    });

    // Determine cross-root edges
    const rootEdges = new Set<string>();
    allEdges.forEach((e) => {
        const srcNode = nodeMap.get(e.source) || bandNodes.find(n => n.id === e.source);
        const tgtNode = nodeMap.get(e.target) || bandNodes.find(n => n.id === e.target);
        
        if (srcNode && tgtNode) {
            const srcRoot = srcNode.parentId || srcNode.id;
            const tgtRoot = tgtNode.parentId || tgtNode.id;
            
            // Only add edges between different roots in the same band
            if (srcRoot !== tgtRoot && rootIdSet.has(srcRoot) && rootIdSet.has(tgtRoot)) {
                const edgeKey = `${srcRoot}->${tgtRoot}`;
                if (!rootEdges.has(edgeKey)) {
                    g.setEdge(srcRoot, tgtRoot);
                    rootEdges.add(edgeKey);
                }
            }
        }
    });

    try {
        dagre.layout(g);

        roots.forEach((node, idx) => {
            const pos = g.node(node.id);
            const w = (node.style?.width as number) || NODE_WIDTH;
            const h = (node.style?.height as number) || NODE_HEIGHT;

            if (!pos || isNaN(pos.x) || isNaN(pos.y)) {
                // Fallback inner
                const cols = Math.max(1, Math.ceil(Math.sqrt(roots.length * 4)));
                node.position = {
                    x: BAND_PAD_X + (idx % cols) * (w + GRID_H_GAP),
                    y: BAND_PAD_Y + Math.floor(idx / cols) * (h + GRID_V_GAP),
                };
            } else {
                node.position = {
                    x: pos.x - w / 2,
                    y: pos.y - h / 2,
                };
            }
        });
    } catch (e) {
        console.warn('Dagre layout failed for band', e);
        layoutBandGrid(roots);
    }

    return bandNodes;
}


function bandHeight(bandNodes: Node<FileNodeData>[]): number {
    if (bandNodes.length === 0) return 0;
    // Calculate off roots only (children are internal to roots)
    const roots = bandNodes.filter(n => !n.parentId);
    if (roots.length === 0) return 0;
    
    let maxBot = 0;
    for (const n of roots) {
        const h = (n.style?.height as number) || NODE_HEIGHT;
        maxBot = Math.max(maxBot, n.position.y + h);
    }
    return maxBot + BAND_PAD_Y;
}

// ── Main layout function ──────────────────────────────────────────────────────

/**
 * Compute x/y positions for every node using layer-banded dagre layout.
 *
 * @param nodes  Un-positioned nodes (position can be {x:0, y:0}).
 * @param edges  Directed edges that drive the rank ordering.
 * @returns      A new nodes array with `position` set to computed values.
 */
export function layoutGraph(
    nodes: Node<FileNodeData>[],
    edges: Edge[],
): Node<FileNodeData>[] {
    if (nodes.length === 0) return nodes;

    // ── Group by layer ──────────────────────────────────────────────────────
    const byLayer = new Map<LayerKind, Node<FileNodeData>[]>();
    for (const layer of LAYER_ORDER) byLayer.set(layer, []);

    for (const node of nodes) {
        const layer = (node.data.layer as LayerKind) ?? 'other';
        byLayer.get(layer)?.push(node);
    }

    // ── Layout each band and stack vertically ───────────────────────────────
    const resultNodes: Node<FileNodeData>[] = [];
    let yOffset = 0;

    for (const layer of LAYER_ORDER) {
        const bandNodes = byLayer.get(layer) ?? [];
        if (bandNodes.length === 0) continue;

        const laid = layoutBand(bandNodes, edges);

        // Offset each root node by the accumulated yOffset
        // Children inherit position from parent implicitly
        const shifted = laid.map((n) => {
            if (n.parentId) {
                return n; // don't shift children
            }
            return {
                ...n,
                position: {
                    x: n.position.x,
                    y: n.position.y + yOffset,
                },
            };
        });

        resultNodes.push(...shifted);
        yOffset += bandHeight(laid) + BAND_GAP;
    }

    return resultNodes;
}

// ── Band metrics (used by swimlane renderer) ──────────────────────────────────

export interface BandMetrics {
    layer: LayerKind;
    /** Top-left Y of the band in graph coordinates. */
    y: number;
    /** Height of the band. */
    height: number;
}

/**
 * Given the laid-out nodes, compute per-layer bounding boxes for swimlane
 * panel rendering.  Returns only layers that have at least one node.
 */
export function computeBandMetrics(nodes: Node<FileNodeData>[]): BandMetrics[] {
    const metrics = new Map<LayerKind, { minY: number; maxY: number }>();

    for (const node of nodes) {
        // Only use roots for metrics, as children are enclosed
        if (node.parentId) continue;
        
        const layer = (node.data.layer as LayerKind) ?? 'other';
        const top = node.position.y;
        const h = (node.style?.height as number) || NODE_HEIGHT;
        const bot = node.position.y + h;
        
        const cur = metrics.get(layer);
        if (!cur) {
            metrics.set(layer, { minY: top, maxY: bot });
        } else {
            cur.minY = Math.min(cur.minY, top);
            cur.maxY = Math.max(cur.maxY, bot);
        }
    }

    const PANEL_PAD = 24;
    return LAYER_ORDER.filter((l) => metrics.has(l)).map((layer) => {
        const { minY, maxY } = metrics.get(layer)!;
        return {
            layer,
            y: minY - PANEL_PAD,
            height: (maxY - minY) + PANEL_PAD * 2,
        };
    });
}
