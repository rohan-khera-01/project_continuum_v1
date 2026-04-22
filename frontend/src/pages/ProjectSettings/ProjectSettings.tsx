/**
 * ProjectSettings Page — Ignore Rules & Parser Heuristics
 *
 * Allows users to view and edit per-project ignore rules and parser heuristics.
 */

import { useState, useRef, useEffect, useCallback } from 'react';
import {
    Settings,
    FolderOpen,
    Trash2,
    Plus,
    Save,
    Loader2,
    CheckCircle,
    AlertCircle,
    ChevronUp,
    X,
    FileCode,
    Cpu,
    FlaskConical,
    EyeOff,
    RefreshCw,
} from 'lucide-react';
import { directoriesApi, projectsApi, snapshotsApi } from '../../services/api';
import type { IgnoreRule, ParserConfig, ParserConfigItem, ParserConfigUpdate } from '../../types';
import type { DirectoryEntry } from '../../types';
import styles from './ProjectSettings.module.css';

// ── Types ─────────────────────────────────────────────────────────────────

interface EditableRule extends IgnoreRule {
    _id: string; // local key for React
}

interface ProjectSettingsProps {
    projectId: string;
    initialRules: IgnoreRule[];
    initialParserConfig?: ParserConfig;
    onRefresh?: () => void;
}

// ── Helpers ───────────────────────────────────────────────────────────────

let _idCounter = 0;
function nextId(): string {
    return `rule-${++_idCounter}`;
}

function toEditable(rules: IgnoreRule[]): EditableRule[] {
    return rules.map(r => ({ ...r, _id: nextId() }));
}

// ── Browse Popover (inline directory picker) ──────────────────────────────

interface BrowsePopoverProps {
    anchorRef: React.RefObject<HTMLButtonElement | null>;
    onSelect: (path: string, isDir: boolean) => void;
    onClose: () => void;
}

