// Pipeline Progress Types — synced with backend app/services/progress.py

export type StepType = 'init' | 'scan' | 'llm' | 'git' | 'combine' | 'db' | 'done' | 'error';

export interface ProgressEvent {
    project_id: string;
    message: string;
    step_type: StepType;
    event_type?: 'progress' | 'booting';
    meta?: {
        provider?: string;
        model?: string;
        estimated_seconds?: number;
    } | null;
    step: number;
    timestamp: string;
    is_running: boolean;
    is_done: boolean;
    error: string | null;
}

/** Kept for REST fallback / pipeline-status endpoint */
export interface PipelineStatus {
    project_id: string;
    is_running: boolean;
    current_step: string;
    step_type: StepType;
    recent_steps: ProgressEvent[];
    started_at: string | null;
    finished_at: string | null;
    error: string | null;
}
