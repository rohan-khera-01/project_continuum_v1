/**
 * Logs API Service
 *
 * Typed API calls for the structured log endpoints.
 */

import axios from 'axios';

const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '');

const api = axios.create({
    baseURL: `${API_BASE}/api`,
    timeout: 30000,
    headers: { 'Content-Type': 'application/json' },
});

// ── Types ─────────────────────────────────────────────

export interface ProjectLogEntry {
    id: string;
    project_id: string | null;
    level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL';
    source: string;
    message: string;
    log_metadata: Record<string, unknown> | null;
    created_at: string;
}

export interface ProjectLogsResponse {
    logs: ProjectLogEntry[];
    total: number;
    page: number;
    limit: number;
    has_more: boolean;
}

export interface LevelStats {
    level: string;
    count: number;
}

export interface LogStats {
    total: number;
    by_level: LevelStats[];
    last_24h: number;
}

export interface ApiLogEntry {
    id: string;
    project_id: string | null;
    method: string;
    path: string;
    status_code: number;
    duration_ms: number;
    user_agent: string | null;
    client_ip: string | null;
    query_params: Record<string, string> | null;
    request_body: Record<string, unknown> | null;
    response_body: Record<string, unknown> | null;
    created_at: string;
}

export interface ApiLogsResponse {
    logs: ApiLogEntry[];
    total: number;
    page: number;
    limit: number;
    has_more: boolean;
}

export interface SystemLogLine {
    raw: string;
    level: string | null;
}

export interface SystemLogsResponse {
    log_file: string;
    total_lines_read: number;
    lines: SystemLogLine[];
}

export interface AgentFlowLogEntry {
    id: string;
    project_id: string;
    project_name: string | null;
    snapshot_id: string | null;
    agent_name: string;
    file_path: string | null;
    prompt_content: string;
    prompt_parameters: Record<string, unknown> | null;
    response_content: string;
    tokens_prompt: number | null;
    tokens_completion: number | null;
    processing_time_ms: number | null;
    action_chain: unknown[] | null;
    rationale: string | null;
    llm_provider: string | null;
    llm_model: string | null;
    created_at: string;
}

export interface AgentFlowLogsResponse {
    logs: AgentFlowLogEntry[];
    total: number;
    page: number;
    limit: number;
    has_more: boolean;
}

// ── API Functions ─────────────────────────────────────

export const logsApi = {
    /** Get paginated structured project logs from DB */
    getProjectLogs: async (
        projectId: string,
        params: {
            level?: string;
            source?: string;
            search?: string;
            page?: number;
            limit?: number;
        } = {}
    ): Promise<ProjectLogsResponse> => {
        const { data } = await api.get(`/logs/project/${projectId}`, { params });
        return data;
    },

    /** Get log counts by level + last-24h count */
    getProjectStats: async (projectId: string): Promise<LogStats> => {
        const { data } = await api.get(`/logs/project/${projectId}/stats`);
        return data;
    },

    /** Get paginated API request logs */
    getApiLogs: async (
        params: {
            project_id?: string;
            method?: string;
            status_gte?: number;
            status_lte?: number;
            errors_only?: boolean;
            page?: number;
            limit?: number;
        } = {}
    ): Promise<ApiLogsResponse> => {
        const { data } = await api.get('/logs/api', { params });
        return data;
    },

    /** Get detailed LLM agent interaction traces for one project */
    getAgentFlowLogs: async (
        projectId: string,
        params: {
            agent_name?: string;
            search?: string;
            page?: number;
            limit?: number;
        } = {}
    ): Promise<AgentFlowLogsResponse> => {
        const { data } = await api.get(`/logs/agent-flow/${projectId}`, { params });
        return data;
    },

    /** Get LLM agent interaction traces across ALL projects */
    getAllAgentFlowLogs: async (
        params: {
            agent_name?: string;
            search?: string;
            page?: number;
            limit?: number;
        } = {}
    ): Promise<AgentFlowLogsResponse> => {
        const { data } = await api.get('/logs/agent-flow', { params });
        return data;
    },

    /** Get raw log file tail (legacy system logs) */
    getSystemLogs: async (lines = 200, level = 'DEBUG'): Promise<SystemLogsResponse> => {
        const { data } = await api.get('/logs/system', { params: { lines, level } });
        return data;
    },
};

export default logsApi;
