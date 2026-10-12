import type { ReactNode } from "react";

import { isApiError } from "../api/client";
import { errorMessage } from "../lib/errors";
import { Icon } from "./Icon";

export function Skeleton({ height = 14, width }: { height?: number | string; width?: number | string }) {
  return <div className="skeleton" style={{ height, width }} aria-hidden="true" />;
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return <span className="spinner" role="status" aria-label={label} />;
}

export function ErrorState({
  error,
  title = "Something went wrong",
  compact = false,
}: {
  error: unknown;
  title?: string;
  compact?: boolean;
}) {
  const code = isApiError(error) ? error.code : null;
  return (
    <div className={compact ? "error-box compact" : "error-box"} role="alert">
      <Icon name="alert" className="error-icon" />
      <div className="error-text">
        <strong>{title}</strong>
        <pre className="error-message">{errorMessage(error)}</pre>
        {code ? <span className="error-code">{code}</span> : null}
      </div>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty-state">
      <img src="/mark.png" alt="" width={40} height={40} />
      <strong>{title}</strong>
      {children ? <div className="empty-body">{children}</div> : null}
    </div>
  );
}

/** Shown when an endpoint is not provided by this server version. */
export function MissingFeature({ feature }: { feature: string }) {
  return (
    <EmptyState title={`${feature} are not available on this server`}>
      This Platybus server does not expose the {feature.toLowerCase()} API yet. Upgrade the
      server or check back after the feature lands.
    </EmptyState>
  );
}

/** Loading / error wrapper for a query; renders children once data is present. */
export function QueryState<T>({
  query,
  children,
  feature,
  skeleton,
}: {
  query: { data: T | undefined; error: unknown; isLoading: boolean };
  children: (data: T) => ReactNode;
  feature?: string;
  skeleton?: ReactNode;
}) {
  if (query.error) {
    if (feature && isApiError(query.error) && query.error.isMissingEndpoint) {
      return <MissingFeature feature={feature} />;
    }
    return <ErrorState error={query.error} />;
  }
  if (query.data === undefined) {
    return (
      <>
        {skeleton ?? (
          <div className="stack">
            <Skeleton height={16} width="40%" />
            <Skeleton height={12} />
            <Skeleton height={12} width="80%" />
          </div>
        )}
      </>
    );
  }
  return <>{children(query.data)}</>;
}
