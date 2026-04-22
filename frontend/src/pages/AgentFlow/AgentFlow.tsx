/**
 * Agent Flow Tracker
 *
 * 3-zone layout:
 *   - Top: metrics bar (avg time, files processed, tokens, provider pills)
 *   - Left (300px): project accordion → run accordion → entry list
 *   - Right: collapsible prompt / response detail panel
 *
 * State persisted to localStorage: { projectId, entryId }
 */

import { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
    Workflow, Search, Clock, FileText, ChevronDown, ChevronRight,
    Download, Copy, Check, Info, Loader2
} from 'lucide-react';
import { logsApi, type AgentFlowLogEntry } from '../../services/logsApi';
import { groupLogs, type ProjectGroup, type RunGroup } from './groupLogs';
import styles from './AgentFlow.module.css';

const LS_KEY = 'agentflow_state';

// ── Provider colour map ───────────────────────────────────────────────────────

const PROVIDER_COLORS: Record<string, string> = {
    groq: '#6366f1',
    nvidia: '#22c55e',
    cerebras: '#f97316',
    ollama: '#94a3b8',
    gemini: '#3b82f6',
    openai: '#10b981',
    huggingface: '#f59e0b',
    openrouter: '#a855f7',
};

function providerColor(provider: string): string {
    return PROVIDER_COLORS[provider.toLowerCase()] ?? '#94a3b8';
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function agentBadgeClass(name: string): string {
    if (name.includes('Context')) return styles.agentContext;
    if (name.includes('Commit')) return styles.agentCommit;
    if (name.includes('FileTree')) return styles.agentFileTree;
    if (name.includes('Project')) return styles.agentProject;
    return styles.agentDefault;
}

function chunkParts(filePath: string | null): { file: string; chunk: string | null } {
    if (!filePath) return { file: '', chunk: null };
    const idx = filePath.indexOf('::');
    if (idx === -1) return { file: filePath, chunk: null };
    return { file: filePath.slice(0, idx), chunk: filePath.slice(idx + 2) };
}

// ── CopyButton ────────────────────────────────────────────────────────────────

function CopyButton({ text }: { text: string }) {
    const [copied, setCopied] = useState(false);
    const handle = () => {
        navigator.clipboard.writeText(text).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
        });
    };
    return (
        <button className={styles.copyBtn} onClick={handle} title="Copy">
            {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
    );
}

// ── CollapsibleSection ────────────────────────────────────────────────────────

interface CollapsibleSectionProps {
    title: string;
    content: string;
    defaultOpen?: boolean;
}

