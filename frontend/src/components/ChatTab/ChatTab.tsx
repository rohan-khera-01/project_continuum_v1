/**
 * ChatTab
 *
 * Context-aware chat powered by the latest completed snapshot.
 * The system prompt is injected server-side — the component just streams tokens.
 *
 * Features:
 * - "Context loaded" indicator showing snapshot age
 * - Message history kept in local state (no persistence)
 * - Streaming token-by-token display
 * - Empty state when no snapshot exists
 * - Auto-scroll to latest message
 * - Abort in-flight stream on new send
 */

import { useState, useRef, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Send, Loader2, MessageSquare, Camera, Bot, User, Trash2 } from 'lucide-react';
import { chatApi } from '../../services/api';
import type { Snapshot } from '../../types';
import styles from './ChatTab.module.css';

// ── Types ──────────────────────────────────────────────────────────────────

interface Message {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    streaming?: boolean;
    bootingStartedAt?: number;
    bootingModel?: string;
    bootingEstimateSeconds?: number;
}

interface ChatTabProps {
    projectId: string;
    latestSnapshot: Snapshot | null;
}

// ── Helpers ────────────────────────────────────────────────────────────────

function snapshotAge(createdAt: string): string {
    const diffMs = Date.now() - new Date(createdAt).getTime();
    const mins = Math.floor(diffMs / 60_000);
    if (mins < 2) return 'just now';
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    return `${Math.floor(hrs / 24)}d ago`;
}

function uid() {
    return Math.random().toString(36).slice(2);
}

