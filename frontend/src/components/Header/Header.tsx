/**
 * Header Component
 *
 * Top navigation bar with branding, system status indicator,
 * and quick actions. Shows real-time Ollama/DB health.
 */

import { useState, useEffect } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { motion } from 'framer-motion';
import { Plus, LayoutDashboard, Zap, Terminal, Workflow } from 'lucide-react';
import { healthApi } from '../../services/api';
import type { HealthResponse } from '../../types';
import styles from './Header.module.css';

interface HeaderProps {
    onAddProject: () => void;
}

export default function Header({ onAddProject }: HeaderProps) {
    const location = useLocation();
    const [health, setHealth] = useState<HealthResponse | null>(null);

    useEffect(() => {
        const fetchHealth = async () => {
            try {
                const data = await healthApi.check();
                setHealth(data);
            } catch {
                setHealth(null);
            }
        };
        fetchHealth();
        const interval = setInterval(fetchHealth, 30000); // every 30s
        return () => clearInterval(interval);
    }, []);

    const overallStatus = health?.overall ?? 'unknown';

    const statusColor = {
        healthy: 'var(--color-healthy)',
        degraded: 'var(--color-degraded)',
        unhealthy: 'var(--color-unhealthy)',
        unknown: 'var(--color-text-muted)',
    }[overallStatus];

    return (
        <header className={styles.header}>
            <div className={`container ${styles.inner}`}>
                {/* Brand */}
                <Link to="/" className={styles.brand}>
                    <motion.div
                        className={styles.logo}
                        whileHover={{ rotate: 180, scale: 1.1 }}
                        transition={{ duration: 0.4 }}
                    >
                        <Zap size={20} />
                    </motion.div>
                    <span className={styles.brandText}>Project Continuum</span>
                </Link>

                {/* Navigation */}
                <nav className={styles.nav}>
                    <Link
                        to="/"
                        className={`${styles.navLink} ${location.pathname === '/' ? styles.navLinkActive : ''}`}
                    >
                        <LayoutDashboard size={16} />
                        Dashboard
                    </Link>
                    <Link
                        to="/logs"
                        className={`${styles.navLink} ${location.pathname === '/logs' ? styles.navLinkActive : ''}`}
                    >
                        <Terminal size={16} />
                        Logs
                    </Link>
                    <Link
                        to="/agent-flow"
                        className={`${styles.navLink} ${location.pathname === '/agent-flow' ? styles.navLinkActive : ''}`}
                    >
                        <Workflow size={16} />
                        Agent Flow
                    </Link>
                </nav>

                {/* Actions */}
                <div className={styles.actions}>
                    {/* System Status Indicator */}
                    <div className={styles.statusIndicator}>
                        <motion.div
                            className={styles.statusDot}
                            style={{ background: statusColor }}
                            animate={{
                                boxShadow: overallStatus === 'healthy'
                                    ? ['0 0 4px ' + statusColor, '0 0 12px ' + statusColor, '0 0 4px ' + statusColor]
                                    : '0 0 4px ' + statusColor,
                            }}
                            transition={{ duration: 2, repeat: Infinity }}
                        />
                        <span className={styles.statusLabel}>
                            {overallStatus === 'healthy' ? 'Systems OK' : overallStatus === 'degraded' ? 'Degraded' : overallStatus === 'unhealthy' ? 'Offline' : 'Checking...'}
                        </span>
                    </div>

                    {/* Add Project Button */}
                    <motion.button
                        className="btn btn-primary"
                        onClick={onAddProject}
                        whileHover={{ scale: 1.02 }}
                        whileTap={{ scale: 0.98 }}
                    >
                        <Plus size={16} />
                        Add Project
                    </motion.button>
                </div>
            </div>
        </header>
    );
}
