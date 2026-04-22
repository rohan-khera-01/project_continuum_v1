/**
 * groupLogs.ts
 *
 * Groups a flat list of AgentFlowLogEntry records into a two-level hierarchy:
 *   ProjectGroup → RunGroup[] → AgentFlowLogEntry[]
 *
 * Grouping rules:
 *   - Entries within 30 minutes of each other (by created_at) → same run
 *   - Runs sorted newest-first within each project
 *   - Projects sorted by most-recent run (newest first)
 */

import type { AgentFlowLogEntry } from '../../services/logsApi';

const RUN_GAP_MS = 30 * 60 * 1000; // 30 minutes

export interface RunGroup {
    runKey: string;          // ISO truncated to minute — stable key
    label: string;           // "Apr 9, 10:20 PM"
    entries: AgentFlowLogEntry[];
    providers: string[];     // unique llm_provider values in this run
    fileCount: number;       // unique non-batch file_paths
    durationRange: string;   // "10:20 PM – 10:31 PM"
    startTime: Date;
    snapshotId: string | null; // first entry's snapshot_id (for display)
}

export interface ProjectGroup {
    projectId: string;
    projectName: string;
    runs: RunGroup[];
    totalEntries: number;
    mostRecentRun: Date;
}

function formatTime(d: Date): string {
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function formatRunLabel(d: Date): string {
    return d.toLocaleDateString([], { month: 'short', day: 'numeric' })
        + ', ' + formatTime(d);
}

function runKey(d: Date): string {
    // Truncate to minute precision
    return d.toISOString().slice(0, 16);
}

export function groupLogs(logs: AgentFlowLogEntry[]): ProjectGroup[] {
    if (logs.length === 0) return [];

    // ── 1. Partition by project ───────────────────────────────────────────────
    const byProject = new Map<string, AgentFlowLogEntry[]>();
    for (const entry of logs) {
        const existing = byProject.get(entry.project_id);
        if (existing) {
            existing.push(entry);
        } else {
            byProject.set(entry.project_id, [entry]);
        }
    }

    const projectGroups: ProjectGroup[] = [];

    for (const [projectId, projectEntries] of byProject) {
        // Sort entries oldest→newest so we can window them into runs
        const sorted = [...projectEntries].sort(
            (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
        );

        // ── 2. Window into runs (30-min gap = new run) ────────────────────────
        const runs: RunGroup[] = [];
        let currentRun: AgentFlowLogEntry[] = [];
        let lastTime = 0;

        for (const entry of sorted) {
            const t = new Date(entry.created_at).getTime();
            if (currentRun.length > 0 && t - lastTime > RUN_GAP_MS) {
                runs.push(buildRun(currentRun));
                currentRun = [];
            }
            currentRun.push(entry);
            lastTime = t;
        }
        if (currentRun.length > 0) runs.push(buildRun(currentRun));

        // Newest-first
        runs.sort((a, b) => b.startTime.getTime() - a.startTime.getTime());

        const mostRecentRun = runs[0]?.startTime ?? new Date(0);
        const projectName = projectEntries[0]?.project_name ?? projectId.slice(0, 8);

        projectGroups.push({
            projectId,
            projectName,
            runs,
            totalEntries: projectEntries.length,
            mostRecentRun,
        });
    }

    // Sort projects by most recent run, newest first
    projectGroups.sort((a, b) => b.mostRecentRun.getTime() - a.mostRecentRun.getTime());

    return projectGroups;
}

function buildRun(entries: AgentFlowLogEntry[]): RunGroup {
    const times = entries.map(e => new Date(e.created_at));
    const start = times[0];
    const end = times[times.length - 1];

    const providers = [...new Set(
        entries.map(e => e.llm_provider).filter((p): p is string => Boolean(p))
    )];

    // Exclude batch/synthesize paths when counting files
    const filePaths = new Set(
        entries
            .map(e => e.file_path)
            .filter((p): p is string => p != null && !p.startsWith('batch('))
    );

    const durationRange = start.getTime() === end.getTime()
        ? formatTime(start)
        : `${formatTime(start)} – ${formatTime(end)}`;

    return {
        runKey: runKey(start),
        label: formatRunLabel(start),
        entries: [...entries].reverse(), // newest first for display
        providers,
        fileCount: filePaths.size,
        durationRange,
        startTime: start,
        snapshotId: entries[0]?.snapshot_id ?? null,
    };
}
