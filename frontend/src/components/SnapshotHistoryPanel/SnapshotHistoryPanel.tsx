/**
 * SnapshotHistoryPanel
 *
 * Displays collapsible snapshot history cards, plus a live
 * "In Progress" card at the top when a snapshot is generating.
 *
 * Key behaviours:
 * - Pre-seeds all accumulated steps via REST on mount (SSE only replays latest)
 * - Merges new SSE events on top without duplicates
 * - Shows elapsed time + dynamic ETA (recalculates every second)
 * - Cancel button dismisses the panel (backend pipeline keeps running)
 */

import React, { useState, useCallback, useEffect, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
    ChevronDown, ChevronRight, Camera, FileText, GitBranch, Cpu,
    Database, FolderSearch, Layers, Zap, CheckCircle2, XCircle,
    Loader2, Activity, X, AlertTriangle, RotateCcw,
} from 'lucide-react';
import type { Snapshot } from '../../types';
import styles from './SnapshotHistoryPanel.module.css';

// ── Types ──────────────────────────────────────────────────────────────────

type StepType = 'init' | 'scan' | 'llm' | 'git' | 'combine' | 'db' | 'done' | 'error';

interface ProgressEvent {
    project_id: string;
    message: string;
    step_type: StepType;
    step: number;
    timestamp: string;
    is_running: boolean;
    is_done: boolean;
    error: string | null;
}

interface SnapshotHistoryPanelProps {
    projectId: string;
    snapshots: Snapshot[];
    isGenerating: boolean;
    onComplete: () => void;
    onRetry?: () => void;
}

// ── Lookup tables ─────────────────────────────────────────────────────────

const STEP_ICONS: Record<StepType, React.ElementType> = {
    init: Zap,
    scan: FolderSearch,
    llm: Cpu,
    git: GitBranch,
    combine: Layers,
    db: Database,
    done: CheckCircle2,
    error: XCircle,
};

const STEP_LABELS: Record<StepType, string> = {
    init: 'INIT',
    scan: 'SCAN',
    llm: 'LLM',
    git: 'GIT',
    combine: 'MERGE',
    db: 'SAVE',
    done: 'DONE',
    error: 'ERR',
};

// ── ETA helpers ───────────────────────────────────────────────────────────

/**
 * Estimate remaining time based on step velocity.
 * TOTAL_STEPS_ESTIMATE = typical pipeline depth (files + overhead).
 * Recalculates every second via the elapsed state tick.
 */
const TOTAL_STEPS_ESTIMATE = 22;

function estimateRemaining(elapsedSecs: number, completedSteps: number): string {
    if (completedSteps < 3) return 'Estimating…';
    const secsPerStep = elapsedSecs / completedSteps;
    const remaining = Math.max(0, (TOTAL_STEPS_ESTIMATE - completedSteps) * secsPerStep);
    if (remaining <= 3) return 'Almost done';
    if (remaining < 60) return `~${Math.round(remaining)}s left`;
    const m = Math.floor(remaining / 60);
    const s = Math.round(remaining % 60);
    return `~${m}m ${s > 0 ? s + 's' : ''} left`;
}

function fmtElapsed(s: number): string {
    if (s < 60) return `${s}s`;
    return `${Math.floor(s / 60)}m ${s % 60}s`;
}

// ── In-Progress Card ───────────────────────────────────────────────────────

interface InProgressCardProps {
    projectId: string;
    onComplete: () => void;
}

