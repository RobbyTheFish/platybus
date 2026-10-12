import type { Connector, ConnectorField, ConnectorValues } from "../api/types";
import { Field, SecretInput } from "../components/Field";
import { fieldAria } from "../lib/forms";

function Control({
  field,
  id,
  value,
  error,
  hasHelp,
  onChange,
}: {
  field: ConnectorField;
  id: string;
  hasHelp: boolean;
  value: string | boolean;
  error?: string;
  onChange: (value: string | boolean) => void;
}) {
  const aria = fieldAria(id, { help: hasHelp, error, required: field.required });
  const text = typeof value === "string" ? value : "";
  if (field.kind === "checkbox") {
    return (
      <input {...aria} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
    );
  }
  if (field.kind === "select") {
    return (
      <select {...aria} className="input" value={text} onChange={(e) => onChange(e.target.value)}>
        {/* optional selects (and required ones without a default) start unset */}
        {!field.required || !field.default ? <option value="">{field.placeholder ?? "(default)"}</option> : null}
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  if (field.secret || field.kind === "password") {
    return <SecretInput {...aria} value={text} placeholder={field.placeholder ?? undefined} onChange={onChange} />;
  }
  return (
    <input
      {...aria}
      className="input"
      type="text"
      inputMode={field.kind === "number" ? "numeric" : undefined}
      autoComplete="off"
      spellCheck={false}
      value={text}
      placeholder={field.placeholder ?? undefined}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

/** Form fields generated from a connector's field definitions (`GET /api/connectors`). */
export function ConnectorForm({
  connector,
  values,
  errors,
  onChange,
}: {
  connector: Connector;
  values: ConnectorValues;
  errors: Record<string, string>;
  onChange: (name: string, value: string | boolean) => void;
}) {
  return (
    <div className="form-grid">
      {connector.fields.map((field) => {
        const id = `cf-${connector.key}-${field.name}`;
        const help = field.secret ? (
          <>
            {field.help ? `${field.help} ` : ""}Stored in the project&apos;s <code>.env</code>, never shown again.
          </>
        ) : (
          field.help
        );
        return (
          <Field
            key={field.name}
            id={id}
            label={field.label}
            required={field.required}
            help={help}
            error={errors[field.name]}
            inline={field.kind === "checkbox"}
          >
            <Control
              field={field}
              hasHelp={Boolean(help)}
              id={id}
              value={values[field.name] ?? ""}
              error={errors[field.name]}
              onChange={(value) => onChange(field.name, value)}
            />
          </Field>
        );
      })}
    </div>
  );
}
