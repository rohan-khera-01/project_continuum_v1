/**
 * GraphLegend
 *
 * Compact horizontal legend row showing:
 *   • Per-layer colour swatches
 *   • Hub node indicator (amber outlined square)
 *   • Entry-point indicator (green glowing dot)
 */

import { LAYER_COLOR, LAYER_LABEL, LAYER_ORDER } from '../utils/transformGraphData';
import styles from './GraphControls.module.css';

export default function GraphLegend() {
    return (
        <div className={styles.legend} aria-label="Graph legend">
            {/* Layer colour swatches */}
            {LAYER_ORDER.map((layer) => (
                <span key={layer} className={styles.legendItem}>
                    <span
                        className={styles.legendDot}
                        style={{ background: LAYER_COLOR[layer] }}
                        aria-hidden="true"
                    />
                    {LAYER_LABEL[layer]}
                </span>
            ))}

            {/* Hub nodes — amber outlined square */}
            <span className={styles.legendItem}>
                <span className={styles.legendDotOutline} aria-hidden="true" />
                hub
            </span>

            {/* Entry points — green glow dot */}
            <span className={styles.legendItem}>
                <span className={styles.legendDotGreen} aria-hidden="true" />
                entry
            </span>
        </div>
    );
}
