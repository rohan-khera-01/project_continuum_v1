/**
 * API Service Layer
 *
 * Centralized HTTP client for all backend communication.
 * Uses Axios with typed request/response interfaces.
 */

import axios from 'axios';
import type {
  Project,
  ProjectCreate,
  ProjectUpdate,
  ProjectListResponse,
  Snapshot,
  SnapshotListResponse,
  HealthResponse,
  DirectoryListResponse,
  ResumeResponse,
  OllamaActionResponse,
  SnapshotTriggerResponse,
  IgnoreRule,
  ParserConfigUpdate,
} from '../types';
import type { PipelineStatus } from '../types/progress';

// If VITE_API_URL is not set, fall back to same-origin /api (useful when
// frontend and backend are served from the same host in production).
const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '');

const api = axios.create({
  baseURL: `${API_BASE}/api`,
  timeout: 30000,
  headers: { 'Content-Type': 'application/json' },
});

// ── Projects ───────────────────────────────────────────

export const projectsApi = {
  list: async (status?: string): Promise<ProjectListResponse> => {
    const params = status ? { status } : {};
    const { data } = await api.get('/projects', { params });
    return data;
  },

  get: async (id: string): Promise<Project> => {
    const { data } = await api.get(`/projects/${id}`);
    return data;
  },

  create: async (payload: ProjectCreate): Promise<Project> => {
    const { data } = await api.post('/projects', payload);
    return data;
  },

  update: async (id: string, payload: ProjectUpdate): Promise<Project> => {
    const { data } = await api.put(`/projects/${id}`, payload);
    return data;
  },

  updateStatus: async (id: string, status: string): Promise<Project> => {
    const { data } = await api.patch(`/projects/${id}/status`, { status });
    return data;
  },

  delete: async (id: string): Promise<void> => {
    await api.delete(`/projects/${id}`);
  },

  saveIgnoreRules: async (id: string, rules: IgnoreRule[]): Promise<Project> => {
    const { data } = await api.patch(`/projects/${id}/ignore-rules`, { rules });
    return data;
  },
  updateParserConfig: async (id: string, payload: ParserConfigUpdate): Promise<Project> => {
    const { data } = await api.put(`/projects/${id}/parser-config`, payload);
    return data;
  },
};

// ── Snapshots ──────────────────────────────────────────

export const snapshotsApi = {
  trigger: async (projectId: string): Promise<SnapshotTriggerResponse> => {
    const { data } = await api.post(`/projects/${projectId}/snapshots`);
    return data;
  },

  list: async (projectId: string): Promise<SnapshotListResponse> => {
    const { data } = await api.get(`/projects/${projectId}/snapshots`);
    return data;
  },

  latest: async (projectId: string): Promise<Snapshot | null> => {
    const { data } = await api.get(`/projects/${projectId}/snapshots/latest`);
    return data;
  },

  get: async (projectId: string, snapshotId: string): Promise<Snapshot> => {
    const { data } = await api.get(`/projects/${projectId}/snapshots/${snapshotId}`);
    return data;
  },

  pipelineStatus: async (projectId: string): Promise<PipelineStatus | { is_running: false }> => {
    const { data } = await api.get(`/projects/${projectId}/snapshots/pipeline-status`);
    return data;
  },

  /** Open an SSE stream for live pipeline progress. Caller must .close() it. */
  streamProgress: (projectId: string): EventSource => {
    return new EventSource(
      `${API_BASE}/api/projects/${projectId}/snapshots/stream`
    );
  },
};

// ── Resume ─────────────────────────────────────────────

export const resumeApi = {
  resume: async (projectId: string): Promise<ResumeResponse> => {
    const { data } = await api.post(`/projects/${projectId}/resume`);
    return data;
  },
};

// ── Health ─────────────────────────────────────────────

export const healthApi = {
  check: async (): Promise<HealthResponse> => {
    const { data } = await api.get('/health');
    return data;
  },

  startOllama: async (): Promise<OllamaActionResponse> => {
    const { data } = await api.post('/health/ollama/start');
    return data;
  },

  pullModel: async (): Promise<OllamaActionResponse> => {
    const { data } = await api.post('/health/ollama/pull');
    return data;
  },
};

// ── Directories ────────────────────────────────────────

export const directoriesApi = {
  browse: async (path?: string): Promise<DirectoryListResponse> => {
    const params = path ? { path } : {};
    const { data } = await api.get('/directories', { params });
    return data;
  },
};

// ── Chat ───────────────────────────────────────────────

export interface ChatMessageRecord {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: string;
}

export const chatApi = {
  /**
   * Open an SSE stream for a context-aware chat message.
   * Returns a raw fetch Response so the caller can read the stream.
   * Each SSE line: `data: {"token":"...", "done": bool}`
   */
  stream: (
    projectId: string,
    message: string,
    history: Array<{ role: 'user' | 'assistant'; content: string }>,
  ): Promise<Response> => {
    return fetch(`${API_BASE}/api/projects/${projectId}/chat/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, history }),
    });
  },

  /** Load persisted chat history for a project. */
  getHistory: async (projectId: string): Promise<ChatMessageRecord[]> => {
    const { data } = await api.get(`/projects/${projectId}/chat/history`);
    return data.messages;
  },

  /** Clear all chat history for a project. */
  clearHistory: async (projectId: string): Promise<void> => {
    await api.delete(`/projects/${projectId}/chat/history`);
  },
};

export default api;
