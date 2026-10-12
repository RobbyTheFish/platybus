/** Pure helpers for the "add connection" form (no React). */
import type { Connector, ConnectorField, ConnectorValues } from "../api/types";

export const NAME_MAX_LENGTH = 63;
const NAME_PATTERN = /^[a-z_][a-z0-9_]*$/;

/** Same rule as the server: the name is the SQL alias of the connection. */
export function validateConnectionName(name: string): string | null {
  if (!name) return "Enter a name.";
  if (name.length > NAME_MAX_LENGTH) return `At most ${NAME_MAX_LENGTH} characters.`;
  if (!NAME_PATTERN.test(name)) {
    return /^[0-9]/.test(name)
      ? "The name cannot start with a digit."
      : "Use lowercase letters, digits and underscores only.";
  }
  return null;
}

function isTrue(value: string | null | undefined): boolean {
  return ["true", "1", "yes", "on"].includes((value ?? "").toLowerCase());
}

export function initialValues(connector: Connector): ConnectorValues {
  const values: ConnectorValues = {};
  for (const field of connector.fields) {
    values[field.name] = field.kind === "checkbox" ? isTrue(field.default) : (field.default ?? "");
  }
  return values;
}

function isEmpty(field: ConnectorField, value: string | boolean | undefined): boolean {
  if (field.kind === "checkbox") return value !== true;
  return typeof value !== "string" || value.trim() === "";
}

/** Field name -> message for everything the user has to fix before submitting. */
export function validateValues(connector: Connector, values: ConnectorValues): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of connector.fields) {
    const value = values[field.name];
    if (isEmpty(field, value)) {
      if (field.required) errors[field.name] = `${field.label} is required.`;
      continue;
    }
    if (field.kind === "number" && typeof value === "string" && !Number.isFinite(Number(value))) {
      errors[field.name] = `${field.label} must be a number.`;
    }
    if (field.kind === "select" && typeof value === "string" && !field.options.includes(value)) {
      errors[field.name] = `Pick one of the listed options.`;
    }
  }
  return errors;
}

/** Values as sent to the server: empty optional fields are left out. */
export function toPayloadValues(connector: Connector, values: ConnectorValues): ConnectorValues {
  const payload: ConnectorValues = {};
  for (const field of connector.fields) {
    const value = values[field.name];
    if (field.kind === "checkbox") {
      if (typeof value === "boolean") payload[field.name] = value;
    } else if (typeof value === "string" && value.trim() !== "") {
      // secrets are sent exactly as typed; everything else is trimmed
      payload[field.name] = field.secret || field.kind === "password" ? value : value.trim();
    }
  }
  return payload;
}

/** Starting query for a freshly added connection (attach strategy = a SQL catalog). */
export function starterSql(name: string): string {
  return `select * from ${name}.`;
}
