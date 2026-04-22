/**
 * GraphControls
 *
 * Floating control cluster rendered inside a React Flow <Panel>.
 * Contains:
 *   • Zoom in / out / fit-view buttons
 *   • Per-layer visibility toggles (eye icon toggle per layer)
 *   • Show Resources toggle
 */

import { ZoomIn, ZoomOut, Maximize2, Eye, EyeOff, FileCode } from 'lucide-react';
import { useReactFlow, Panel } from '@xyflow/react';
import type { LayerKind } from '../utils/transformGraphData';
import { LAYER_COLOR, LAYER_LABEL, LAYER_ORDER } from '../utils/transformGraphData';
import styles from './GraphControls.module.css';

interface GraphControlsProps {
    hiddenLayers: Set<LayerKind>;
    onToggleLayer: (layer: LayerKind) => void;
    showResources: boolean;
    onToggleResources: () => void;
}

export default function GraphControls({
    hiddenLayers,
    onToggleLayer,
    showResources,
    onToggleResources,
}: GraphControlsProps) {
    const { zoomIn, zoomOut, fitView } = useReactFlow();

    return (
        <Panel position="bottom-left">
            <div className={styles.controlsCol}>

                {/* ── Zoom cluster ── */}
                <div className={styles.controls}>
                    <button
                        className={styles.ctrlBtn}
                        onClick={() => zoomIn({ duration: 220 })}
                        title="Zoom in"
                        aria-label="Zoom in"
                        type="button"
                    >
                        <ZoomIn size={13} />
                    </button>

                    <button
                        className={styles.ctrlBtn}
                        onClick={() => zoomOut({ duration: 220 })}
                        title="Zoom out"
                        aria-label="Zoom out"
                        type="button"
                    >
                        <ZoomOut size={13} />
                    </button>

                    <button
                        className={styles.ctrlBtn}
                        onClick={() => fitView({ duration: 320, padding: 0.1 })}
                        title="Fit view"
                        aria-label="Fit view"
                        type="button"
                    >
                        <Maximize2 size={13} />
                    </button>
                </div>

                {/* ── Layer visibility toggles ── */}
                <div className={styles.layerToggles}>
                    {LAYER_ORDER.map((layer) => {
                        const hidden = hiddenLayers.has(layer);
                        const color = LAYER_COLOR[layer];
                        return (
                            <button
                                key={layer}
                                className={styles.layerToggleBtn}
                                style={{
                                    borderColor: hidden ? 'rgba(255,255,255,0.08)' : `${color}55`,
                                    opacity: hidden ? 0.4 : 1,
                                }}
                                onClick={() => onToggleLayer(layer)}
                                title={`${hidden ? 'Show' : 'Hide'} ${LAYER_LABEL[layer]}`}
                                type="button"
                            >
                                <span
                                    className={styles.layerDot}
                                    style={{ background: hidden ? 'rgba(255,255,255,0.18)' : color }}
                                />
                                <span className={styles.layerName}>
                                    {LAYER_LABEL[layer]}
                                </span>
                                {hidden
                                    ? <EyeOff size={11} className={styles.eyeIcon} />
                                    : <Eye size={11} className={styles.eyeIcon} />
                                }
                            </button>
                        );
                    })}

                    {/* Show Resources toggle */}
                    <button
                        className={styles.layerToggleBtn}
                        style={{
                            borderColor: showResources ? 'rgba(250,204,21,0.4)' : 'rgba(255,255,255,0.08)',
                            opacity: showResources ? 1 : 0.5,
                        }}
                        onClick={onToggleResources}
                        title={showResources ? 'Hide isolated resource nodes' : 'Show isolated resource nodes'}
                        type="button"
                    >
                        <FileCode size={11} style={{ color: '#facc15', flexShrink: 0 }} />
                        <span className={styles.layerName}>Resources</span>
                        {showResources
                            ? <Eye size={11} className={styles.eyeIcon} />
                            : <EyeOff size={11} className={styles.eyeIcon} />
                        }
                    </button>
                </div>

            </div>
        </Panel>
    );
}
