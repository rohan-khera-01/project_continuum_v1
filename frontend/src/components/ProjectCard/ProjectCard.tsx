/**
 * Project Card Component
 *
 * Animated card that displays a project's status, metadata,
 * and quick actions. Features status-dependent glow effects,
 * hover animations, and contextual controls.
 */

import { motion } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
    FolderOpen,
    Clock,
    Camera,
    Play,
    MoreHorizontal,
    Trash2,
    Archive,
    Moon,
    Zap,
} from 'lucide-react';
import type { Project, ProjectStatus } from '../../types';
import styles from './ProjectCard.module.css';
import { useState } from 'react';
import SnapshotProgress from '../SnapshotProgress/SnapshotProgress';

interface ProjectCardProps {
    project: Project;
    onResume: (id: string) => void;
    onSnapshot: (id: string) => void;
    onStatusChange: (id: string, status: ProjectStatus) => void;
    onDelete: (id: string) => void;
    showProgress: boolean;
    onSnapshotComplete: (id: string) => void;
}

export default function ProjectCard({
    project,
    onResume,
    onSnapshot,
    onStatusChange,
    onDelete,
    showProgress,
    onSnapshotComplete,
}: ProjectCardProps) {
    const navigate = useNavigate();
    const [showMenu, setShowMenu] = useState(false);

    const handleSnapshot = (e: React.MouseEvent) => {
        e.stopPropagation();
        onSnapshot(project.id);
    };

    const statusConfig = {
        active: {
            icon: <Zap size={14} />,
            label: 'Active',
            className: styles.statusActive,
            badgeClass: 'badge badge-active',
        },
        dormant: {
            icon: <Moon size={14} />,
            label: 'Dormant',
            className: styles.statusDormant,
            badgeClass: 'badge badge-dormant',
        },
        archived: {
            icon: <Archive size={14} />,
            label: 'Archived',
            className: styles.statusArchived,
            badgeClass: 'badge badge-archived',
        },
    };

    const config = statusConfig[project.status];

    const timeAgo = (dateStr: string) => {
        const diff = Date.now() - new Date(dateStr).getTime();
        const days = Math.floor(diff / (1000 * 60 * 60 * 24));
        if (days === 0) return 'Today';
        if (days === 1) return 'Yesterday';
        if (days < 30) return `${days}d ago`;
        const months = Math.floor(days / 30);
        return `${months}mo ago`;
    };

    return (
        <motion.div
            className={`${styles.card} ${config.className}`}
            layout
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10, scale: 0.95 }}
            whileHover={{ y: -4, scale: 1.01 }}
            transition={{ type: 'spring', stiffness: 300, damping: 25 }}
            onClick={() => navigate(`/project/${project.id}`)}
        >
            {/* Status Glow Effect */}
            <div className={styles.glowEffect} />

            {/* Card Header */}
            <div className={styles.cardHeader}>
                <div className={styles.titleRow}>
                    <FolderOpen size={18} className={styles.folderIcon} />
                    <h3 className={styles.title}>{project.name}</h3>
                </div>
                <div className={styles.headerActions}>
                    <span className={config.badgeClass}>
                        <span className={`status-dot status-dot-${project.status}`} />
                        {config.label}
                    </span>
                    <div className={styles.menuWrapper}>
                        <button
                            className={styles.menuBtn}
                            onClick={(e) => {
                                e.stopPropagation();
                                setShowMenu(!showMenu);
                            }}
                        >
                            <MoreHorizontal size={16} />
                        </button>
                        {showMenu && (
                            <motion.div
                                className={styles.dropdown}
                                initial={{ opacity: 0, scale: 0.9, y: -8 }}
                                animate={{ opacity: 1, scale: 1, y: 0 }}
                                exit={{ opacity: 0, scale: 0.9 }}
                            >
                                {project.status !== 'active' && (
                                    <button
                                        onClick={(e) => { e.stopPropagation(); onStatusChange(project.id, 'active'); setShowMenu(false); }}
                                    >
                                        <Zap size={14} /> Set Active
                                    </button>
                                )}
                                {project.status !== 'dormant' && (
                                    <button
                                        onClick={(e) => { e.stopPropagation(); onStatusChange(project.id, 'dormant'); setShowMenu(false); }}
                                    >
                                        <Moon size={14} /> Set Dormant
                                    </button>
                                )}
                                {project.status !== 'archived' && (
                                    <button
                                        onClick={(e) => { e.stopPropagation(); onStatusChange(project.id, 'archived'); setShowMenu(false); }}
                                    >
                                        <Archive size={14} /> Archive
                                    </button>
                                )}
                                <div className={styles.divider} />
                                <button
                                    className={styles.dangerItem}
                                    onClick={(e) => { e.stopPropagation(); onDelete(project.id); setShowMenu(false); }}
                                >
                                    <Trash2 size={14} /> Delete
                                </button>
                            </motion.div>
                        )}
                    </div>
                </div>
            </div>

            {/* Description */}
            {project.description && (
                <p className={styles.description}>{project.description}</p>
            )}

            {/* Meta Info */}
            <div className={styles.meta}>
                <div className={styles.metaItem}>
                    <Clock size={13} />
                    <span>{timeAgo(project.last_active)}</span>
                </div>
                <div className={styles.metaItem}>
                    <Camera size={13} />
                    <span>{project.snapshot_count} snapshots</span>
                </div>
                {project.tech_stack && (
                    <div className={styles.techBadge}>{project.tech_stack}</div>
                )}
            </div>

            {/* Path */}
            <p className={styles.path}>{project.root_path}</p>

            {/* Actions */}
            <div className={styles.actions}>
                <motion.button
                    className="btn btn-primary btn-sm"
                    onClick={(e) => { e.stopPropagation(); onResume(project.id); }}
                    whileHover={{ scale: 1.05 }}
                    whileTap={{ scale: 0.95 }}
                >
                    <Play size={13} /> Resume
                </motion.button>
                <motion.button
                    className="btn btn-secondary btn-sm"
                    onClick={handleSnapshot}
                    whileHover={{ scale: 1.05 }}
                    whileTap={{ scale: 0.95 }}
                >
                    <Camera size={13} /> Snapshot
                </motion.button>
            </div>

            {/* Pipeline Progress Area */}
            {showProgress && (
                <SnapshotProgress
                    projectId={project.id}
                    onComplete={() => onSnapshotComplete(project.id)}
                />
            )}
        </motion.div>
    );
}
