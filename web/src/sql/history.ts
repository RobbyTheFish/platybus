/** Query history kept in localStorage (most recent first, deduplicated). */

const KEY = "platybus.sql.history";
const MAX_ENTRIES = 50;

export interface HistoryEntry {
  sql: string;
  at: string;
  ok: boolean;
  rows?: number;
  elapsed_ms?: number;
}

export function loadHistory(): HistoryEntry[] {
  try {
    const raw = localStorage.getItem(KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter((e): e is HistoryEntry => typeof e === "object" && e !== null && typeof (e as HistoryEntry).sql === "string")
      : [];
  } catch {
    return [];
  }
}

export function addHistory(entry: HistoryEntry): HistoryEntry[] {
  const next = [entry, ...loadHistory().filter((e) => e.sql.trim() !== entry.sql.trim())].slice(
    0,
    MAX_ENTRIES,
  );
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    // storage full or unavailable: history is best effort
  }
  return next;
}

export function clearHistory(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // ignore
  }
}
