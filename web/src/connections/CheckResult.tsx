import type { ConnectionTestResult } from "../api/types";
import { Icon } from "../components/Icon";
import { formatMs } from "../lib/format";

/** One-line status of a connection check: icon + words (never color alone). */
export function CheckStatus({ check }: { check: ConnectionTestResult }) {
  return (
    <span className={`nowrap ${check.ok ? "test-ok" : "test-fail"}`}>
      <Icon name={check.ok ? "check" : "alert"} size={12} /> {check.ok ? "OK" : "Failed"} ·{" "}
      {formatMs(check.latency_ms)}
    </span>
  );
}

/** Full check result: status, server message and details. */
export function CheckResult({ check }: { check: ConnectionTestResult }) {
  const details = Object.entries(check.details ?? {});
  return (
    <div className={`notice ${check.ok ? "notice-ok" : "notice-error"}`} role="status">
      <div className="notice-title">
        <Icon name={check.ok ? "check" : "alert"} />
        {check.ok ? "Connection works" : "Connection check failed"}
        <span className="muted small">{formatMs(check.latency_ms)}</span>
      </div>
      {check.message ? <pre className="notice-message">{check.message}</pre> : null}
      {details.length > 0 ? (
        <dl className="kv">
          {details.map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd className="mono">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}
