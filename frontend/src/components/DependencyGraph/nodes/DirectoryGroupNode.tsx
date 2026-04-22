import { memo } from 'react';
import { Handle, Position } from '@xyflow/react';
import type { NodeProps } from '@xyflow/react';
import { Folder } from 'lucide-react';
import styles from './FileNode.module.css';

interface DirectoryGroupNodeData extends Record<string, unknown> {
    label: string;
}

function DirectoryGroupNode({ data, selected }: NodeProps) {
    const label = (data as DirectoryGroupNodeData).label || 'Directory';
    
    return (
        <div 
            style={{ 
                width: '100%', 
                height: '100%', 
                position: 'relative' 
            }}
        >
            <div
                style={{
                    position: 'absolute',
                    top: -12,
                    left: 20,
                    fontSize: 11,
                    fontWeight: 600,
                    letterSpacing: '0.04em',
                    color: selected ? '#cbd5e1' : '#94a3b8',
                    background: selected ? 'rgba(30,35,50,0.95)' : 'rgba(15,20,35,0.95)',
                    padding: '2px 8px',
                    borderRadius: 4,
                    border: `1px solid ${selected ? '#6366f1' : '#334155'}`,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    zIndex: 20,
                    textTransform: 'uppercase',
                    userSelect: 'none',
                    boxShadow: '0 4px 6px rgba(0,0,0,0.3)',
                    transition: 'all 200ms ease',
                }}
            >
                <Folder size={11} color={selected ? '#818cf8' : '#64748b'} />
                {label}
            </div>

            {/* Empty handles so edges don't break if directed at group */}
            <Handle type="target" position={Position.Top} id="tgt" style={{ opacity: 0 }} />
            <Handle type="source" position={Position.Bottom} id="src" style={{ opacity: 0 }} />
        </div>
    );
}

export default memo(DirectoryGroupNode);
