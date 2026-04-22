/**
 * LogPanel Component
 *
 * Compact, auto-refreshing log widget embedded in the Project Detail page.
 * Shows the last 20 project events with level badges and expandable metadata.
 * Links to the full Logs page for deeper inspection.
 */

import { useState, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Terminal, RefreshCw, ChevronRight, ChevronDown, ExternalLink } from 'lucide-react';
import { Link } from 'react-router-dom';
import { logsApi } from '../../services/logsApi';
import type { ProjectLogEntry } from '../../services/logsApi';
import styles from './LogPanel.module.css';

// ── Config ────────────────────────────────────────────

const LEVEL_COLORS: Record<string, string> = {
    DEBUG: '#6b7280',
    INFO: '#38bdf8',
    WARNING: '#fbbf24',
    ERROR: '#f87171',
    CRITICAL: '#e879f9',
};

// ── Props ─────────────────────────────────────────────

interface LogPanelProps {
    projectId: string;
}

// ── Sub-component: single log row ─────────────────────

function PanelRow({ log }: { log: ProjectLogEntry }) {
    const [expanded, setExpanded] = useState(false);
    const color = LEVEL_COLORS[log.level] || '#6b7280';
    const hasMetadata = log.log_metadata && Object.keys(log.log_metadata).length > 0;

    const date = new Date(log.created_at);
    const timeLabel = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    return (
        <div className={styles.row} style={{ borderLeftColor: color }}>
            <div
                className={styles.rowMain}
                onClick={() => hasMetadata && setExpanded(p => !p)}
                style={{ cursor: hasMetadata ? 'pointer' : 'default' }}
            >
                {hasMetadata ? (
                    expanded ? <ChevronDown size={10} className={styles.chevron} />
                        : <ChevronRight size={10} className={styles.chevron} />
                ) : <span className={styles.chevronPlaceholder} />}

                <span
                    className={styles.levelTag}
                    style={{ color, borderColor: `${color}33`, background: `${color}14` }}
                >
                    {log.level}
                </span>
                <span className={styles.sourceTag}>{log.source}</span>
                <span className={styles.message}>{log.message}</span>
                <span className={styles.time}>{timeLabel}</span>
            </div>
            <AnimatePresence>
                {expanded && hasMetadata && (
                    <motion.div
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: 'auto', opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={{ duration: 0.18 }}
                        className={styles.metaWrapper}
                    >
                        <pre className={styles.metaJson}>
                            {JSON.stringify(log.log_metadata, null, 2)}
                        </pre>
                    </motion.div>
                )}
            </AnimatePresence>
        </div>
    );
}

// ── Main Component ────────────────────────────────────

export default function LogPanel({ projectId }: LogPanelProps) {
    const [logs, setLogs] = useState<ProjectLogEntry[]>([]);
    const [loading, setLoading] = useState(true);
    const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

    const fetchLogs = async () => {
        try {
            const res = await logsApi.getProjectLogs(projectId, { limit: 20 });
            setLogs(res.logs);
            setLastUpdated(new Date());
        } catch (err) {
            console.error('LogPanel fetch failed:', err);
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        fetchLogs();
        const interval = setInterval(fetchLogs, 10_000); // auto-refresh every 10s
        return () => clearInterval(interval);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [projectId]);

    return (
        <div className={styles.panel}>
            {/* ── Header ── */}
            <div className={styles.header}>
                <div className={styles.headerLeft}>
                    <Terminal size={14} className={styles.headerIcon} />
                    <span className={styles.headerTitle}>Activity Log</span>
                    {lastUpdated && (
                        <span className={styles.headerSub}>
                            Updated {lastUpdated.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                        </span>
                    )}
                </div>
                <div className={styles.headerRight}>
                    <button className={styles.actionBtn} onClick={fetchLogs} title="Refresh">
                        <RefreshCw size={12} className={loading ? styles.spinning : ''} />
                    </button>
                    <Link
                        to={`/logs?project=${projectId}`}
                        className={styles.viewAllLink}
                        title="Open in Log Explorer"
                    >
                        <ExternalLink size={12} />
                        View all
                    </Link>
                </div>
            </div>

            {/* ── Body ── */}
            <div className={styles.body}>
                {loading && logs.length === 0 && (
                    <div className={styles.emptyState}>
                        <RefreshCw size={16} className={styles.spinning} />
                        <span>Loading…</span>
                    </div>
                )}

                {!loading && logs.length === 0 && (
                    <div className={styles.emptyState}>
                        <Terminal size={22} strokeWidth={1.2} style={{ opacity: 0.3 }} />
                        <span>No activity yet — trigger a snapshot to see logs.</span>
                    </div>
                )}

                {logs.map(log => (
                    <PanelRow key={log.id} log={log} />
                ))}
            </div>
        </div>
    );
}