function CollapsibleSection({ title, content, defaultOpen = false }: CollapsibleSectionProps) {
    const [open, setOpen] = useState(defaultOpen);
    return (
        <div className={styles.collapsibleSection}>
            <button className={styles.collapsibleHeader} onClick={() => setOpen(o => !o)}>
                {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <span>{title}</span>
                <span className={styles.collapsibleHint}>
                    {open ? 'collapse' : `${content.length} chars`}
                </span>
            </button>
            {open && (
                <div className={styles.codeBlockWrapper}>
                    <CopyButton text={content} />
                    <pre className={styles.codeBlock}>{content}</pre>
                </div>
            )}
        </div>
    );
}

// ── Main Component ────────────────────────────────────────────────────────────

export default function AgentFlow() {
    const [allLogs, setAllLogs] = useState<AgentFlowLogEntry[]>([]);
    const [loading, setLoading] = useState(true);
    const [search, setSearch] = useState('');
    const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
    const [selectedEntryId, setSelectedEntryId] = useState<string | null>(null);
    const [expandedProjects, setExpandedProjects] = useState<Set<string>>(new Set());
    const [expandedRuns, setExpandedRuns] = useState<Set<string>>(new Set());
    const searchRef = useRef<HTMLInputElement>(null);

    // Load logs on mount
    useEffect(() => {
        const load = async () => {
            setLoading(true);
            try {
                const data = await logsApi.getAllAgentFlowLogs({ limit: 500 });
                setAllLogs(data.logs);
            } catch {
                setAllLogs([]);
            } finally {
                setLoading(false);
            }
        };
        load();
    }, []);

    // Restore localStorage state after logs are loaded
    useEffect(() => {
        if (allLogs.length === 0) return;
        try {
            const saved = localStorage.getItem(LS_KEY);
            if (saved) {
                const { projectId, entryId } = JSON.parse(saved) as {
                    projectId: string;
                    entryId: string;
                };
                setSelectedProjectId(projectId);
                setSelectedEntryId(entryId);
                setExpandedProjects(new Set([projectId]));
            }
        } catch { /* ignore */ }
    }, [allLogs]);

    // Group logs
    const projectGroups = useMemo(() => groupLogs(allLogs), [allLogs]);

    // Apply search filter to entry list
    const filteredGroups = useMemo((): ProjectGroup[] => {
        if (!search.trim()) return projectGroups;
        const q = search.toLowerCase();
        return projectGroups
            .map(pg => ({
                ...pg,
                runs: pg.runs
                    .map(rg => ({
                        ...rg,
                        entries: rg.entries.filter(e =>
                            (e.file_path ?? '').toLowerCase().includes(q) ||
                            e.agent_name.toLowerCase().includes(q) ||
                            (e.llm_provider ?? '').toLowerCase().includes(q) ||
                            e.prompt_content.toLowerCase().includes(q) ||
                            e.response_content.toLowerCase().includes(q)
                        ),
                    }))
                    .filter(rg => rg.entries.length > 0),
            }))
            .filter(pg => pg.runs.length > 0);
    }, [projectGroups, search]);

    // Persist selection to localStorage
    const selectEntry = useCallback((projectId: string, entryId: string) => {
        setSelectedProjectId(projectId);
        setSelectedEntryId(entryId);
        localStorage.setItem(LS_KEY, JSON.stringify({ projectId, entryId }));
    }, []);

    // Auto-expand first project / run when data loads
    useEffect(() => {
        if (filteredGroups.length === 0 || selectedProjectId) return;
        const first = filteredGroups[0];
        setExpandedProjects(new Set([first.projectId]));
        if (first.runs.length > 0) {
            const firstRunKey = `${first.projectId}::${first.runs[0].runKey}`;
            setExpandedRuns(new Set([firstRunKey]));
            if (first.runs[0].entries.length > 0) {
                selectEntry(first.projectId, first.runs[0].entries[0].id);
            }
        }
    }, [filteredGroups, selectedProjectId, selectEntry]);

    // Selected log
    const selectedLog = useMemo(
        () => allLogs.find(l => l.id === selectedEntryId) ?? null,
        [allLogs, selectedEntryId]
    );

    // Metrics from all logs (not filtered)
    const metrics = useMemo(() => {
        const timed = allLogs.filter(l => l.processing_time_ms != null);
        const avgTime = timed.length > 0
            ? Math.round(timed.reduce((s, l) => s + l.processing_time_ms!, 0) / timed.length)
            : null;

        const filePaths = new Set(
            allLogs
                .map(l => l.file_path)
                .filter((p): p is string => p != null && !p.startsWith('batch('))
        );

        const allTokens = allLogs.filter(
            l => l.tokens_prompt != null || l.tokens_completion != null
        );
        const totalTokens = allTokens.length > 0
            ? allLogs.reduce((s, l) => s + (l.tokens_prompt ?? 0) + (l.tokens_completion ?? 0), 0)
            : null;

        const providers = [...new Set(
            allLogs.map(l => l.llm_provider).filter((p): p is string => Boolean(p))
        )];

        return { avgTime, fileCount: filePaths.size, totalTokens, providers };
    }, [allLogs]);

    // Toggle helpers
    const toggleProject = (id: string) => {
        setExpandedProjects(prev => {
            const next = new Set(prev);
            if (next.has(id)) { next.delete(id); } else { next.add(id); }
            return next;
        });
    };

    const toggleRun = (key: string) => {
        setExpandedRuns(prev => {
            const next = new Set(prev);
            if (next.has(key)) { next.delete(key); } else { next.add(key); }
            return next;
        });
    };

    // Export
    const handleExport = () => {
        const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(allLogs, null, 2));
        const a = document.createElement('a');
        a.href = dataStr;
        a.download = 'agent_flow_logs.json';
        a.click();
    };

    // ── Render ────────────────────────────────────────────────────────────────

    return (
        <div className={styles.page}>
            {/* ── Top bar ─────────────────────────────────────────────────── */}
            <div className={styles.topBar}>
                <div className={styles.titleGroup}>
                    <Workflow size={20} />
                    <span className={styles.pageTitle}>Agent Flow Tracker</span>
                </div>
                <div className={styles.searchWrapper}>
                    <Search size={13} className={styles.searchIcon} />
                    <input
                        ref={searchRef}
                        type="text"
                        className={styles.searchInput}
                        placeholder="Search files, agents, content…"
                        value={search}
                        onChange={e => setSearch(e.target.value)}
                    />
                </div>
                <button className={styles.exportBtn} onClick={handleExport} title="Export all logs as JSON">
                    <Download size={14} />
                    Export
                </button>
            </div>

            {/* ── Metrics bar ─────────────────────────────────────────────── */}
            <div className={styles.metricsBar}>
                <div className={styles.metricChip}>
                    <Clock size={12} />
                    <span className={styles.metricLabel}>Avg Time</span>
                    <span className={styles.metricVal}>
                        {metrics.avgTime != null ? `${metrics.avgTime}ms` : '—'}
                    </span>
                </div>
                <div className={styles.metricDivider} />
                <div className={styles.metricChip}>
                    <FileText size={12} />
                    <span className={styles.metricLabel}>Files</span>
                    <span className={styles.metricVal}>{metrics.fileCount}</span>
                </div>
                <div className={styles.metricDivider} />
                <div className={styles.metricChip}>
                    <span className={styles.metricLabel}>Tokens</span>
                    <span className={styles.metricVal}>
                        {metrics.totalTokens != null ? metrics.totalTokens.toLocaleString() : '—'}
                    </span>
                </div>
                <div className={styles.metricDivider} />
                <div className={styles.metricChip}>
                    <span className={styles.metricLabel}>Providers</span>
                    <span className={styles.providerPills}>
                        {metrics.providers.map(p => (
                            <span
                                key={p}
                                className={styles.providerPill}
                                style={{ '--provider-color': providerColor(p) } as React.CSSProperties}
                            >
                                {p}
                            </span>
                        ))}
                        {metrics.providers.length === 0 && <span className={styles.metricVal}>—</span>}
                    </span>
                </div>
            </div>

            {/* ── 2-column layout ─────────────────────────────────────────── */}
            <div className={styles.layout}>
                {/* ── LEFT: project / run accordion ─────────────────────── */}
                <div className={styles.leftPanel}>
                    {loading && (
                        <div className={styles.loadingState}>
                            <Loader2 size={18} className={styles.spinner} />
                            <span>Loading logs…</span>
                        </div>
                    )}

                    {!loading && filteredGroups.length === 0 && (
                        <div className={styles.emptyState}>
                            <Info size={32} />
                            <p>No logs found.</p>
                            <p className={styles.emptyHint}>Run a snapshot to generate agent logs.</p>
                        </div>
                    )}

                    {filteredGroups.map(pg => (
                        <ProjectAccordion
                            key={pg.projectId}
                            pg={pg}
                            expanded={expandedProjects.has(pg.projectId)}
                            onToggle={() => toggleProject(pg.projectId)}
                            expandedRuns={expandedRuns}
                            onToggleRun={toggleRun}
                            selectedEntryId={selectedEntryId}
                            onSelectEntry={(entryId) => selectEntry(pg.projectId, entryId)}
                        />
                    ))}
                </div>

                {/* ── RIGHT: detail panel ───────────────────────────────── */}
                <div className={styles.rightPanel}>
                    {selectedLog
                        ? <DetailPanel log={selectedLog} />
                        : (
                            <div className={styles.emptyState}>
                                <FileText size={32} />
                                <p>Select an entry to view details.</p>
                            </div>
                        )
                    }
                </div>
            </div>
        </div>
    );
}

