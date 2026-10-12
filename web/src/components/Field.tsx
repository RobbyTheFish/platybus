import { useState, type ReactNode } from "react";

import { Icon } from "./Icon";

/** Label + control + help/error line. `htmlFor` must match the control's id. */
export function Field({
  id,
  label,
  required = false,
  help,
  error,
  inline = false,
  children,
}: {
  id: string;
  label: ReactNode;
  required?: boolean;
  help?: ReactNode;
  error?: string | null;
  /** Checkbox layout: control before the label on one line. */
  inline?: boolean;
  children: ReactNode;
}) {
  const labelEl = (
    <label htmlFor={id} className="field-label">
      {label}
      {required ? (
        <span className="field-required" title="Required" aria-hidden="true">
          {" "}
          *
        </span>
      ) : null}
    </label>
  );
  return (
    <div className={`field${error ? " field-invalid" : ""}`}>
      {inline ? (
        <div className="field-inline">
          {children}
          {labelEl}
        </div>
      ) : (
        <>
          {labelEl}
          {children}
        </>
      )}
      {error ? (
        <p className="field-error" id={`${id}-error`} role="alert">
          {error}
        </p>
      ) : null}
      {help ? (
        <p className="field-help" id={`${id}-help`}>
          {help}
        </p>
      ) : null}
    </div>
  );
}

/**
 * Password input with a show/hide toggle. The value is whatever the user is typing
 * right now: stored secrets are never sent to the browser, so there is nothing to reveal.
 */
export function SecretInput({
  value,
  onChange,
  placeholder,
  ...aria
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="input-group">
      <input
        {...aria}
        className="input"
        type={visible ? "text" : "password"}
        autoComplete="new-password"
        spellCheck={false}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
      <button
        type="button"
        className="btn btn-icon"
        aria-label={visible ? "Hide value" : "Show value"}
        aria-pressed={visible}
        onClick={() => setVisible((v) => !v)}
      >
        <Icon name={visible ? "eyeOff" : "eye"} />
      </button>
    </div>
  );
}
