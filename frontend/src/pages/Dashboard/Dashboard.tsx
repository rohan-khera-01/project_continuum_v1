/**
 * Dashboard Page
 *
 * Main view showing all tracked projects as animated cards,
 * stats counters, and the system status panel.
 */

import { useState, useEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
    FolderGit2,
    Zap,
    Moon,
    Archive,
    Loader2,
    Inbox,
    AlertTriangle,
    Trash2,
} from 'lucide-react';
import ProjectCard from '../../components/ProjectCard/ProjectCard';
import SystemStatus from '../../components/SystemStatus/SystemStatus';
import { projectsApi, snapshotsApi, resumeApi, healthApi } from '../../services/api';
import type { Project, ProjectStatus } from '../../types';
import styles from './Dashboard.module.css';

interface DashboardProps {
    refreshTrigger: number;
}

export default function Dashboard({ refreshTrigger }: DashboardProps) {
    const [projects, setProjects] = useState<Project[]>([]);
    const [loading, setLoading] = useState(true);
    const [filter, setFilter] = useState<ProjectStatus | 'all'>('all');
    // Hoisted here so fetchProjects() re-renders don't reset it
    const [snapshottingIds, setSnapshottingIds] = useState<Set<string>>(new Set());
    const [deleteTargetId, setDeleteTargetId] = useState<string | null>(null);
    const [deleting, setDeleting] = useState(false);
    const [unhealthyServices, setUnhealthyServices] = useState<string[]>([]);

    const fetchProjects = useCallback(async () => {
        try {
            const filterParam = filter === 'all' ? undefined : filter;
            const data = await projectsApi.list(filterParam);
            setProjects(data.projects);
        } catch (err) {
            console.error('Failed to fetch projects:', err);
        } finally {
            setLoading(false);
        }
    }, [filter]);

    useEffect(() => {
        fetchProjects();
    }, [fetchProjects, refreshTrigger]);

    // Poll health every 30s to drive the error banner
    useEffect(() => {
        const check = async () => {
            try {
                const h = await healthApi.check();
                setUnhealthyServices(
                    h.services
                        .filter(s => s.status === 'unhealthy')
                        .map(s => s.name)
                );
            } catch {
                setUnhealthyServices(['backend']);
            }
        };
        check();
        const t = setInterval(check, 30_000);
        return () => clearInterval(t);
    }, []);

    // ── Check if any pipeline is running on mount ─────────────────────
    useEffect(() => {
        if (projects.length === 0) return;
        const controller = new AbortController();
        let cancelled = false;

        const checkPipelines = async () => {
            const running = new Set<string>();
            await Promise.allSettled(
                projects.map(async (p) => {
                    try {
                        const status = await snapshotsApi.pipelineStatus(p.id);
                        if (status.is_running) running.add(p.id);
                    } catch { /* ignore per-project failures */ }
                }),
            );
            if (!cancelled && running.size > 0) {
                setSnapshottingIds(prev => {
                    const merged = new Set(prev);
                    running.forEach(id => merged.add(id));
                    return merged;
                });
            }
        };

        checkPipelines();
        return () => { cancelled = true; controller.abort(); };
    }, [projects.length]); // re-check when project list changes

    const handleResume = async (id: string) => {
        try {
            await resumeApi.resume(id);
            fetchProjects();
        } catch (err) { console.error('Resume failed:', err); }
    };

    const handleSnapshot = async (id: string) => {
        try {
            await snapshotsApi.trigger(id);
            // Show progress panel — survives re-renders because state lives here
            setSnapshottingIds(prev => new Set(prev).add(id));
            // Refresh project list in background without destroying progress state
            setTimeout(fetchProjects, 3000);
        } catch (err) { console.error('Snapshot trigger failed:', err); }
    };

    const handleSnapshotComplete = (id: string) => {
        setSnapshottingIds(prev => { const n = new Set(prev); n.delete(id); return n; });
        fetchProjects();
    };

    const handleStatusChange = async (id: string, status: ProjectStatus) => {
        try {
            await projectsApi.updateStatus(id, status);
            fetchProjects();
        } catch (err) { console.error('Status change failed:', err); }
    };

    const handleDeleteRequest = (id: string) => {
        setDeleteTargetId(id);
    };

    const handleDeleteConfirm = async () => {
        if (!deleteTargetId) return;
        setDeleting(true);
        try {
            await projectsApi.delete(deleteTargetId);
            setDeleteTargetId(null);
            fetchProjects();
        } catch (err) {
            console.error('Delete failed:', err);
        } finally {
            setDeleting(false);
        }
    };

    // Stats
    const counts = {
        total: projects.length,
        active: projects.filter(p => p.status === 'active').length,
        dormant: projects.filter(p => p.status === 'dormant').length,
        archived: projects.filter(p => p.status === 'archived').length,
    };

    const filterOptions: { key: ProjectStatus | 'all'; label: string; count: number; icon: React.ReactNode }[] = [
        { key: 'all', label: 'All', count: counts.total, icon: <FolderGit2 size={14} /> },
        { key: 'active', label: 'Active', count: counts.active, icon: <Zap size={14} /> },
        { key: 'dormant', label: 'Dormant', count: counts.dormant, icon: <Moon size={14} /> },
        { key: 'archived', label: 'Archived', count: counts.archived, icon: <Archive size={14} /> },
    ];

    return (
        <div className={`container ${styles.dashboard}`}>
            {/* Unhealthy service banner */}
            <AnimatePresence>
                {unhealthyServices.length > 0 && (
                    <motion.div
                        className={styles.errorBanner}
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: 'auto' }}
                        exit={{ opacity: 0, height: 0 }}
                    >
                        <AlertTriangle size={14} />
                        <span>
                            Service{unhealthyServices.length > 1 ? 's' : ''}{' '}
                            <strong>{unhealthyServices.join(', ')}</strong>{' '}
                            {unhealthyServices.length > 1 ? 'are' : 'is'} unhealthy.
                            Check the System Status panel for details.
                        </span>
                    </motion.div>
                )}
            </AnimatePresence>

            {/* Stats Bar */}
            <motion.div
                className={styles.statsBar}
                initial={{ opacity: 0, y: -10 }}
                animate={{ opacity: 1, y: 0 }}
            >
                {filterOptions.map(opt => (
                    <motion.button
                        key={opt.key}
                        className={`${styles.filterBtn} ${filter === opt.key ? styles.filterActive : ''}`}
                        onClick={() => setFilter(opt.key)}
                        whileHover={{ scale: 1.03 }}
                        whileTap={{ scale: 0.97 }}
                    >
                        {opt.icon}
                        <span className={styles.filterLabel}>{opt.label}</span>
                        <span className={styles.filterCount}>{opt.count}</span>
                    </motion.button>
                ))}
            </motion.div>

            <div className={styles.content}>
                {/* Project Grid */}
                <div className={styles.mainArea}>
                    {loading ? (
                        <div className={styles.loadingState}>
                            <Loader2 size={24} className={styles.spinner} />
                            <span>Loading projects...</span>
                        </div>
                    ) : projects.length === 0 ? (
                        <motion.div
                            className={styles.emptyState}
                            initial={{ opacity: 0, scale: 0.95 }}
                            animate={{ opacity: 1, scale: 1 }}
                        >
                            <Inbox size={48} strokeWidth={1} />
                            <h3>No projects yet</h3>
                            <p>Register your first project to start tracking it</p>
                        </motion.div>
                    ) : (
                        <div className={styles.grid}>
                            <AnimatePresence mode="popLayout">
                                {projects.map((project) => (
                                    <ProjectCard
                                        key={project.id}
                                        project={project}
                                        onResume={handleResume}
                                        onSnapshot={handleSnapshot}
                                        onStatusChange={handleStatusChange}
                                        onDelete={handleDeleteRequest}
                                        showProgress={snapshottingIds.has(project.id)}
                                        onSnapshotComplete={handleSnapshotComplete}
                                    />
                                ))}
                            </AnimatePresence>
                        </div>
                    )}
                </div>

                {/* Sidebar */}
                <aside className={styles.sidebar}>
                    <SystemStatus
                        runningProjects={projects
                            .filter(p => snapshottingIds.has(p.id))
                            .map(p => ({ id: p.id, name: p.name }))}
                    />
                </aside>
            </div>

            {/* ── Delete confirmation dialog ── */}
            {createPortal(
                <AnimatePresence>
                    {deleteTargetId && (
                        <>
                            <motion.div
                                className={styles.deleteBackdrop}
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                                exit={{ opacity: 0 }}
                                onClick={() => !deleting && setDeleteTargetId(null)}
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
                                    This removes <strong>{projects.find(p => p.id === deleteTargetId)?.name}</strong> and
                                    all its snapshots from Project Continuum.
                                </p>
                                <p className={styles.deleteNote}>
                                    ✓ Your files on disk are <strong>not</strong> touched —
                                    you can re-register this project as a fresh entry anytime.
                                </p>
                                <div className={styles.deleteActions}>
                                    <button
                                        className="btn btn-secondary"
                                        onClick={() => setDeleteTargetId(null)}
                                        disabled={deleting}
                                    >
                                        Cancel
                                    </button>
                                    <button
                                        className="btn btn-danger"
                                        onClick={handleDeleteConfirm}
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
        </div>
    );
}