function InProgressCard({ projectId, onComplete }: InProgressCardProps) {
    const [steps, setSteps] = useState<ProgressEvent[]>([]);
    const [isDone, setIsDone] = useState(false);
    const [isError, setIsError] = useState(false);
    const [elapsed, setElapsed] = useState(0);

    const startRef = useRef(Date.now());
    const esRef = useRef<EventSource | null>(null);
    const streamRef = useRef<HTMLDivElement>(null);

    /** Merge one step by step-number, avoiding duplicates */
    const mergeStep = useCallback((event: ProgressEvent) => {
        setSteps(prev =>
            prev.some(s => s.step === event.step)
                ? prev
                : [...prev, event].sort((a, b) => a.step - b.step)
        );
    }, []);

    // ── Elapsed ticker ───────────────────────────────────────────────────
    useEffect(() => {
        const t = setInterval(
            () => setElapsed(Math.floor((Date.now() - startRef.current) / 1000)),
            1000,
        );
        return () => clearInterval(t);
    }, []);

    // Auto-scroll step stream to the latest entry
    useEffect(() => {
        if (streamRef.current) {
            streamRef.current.scrollTop = streamRef.current.scrollHeight;
        }
    }, [steps]);

    // ── STEP 1: Pre-seed from REST (SSE only replays the latest step) ────
    //    We fetch recent_steps immediately so the user sees ALL history,
    //    not just the single step that SSE replays on initial subscribe.
    useEffect(() => {
        const seed = async () => {
            try {
                const res = await fetch(
                    `http://127.0.0.1:8000/api/projects/${projectId}/snapshots/pipeline-status`
                );
                const data = await res.json();

                if (data.recent_steps?.length) {
                    // Sort by step number ascending for consistent display
                    const sorted = [...data.recent_steps].sort(
                        (a: ProgressEvent, b: ProgressEvent) => a.step - b.step
                    );
                    setSteps(sorted);
                }

                // Handle the already-finished-before-mount case
                if (!data.is_running) {
                    if (data.error) {
                        setIsError(true);
                    } else if (data.finished_at) {
                        setIsDone(true);
                        setTimeout(onComplete, 1800);
                    }
                }
            } catch {
                // Non-fatal: SSE will continue providing events
            }
        };
        seed();
    }, [projectId, onComplete]);

    // ── STEP 2: SSE — merge new events on top of the seeded state ────────
    const connect = useCallback(() => {
        const es = new EventSource(
            `http://127.0.0.1:8000/api/projects/${projectId}/snapshots/stream`
        );
        esRef.current = es;

        es.onmessage = (e: MessageEvent) => {
            try {
                const event: ProgressEvent = JSON.parse(e.data);
                mergeStep(event);

                if (event.is_done) {
                    if (event.error) {
                        setIsError(true);
                    } else {
                        setIsDone(true);
                        setTimeout(onComplete, 1800);
                    }
                    es.close();
                }
            } catch { /* malformed SSE — ignore */ }
        };

        es.onerror = () => {
            if (es.readyState === EventSource.CLOSED && !isDone && !isError) {
                // SSE dropped; UI will show what we have from the REST seed
                console.warn('SSE stream closed');
            }
        };
    }, [projectId, onComplete, mergeStep, isDone, isError]);

    useEffect(() => {
        connect();
        return () => esRef.current?.close();
    }, [connect]);

    // ── Cancel: close the SSE panel; pipeline keeps running in background ─
    const handleCancel = () => {
        esRef.current?.close();
        onComplete();
    };

    // ── Render ────────────────────────────────────────────────────────────
    const eta = estimateRemaining(elapsed, steps.length);
    const latestIndex = steps.length - 1;

    return (
        <motion.div
            className={[
                styles.card,
                styles.inProgressCard,
                isDone ? styles.cardDone : '',
                isError ? styles.cardError : '',
            ].join(' ')}
            initial={{ opacity: 0, y: -10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.28 }}
        >
            {/* Animated sweep progress bar */}
            {!isDone && !isError && (
                <div className={styles.sweepBar}>
                    <div className={styles.sweepFill} />
                </div>
            )}

            {/* ── Header row ── */}
            <div className={styles.cardHeader}>
                {/* Status chip */}
                <span className={[
                    styles.statusChip,
                    isDone ? styles.chipDone :
                        isError ? styles.chipError :
                            styles.chipActive,
                ].join(' ')}>
                    {isDone ? <CheckCircle2 size={12} /> :
                        isError ? <XCircle size={12} /> :
                            <Loader2 size={12} className={styles.spin} />}
                    {isDone ? 'Complete' : isError ? 'Failed' : 'Generating'}
                </span>

                {/* Timer + ETA + Cancel */}
                <div className={styles.timerGroup}>
                    {!isDone && !isError && (
                        <>
                            {/* ETA — computed dynamically from step velocity */}
                            <span className={styles.eta}>⏱ {eta}</span>
                            <span className={styles.timerDivider}>·</span>
                        </>
                    )}
                    <span className={styles.elapsed}>{fmtElapsed(elapsed)}</span>

                    {!isDone && !isError && (
                        <button
                            className={styles.cancelBtn}
                            onClick={handleCancel}
                            title="Dismiss panel (pipeline continues in background)"
                        >
                            <X size={11} />
                        </button>
                    )}
                </div>
            </div>

            {/* ── Scrollable step stream ── */}
            <div className={styles.stepStream} ref={streamRef}>
                {steps.length === 0 ? (
                    <div className={styles.waitingRow}>
                        <Loader2 size={11} className={styles.spin} />
                        <span>Connecting to pipeline…</span>
                    </div>
                ) : (
                    steps.map((step, idx) => {
                        const isLatest = idx === latestIndex && !isDone && !isError;
                        const Icon = STEP_ICONS[step.step_type] ?? Activity;
                        return (
                            <motion.div
                                key={`${step.step}-${step.step_type}`}
                                className={[
                                    styles.stepRow,
                                    isLatest ? styles.stepRowActive : '',
                                ].join(' ')}
                                initial={{ opacity: 0, x: -8 }}
                                animate={{ opacity: isLatest ? 1 : 0.5, x: 0 }}
                                transition={{ duration: 0.15 }}
                            >
                                {/* Step type badge */}
                                <span className={`${styles.stepBadge} ${styles[`badge_${step.step_type}`] ?? ''}`}>
                                    <Icon size={8} />
                                    {STEP_LABELS[step.step_type] ?? step.step_type.toUpperCase()}
                                </span>

                                {/* Full message — wraps, NOT truncated */}
                                <span className={styles.stepMsg}>{step.message}</span>

                                {/* Active pulse vs done tick */}
                                {isLatest
                                    ? <span className={styles.pulseDot} />
                                    : <CheckCircle2 size={10} className={styles.doneCheck} />}
                            </motion.div>
                        );
                    })
                )}
            </div>

            {/* Error message */}
            {isError && steps.at(-1)?.error && (
                <div className={styles.errorBox}>{steps.at(-1)!.error}</div>
            )}
        </motion.div>
    );
}

