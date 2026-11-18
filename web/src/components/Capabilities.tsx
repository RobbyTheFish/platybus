import type { StoreCapabilities } from "../api/types";
import { capabilityLabel } from "../stores/model";
import { Icon } from "./Icon";

/** What a store type can do, as small badges (supported first, missing ones muted). */
export function CapabilityBadges({
  capabilities,
  showMissing = true,
}: {
  capabilities: StoreCapabilities;
  showMissing?: boolean;
}) {
  const entries = Object.entries(capabilities as Record<string, boolean>).sort(
    ([, a], [, b]) => Number(b) - Number(a),
  );
  return (
    <span className="caps" aria-label="Capabilities">
      {entries
        .filter(([, value]) => value || showMissing)
        .map(([key, value]) => (
          <span key={key} className={`cap${value ? "" : " cap-off"}`}>
            <Icon name={value ? "check" : "close"} size={10} />
            {capabilityLabel(key, value)}
          </span>
        ))}
    </span>
  );
}
