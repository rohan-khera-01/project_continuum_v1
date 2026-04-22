/**
 * ProjectDetail Page
 *
 * Displays full project info, latest snapshot content,
 * snapshot history with collapsible cards, and a live
 * in-progress card when generating. Also supports
 * deleting the project (DB-only, no files removed).
 */

import { useState, useEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { useParams, useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
    ArrowLeft,
    Play,
    Camera,
    Loader2,
    FolderOpen,
    Trash2,
    AlertTriangle,
    Layers,
    Network,
    Activity,
    MessageSquare,
    Settings,
} from 'lucide-react';
import { projectsApi, snapshotsApi, resumeApi } from '../../services/api';
import type { Project, Snapshot } from '../../types';
import SnapshotHistoryPanel from '../../components/SnapshotHistoryPanel/SnapshotHistoryPanel';
import LogPanel from '../../components/LogPanel/LogPanel';
import DependencyGraph from '../../components/DependencyGraph/DependencyGraph';
import ChatTab from '../../components/ChatTab/ChatTab';
import ProjectSettings from '../ProjectSettings/ProjectSettings';
import styles from './ProjectDetail.module.css';

// ── Component ─────────────────────────────────────────────────────────────

export default function ProjectDetail() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();

    // Data state
    const [project, setProject] = useState<Project | null>(null);
    const [latestSnapshot, setLatestSnapshot] = useState<Snapshot | null>(null);
    const [snapshots, setSnapshots] = useState<Snapshot[]>([]);

    // UI state
    const [loading, setLoading] = useState(true);
    const [fetchError, setFetchError] = useState<string | null>(null);
    const [isGenerating, setIsGenerating] = useState(false);
    const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
    const [deleting, setDeleting] = useState(false);

    // Active tab
    type ActiveTab = 'overview' | 'graph' | 'logs' | 'chat' | 'settings';
    const [activeTab, setActiveTab] = useState<ActiveTab>('overview');

    // The latest *completed* snapshot — used by the graph tab so that an
    // in-progress pipeline doesn't replace the last known good graph.
    const graphSnapshot = snapshots.find(s => s.status === 'completed') ?? null;

    // ── Data fetching ────────────────────────────────────────────────────

    const fetchData = useCallback(async () => {
        if (!id) return;
        try {
            const [proj, snap, history] = await Promise.all([
                projectsApi.get(id),
                snapshotsApi.latest(id),
                snapshotsApi.list(id),
            ]);
            setProject(proj);
            setLatestSnapshot(snap);
            setSnapshots(history.snapshots.filter(s => s.status !== 'pending'));
            setFetchError(null);
        } catch (err: unknown) {
            console.error('Failed to fetch project:', err);
            const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
                ?? (err as Error)?.message
                ?? 'Unknown error';
            setFetchError(msg);
        } finally {
            setLoading(false);
        }
    }, [id]);

    useEffect(() => { fetchData(); }, [fetchData]);

    // ── Check if a pipeline is already running on mount ───────────────
    useEffect(() => {
        if (!id) return;
        const controller = new AbortController();
        let cancelled = false;

        snapshotsApi.pipelineStatus(id)
            .then((status) => {
                if (!cancelled && status.is_running) {
                    setIsGenerating(true);
                }
            })
            .catch((err) => {
                if (!cancelled && err?.name !== 'CanceledError') {
                    console.error('Pipeline status check failed:', err);
                }
            });

        return () => {
            cancelled = true;
            controller.abort();
        };
    }, [id]);

    // ── Actions ──────────────────────────────────────────────────────────

    const handleResume = async () => {
        if (!id) return;
        try { await resumeApi.resume(id); }
        catch (err) { console.error('Resume failed:', err); }
    };

    const handleSnapshot = async () => {
        if (!id || isGenerating) return;
        try {
            await snapshotsApi.trigger(id);
            setIsGenerating(true);
        } catch (err) { console.error('Snapshot failed:', err); }
    };

    const handleSnapshotComplete = () => {
        setIsGenerating(false);
        fetchData(); // Refresh to show the new snapshot
    };

    /**
     * Delete the project from the DB.
     * ⚠️ NO files are removed from disk — only the DB record and
     * associated snapshots are deleted. The directory remains intact
     * so the project can be re-registered as a fresh entry.
     */
    const handleDelete = async () => {
        if (!id) return;
        setDeleting(true);
        try {
            await projectsApi.delete(id);
            navigate('/'); // Return to dashboard after deletion
        } catch (err) {
            console.error('Delete failed:', err);
            setDeleting(false);
        }
    };

    // ── Render guards ────────────────────────────────────────────────────

    if (loading) {
        return (
            <div className={`container ${styles.loading}`}>
                <Loader2 size={24} className={styles.spinner} />
                <span>Loading project…</span>
            </div>
        );
    }

    if (fetchError) {
        return (
            <div className={`container ${styles.notFound}`}>
                <h2>Failed to load project</h2>
                <p style={{ color: 'var(--text-secondary)', marginBottom: '1rem' }}>{fetchError}</p>
                <button className="btn btn-secondary" onClick={() => navigate('/')}>
                    <ArrowLeft size={14} /> Back to Dashboard
                </button>
            </div>
        );
    }

    if (!project) {
        return (
            <div className={`container ${styles.notFound}`}>
                <h2>Project not found</h2>
                <button className="btn btn-secondary" onClick={() => navigate('/')}>
                    <ArrowLeft size={14} /> Back to Dashboard
                </button>
            </div>
        );
    }

    // ── Render ───────────────────────────────────────────────────────────

    return (
        <div className={`container ${styles.page}`}>

            {/* ── Back navigation ── */}
            <button className={styles.backBtn} onClick={() => navigate('/')}>
                <ArrowLeft size={14} /> Dashboard
            </button>

            {/* ── Project header card ── */}
            <motion.div
                className={styles.projectHeader}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
            >
                <div className={styles.headerInfo}>
                    <div className={styles.titleRow}>
                        <FolderOpen size={20} className={styles.folderIcon} />
                        <h1>{project.name}</h1>
                        <span className={`badge badge-${project.status}`}>{project.status}</span>
                    </div>
                    {project.description && (
                        <p className={styles.description}>{project.description}</p>
                    )}
                    <code className={styles.path}>{project.root_path}</code>
                </div>

                <div className={styles.headerActions}>
                    <motion.button
                        className="btn btn-primary"
                        onClick={handleResume}
                        whileHover={{ scale: 1.03 }}
                        whileTap={{ scale: 0.97 }}
                    >
                        <Play size={14} /> Resume
                    </motion.button>

                    <motion.button
                        className={`btn btn-secondary ${isGenerating ? styles.btnGenerating : ''}`}
                        onClick={handleSnapshot}
                        disabled={isGenerating}
                        whileHover={isGenerating ? {} : { scale: 1.03 }}
                        whileTap={isGenerating ? {} : { scale: 0.97 }}
                    >
                        {isGenerating
                            ? <><Loader2 size={13} className={styles.spinner} /> Generating…</>
                            : <><Camera size={14} /> Snapshot</>
                        }
                    </motion.button>

                    {/* Delete button — opens confirmation modal */}
                    <motion.button
                        className="btn btn-danger"
                        onClick={() => setShowDeleteConfirm(true)}
                        whileHover={{ scale: 1.03 }}
                        whileTap={{ scale: 0.97 }}
                        title="Remove from Project Continuum (files stay on disk)"
                    >
                        <Trash2 size={14} />
                    </motion.button>
                </div>
            </motion.div>

            {/* ── Delete confirmation dialog — rendered via portal so it escapes
                   any CSS transform / scroll container ── */}
            {createPortal(
                <AnimatePresence>
                    {showDeleteConfirm && (
                        <>
                            <motion.div
                                className={styles.deleteBackdrop}
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                                exit={{ opacity: 0 }}
                                onClick={() => !deleting && setShowDeleteConfirm(false)}
                            />
                            <motion.div
                                className={styles.deleteDialog}
                                initial={{ opacity: 0, scale: 0.93, y: 12 }}
                                animate={{ opacity: 1, scale: 1, y: 0 }}
                                exit={{ opacity: 0, scale: 0.93, y: 12 }}
                                transition={{ type: 'spring', stiffness: 400, damping: 30 }}
                            >
                                <div className={styles.deleteIcon}>
                                    <AlertTriangle size={28} />
                                </div>
                                <h3>Remove Project?</h3>
                                <p>
                                    This removes <strong>{project.name}</strong> and all its snapshots
                                    from Project Continuum.
                                </p>
                                <p className={styles.deleteNote}>
                                    ✓ Your files on disk are <strong>not</strong> touched —
                                    you can re-register this project as a fresh entry anytime.
                                </p>
                                <div className={styles.deleteActions}>
                                    <button
                                        className="btn btn-secondary"
                                        onClick={() => setShowDeleteConfirm(false)}
                                        disabled={deleting}
                                    >
                                        Cancel
                                    </button>
                                    <button
                                        className="btn btn-danger"
                                        onClick={handleDelete}
                                        disabled={deleting}
                                    >
                                        {deleting
                                            ? <><Loader2 size={13} className={styles.spinner} /> Removing…</>
                                            : <><Trash2 size={13} /> Remove Project</>
                                        }
                                    </button>
                                </div>
                            </motion.div>
                        </>
                    )}
                </AnimatePresence>,
                document.body,
            )}

            {/* ── Tab navigation ── */}
            <div className={styles.tabNav}>
                <button
                    className={`${styles.tabBtn} ${activeTab === 'overview' ? styles.tabBtnActive : ''}`}
                    onClick={() => setActiveTab('overview')}
                >
                    <Layers size={14} /> Overview
                </button>
                <button
                    className={`${styles.tabBtn} ${activeTab === 'graph' ? styles.tabBtnActive : ''}`}
                    onClick={() => setActiveTab('graph')}
                >
                    <Network size={14} /> Dependency Graph
                </button>
                <button
                    className={`${styles.tabBtn} ${activeTab === 'logs' ? styles.tabBtnActive : ''}`}
                    onClick={() => setActiveTab('logs')}
                >
                    <Activity size={14} /> Activity Logs
                </button>
                <button
                    className={`${styles.tabBtn} ${activeTab === 'chat' ? styles.tabBtnActive : ''}`}
                    onClick={() => setActiveTab('chat')}
                >
                    <MessageSquare size={14} /> Chat
                </button>
                <button
                    className={`${styles.tabBtn} ${activeTab === 'settings' ? styles.tabBtnActive : ''}`}
                    onClick={() => setActiveTab('settings')}
                >
                    <Settings size={14} /> Settings
                </button>
            </div>

            {/* ── Tab content ── */}
            <div className={styles.tabContent}>

                {/* Overview — snapshot summary + snapshot history */}
                {activeTab === 'overview' && (
                    <motion.div
                        className={styles.content}
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        transition={{ duration: 0.18 }}
                    >
                        {latestSnapshot && (
                            <motion.div
                                className={`glass-card ${styles.snapshotPanel}`}
                                initial={{ opacity: 0, y: 10 }}
                                animate={{ opacity: 1, y: 0 }}
                                transition={{ delay: 0.05 }}
                            >
                                <LatestSnapshotContent snapshot={latestSnapshot} />
                            </motion.div>
                        )}

                        <motion.div
                            className={`glass-card ${styles.historyPanel}`}
                            initial={{ opacity: 0, y: 10 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ delay: 0.1 }}
                        >
                            <SnapshotHistoryPanel
                                projectId={id!}
                                snapshots={snapshots}
                                isGenerating={isGenerating}
                                onComplete={handleSnapshotComplete}
                                onRetry={handleSnapshot}
                            />
                        </motion.div>

                        {/* Empty state when no snapshot exists yet */}
                        {!latestSnapshot && !isGenerating && (
                            <motion.div
                                className={styles.emptyState}
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                                transition={{ delay: 0.15 }}
                            >
                                <Camera size={36} strokeWidth={1} className={styles.emptyIcon} />
                                <p>No snapshots yet — click <strong>Snapshot</strong> to analyse this project.</p>
                            </motion.div>
                        )}
                    </motion.div>
                )}

                {/* Dependency Graph tab */}
                {activeTab === 'graph' && (
                    <motion.div
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        transition={{ duration: 0.18 }}
                    >
                        {graphSnapshot?.dependency_list &&
                         Object.keys(graphSnapshot.dependency_list.nodes ?? {}).length > 0 ? (
                            <DependencyGraph
                                dependencyList={graphSnapshot.dependency_list}
                                files={graphSnapshot.files}
                            />
                        ) : (
                            <div className={styles.emptyState}>
                                <Network size={36} strokeWidth={1} className={styles.emptyIcon} />
                                <p>
                                    {snapshots.length > 0
                                        ? 'No dependency data available — re-run Snapshot to generate the graph.'
                                        : 'Generate a snapshot first to see the dependency graph.'}
                                </p>
                            </div>
                        )}
                    </motion.div>
                )}

                {/* Activity Logs tab */}
                {activeTab === 'logs' && (
                    <motion.div
                        className={`glass-card ${styles.historyPanel}`}
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ duration: 0.18 }}
                    >
                        <LogPanel projectId={id!} />
                    </motion.div>
                )}

                {/* Chat tab */}
                {activeTab === 'chat' && (
                    <motion.div
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ duration: 0.18 }}
                    >
                        <ChatTab
                            projectId={id!}
                            latestSnapshot={snapshots.find(s => s.status === 'completed') ?? null}
                        />
                    </motion.div>
                )}

                {/* Settings tab */}
                {activeTab === 'settings' && (
                    <motion.div
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ duration: 0.18 }}
                    >
                        <ProjectSettings
                            projectId={id!}
                            initialRules={project.ignore_rules ?? []}
                            initialParserConfig={project.parser_config}
                            onRefresh={() => fetchData()}
                        />
                    </motion.div>
                )}

            </div>
        </div>
    );
}