// ── Collapsible completed snapshot card ───────────────────────────────────

interface SnapshotCardProps {
    snap: Snapshot;
    isLatest: boolean;
    formatDate: (s: string) => string;
    onRetry?: () => void;
}

function SnapshotCard({ snap, isLatest, formatDate, onRetry }: SnapshotCardProps) {
    const [open, setOpen] = useState(false);

    const isFailed = snap.status === 'failed';
    const isPending = snap.status === 'pending';
    // Interrupted = failed because server restarted (recovered_at is set)
    const isInterrupted = isFailed && snap.recovered_at != null;

    const cardClass = [
        styles.card,
        isLatest && !isFailed && !isPending ? styles.latestCard : '',
        isInterrupted ? styles.interruptedCard : isFailed ? styles.failedCard : '',
        isPending ? styles.pendingCard : '',
    ].filter(Boolean).join(' ');

    return (
        <div className={cardClass}>
            {/* Toggle header */}
            <button className={styles.cardToggle} onClick={() => setOpen(v => !v)}>
                <div className={styles.cardToggleLeft}>
                    <Camera size={12} className={styles.camIcon} />
                    <span className={styles.snapDate}>{formatDate(snap.created_at)}</span>
                    {isLatest && !isFailed && !isPending && (
                        <span className={styles.latestBadge}>Latest</span>
                    )}
                    {isInterrupted ? (
                        <span className={styles.interruptedBadge}>
                            <AlertTriangle size={8} /> Interrupted
                        </span>
                    ) : isFailed ? (
                        <span className={styles.failedBadge}>
                            <XCircle size={8} /> Failed
                        </span>
                    ) : null}
                    {isPending && (
                        <span className={styles.pendingBadge}>
                            <Loader2 size={8} className={styles.spin} /> Pending
                        </span>
                    )}
                    <span className={styles.fileCount}>{snap.files.length} files</span>
                </div>
                {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            </button>

            {/* Collapsible body */}
            <AnimatePresence initial={false}>
                {open && (
                    <motion.div
                        className={styles.cardBody}
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: 'auto' }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={{ duration: 0.2, ease: 'easeOut' }}
                    >
                        {/* Error / Interrupted message */}
                        {isFailed && snap.error_message && (
                            <div className={styles.section}>
                                <span className={styles.sLabel}>
                                    <AlertTriangle size={9} style={{ display: 'inline', marginRight: 3 }} />
                                    {isInterrupted ? 'Interrupted' : 'Error'}
                                </span>
                                <div className={styles.cardErrorMsg}>{snap.error_message}</div>
                                {isInterrupted && onRetry && (
                                    <button className={styles.retryBtn} onClick={onRetry}>
                                        <RotateCcw size={11} /> Run snapshot again
                                    </button>
                                )}
                            </div>
                        )}

                        {/* Partial data available even on failed/pending snapshots */}
                        {snap.architecture_summary &&
                            snap.architecture_summary !== 'Generation in progress...' && (
                            <Section label="🏗 Architecture" text={snap.architecture_summary} />
                        )}
                        {snap.next_logical_step && (
                            <div className={styles.section}>
                                <span className={styles.sLabel}>⚡ Next Step</span>
                                <blockquote className={styles.nextStep}>
                                    {snap.next_logical_step}
                                </blockquote>
                            </div>
                        )}
                        {snap.commit_summary && (
                            <Section label="📝 Git Activity" text={snap.commit_summary} />
                        )}
                        {snap.files.length > 0 && (
                            <div className={styles.section}>
                                <span className={styles.sLabel}>
                                    📁 Files ({snap.files.length}
                                    {isFailed ? ' — partial' : ''})
                                </span>
                                <div className={styles.fileList}>
                                    {snap.files.slice(0, 8).map(f => (
                                        <div key={f.id} className={styles.fileRow}>
                                            <FileText size={10} />
                                            <div className={styles.fileInfo}>
                                                <code className={styles.filePath}>{f.file_path}</code>
                                                {f.summary && (
                                                    <span className={styles.fileSummaryText}>
                                                        {f.summary}
                                                    </span>
                                                )}
                                            </div>
                                        </div>
                                    ))}
                                    {snap.files.length > 8 && (
                                        <p className={styles.moreFiles}>
                                            +{snap.files.length - 8} more files
                                        </p>
                                    )}
                                </div>
                            </div>
                        )}
                        {isFailed && snap.files.length === 0 && !snap.error_message && (
                            <p className={styles.empty}>No partial data was saved for this run.</p>
                        )}
                    </motion.div>
                )}
            </AnimatePresence>
        </div>
    );
}

