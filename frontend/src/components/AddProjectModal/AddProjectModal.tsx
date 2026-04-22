/**
 * Add Project Modal
 *
 * Form for registering a new project with a built-in
 * directory browser powered by the backend API.
 */

import { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
    X,
    FolderOpen,
    ChevronRight,
    ChevronUp,
    Loader2,
} from 'lucide-react';
import { directoriesApi, projectsApi } from '../../services/api';
import type { DirectoryEntry } from '../../types';
import styles from './AddProjectModal.module.css';

interface AddProjectModalProps {
    isOpen: boolean;
    onClose: () => void;
    onProjectAdded: () => void;
}

export default function AddProjectModal({ isOpen, onClose, onProjectAdded }: AddProjectModalProps) {
    const [name, setName] = useState('');
    const [rootPath, setRootPath] = useState('');
    const [description, setDescription] = useState('');
    const [techStack, setTechStack] = useState('');
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState('');

    // Directory browser state
    const [showBrowser, setShowBrowser] = useState(false);
    const [directories, setDirectories] = useState<DirectoryEntry[]>([]);
    const [currentPath, setCurrentPath] = useState('');
    const [parentPath, setParentPath] = useState<string | null>(null);
    const [loadingDirs, setLoadingDirs] = useState(false);

    const browseTo = async (path?: string) => {
        setLoadingDirs(true);
        try {
            const data = await directoriesApi.browse(path);
            setDirectories(data.entries);
            setCurrentPath(data.current_path);
            setParentPath(data.parent_path);
        } catch {
            setError('Failed to browse directories');
        } finally {
            setLoadingDirs(false);
        }
    };

    const openBrowser = () => {
        setShowBrowser(true);
        browseTo(rootPath || undefined);
    };

    const selectDirectory = (path: string) => {
        setRootPath(path);
        setShowBrowser(false);
        // Auto-fill name from folder name
        if (!name) {
            const folderName = path.split('\\').pop() || path.split('/').pop() || '';
            setName(folderName);
        }
    };

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!name.trim() || !rootPath.trim()) return;

        setSubmitting(true);
        setError('');
        try {
            await projectsApi.create({
                name: name.trim(),
                root_path: rootPath.trim(),
                description: description.trim() || undefined,
                tech_stack: techStack.trim() || undefined,
            });
            onProjectAdded();
            onClose();
            // Reset form
            setName(''); setRootPath(''); setDescription(''); setTechStack('');
        } catch (err: unknown) {
            const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail || 'Failed to create project';
            setError(msg);
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <AnimatePresence>
            {isOpen && (
                <>
                    {/* Backdrop */}
                    <motion.div
                        className={styles.backdrop}
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0 }}
                        onClick={onClose}
                    />

                    {/* Centering wrapper — not animated, avoids framer transform conflict */}
                    <div className={styles.modalWrap}>
                        {/* Modal box — animated */}
                        <motion.div
                            className={styles.modal}
                            initial={{ opacity: 0, scale: 0.94, y: 16 }}
                            animate={{ opacity: 1, scale: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.94, y: 16 }}
                            transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                        >
                            <div className={styles.header}>
                                <h2>Register New Project</h2>
                                <button className={styles.closeBtn} onClick={onClose}>
                                    <X size={18} />
                                </button>
                            </div>

                            <form id="add-project-form" onSubmit={handleSubmit} className={styles.form}>
                                {/* Project Name */}
                                <div className={styles.field}>
                                    <label htmlFor="project-name">Project Name</label>
                                    <input
                                        id="project-name"
                                        className="input"
                                        type="text"
                                        placeholder="My Awesome Project"
                                        value={name}
                                        onChange={(e) => setName(e.target.value)}
                                        required
                                    />
                                </div>

                                {/* Root Path with Browser */}
                                <div className={styles.field}>
                                    <label htmlFor="root-path">Project Directory</label>
                                    <div className={styles.pathInput}>
                                        <input
                                            id="root-path"
                                            className="input"
                                            type="text"
                                            placeholder="C:\path\to\project"
                                            value={rootPath}
                                            onChange={(e) => setRootPath(e.target.value)}
                                            required
                                        />
                                        <button
                                            type="button"
                                            className="btn btn-secondary"
                                            onClick={openBrowser}
                                        >
                                            <FolderOpen size={14} />
                                            Browse
                                        </button>
                                    </div>
                                </div>

                                {/* Directory Browser */}
                                <AnimatePresence>
                                    {showBrowser && (
                                        <motion.div
                                            className={styles.browser}
                                            initial={{ height: 0, opacity: 0 }}
                                            animate={{ height: 'auto', opacity: 1 }}
                                            exit={{ height: 0, opacity: 0 }}
                                        >
                                            <div className={styles.browserHeader}>
                                                <span className={styles.browserPath}>
                                                    {currentPath || 'Drives'}
                                                </span>
                                                {parentPath !== null && (
                                                    <button
                                                        type="button"
                                                        className={styles.upBtn}
                                                        onClick={() => browseTo(parentPath || undefined)}
                                                    >
                                                        <ChevronUp size={14} /> Up
                                                    </button>
                                                )}
                                            </div>
                                            <div className={styles.browserList}>
                                                {loadingDirs ? (
                                                    <div className={styles.browserLoading}>
                                                        <Loader2 size={16} className={styles.spinner} />
                                                    </div>
                                                ) : directories.length === 0 ? (
                                                    <p className={styles.emptyMsg}>No subdirectories</p>
                                                ) : (
                                                    directories.map((dir) => (
                                                        <div key={dir.path} className={styles.dirRow}>
                                                            <button
                                                                type="button"
                                                                className={styles.dirBtn}
                                                                onClick={() => selectDirectory(dir.path)}
                                                            >
                                                                <FolderOpen size={14} />
                                                                {dir.name}
                                                            </button>
                                                            {dir.has_children && (
                                                                <button
                                                                    type="button"
                                                                    className={styles.expandBtn}
                                                                    onClick={() => browseTo(dir.path)}
                                                                >
                                                                    <ChevronRight size={14} />
                                                                </button>
                                                            )}
                                                        </div>
                                                    ))
                                                )}
                                            </div>
                                            {currentPath && (
                                                <button
                                                    type="button"
                                                    className={styles.selectCurrentBtn}
                                                    onClick={() => selectDirectory(currentPath)}
                                                >
                                                    ✓ Select "{currentPath.split('\\').pop() || currentPath}"
                                                </button>
                                            )}
                                        </motion.div>
                                    )}
                                </AnimatePresence>

                                {/* Description */}
                                <div className={styles.field}>
                                    <label htmlFor="description">Description (optional)</label>
                                    <input
                                        id="description"
                                        className="input"
                                        type="text"
                                        placeholder="Brief project description"
                                        value={description}
                                        onChange={(e) => setDescription(e.target.value)}
                                    />
                                </div>

                                {/* Tech Stack */}
                                <div className={styles.field}>
                                    <label htmlFor="tech-stack">Tech Stack (optional)</label>
                                    <input
                                        id="tech-stack"
                                        className="input"
                                        type="text"
                                        placeholder="e.g. React, FastAPI, PostgreSQL"
                                        value={techStack}
                                        onChange={(e) => setTechStack(e.target.value)}
                                    />
                                </div>

                                {/* Error */}
                                {error && <p className={styles.error}>{error}</p>}
                            </form>

                            {/* Actions — outside form, always visible at bottom */}
                            <div className={styles.actions}>
                                <button type="button" className="btn btn-secondary" onClick={onClose}>
                                    Cancel
                                </button>
                                <motion.button
                                    type="submit"
                                    form="add-project-form"
                                    className="btn btn-primary"
                                    disabled={submitting || !name.trim() || !rootPath.trim()}
                                    whileHover={{ scale: 1.02 }}
                                    whileTap={{ scale: 0.98 }}
                                >
                                    {submitting ? <Loader2 size={14} className={styles.spinner} /> : null}
                                    Register Project
                                </motion.button>
                            </div>
                        </motion.div>
                    </div>
                </>
            )}
        </AnimatePresence>
    );
}
