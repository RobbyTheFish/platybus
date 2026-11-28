/**
 * Choosing a store type and filling in its settings — shared by the create-project
 * wizard and the "add store" dialog. Everything is rendered from the service catalog.
 */
import type { StoreType } from "../api/types";
import { CapabilityBadges } from "../components/Capabilities";
import { Field } from "../components/Field";
import { Icon } from "../components/Icon";
import { fieldAria } from "../lib/forms";
import { SchemaFields } from "../plugins/SchemaForm";
import { SandboxToggle } from "../sandbox/SandboxPreset";
import { CATEGORY_TITLES, categoryTitle, storeFields, type StoreDraft } from "./model";

/** Store types as cards, grouped into lakehouses and warehouses. */
export function StoreTypeCards({
  types,
  selected,
  onSelect,
}: {
  types: StoreType[];
  selected: string | null;
  onSelect: (type: StoreType) => void;
}) {
  const categories = [...new Set(types.map((t) => t.category))];
  return (
    <div className="stack">
      {categories.map((category) => (
        <section key={category} className="stack-sm">
          <h3 className="group-title">
            {categoryTitle(category)}
            {CATEGORY_TITLES[category] ? <span className="muted"> — {CATEGORY_TITLES[category].text}</span> : null}
          </h3>
          <div className="pick-grid" role="radiogroup" aria-label={`${categoryTitle(category)} store types`}>
            {types
              .filter((t) => t.category === category)
              .map((t) => (
                <button
                  type="button"
                  key={t.key}
                  role="radio"
                  aria-checked={selected === t.key}
                  className={`pick-card${selected === t.key ? " selected" : ""}`}
                  onClick={() => onSelect(t)}
                >
                  <span className="pick-title">
                    <span className="pick-name">{t.title}</span>
                    <span className="pick-chips">
                      <span className="chip chip-sm">{t.key}</span>
                      {t.zero_config ? <span className="chip chip-sm chip-good">no setup</span> : null}
                      {t.sandbox ? <span className="chip chip-sm">sandbox</span> : null}
                    </span>
                  </span>
                  <span className="pick-desc">{t.description}</span>
                  <CapabilityBadges capabilities={t.capabilities} />
                </button>
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}

/** Name, sandbox toggle and the type's settings form. */
export function StoreSettingsForm({
  idPrefix,
  type,
  value,
  errors,
  onChange,
}: {
  idPrefix: string;
  type: StoreType;
  value: StoreDraft;
  /** Messages to show now (`name` or a settings field). */
  errors: Record<string, string>;
  onChange: (next: StoreDraft) => void;
}) {
  const fields = storeFields(type);
  const nameId = `${idPrefix}-name`;
  const usingSandbox = value.sandbox && type.sandbox;
  return (
    <div className="stack">
      <div className="form-grid">
        <Field
          id={nameId}
          label="Store name"
          required
          error={errors.name}
          help={
            <>
              Its catalog name in SQL: tables are <code>{value.name || "name"}.schema.table</code>. Lowercase letters,
              digits and underscores.
            </>
          }
        >
          <input
            {...fieldAria(nameId, { help: true, error: errors.name, required: true })}
            className="input mono"
            type="text"
            autoComplete="off"
            spellCheck={false}
            value={value.name}
            onChange={(e) => onChange({ ...value, name: e.target.value })}
          />
        </Field>
      </div>
      {type.sandbox ? (
        <SandboxToggle
          id={`${idPrefix}-sandbox`}
          preset={type.sandbox}
          checked={value.sandbox}
          onChange={(sandbox) => onChange({ ...value, sandbox })}
        />
      ) : null}
      {usingSandbox ? null : fields.length > 0 ? (
        <>
          {type.zero_config ? (
            <p className="muted small">
              <Icon name="check" size={11} /> Every setting is optional: leave them empty to keep the data inside the
              project.
            </p>
          ) : null}
          <SchemaFields
            idPrefix={`${idPrefix}-settings`}
            fields={fields}
            draft={value.settings}
            errors={errors}
            onChange={(name, next) => onChange({ ...value, settings: { ...value.settings, [name]: next } })}
          />
        </>
      ) : (
        <p className="muted small">This store type has no settings.</p>
      )}
    </div>
  );
}
