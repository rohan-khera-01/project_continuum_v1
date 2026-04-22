import React, { useEffect, useRef, useState, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
    CheckCircle2,
    XCircle,
    Loader2,
    Database,
    GitBranch,
    Cpu,
    FolderSearch,
    Layers,
    Zap,
    Activity,
} from 'lucide-react';
import styles from './SnapshotProgress.module.css';

// ── Types ────────────────────────────────────────────────────────────────────

type StepType = 'init' | 'scan' | 'llm' | 'git' | 'combine' | 'db' | 'done' | 'error';

interface ProgressEvent {
    project_id: string;
    message: string;
    step_type: StepType;
    event_type?: 'progress' | 'booting';
    meta?: {
        provider?: string;
        model?: string;
        estimated_seconds?: number;
    } | null;
    step: number;
    timestamp: string;
    is_running: boolean;
    is_done: boolean;
    error: string | null;
}

const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '');

interface SnapshotProgressProps {
    projectId: string;
    onComplete: () => void;
}

// ── Step Icon Map ────────────────────────────────────────────────────────────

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
    init: 'Initialising',
    scan: 'File Parser',
    llm: 'LLM Agent',
    git: 'Git Analyser',
    combine: 'Combiner',
    db: 'Database',
    done: 'Complete',
    error: 'Error',
};

// ── Component ────────────────────────────────────────────────────────────────