// ── Latest Snapshot Content sub-component ─────────────────────────────────

import { FileText, ChevronDown, ChevronUp, Search } from 'lucide-react';

const DEFAULT_FILE_COUNT = 5;

/** Returns the lang-badge CSS class for a file extension. */
function langClass(filePath: string): string {
    const ext = filePath.split('.').pop()?.toLowerCase() ?? '';
    const known = ['py', 'ts', 'tsx', 'js', 'jsx', 'sql', 'css', 'md', 'json', 'yaml', 'toml', 'rs', 'go'];
    return `lang-badge lang-${known.includes(ext) ? ext : 'other'}`;
}

function langLabel(filePath: string): string {
    return filePath.split('.').pop()?.toLowerCase() ?? '?';
}

interface LatestSnapshotContentProps {
    snapshot: Snapshot;
}

function LatestSnapshotContent({ snapshot }: LatestSnapshotContentProps) {
    const [filesExpanded, setFilesExpanded] = useState(false);
    const [fileSearch, setFileSearch] = useState('');

    const allFiles = snapshot.files;
    const filteredFiles = fileSearch.trim()
        ? allFiles.filter(f =>
            f.file_path.toLowerCase().includes(fileSearch.trim().toLowerCase()))
        : allFiles;
    const visibleFiles = filesExpanded ? filteredFiles : filteredFiles.slice(0, DEFAULT_FILE_COUNT);

    return (
        <div className={styles.snapshotContent}>
            <h2 className={styles.sectionTitle}>Latest Snapshot</h2>

            {snapshot.architecture_summary && (
                <div className={styles.snapshotSection}>
                    <span className={styles.sectionLabel}>🏗 Architecture</span>
                    <p>{snapshot.architecture_summary}</p>
                </div>
            )}

            {snapshot.next_logical_step && (
                <div className={styles.snapshotSection}>
                    <span className={styles.sectionLabel}>⚡ Next Step</span>
                    <blockquote className={styles.nextStep}>
                        {snapshot.next_logical_step}
                    </blockquote>
                </div>
            )}

            {snapshot.commit_summary && (
                <div className={styles.snapshotSection}>
                    <span className={styles.sectionLabel}>📝 Git Activity</span>
                    <p>{snapshot.commit_summary}</p>
                </div>
            )}

            {allFiles.length > 0 && (
                <div className={styles.snapshotSection}>
                    <div className={styles.fileListHeader}>
                        <span className={styles.sectionLabel}>
                            📁 File Summaries ({allFiles.length})
                        </span>
                        {allFiles.length > DEFAULT_FILE_COUNT && (
                            <button
                                className={styles.expandFilesBtn}
                                onClick={() => { setFilesExpanded(v => !v); setFileSearch(''); }}
                            >
                                {filesExpanded
                                    ? <><ChevronUp size={12} /> Show less</>
                                    : <><ChevronDown size={12} /> Show all {allFiles.length} files</>}
                            </button>
                        )}
                    </div>

                    {/* Search — only visible when expanded */}
                    {filesExpanded && (
                        <div className={styles.fileSearchRow}>
                            <Search size={12} className={styles.fileSearchIcon} />
                            <input
                                className={styles.fileSearchInput}
                                placeholder="Filter by filename…"
                                value={fileSearch}
                                onChange={e => setFileSearch(e.target.value)}
                                autoFocus
                            />
                        </div>
                    )}

                    {/* File list — scrollable when expanded */}
                    <div className={filesExpanded ? styles.fileListScrollable : styles.fileList}>
                        {visibleFiles.map(f => (
                            <div key={f.id} className={styles.fileItem}>
                                <FileText size={12} />
                                <div className={styles.fileDetails}>
                                    <div className={styles.fileNameRow}>
                                        <code className={styles.fileName} title={f.file_path}>
                                            {f.file_path}
                                        </code>
                                        <span className={styles.fileScoreBadge} style={{ fontSize: '0.75rem', color: 'var(--text-tertiary)', background: 'var(--bg-tertiary)', padding: '2px 6px', borderRadius: '4px', marginLeft: '8px' }}>
                                            [Score: {f.importance_score ?? 0} | Budget: {f.token_budget ?? 'N/A'}]
                                        </span>
                                        <span className={langClass(f.file_path)}>
                                            {langLabel(f.file_path)}
                                        </span>
                                    </div>
                                    {f.summary && (
                                        <span className={styles.fileSummary}>{f.summary}</span>
                                    )}
                                </div>
                            </div>
                        ))}
                        {filteredFiles.length === 0 && (
                            <p className={styles.noResults}>No files match "{fileSearch}"</p>
                        )}
                    </div>
                </div>
            )}
        </div>
    );
}
