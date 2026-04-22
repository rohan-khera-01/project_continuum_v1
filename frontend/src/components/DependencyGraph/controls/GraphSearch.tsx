/**
 * GraphSearch
 *
 * Search bar that filters nodes in the dependency graph by file path.
 * As the user types, matching nodes stay fully visible while non-matching
 * nodes are dimmed to ~10 % opacity.
 */

import { Search, X } from 'lucide-react';
import styles from './GraphControls.module.css';

interface GraphSearchProps {
    value: string;
    onChange: (value: string) => void;
}

export default function GraphSearch({ value, onChange }: GraphSearchProps) {
    return (
        <div className={styles.searchWrapper}>
            <Search size={13} className={styles.searchIcon} aria-hidden="true" />

            <input
                className={styles.searchInput}
                type="text"
                placeholder="Search files…"
                value={value}
                onChange={(e) => onChange(e.target.value)}
                aria-label="Search files in dependency graph"
                spellCheck={false}
            />

            {value && (
                <button
                    className={styles.searchClear}
                    onClick={() => onChange('')}
                    aria-label="Clear search"
                    type="button"
                >
                    <X size={11} />
                </button>
            )}
        </div>
    );
}