export default function SnapshotProgress({ projectId, onComplete }: SnapshotProgressProps) {
    const [steps, setSteps] = useState<ProgressEvent[]>([]);
    const [isDone, setIsDone] = useState(false);
    const [isError, setIsError] = useState(false);
    const [elapsed, setElapsed] = useState(0);
    const startRef = useRef<number>(Date.now());
    const esRef = useRef<EventSource | null>(null);
    const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

    // Elapsed-time ticker
    useEffect(() => {
        timerRef.current = setInterval(() => {
            setElapsed(Math.floor((Date.now() - startRef.current) / 1000));
        }, 1000);
        return () => { if (timerRef.current) clearInterval(timerRef.current); };
    }, []);

    // Stop timer when finished
    useEffect(() => {
        if ((isDone || isError) && timerRef.current) {
            clearInterval(timerRef.current);
        }
    }, [isDone, isError]);

    // SSE connection + REST fallback for race condition
    const connect = useCallback(() => {
        const url = `${API_BASE}/api/projects/${projectId}/snapshots/stream`;
        const es = new EventSource(url);
        esRef.current = es;
        let receivedAnyEvent = false;

        // If the pipeline already finished before EventSource opened,
        // SSE will send nothing. Fall back to REST after 3s.
        const fallbackTimer = setTimeout(async () => {
            if (receivedAnyEvent) return;
            try {
                const res = await fetch(
                    `${API_BASE}/api/projects/${projectId}/snapshots/pipeline-status`
                );
                const data = await res.json();
                if (!data.is_running && data.recent_steps?.length) {
                    setSteps(data.recent_steps as ProgressEvent[]);
                    if (data.error) {
                        setIsError(true);
                    } else if (data.finished_at) {
                        setIsDone(true);
                        setTimeout(onComplete, 2000);
                    }
                    es.close();
                }
            } catch { /* silently ignore */ }
        }, 3000);

        es.onmessage = (e: MessageEvent) => {
            try {
                const event: ProgressEvent = JSON.parse(e.data);
                receivedAnyEvent = true;
                clearTimeout(fallbackTimer);

                setSteps(prev => {
                    if (prev.some(s => s.step === event.step)) return prev;
                    return [...prev, event];
                });

                if (event.is_done) {
                    if (event.error) {
                        setIsError(true);
                    } else {
                        setIsDone(true);
                        setTimeout(onComplete, 2500);
                    }
                    es.close();
                }
            } catch { /* ignore malformed events */ }
        };

        es.onerror = () => {
            if (es.readyState === EventSource.CLOSED) {
                clearTimeout(fallbackTimer);
                setIsError(true);
            }
        };
    }, [projectId, onComplete]);


    useEffect(() => {
        connect();
        return () => { esRef.current?.close(); };
    }, [connect]);

    // ── Render ─────────────────────────────────────────────────────────────

    const latestStep = steps[steps.length - 1];
    const currentType: StepType = latestStep?.step_type ?? 'init';
    const ActiveIcon = isDone ? CheckCircle2 : isError ? XCircle : STEP_ICONS[currentType] ?? Activity;

    const formatElapsed = (s: number) => {
        const m = Math.floor(s / 60);
        const sec = s % 60;
        return m > 0 ? `${m}m ${sec}s` : `${sec}s`;
    };

    const formatBootMessage = (step: ProgressEvent) => {
        const model = step.meta?.model;
        const started = new Date(step.timestamp).getTime();
        const seconds = Number.isFinite(started)
            ? Math.max(0, Math.floor((Date.now() - started) / 1000))
            : 0;
        const estimated = step.meta?.estimated_seconds
            ? ` / est. ${formatElapsed(step.meta.estimated_seconds)}`
            : ' / est. 5-7m';
        const prefix = model ? `Booting ${model}` : step.message;
        return `${prefix} - ${formatElapsed(seconds)} elapsed${estimated}`;
    };

    return (
        <div className={`${styles.card} ${isError ? styles.cardError : isDone ? styles.cardDone : ''}`}>
            {/* ── Animated top border bar ── */}
            <div className={styles.progressBar}>
                {!isDone && !isError && <div className={styles.progressBarFill} />}
            </div>

            {/* ── Header ── */}
            <div className={styles.header}>
                <div className={`${styles.headerIcon} ${isError ? styles.headerIconError : isDone ? styles.headerIconDone : styles.headerIconActive}`}>
                    {!isDone && !isError
                        ? <Loader2 size={16} className={styles.spinIcon} />
                        : <ActiveIcon size={16} />
                    }
                </div>
                <span className={styles.headerTitle}>
                    {isError ? 'Pipeline Failed' : isDone ? 'Snapshot Complete' : 'Generating Snapshot…'}
                </span>
                <span className={styles.elapsed}>{formatElapsed(elapsed)}</span>
            </div>

            {/* ── Step stream ── */}
            <div className={styles.stepsScroll}>
                <AnimatePresence initial={false}>
                    {steps.map((step, idx) => {
                        const isLatest = idx === steps.length - 1;
                        const isRecent = idx >= steps.length - 3;
                        const Icon = STEP_ICONS[step.step_type] ?? Activity;
                        const label = step.event_type === 'booting'
                            ? 'Ollama Boot'
                            : STEP_LABELS[step.step_type];
                        const message = step.event_type === 'booting'
                            ? formatBootMessage(step)
                            : step.message;

                        return (
                            <motion.div
                                key={step.step}
                                className={`${styles.stepRow}
                                    ${isLatest ? styles.stepLatest : ''}
                                    ${isRecent && !isLatest ? styles.stepRecent : ''}
                                    ${!isRecent ? styles.stepOld : ''}
                                    ${step.step_type === 'error' ? styles.stepError : ''}
                                `}
                                initial={{ opacity: 0, y: 8, height: 0 }}
                                animate={{
                                    opacity: isLatest ? 1 : isRecent ? 0.55 : 0.25,
                                    y: 0,
                                    height: 'auto',
                                }}
                                exit={{ opacity: 0, height: 0 }}
                                transition={{ duration: 0.25, ease: 'easeOut' }}
                            >
                                {/* Left: icon badge */}
                                <div className={`${styles.stepBadge} ${styles[`badge_${step.step_type}`]}`}>
                                    <Icon size={10} />
                                </div>

                                {/* Middle: label + message */}
                                <div className={styles.stepBody}>
                                    <span className={styles.stepLabel}>{label}</span>
                                    <span className={styles.stepMessage}>{message}</span>
                                </div>

                                {/* Right: status dot */}
                                <div className={styles.stepEnd}>
                                    {isLatest && !isDone && !isError ? (
                                        <span className={styles.activeDot} />
                                    ) : (
                                        <CheckCircle2 size={11} className={styles.doneCheck} />
                                    )}
                                </div>
                            </motion.div>
                        );
                    })}
                </AnimatePresence>
            </div>

            {/* ── Error message ── */}
            <AnimatePresence>
                {isError && latestStep?.error && (
                    <motion.div
                        className={styles.errorBox}
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: 'auto' }}
                        exit={{ opacity: 0, height: 0 }}
                    >
                        {latestStep.error}
                    </motion.div>
                )}
            </AnimatePresence>

            {/* ── Completion glow ── */}
            <AnimatePresence>
                {isDone && (
                    <motion.div
                        className={styles.doneGlow}
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        transition={{ duration: 0.6 }}
                    />
                )}
            </AnimatePresence>
        </div>
    );
}
