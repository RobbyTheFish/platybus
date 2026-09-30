import { Icon, type IconName } from "./Icon";

type Status = "queued" | "running" | "success" | "failed" | "skipped" | "warn";

const ICONS: Record<Status, IconName> = {
  queued: "clock",
  running: "refresh",
  success: "check",
  failed: "close",
  skipped: "chevronRight",
  warn: "alert",
};

/** Run/step status: icon + label, never color alone. */
export function StatusBadge({ status }: { status: Status }) {
  return (
    <span className={`badge badge-${status}`}>
      <Icon name={ICONS[status]} size={12} className={status === "running" ? "spin" : undefined} />
      {status}
    </span>
  );
}
