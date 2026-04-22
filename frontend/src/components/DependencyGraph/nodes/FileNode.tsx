/**
 * FileNode
 *
 * Custom React Flow node that represents a single source file in the
 * dependency graph.
 *
 * Visual elements
 * ───────────────
 * • Extension badge  — language-specific accent colour (e.g. ".py" → sky-blue)
 * • File name        — truncated with ellipsis, full path in `title` tooltip
 * • Connection count — compact pill showing total import connections
 * • Entry-point dot  — green glow dot (top-right) for declared entry points
 * • Hub ring         — amber border when connection count > HUB_THRESHOLD
 * • Selected ring    — accent-coloured border + shadow when the node is active
 */

import { memo } from 'react';
import { Handle, Position } from '@xyflow/react';
import type { Node, NodeProps } from '@xyflow/react';
import { getExtColor } from '../utils/transformGraphData';
import type { FileNodeData } from '../utils/transformGraphData';
import styles from './FileNode.module.css';

// ── Type alias ────────────────────────────────────────────────────────────────

/** Full React Flow node type — used when registering the `nodeTypes` map. */
export type FileNodeType = Node<FileNodeData, 'fileNode'>;

// ── Component ─────────────────────────────────────────────────────────────────

const FileNode = memo(function FileNode({
    data,
    selected,
}: NodeProps<FileNodeType>) {
    const color = getExtColor(data.ext);

    const cls = [
        styles.node,
        data.isHub     ? styles.hub      : '',
        selected       ? styles.selected : '',
    ]
        .filter(Boolean)
        .join(' ');

    return (
        <div
            className={cls}
            style={{ '--node-color': color } as React.CSSProperties}
        >
            {/* Inbound handle (imports from other files → this file) */}
            <Handle
                type="target"
                position={Position.Top}
                className={styles.handle}
                isConnectable={false}
            />

            {/* Extension badge */}
            <span
                className={styles.extBadge}
                style={{ background: `${color}22`, color }}
            >
                {data.ext || '?'}
            </span>

            {/* File name — truncated, full path in title tooltip */}
            <span className={styles.fileName} title={data.path}>
                {data.label}
            </span>

            {/* Connection count pill */}
            <span
                className={styles.connCount}
                title={`${data.connectionCount} total connections`}
            >
                {data.connectionCount}
            </span>

            {/* Entry-point indicator (green dot, top-right) */}
            {data.isEntryPoint && (
                <span
                    className={styles.entryDot}
                    title="Entry point"
                    aria-label="Entry point"
                />
            )}

            {/* Outbound handle (this file → files it imports) */}
            <Handle
                type="source"
                position={Position.Bottom}
                className={styles.handle}
                isConnectable={false}
            />
        </div>
    );
});

export default FileNode;