function BrowsePopover({ anchorRef, onSelect, onClose }: BrowsePopoverProps) {
    const [entries, setEntries] = useState<DirectoryEntry[]>([]);
    const [currentPath, setCurrentPath] = useState('');
    const [parentPath, setParentPath] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);
    const popoverRef = useRef<HTMLDivElement>(null);

    const browseTo = useCallback(async (path?: string) => {
        setLoading(true);
        try {
            const data = await directoriesApi.browse(path);
            setEntries(data.entries);
            setCurrentPath(data.current_path);
            setParentPath(data.parent_path);
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => { browseTo(undefined); }, [browseTo]);

    const [style, setStyle] = useState<React.CSSProperties>({});
    useEffect(() => {
        if (!anchorRef.current) return;
        const rect = anchorRef.current.getBoundingClientRect();
        const spaceBelow = window.innerHeight - rect.bottom;
        const top = spaceBelow > 380 ? rect.bottom + 6 : rect.top - 380 - 6;
        setStyle({
            top: Math.max(8, top),
            left: Math.min(rect.left, window.innerWidth - 356),
        });
    }, [anchorRef]);

    useEffect(() => {
        const handler = (e: MouseEvent) => {
            if (
                popoverRef.current &&
                !popoverRef.current.contains(e.target as Node) &&
                !anchorRef.current?.contains(e.target as Node)
            ) {
                onClose();
            }
        };
        document.addEventListener('mousedown', handler);
        return () => document.removeEventListener('mousedown', handler);
    }, [anchorRef, onClose]);

    const dirs = entries.filter(e => e.is_dir);
    const files = entries.filter(e => !e.is_dir);

    return (
        <div ref={popoverRef} className={styles.browsePopover} style={style}>
            <div className={styles.browsePopoverHeader}>
                <span className={styles.browseCurrentPath} title={currentPath}>
                    {currentPath || 'Select…'}
                </span>
                <button className={styles.browseCloseBtn} onClick={onClose} title="Close">
                    <X size={13} />
                </button>
            </div>

            <div className={styles.browseList}>
                {loading && (
                    <div className={styles.browseLoading}>
                        <Loader2 size={14} className={styles.spin} />
                        Browsing…
                    </div>
                )}

                {!loading && (
                    <>
                        {parentPath !== null && (
                            <button
                                className={styles.browseParentBtn}
                                onClick={() => browseTo(parentPath)}
                            >
                                <ChevronUp size={13} />
                                ..  (up one level)
                            </button>
                        )}

                        {currentPath && (
                            <button
                                className={styles.browseSelectBtn}
                                onClick={() => onSelect(currentPath, true)}
                            >
                                <FolderOpen size={12} />
                                Use this folder: <code style={{ marginLeft: 4 }}>{currentPath.split(/[/\\]/).pop()}/</code>
                            </button>
                        )}

                        {dirs.map(entry => (
                            <div
                                key={entry.path}
                                className={styles.browseItem}
                                onClick={() => entry.has_children ? browseTo(entry.path) : onSelect(entry.path, true)}
                            >
                                <FolderOpen size={13} className={styles.browseItemIcon} />
                                <span className={styles.browseItemName}>{entry.name}</span>
                            </div>
                        ))}

                        {files.slice(0, 20).map(entry => (
                            <div
                                key={entry.path}
                                className={styles.browseItem}
                                onClick={() => onSelect(entry.path, false)}
                            >
                                <span className={styles.browseItemIcon} style={{ width: 13 }} />
                                <span className={styles.browseItemName}>{entry.name}</span>
                            </div>
                        ))}
                    </>
                )}
            </div>
        </div>
    );
}

// ── Parser Heuristics Section ─────────────────────────────────────────────

interface ParserSectionProps {
    title: string;
    icon: React.ReactNode;
    items: ParserConfigItem[];
    onAdd: (val: string) => void;
    onRemove: (val: string) => void;
    onBrowse?: () => void;
    browseRef?: (el: HTMLButtonElement | null) => void;
    showDirs?: boolean; // if true, browse shows dirs only
}

function ParserSection({ title, icon, items, onAdd, onRemove, onBrowse, browseRef, showDirs }: ParserSectionProps) {
    const [inputValue, setInputValue] = useState('');
    const [showMissing, setShowMissing] = useState(false);

    const handleAdd = (val?: string) => {
        const v = (val ?? inputValue).trim();
        if (v) {
            onAdd(v);
            setInputValue('');
        }
    };

    // Split visible vs hidden-missing
    const visibleItems = showMissing ? items : items.filter(i => i.exists || i.source === 'custom');
    const hiddenCount = items.length - visibleItems.length;

    return (
        <div className={styles.parserSection}>
            <div className={styles.parserSectionTitle}>
                {icon} {title}
            </div>
            <div className={styles.tagList}>
                {visibleItems.map(item => (
                    <div
                        key={item.value}
                        className={`${styles.tag} ${item.source === 'default' ? styles.tagDefault : styles.tagCustom} ${!item.exists ? styles.tagMissing : ''}`}
                        title={!item.exists ? 'Not found on disk' : 'Exists on disk'}
                    >
                        <span className={styles.tagValue}>{item.value}</span>
                        {item.exists
                            ? <span className={styles.badgeExists}>FOUND</span>
                            : <span className={styles.badgeMissing}>MISSING</span>
                        }
                        <button
                            className={styles.tagRemove}
                            onClick={() => onRemove(item.value)}
                            title="Remove"
                        >
                            <X size={10} />
                        </button>
                    </div>
                ))}

                {hiddenCount > 0 && (
                    <button
                        className={styles.tagShowMore}
                        onClick={() => setShowMissing(true)}
                        title="Show missing default items"
                    >
                        +{hiddenCount} not found
                    </button>
                )}
                {showMissing && hiddenCount > 0 && (
                    <button
                        className={styles.tagShowMore}
                        onClick={() => setShowMissing(false)}
                    >
                        Hide missing
                    </button>
                )}
            </div>
            <div className={styles.tagAddRow}>
                {onBrowse && (
                    <button
                        ref={browseRef}
                        className={styles.browseBtn}
                        onClick={onBrowse}
                        title={showDirs ? 'Browse directories' : 'Browse files'}
                    >
                        <FolderOpen size={11} /> Browse
                    </button>
                )}
                <input
                    className={styles.tagInput}
                    placeholder="Add item..."
                    value={inputValue}
                    onChange={e => setInputValue(e.target.value)}
                    onKeyDown={e => e.key === 'Enter' && handleAdd()}
                />
                <button className={styles.tagAddBtn} onClick={() => handleAdd()}>
                    <Plus size={12} />
                </button>
            </div>
        </div>
    );
}

// ── Main Component ────────────────────────────────────────────────────────

export default function ProjectSettings({
    projectId,
    initialRules,
    initialParserConfig,
    onRefresh
}: ProjectSettingsProps) {
    const [rules, setRules] = useState<EditableRule[]>(() => toEditable(initialRules));
    const [parserConfig, setParserConfig] = useState<ParserConfig | undefined>(initialParserConfig);
    
    const [saving, setSaving] = useState(false);
    const [saved, setSaved] = useState(false);
    const [retriggering, setRetriggering] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const [browseRowId, setBrowseRowId] = useState<string | null>(null);
    const browseButtonRefs = useRef<Map<string, HTMLButtonElement | null>>(new Map());

    // ── Browse state for parser sections ─────────────────────────────────────
    const [parserBrowseKey, setParserBrowseKey] = useState<string | null>(null); // 'core_dirs'|'test_dirs'|'ignore_dirs'|'entry_points'
    const parserBrowseBtnRefs = useRef<Map<string, HTMLButtonElement | null>>(new Map());

    useEffect(() => {
        setRules(toEditable(initialRules));
    }, [initialRules]);

    useEffect(() => {
        setParserConfig(initialParserConfig);
    }, [initialParserConfig]);

    // ── Rule mutations ────────────────────────────────────────────────────

    const addRule = () => {
        setRules(prev => [...prev, { _id: nextId(), pattern: '', skip_snapshot: true, skip_graph: false, source: 'user' }]);
        setSaved(false);
    };

    const deleteRule = (id: string) => {
        setRules(prev => prev.filter(r => r._id !== id));
        setSaved(false);
    };

    const updateRule = (id: string, patch: Partial<Omit<EditableRule, '_id'>>) => {
        setRules(prev => prev.map(r => {
            if (r._id !== id) return r;
            const updated = { ...r, ...patch };
            if (patch.skip_graph === true) updated.skip_snapshot = true;
            return updated;
        }));
        setSaved(false);
    };

    // ── Parser mutations ──────────────────────────────────────────────────

    const updateParserList = (key: keyof ParserConfig, val: string, action: 'add' | 'remove') => {
        if (!parserConfig) return;
        setSaved(false);
        setParserConfig(prev => {
            if (!prev) return prev;
            const currentList = prev[key];
            let newList;
            if (action === 'add') {
                if (currentList.some(i => i.value === val)) return prev;
                newList = [...currentList, { value: val, source: 'custom', exists: true }];
            } else {
                newList = currentList.filter(i => i.value !== val);
            }
            return { ...prev, [key]: newList };
        });
    };

    const handleBrowseSelect = (ruleId: string, path: string, isDir: boolean) => {
        const normalized = path.replace(/\\/g, '/');
        const pattern = isDir ? (normalized.endsWith('/**') ? normalized : `${normalized}/**`) : normalized;
        updateRule(ruleId, { pattern });
        setBrowseRowId(null);
    };

    const handleParserBrowseSelect = (path: string, isDir: boolean) => {
        if (!parserBrowseKey) return;
        const normalized = path.replace(/\\/g, '/');
        // For dirs, use just the folder name (last segment) since parser_config stores relative dir names
        const segment = normalized.split(/[\\/]/).filter(Boolean).pop() ?? normalized;
        const val = (isDir || parserBrowseKey !== 'entry_points') ? segment : normalized.split(/[\\/]/).pop() ?? normalized;
        updateParserList(parserBrowseKey as keyof ParserConfig, val, 'add');
        setParserBrowseKey(null);
    };

    // ── Save Logic ────────────────────────────────────────────────────────

    const handleSave = async (andRetrigger = false) => {
        setSaving(true);
        setError(null);
        setSaved(false);
        if (andRetrigger) setRetriggering(true);

        try {
            // 1. Save Ignore Rules
            const rulesPayload: IgnoreRule[] = rules.map(({ _id: _ignored, ...rest }) => rest);
            await projectsApi.saveIgnoreRules(projectId, rulesPayload);

            // 2. Save Parser Config if present
            if (parserConfig) {
                const configPayload: ParserConfigUpdate = {
                    entry_points: parserConfig.entry_points.map(i => i.value),
                    core_dirs: parserConfig.core_dirs.map(i => i.value),
                    test_dirs: parserConfig.test_dirs.map(i => i.value),
                    ignore_dirs: parserConfig.ignore_dirs.map(i => i.value),
                };
                await projectsApi.updateParserConfig(projectId, configPayload);
            }

            setSaved(true);
            
            // 3. Optional Retrigger
            if (andRetrigger) {
                await snapshotsApi.trigger(projectId);
                // Redirect to project detail or just show success
                if (onRefresh) onRefresh();
            }
        } catch (err: unknown) {
            const detail = (err as { response?: { data?: { detail?: string } } })
                ?.response?.data?.detail ?? 'Failed to save settings.';
            setError(detail);
        } finally {
            setSaving(false);
            setRetriggering(false);
        }
    };

    const activeBrowseAnchor = browseRowId !== null
        ? { current: browseButtonRefs.current.get(browseRowId) ?? null }
        : null;

    return (
        <div className={styles.container}>
            {/* Ignore Rules Section */}
            <div className={styles.card}>
                <div className={styles.header}>
                    <div className={styles.titleRow}>
                        <Settings size={18} className={styles.settingsIcon} />
                        <h2>Ignore Rules</h2>
                    </div>
                    <p className={styles.subtitle}>
                        Rules control which files are excluded from analysis. 
                        Default rules are pre-populated; you can add your own.
                    </p>
                </div>

                <div className={styles.legend}>
                    <span className={styles.legendLabel}>Legend</span>
                    <span className={styles.legendItem}>
                        <span className={styles.badgeDefault}>default</span> pre-populated
                    </span>
                    <span className={styles.legendItem}>
                        <span className={styles.badgeUser}>custom</span> added by you
                    </span>
                </div>

                <div className={styles.tableWrapper}>
                    <table className={styles.table}>
                        <thead>
                            <tr>
                                <th style={{ width: 80 }}>Source</th>
                                <th>Pattern</th>
                                <th className={styles.thCenter} style={{ width: 100 }}>Skip LLM</th>
                                <th className={styles.thCenter} style={{ width: 100 }}>Skip Graph</th>
                                <th style={{ width: 40 }}></th>
                            </tr>
                        </thead>
                        <tbody>
                            {rules.length === 0 && (
                                <tr>
                                    <td colSpan={5} style={{ textAlign: 'center', padding: '2rem', color: 'var(--color-text-muted)' }}>
                                        No rules yet.
                                    </td>
                                </tr>
                            )}
                            {rules.map(rule => (
                                <tr key={rule._id}>
                                    <td className={styles.sourceCell}>
                                        <span className={rule.source === 'default' ? styles.badgeDefault : styles.badgeUser}>
                                            {rule.source}
                                        </span>
                                    </td>
                                    <td>
                                        <div className={styles.patternCell}>
                                            <button
                                                ref={el => { browseButtonRefs.current.set(rule._id, el); }}
                                                className={styles.browseBtn}
                                                onClick={() => setBrowseRowId(prev => prev === rule._id ? null : rule._id)}
                                            >
                                                <FolderOpen size={11} /> Browse
                                            </button>
                                            <input
                                                className={styles.patternInput}
                                                value={rule.pattern}
                                                onChange={e => updateRule(rule._id, { pattern: e.target.value })}
                                            />
                                        </div>
                                    </td>
                                    <td className={styles.tdCenter}>
                                        <input className={styles.checkbox} type="checkbox" checked={rule.skip_snapshot} disabled={rule.skip_graph} onChange={e => updateRule(rule._id, { skip_snapshot: e.target.checked })} />
                                    </td>
                                    <td className={styles.tdCenter}>
                                        <input className={styles.checkbox} type="checkbox" checked={rule.skip_graph} onChange={e => updateRule(rule._id, { skip_graph: e.target.checked })} />
                                    </td>
                                    <td className={styles.tdCenter}>
                                        <button className={styles.deleteBtn} onClick={() => deleteRule(rule._id)}><Trash2 size={13} /></button>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>

                <div className={styles.footer}>
                    <button className={styles.addRuleBtn} onClick={addRule}><Plus size={14} /> Add Rule</button>
                </div>
            </div>

            {/* Parser Heuristics Section */}
            {parserConfig && (
                <div className={styles.card}>
                    <div className={styles.header}>
                        <div className={styles.titleRow}>
                            <Cpu size={18} className={styles.settingsIcon} />
                            <h2>Parser Heuristics</h2>
                        </div>
                        <p className={styles.subtitle}>
                            Fine-tune how the parser identifies core code, entry points, and test files. 
                            Labels show if the directory/file exists on disk.
                        </p>
                    </div>

                    <div className={styles.parserGrid}>
                        <ParserSection 
                            title="Entry Points" 
                            icon={<FileCode size={14} />} 
                            items={parserConfig.entry_points}
                            onAdd={val => updateParserList('entry_points', val, 'add')}
                            onRemove={val => updateParserList('entry_points', val, 'remove')}
                            onBrowse={() => setParserBrowseKey(prev => prev === 'entry_points' ? null : 'entry_points')}
                            browseRef={el => { parserBrowseBtnRefs.current.set('entry_points', el); }}
                        />
                        <ParserSection 
                            title="Core Dirs" 
                            icon={<FolderOpen size={14} />} 
                            items={parserConfig.core_dirs}
                            onAdd={val => updateParserList('core_dirs', val, 'add')}
                            onRemove={val => updateParserList('core_dirs', val, 'remove')}
                            onBrowse={() => setParserBrowseKey(prev => prev === 'core_dirs' ? null : 'core_dirs')}
                            browseRef={el => { parserBrowseBtnRefs.current.set('core_dirs', el); }}
                            showDirs
                        />
                        <ParserSection 
                            title="Test Dirs" 
                            icon={<FlaskConical size={14} />} 
                            items={parserConfig.test_dirs}
                            onAdd={val => updateParserList('test_dirs', val, 'add')}
                            onRemove={val => updateParserList('test_dirs', val, 'remove')}
                            onBrowse={() => setParserBrowseKey(prev => prev === 'test_dirs' ? null : 'test_dirs')}
                            browseRef={el => { parserBrowseBtnRefs.current.set('test_dirs', el); }}
                            showDirs
                        />
                        <ParserSection 
                            title="Hard Ignore" 
                            icon={<EyeOff size={14} />} 
                            items={parserConfig.ignore_dirs}
                            onAdd={val => updateParserList('ignore_dirs', val, 'add')}
                            onRemove={val => updateParserList('ignore_dirs', val, 'remove')}
                            onBrowse={() => setParserBrowseKey(prev => prev === 'ignore_dirs' ? null : 'ignore_dirs')}
                            browseRef={el => { parserBrowseBtnRefs.current.set('ignore_dirs', el); }}
                            showDirs
                        />
                    </div>
                </div>
            )}

            {/* Global Actions */}
            <div className={styles.footer} style={{ justifyContent: 'flex-end', gap: '1rem' }}>
                <button
                    className={styles.retriggerBtn}
                    onClick={() => handleSave(true)}
                    disabled={saving}
                >
                    {retriggering 
                        ? <><Loader2 size={13} className={styles.spin} /> Retriggering…</>
                        : <><RefreshCw size={13} /> Save & Retrigger Snapshot</>
                    }
                </button>
                <button
                    className={styles.saveBtn}
                    onClick={() => handleSave(false)}
                    disabled={saving}
                >
                    {saving && !retriggering
                        ? <><Loader2 size={13} className={styles.spin} /> Saving…</>
                        : <><Save size={13} /> Save Settings</>
                    }
                </button>
            </div>

            {saved && (
                <div className={styles.successBanner}>
                    <CheckCircle size={16} className={styles.successIcon} />
                    <p>Settings saved successfully.</p>
                </div>
            )}

            {error && (
                <div className={styles.errorBanner}>
                    <AlertCircle size={15} />
                    {error}
                </div>
            )}

            {browseRowId !== null && activeBrowseAnchor && (
                <BrowsePopover
                    anchorRef={activeBrowseAnchor as React.RefObject<HTMLButtonElement | null>}
                    onSelect={(path, isDir) => handleBrowseSelect(browseRowId, path, isDir)}
                    onClose={() => setBrowseRowId(null)}
                />
            )}

            {parserBrowseKey !== null && (
                <BrowsePopover
                    anchorRef={{ current: parserBrowseBtnRefs.current.get(parserBrowseKey) ?? null }}
                    onSelect={handleParserBrowseSelect}
                    onClose={() => setParserBrowseKey(null)}
                />
            )}
        </div>
    );
}
