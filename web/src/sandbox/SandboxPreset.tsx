import { Link } from "react-router";

import { isSandboxMissing, useSandbox, useStartSandbox } from "../api/hooks/sandbox";
import type { SandboxPreset, SandboxStatus } from "../api/types";
import { Icon } from "../components/Icon";
import { errorMessage } from "../lib/errors";

/** Services of a preset that are not up (running and healthy) right now. */
export function missingServices(preset: SandboxPreset, status: SandboxStatus | undefined): string[] {
  const up = new Set(
    (status?.services ?? []).filter((s) => s.state === "running" && s.healthy).map((s) => s.name),
  );
  return preset.services.filter((name) => !up.has(name));
}

/** Whether the sandbox services a preset needs are running; offers to start them. */
export function SandboxPresetStatus({ preset }: { preset: SandboxPreset }) {
  const sandbox = useSandbox();
  const start = useStartSandbox();
  const services = preset.services.join(", ");

  if (sandbox.error) {
    return (
      <div className="notice notice-warn" role="status">
        <div className="notice-title">
          <Icon name="alert" />
          {isSandboxMissing(sandbox.error)
            ? "The sandbox is not available in this build of the server"
            : "Could not check the sandbox"}
        </div>
        <p className="notice-text">
          {isSandboxMissing(sandbox.error)
            ? `The preset needs the sandbox services ${services}. Enter the settings by hand instead.`
            : errorMessage(sandbox.error)}
        </p>
      </div>
    );
  }
  if (!sandbox.data) return <p className="muted small">Checking the sandbox…</p>;
  if (!sandbox.data.available) {
    return (
      <div className="notice notice-warn" role="status">
        <div className="notice-title">
          <Icon name="alert" /> The sandbox cannot run on this server
        </div>
        <p className="notice-text">{sandbox.data.reason ?? "Docker is required."}</p>
      </div>
    );
  }
  const missing = missingServices(preset, sandbox.data);
  if (missing.length === 0) {
    return (
      <p className="test-ok small" role="status">
        <Icon name="check" size={12} /> Sandbox services are running: <span className="mono">{services}</span>
      </p>
    );
  }
  const starting = sandbox.data.state === "starting" || start.isPending;
  return (
    <div className="notice notice-warn" role="status">
      <div className="notice-title">
        <Icon name="alert" />
        {starting ? "The sandbox is starting…" : "The sandbox services are not running"}
      </div>
      <p className="notice-text">
        Needed: <span className="mono">{missing.join(", ")}</span>. The first start downloads container images and
        can take a few minutes.
      </p>
      {start.error ? <p className="notice-text test-fail">{errorMessage(start.error)}</p> : null}
      <div className="notice-actions">
        <button
          type="button"
          className="btn btn-sm"
          disabled={starting}
          onClick={() => start.mutate(preset.services)}
        >
          {starting ? <span className="spinner spinner-xs" /> : <Icon name="play" size={11} />}
          Start sandbox
        </button>
        <Link to="/sandbox" target="_blank" rel="noreferrer" className="small">
          Open the Sandbox page
        </Link>
      </div>
    </div>
  );
}

/** "Use sandbox" checkbox for a store type or connector that ships a sandbox preset. */
export function SandboxToggle({
  id,
  preset,
  checked,
  onChange,
}: {
  id: string;
  preset: SandboxPreset;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <div className="stack sandbox-toggle">
      <label className="check-row" htmlFor={id}>
        <input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span>
          Use sandbox{" "}
          <span className="muted">
            — connect to the local development containers (<span className="mono">{preset.services.join(", ")}</span>)
            with their preset settings
          </span>
        </span>
      </label>
      {checked ? <SandboxPresetStatus preset={preset} /> : null}
    </div>
  );
}