function Section({ label, text }: { label: string; text: string }) {
    return (
        <div className={styles.section}>
            <span className={styles.sLabel}>{label}</span>
            <p className={styles.sText}>{text}</p>
        </div>
    );
}

// ── Panel (root export) ────────────────────────────────────────────────────

export default function SnapshotHistoryPanel({
    projectId, snapshots, isGenerating, onComplete, onRetry,
}: SnapshotHistoryPanelProps) {
    const fmtDate = (d: string) =>
        new Date(d).toLocaleDateString('en-US', {
            year: 'numeric', month: 'short', day: 'numeric',
            hour: '2-digit', minute: '2-digit',
        });

    return (
        <div className={styles.panel}>
            {/* Panel header */}
            <div className={styles.panelHeader}>
                <Camera size={14} className={styles.panelIcon} />
                <span className={styles.panelTitle}>Snapshot History</span>
                <span className={styles.countBadge}>{snapshots.length}</span>
            </div>

            {/* Live in-progress card */}
            <AnimatePresence>
                {isGenerating && (
                    <InProgressCard
                        key={`progress-${projectId}`}
                        projectId={projectId}
                        onComplete={onComplete}
                    />
                )}
            </AnimatePresence>

            {/* Completed snapshot cards */}
            {snapshots.length === 0 && !isGenerating ? (
                <p className={styles.empty}>
                    No snapshots yet — click <strong>Snapshot</strong> to start.
                </p>
            ) : (
                <div className={styles.cardList}>
                    {snapshots.map((snap, idx) => (
                        <SnapshotCard
                            key={snap.id}
                            snap={snap}
                            isLatest={idx === 0}
                            formatDate={fmtDate}
                            onRetry={onRetry}
                        />
                    ))}
                </div>
            )}
        </div>
    );
}
