/** Query history kept in localStorage per project (most recent first, deduplicated). */

const PREFIX = "platybus.sql.history";

function key(project: string): string {
  return `${PREFIX}.${project}`;
}
const MAX_ENTRIES = 50;

export interface HistoryEntry {
  sql: string;
  at: string;
  ok: boolean;
  rows?: number;
  elapsed_ms?: number;
}

export function loadHistory(project: string): HistoryEntry[] {
  try {
    const raw = localStorage.getItem(key(project));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter((e): e is HistoryEntry => typeof e === "object" && e !== null && typeof (e as HistoryEntry).sql === "string")
      : [];
  } catch {
    return [];
  }
}

export function addHistory(project: string, entry: HistoryEntry): HistoryEntry[] {
  const next = [entry, ...loadHistory(project).filter((e) => e.sql.trim() !== entry.sql.trim())].slice(
    0,
    MAX_ENTRIES,
  );
  try {
    localStorage.setItem(key(project), JSON.stringify(next));
  } catch {
    // storage full or unavailable: history is best effort
  }
  return next;
}

export function clearHistory(project: string): void {
  try {
    localStorage.removeItem(key(project));
  } catch {
    // ignore
  }
}
