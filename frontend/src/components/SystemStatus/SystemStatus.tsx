/**
 * System Status Panel
 *
 * Shows health of all backend services with actionable controls.
 * Ollama-specific: start button with 30s polling, model pull, status messages.
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
    Activity,
    Database,
    Cpu,
    Eye,
    RefreshCw,
    Play,
    Download,
    CheckCircle2,
    XCircle,
    AlertTriangle,
    Loader2,
    GitBranch,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { healthApi } from '../../services/api';
import type { HealthResponse, ServiceStatus } from '../../types';
import styles from './SystemStatus.module.css';

// Polling config for Start button
const POLL_INTERVAL_MS = 2000;
const POLL_TIMEOUT_MS = 30000;

type OllamaStartState = 'idle' | 'starting' | 'success' | 'failed' | 'not_installed';

interface SystemStatusProps {
    /** Projects that currently have a snapshot pipeline running. */
    runningProjects?: Array<{ id: string; name: string }>;
}

export default function SystemStatus({ runningProjects = [] }: SystemStatusProps) {
    const navigate = useNavigate();
    const [health, setHealth] = useState<HealthResponse | null>(null);
    const [loading, setLoading] = useState(true);
    const [lastChecked, setLastChecked] = useState<Date | null>(null);
    const [actionLoading, setActionLoading] = useState<string | null>(null);
    const [ollamaStartState, setOllamaStartState] = useState<OllamaStartState>('idle');
    const [ollamaStartMsg, setOllamaStartMsg] = useState('');

    const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
    const pollTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const stopPolling = useCallback(() => {
        if (pollIntervalRef.current) {
            clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
        }
        if (pollTimeoutRef.current) {
            clearTimeout(pollTimeoutRef.current);
            pollTimeoutRef.current = null;
        }
    }, []);

    const fetchHealth = useCallback(async () => {
        try {
            const data = await healthApi.check();
            setHealth(data);
            setLastChecked(new Date());
            return data;
        } catch {
            setHealth(null);
            setLastChecked(new Date());
            return null;
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        fetchHealth();
        const interval = setInterval(fetchHealth, 60000);
        return () => clearInterval(interval);
    }, [fetchHealth]);

    // Clean up polling on unmount
    useEffect(() => () => stopPolling(), [stopPolling]);

    const handleStartOllama = async () => {
        setOllamaStartState('starting');
        setOllamaStartMsg('Sending start command…');
        stopPolling();

        try {
            const resp = await healthApi.startOllama();

            if (!resp.success) {
                // Backend says ollama not installed or other failure
                const isNotInstalled =
                    resp.message.toLowerCase().includes('not installed') ||
                    resp.message.toLowerCase().includes('not in path');
                setOllamaStartState(isNotInstalled ? 'not_installed' : 'failed');
                setOllamaStartMsg(resp.message);
                return;
            }

            setOllamaStartMsg('Ollama starting — polling for ready state…');

            // Start polling every 2s
            pollIntervalRef.current = setInterval(async () => {
                const data = await fetchHealth();
                const ollamaSvc = data?.services.find((s) => s.name === 'ollama');
                if (ollamaSvc?.status === 'healthy' || ollamaSvc?.status === 'degraded') {
                    stopPolling();
                    setOllamaStartState('success');
                    setOllamaStartMsg('Ollama is running.');
                }
            }, POLL_INTERVAL_MS);

            // Timeout after 30s
            pollTimeoutRef.current = setTimeout(() => {
                stopPolling();
                setOllamaStartState('failed');
                setOllamaStartMsg("Ollama didn't respond in 30s — is it installed correctly?");
            }, POLL_TIMEOUT_MS);

        } catch (err) {
            setOllamaStartState('failed');
            setOllamaStartMsg('Could not reach backend.');
        }
    };

    const handlePullModel = async () => {
        setActionLoading('pull');
        try {
            await healthApi.pullModel();
        } catch { /* logged in backend */ }
        finally { setActionLoading(null); }
    };

    const resetOllamaStart = () => {
        stopPolling();
        setOllamaStartState('idle');
        setOllamaStartMsg('');
    };

    const statusIcon = (svc: ServiceStatus) => {
        switch (svc.status) {
            case 'healthy': return <CheckCircle2 size={14} className={styles.iconHealthy} />;
            case 'degraded': return <AlertTriangle size={14} className={styles.iconDegraded} />;
            case 'unhealthy': return <XCircle size={14} className={styles.iconUnhealthy} />;
            default: return <Loader2 size={14} className={styles.iconUnknown} />;
        }
    };

    const serviceIcon = (name: string) => {
        switch (name) {
            case 'ollama': return <Cpu size={16} />;
            case 'database': return <Database size={16} />;
            case 'watcher': return <Eye size={16} />;
            default: return <Activity size={16} />;
        }
    };

    const formatLastChecked = (d: Date) => {
        const diff = Math.floor((Date.now() - d.getTime()) / 1000);
        if (diff < 5) return 'just now';
        if (diff < 60) return `${diff}s ago`;
        return `${Math.floor(diff / 60)}m ago`;
    };

    if (loading) {
        return (
            <div className={`glass-card ${styles.panel}`}>
                <div className={styles.panelHeader}>
                    <Activity size={16} />
                    <span>System Status</span>
                    <Loader2 size={14} className={styles.spinner} />
                </div>
            </div>
        );
    }

    return (
        <motion.div
            className={`glass-card ${styles.panel}`}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.2 }}
        >
            <div className={styles.panelHeader}>
                <Activity size={16} />
                <span>System Status</span>
                {lastChecked && (
                    <span className={styles.lastChecked}>
                        {formatLastChecked(lastChecked)}
                    </span>
                )}
                <button
                    className={styles.refreshBtn}
                    onClick={fetchHealth}
                    title="Refresh now"
                >
                    <RefreshCw size={13} />
                </button>
            </div>

            {!health ? (
                <p className={styles.errorMsg}>Cannot reach backend</p>
            ) : (
                <div className={styles.serviceList}>
                    <AnimatePresence>
                        {health.services.map((svc) => (
                            <motion.div
                                key={svc.name}
                                className={styles.serviceRow}
                                layout
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                            >
                                <div className={styles.serviceInfo}>
                                    {serviceIcon(svc.name)}
                                    <div>
                                        <span className={styles.serviceName}>{svc.name}</span>
                                        <span className={styles.serviceMsg}>{svc.message}</span>
                                    </div>
                                </div>
                                <div className={styles.serviceActions}>
                                    {statusIcon(svc)}

                                    {/* Ollama Start button — with polling flow */}
                                    {svc.name === 'ollama' && svc.status === 'unhealthy' && (
                                        ollamaStartState === 'idle' ? (
                                            <button
                                                className="btn btn-sm btn-secondary"
                                                onClick={handleStartOllama}
                                            >
                                                <Play size={12} />
                                                Start
                                            </button>
                                        ) : ollamaStartState === 'starting' ? (
                                            <button className="btn btn-sm btn-secondary" disabled>
                                                <Loader2 size={12} className={styles.spinner} />
                                                Starting…
                                            </button>
                                        ) : ollamaStartState === 'success' ? (
                                            <button
                                                className={`btn btn-sm ${styles.btnSuccess}`}
                                                onClick={resetOllamaStart}
                                            >
                                                <CheckCircle2 size={12} />
                                                Started
                                            </button>
                                        ) : (
                                            <button
                                                className={`btn btn-sm ${styles.btnError}`}
                                                onClick={resetOllamaStart}
                                                title={ollamaStartMsg}
                                            >
                                                <XCircle size={12} />
                                                Retry
                                            </button>
                                        )
                                    )}

                                    {/* Model pull button */}
                                    {svc.name === 'ollama' && svc.status === 'degraded' && (
                                        <button
                                            className="btn btn-sm btn-secondary"
                                            onClick={handlePullModel}
                                            disabled={actionLoading === 'pull'}
                                        >
                                            {actionLoading === 'pull'
                                                ? <Loader2 size={12} className={styles.spinner} />
                                                : <Download size={12} />}
                                            Pull Model
                                        </button>
                                    )}
                                </div>
                            </motion.div>
                        ))}
                    </AnimatePresence>

                    {/* Pipeline row — synthetic service showing active snapshot runs */}
                    <motion.div
                        className={styles.serviceRow}
                        layout
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                    >
                        <div className={styles.serviceInfo}>
                            <GitBranch size={16} />
                            <div>
                                <span className={styles.serviceName}>pipeline</span>
                                <span className={styles.serviceMsg}>
                                    {runningProjects.length === 0
                                        ? 'No snapshots running'
                                        : `${runningProjects.length} snapshot${runningProjects.length > 1 ? 's' : ''} running`}
                                </span>
                            </div>
                        </div>
                        <div className={styles.serviceActions}>
                            {runningProjects.length === 0 ? (
                                <CheckCircle2 size={14} className={styles.iconHealthy} />
                            ) : (
                                <>
                                    <Loader2 size={14} className={`${styles.iconDegraded} ${styles.spinner}`} />
                                    {runningProjects[0] && (
                                        <button
                                            className="btn btn-sm btn-secondary"
                                            onClick={() => navigate(`/project/${runningProjects[0].id}`)}
                                        >
                                            View
                                        </button>
                                    )}
                                </>
                            )}
                        </div>
                    </motion.div>

                    {/* Ollama start log box */}
                    <AnimatePresence>
                        {ollamaStartMsg && ollamaStartState !== 'idle' && (
                            <motion.div
                                className={`${styles.startLog} ${
                                    ollamaStartState === 'success' ? styles.startLogSuccess
                                    : ollamaStartState === 'failed' || ollamaStartState === 'not_installed' ? styles.startLogError
                                    : styles.startLogInfo
                                }`}
                                initial={{ opacity: 0, height: 0 }}
                                animate={{ opacity: 1, height: 'auto' }}
                                exit={{ opacity: 0, height: 0 }}
                            >
                                {ollamaStartState === 'starting' && (
                                    <Loader2 size={11} className={styles.spinner} />
                                )}
                                <span>{ollamaStartMsg}</span>
                                {ollamaStartState === 'not_installed' && (
                                    <span className={styles.installHint}>
                                        Install from: <strong>ollama.ai/download</strong>
                                    </span>
                                )}
                            </motion.div>
                        )}
                    </AnimatePresence>
                </div>
            )}
        </motion.div>
    );
}