function formatElapsed(seconds: number): string {
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

// ── Component ──────────────────────────────────────────────────────────────

export default function ChatTab({ projectId, latestSnapshot }: ChatTabProps) {
    const [messages, setMessages] = useState<Message[]>([]);
    const [input, setInput] = useState('');
    const [streaming, setStreaming] = useState(false);
    const [historyLoaded, setHistoryLoaded] = useState(false);
    const [, setBootClock] = useState(0);
    // Last known provider — persists after stream ends so pill stays visible
    const [lastProvider, setLastProvider] = useState<{ provider: string; model: string } | null>(null);

    const bottomRef = useRef<HTMLDivElement>(null);
    const abortRef = useRef<AbortController | null>(null);
    const textareaRef = useRef<HTMLTextAreaElement>(null);

    // Load persisted history on mount (or when project changes)
    useEffect(() => {
        setMessages([]);
        setHistoryLoaded(false);
        setLastProvider(null);
        chatApi.getHistory(projectId).then(records => {
            if (records.length > 0) {
                setMessages(records.map(r => ({
                    id: r.id,
                    role: r.role as 'user' | 'assistant',
                    content: r.content,
                })));
            }
            setHistoryLoaded(true);
        }).catch(() => setHistoryLoaded(true));
    }, [projectId]);

    // Scroll to bottom whenever messages change
    useEffect(() => {
        bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [messages]);

    useEffect(() => {
        if (!streaming) return;
        const timer = setInterval(() => setBootClock(v => v + 1), 1000);
        return () => clearInterval(timer);
    }, [streaming]);

    const handleClearHistory = useCallback(async () => {
        if (!confirm('Clear all chat history for this project?')) return;
        await chatApi.clearHistory(projectId);
        setMessages([]);
    }, [projectId]);

    // Auto-grow textarea
    const adjustTextarea = () => {
        const el = textareaRef.current;
        if (!el) return;
        el.style.height = 'auto';
        el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
    };

    const hasCompletedSnapshot =
        latestSnapshot?.status === 'completed';

    const sendMessage = useCallback(async () => {
        const text = input.trim();
        if (!text || streaming) return;

        // Abort any in-flight request
        abortRef.current?.abort();
        abortRef.current = null;

        const userMsg: Message = { id: uid(), role: 'user', content: text };
        const assistantId = uid();
        const assistantMsg: Message = { id: assistantId, role: 'assistant', content: '', streaming: true };

        setMessages(prev => [...prev, userMsg, assistantMsg]);
        setInput('');
        setStreaming(true);

        // Build history (exclude the streaming placeholder we just added)
        const history = messages
            .filter(m => !m.streaming)
            .map(m => ({ role: m.role, content: m.content }));

        try {
            const resp = await chatApi.stream(projectId, text, history);

            if (!resp.ok || !resp.body) {
                throw new Error(`HTTP ${resp.status}`);
            }

            const reader = resp.body.getReader();
            const decoder = new TextDecoder();

            while (true) {
                const { value, done } = await reader.read();
                if (done) break;

                const chunk = decoder.decode(value, { stream: true });
                const lines = chunk.split('\n');

                for (const line of lines) {
                    if (!line.startsWith('data: ')) continue;
                    try {
                        const parsed = JSON.parse(line.slice(6));

                        // New typed event format
                        const evtType = parsed.type;

                        if (evtType === 'meta') {
                            setLastProvider({ provider: parsed.provider, model: parsed.model });
                            continue;
                        }

                        if (evtType === 'booting') {
                            setLastProvider({ provider: parsed.provider ?? 'ollama', model: parsed.model });
                            setMessages(prev =>
                                prev.map(m =>
                                    m.id === assistantId
                                        ? {
                                            ...m,
                                            content: 'Local Ollama fallback. Booting model...',
                                            bootingStartedAt: Date.now(),
                                            bootingModel: parsed.model,
                                            bootingEstimateSeconds: parsed.estimated_seconds,
                                        }
                                        : m
                                )
                            );
                            continue;
                        }

                        if (evtType === 'error' || parsed.error) {
                            setMessages(prev =>
                                prev.map(m =>
                                    m.id === assistantId
                                        ? {
                                            ...m,
                                            content: `Warning: ${parsed.error}`,
                                            streaming: false,
                                            bootingStartedAt: undefined,
                                            bootingModel: undefined,
                                            bootingEstimateSeconds: undefined,
                                        }
                                        : m
                                )
                            );
                            setStreaming(false);
                            return;
                        }

                        // token event (new format) or legacy format
                        const token = parsed.token ?? parsed.content;
                        if (token) {
                            setMessages(prev =>
                                prev.map(m =>
                                    m.id === assistantId
                                        ? {
                                            ...m,
                                            content: m.bootingStartedAt ? token : m.content + token,
                                            bootingStartedAt: undefined,
                                            bootingModel: undefined,
                                            bootingEstimateSeconds: undefined,
                                        }
                                        : m
                                )
                            );
                        }

                        if (parsed.done) {
                            setMessages(prev =>
                                prev.map(m =>
                                    m.id === assistantId
                                        ? {
                                            ...m,
                                            streaming: false,
                                            bootingStartedAt: undefined,
                                            bootingModel: undefined,
                                            bootingEstimateSeconds: undefined,
                                        }
                                        : m
                                )
                            );
                            setStreaming(false);
                            return;
                        }
                    } catch { /* malformed line — skip */ }
                }
            }
        } catch (err: unknown) {
            const errMsg = err instanceof Error ? err.message : String(err);
            setMessages(prev =>
                prev.map(m =>
                    m.id === assistantId
                        ? {
                            ...m,
                            content: `Warning: ${errMsg}`,
                            streaming: false,
                            bootingStartedAt: undefined,
                            bootingModel: undefined,
                            bootingEstimateSeconds: undefined,
                        }
                        : m
                )
            );
        } finally {
            setStreaming(false);
            setMessages(prev =>
                prev.map(m => m.id === assistantId
                    ? {
                        ...m,
                        streaming: false,
                        bootingStartedAt: undefined,
                        bootingModel: undefined,
                        bootingEstimateSeconds: undefined,
                    }
                    : m)
            );
        }
    }, [input, streaming, messages, projectId]);

    const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    };

    // ── No snapshot state ───────────────────────────────────────────────────
    if (!hasCompletedSnapshot) {
        return (
            <div className={styles.emptyState}>
                <Camera size={36} strokeWidth={1} className={styles.emptyIcon} />
                <p className={styles.emptyTitle}>No snapshot yet</p>
                <p className={styles.emptyHint}>
                    Run a snapshot first to enable context-aware chat. The assistant
                    will be grounded in your project's architecture, files, and TODOs.
                </p>
            </div>
        );
    }

    // ── Main chat UI ────────────────────────────────────────────────────────
    return (
        <div className={styles.container}>
            {/* Context indicator */}
            <div className={styles.contextBar}>
                <Bot size={13} className={styles.contextIcon} />
                <span className={styles.contextLabel}>
                    Context loaded from snapshot
                </span>
                <span className={styles.contextAge}>
                    {snapshotAge(latestSnapshot!.created_at)}
                </span>
                {lastProvider && (
                    <span className={styles.providerPill} title={`${lastProvider.provider} / ${lastProvider.model}`}>
                        <span className={streaming ? styles.providerDot : styles.providerDotIdle} />
                        {lastProvider.provider}
                        <span className={styles.providerModel}>{lastProvider.model.split('/').pop()}</span>
                    </span>
                )}
                {messages.length > 0 && !streaming && (
                    <button
                        className={styles.clearBtn}
                        onClick={handleClearHistory}
                        title="Clear chat history"
                    >
                        <Trash2 size={11} />
                    </button>
                )}
            </div>

            {/* Message list */}
            <div className={styles.messageList}>
                {messages.length === 0 && historyLoaded && (
                    <div className={styles.welcomeMsg}>
                        <MessageSquare size={20} strokeWidth={1.5} className={styles.welcomeIcon} />
                        <p>Ask anything about <strong>{projectId.slice(0, 8)}…</strong> project.</p>
                        <p className={styles.welcomeHint}>
                            Try: "What does this project do?", "What should I work on next?",
                            "Where is the database logic?"
                        </p>
                    </div>
                )}

                <AnimatePresence initial={false}>
                    {messages.map(msg => (
                        <motion.div
                            key={msg.id}
                            className={`${styles.message} ${msg.role === 'user' ? styles.msgUser : styles.msgAssistant}`}
                            initial={{ opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: 0.15 }}
                        >
                            <span className={styles.msgIcon}>
                                {msg.role === 'user'
                                    ? <User size={13} />
                                    : <Bot size={13} />}
                            </span>
                            <div className={styles.msgBubble}>
                                <pre className={styles.msgContent}>
                                    {msg.bootingStartedAt
                                        ? `Local Ollama fallback. Booting ${msg.bootingModel ?? 'model'} (${formatElapsed(Math.floor((Date.now() - msg.bootingStartedAt) / 1000))} elapsed${msg.bootingEstimateSeconds ? ` / est. ${formatElapsed(msg.bootingEstimateSeconds)}` : ''})`
                                        : msg.content}
                                </pre>
                                {msg.streaming && (
                                    <span className={styles.cursor} aria-hidden="true">▌</span>
                                )}
                            </div>
                        </motion.div>
                    ))}
                </AnimatePresence>

                <div ref={bottomRef} />
            </div>

            {/* Input area */}
            <div className={styles.inputRow}>
                <textarea
                    ref={textareaRef}
                    className={styles.input}
                    placeholder="Ask about this codebase… (Enter to send, Shift+Enter for newline)"
                    value={input}
                    onChange={e => { setInput(e.target.value); adjustTextarea(); }}
                    onKeyDown={handleKeyDown}
                    disabled={streaming}
                    rows={1}
                />
                <button
                    className={styles.sendBtn}
                    onClick={sendMessage}
                    disabled={!input.trim() || streaming}
                    title="Send (Enter)"
                >
                    {streaming
                        ? <Loader2 size={15} className={styles.spinner} />
                        : <Send size={15} />}
                </button>
            </div>
        </div>
    );
}