// ── ProjectAccordion ──────────────────────────────────────────────────────────

interface ProjectAccordionProps {
    pg: ProjectGroup;
    expanded: boolean;
    onToggle: () => void;
    expandedRuns: Set<string>;
    onToggleRun: (key: string) => void;
    selectedEntryId: string | null;
    onSelectEntry: (id: string) => void;
}

function ProjectAccordion({
    pg, expanded, onToggle, expandedRuns, onToggleRun, selectedEntryId, onSelectEntry
}: ProjectAccordionProps) {
    return (
        <div className={styles.projectAccordion}>
            <button className={styles.projectHeader} onClick={onToggle}>
                {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                <span className={styles.projectName}>{pg.projectName}</span>
                <span className={styles.projectCount}>{pg.totalEntries}</span>
            </button>
            {expanded && pg.runs.map(rg => {
                const runFullKey = `${pg.projectId}::${rg.runKey}`;
                return (
                    <RunAccordion
                        key={runFullKey}
                        rg={rg}
                        expanded={expandedRuns.has(runFullKey)}
                        onToggle={() => onToggleRun(runFullKey)}
                        selectedEntryId={selectedEntryId}
                        onSelectEntry={onSelectEntry}
                    />
                );
            })}
        </div>
    );
}

// ── RunAccordion ──────────────────────────────────────────────────────────────

interface RunAccordionProps {
    rg: RunGroup;
    expanded: boolean;
    onToggle: () => void;
    selectedEntryId: string | null;
    onSelectEntry: (id: string) => void;
}

function RunAccordion({ rg, expanded, onToggle, selectedEntryId, onSelectEntry }: RunAccordionProps) {
    return (
        <div className={styles.runGroup}>
            <button className={styles.runHeader} onClick={onToggle}>
                {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                <span className={styles.runLabel}>{rg.label}</span>
                <span className={styles.runMeta}>
                    <span className={styles.runFiles}>{rg.fileCount} files</span>
                    {rg.providers.map(p => (
                        <span
                            key={p}
                            className={styles.runProviderPill}
                            style={{ '--provider-color': PROVIDER_COLORS[p.toLowerCase()] ?? '#94a3b8' } as React.CSSProperties}
                        >
                            {p}
                        </span>
                    ))}
                </span>
            </button>
            {expanded && rg.entries.map(entry => (
                <EntryRow
                    key={entry.id}
                    entry={entry}
                    active={selectedEntryId === entry.id}
                    onSelect={() => onSelectEntry(entry.id)}
                />
            ))}
        </div>
    );
}

// ── EntryRow ──────────────────────────────────────────────────────────────────

interface EntryRowProps {
    entry: AgentFlowLogEntry;
    active: boolean;
    onSelect: () => void;
}

function EntryRow({ entry, active, onSelect }: EntryRowProps) {
    const { file, chunk } = chunkParts(entry.file_path);
    const displayName = file
        ? file.split('/').pop() ?? file
        : entry.agent_name;

    return (
        <button
            className={`${styles.entryRow} ${active ? styles.entryRowActive : ''}`}
            onClick={onSelect}
        >
            <span className={`${styles.agentBadge} ${agentBadgeClass(entry.agent_name)}`}>
                {entry.agent_name.replace('Generator', 'Gen').replace('Analyzer', 'Anlzr')}
            </span>
            <span className={styles.entryFile} title={entry.file_path ?? ''}>
                {displayName}
                {chunk && <span className={styles.chunkBadge}>{chunk}</span>}
            </span>
            {entry.processing_time_ms != null && (
                <span className={styles.entryDuration}>
                    {Math.round(entry.processing_time_ms)}ms
                </span>
            )}
        </button>
    );
}

// ── DetailPanel ───────────────────────────────────────────────────────────────

function DetailPanel({ log }: { log: AgentFlowLogEntry }) {
    const { file, chunk } = chunkParts(log.file_path);

    return (
        <div className={styles.detailPanel}>
            {/* Header */}
            <div className={styles.detailHeader}>
                <div className={styles.detailTitle}>
                    <span className={`${styles.agentBadge} ${agentBadgeClass(log.agent_name)}`}>
                        {log.agent_name}
                    </span>
                    {file && (
                        <span className={styles.detailFilePath}>
                            {file}
                            {chunk && <span className={styles.chunkBadge}>{chunk}</span>}
                        </span>
                    )}
                </div>
            </div>

            {/* Metrics row */}
            <div className={styles.detailMetrics}>
                {log.processing_time_ms != null && (
                    <span className={styles.detailChip}>
                        <Clock size={11} />
                        {Math.round(log.processing_time_ms)}ms
                    </span>
                )}
                {(log.tokens_prompt != null || log.tokens_completion != null) && (
                    <span className={styles.detailChip}>
                        {log.tokens_prompt ?? 0} / {log.tokens_completion ?? 0} tokens
                    </span>
                )}
                {log.llm_provider && (
                    <span
                        className={styles.detailProviderPill}
                        style={{ '--provider-color': providerColor(log.llm_provider) } as React.CSSProperties}
                    >
                        {log.llm_provider}
                        {log.llm_model && (
                            <span className={styles.detailModel}>
                                {log.llm_model.split('/').pop()}
                            </span>
                        )}
                    </span>
                )}
                <span className={styles.detailTimestamp}>
                    {new Date(log.created_at).toLocaleString()}
                </span>
            </div>

            {/* Prompt */}
            <CollapsibleSection
                title="Prompt"
                content={log.prompt_content}
                defaultOpen={log.prompt_content.length <= 500}
            />

            {/* Response — expanded by default */}
            <CollapsibleSection
                title="Response"
                content={log.response_content}
                defaultOpen
            />
        </div>
    );
}
