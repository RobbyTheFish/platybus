import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { useServices } from "../api/hooks/hub";
import { useAddStore, useRemoveStore, useSetDefaultStore, useStores, useTestStore } from "../api/hooks/stores";
import { useProjectPath } from "../api/project";
import type { Store, StoreCheck, StoreType } from "../api/types";
import { CapabilityBadges } from "../components/Capabilities";
import { ConfirmDialog, Dialog } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { PageHeader } from "../components/Layout";
import { EmptyState, ErrorState, QueryState } from "../components/States";
import { CheckStatus } from "../connections/CheckResult";
import { errorMessage } from "../lib/errors";
import { StoreSettingsForm, StoreTypeCards } from "../stores/StoreSettings";
import { categoryTitle, newStoreDraft, storeServerErrors, storeSettings, validateStore, type StoreDraft } from "../stores/model";

type TestState = { pending: true } | { pending: false; result?: StoreCheck; error?: string };

function AddStore({ types, taken, onDone }: { types: StoreType[]; taken: Set<string>; onDone: () => void }) {
  const add = useAddStore();
  const [draft, setDraft] = useState<StoreDraft | null>(null);
  const [makeDefault, setMakeDefault] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const type = types.find((t) => t.key === draft?.type);

  if (!draft || !type) {
    return (
      <StoreTypeCards
        types={types}
        selected={null}
        onSelect={(t) => {
          let name = t.category === "warehouse" ? "warehouse" : "lake";
          for (let i = 2; taken.has(name); i += 1) name = `${t.key}_${i}`;
          setDraft(newStoreDraft(t, name));
        }}
      />
    );
  }

  const errors = validateStore(type, draft);
  if (taken.has(draft.name)) errors.name = "The project already has a store with this name.";
  const server = add.error ? storeServerErrors(type, errorMessage(add.error)) : { byField: {}, rest: "" };
  const shown = { ...server.byField, ...(submitted ? errors : {}) };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(errors).length > 0) return;
    add.mutate(
      {
        name: draft.name,
        type: draft.type,
        settings: storeSettings(type, draft),
        sandbox: draft.sandbox && Boolean(type.sandbox),
        make_default: makeDefault,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <div className="wizard-head">
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setDraft(null)}>
          <Icon name="chevronLeft" /> Store types
        </button>
        <span className="strong">{type.title}</span>
        <span className="chip chip-sm">{categoryTitle(type.category)}</span>
      </div>
      <CapabilityBadges capabilities={type.capabilities} />
      <StoreSettingsForm idPrefix="add-store" type={type} value={draft} errors={shown} onChange={(next) => { add.reset(); setDraft(next); }} />
      <label className="check-row">
        <input type="checkbox" checked={makeDefault} onChange={(e) => setMakeDefault(e.target.checked)} />
        Make it the primary store (unqualified <code>schema.table</code> names and new loads go there)
      </label>
      {add.error && (server.rest || Object.keys(server.byField).length === 0) ? (
        <div className="notice notice-error" role="alert">
          <div className="notice-title">
            <Icon name="alert" /> The store was not added
          </div>
          <pre className="notice-message">{server.rest || errorMessage(add.error)}</pre>
        </div>
      ) : null}
      <div className="dialog-actions">
        <button type="button" className="btn" onClick={onDone}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={add.isPending}>
          {add.isPending ? <span className="spinner spinner-xs" /> : null}
          Add and attach
        </button>
      </div>
    </form>
  );
}

function Location({ store }: { store: Store }) {
  const entries = Object.entries(store.info);
  if (entries.length === 0) return <span className="muted">—</span>;
  return (
    <dl className="kv kv-compact">
      {entries.map(([k, v]) => (
        <div key={k}>
          <dt>{k.replace(/_/g, " ")}</dt>
          <dd className="mono url-wrap" title={v}>
            {v}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Store → Stores: where the project's tables live. */
export function StoresPage() {
  const stores = useStores();
  const services = useServices();
  const test = useTestStore();
  const setDefault = useSetDefaultStore();
  const remove = useRemoveStore();
  const path = useProjectPath();
  const [adding, setAdding] = useState(false);
  const [tests, setTests] = useState<Record<string, TestState>>({});
  const [promoting, setPromoting] = useState<Store | null>(null);
  const [removing, setRemoving] = useState<Store | null>(null);

  const runTest = (name: string) => {
    setTests((t) => ({ ...t, [name]: { pending: true } }));
    test.mutate(name, {
      onSuccess: (result) => setTests((t) => ({ ...t, [name]: { pending: false, result } })),
      onError: (err) => setTests((t) => ({ ...t, [name]: { pending: false, error: errorMessage(err) } })),
    });
  };

  const list = stores.data ?? [];
  const primary = list.find((s) => s.primary);

  return (
    <div className="page">
      <PageHeader
        title="Stores"
        subtitle={
          <>
            Where tables live. The primary store is the default catalog in SQL; every other store is addressed as{" "}
            <code>store.schema.table</code> — see the <Link to={path("/catalog")}>Catalog</Link>.
          </>
        }
        actions={
          <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>
            <Icon name="plus" /> Add store
          </button>
        }
      />
      <QueryState query={stores} feature="Stores">
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No stores">Add a store to keep the project&apos;s tables.</EmptyState>
          ) : (
            <div className="panel panel-flush">
              <div className="grid-scroll">
                <table className="data-grid" aria-label="Stores">
                  <thead>
                    <tr>
                      <th scope="col">Store</th>
                      <th scope="col">Type</th>
                      <th scope="col">Status</th>
                      <th scope="col">Capabilities</th>
                      <th scope="col">Location</th>
                      <th scope="col"><span className="visually-hidden">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((s) => {
                      const state = tests[s.name];
                      return (
                        <tr key={s.name}>
                          <td>
                            <Link
                              className="mono strong"
                              to={`${path("/catalog")}${s.primary ? "" : `?store=${encodeURIComponent(s.name)}`}`}
                            >
                              {s.name}
                            </Link>
                            {s.primary ? (
                              <div>
                                <span className="chip chip-sm chip-good">
                                  <Icon name="star" size={10} /> primary
                                </span>
                              </div>
                            ) : null}
                          </td>
                          <td>
                            {s.title} <span className="chip chip-sm">{s.type}</span>
                            <div className="muted small">{categoryTitle(s.category)}</div>
                          </td>
                          <td>
                            {s.status === "error" ? (
                              <span className="test-fail small wrap" title={s.error ?? undefined}>
                                <Icon name="alert" size={12} /> {s.error ?? "error"}
                              </span>
                            ) : (
                              <span className="test-ok small">
                                <Icon name="check" size={12} /> attached
                              </span>
                            )}
                            {state ? (
                              <div className="small">
                                {state.pending ? (
                                  <span className="muted">
                                    <span className="spinner spinner-xs" /> testing…
                                  </span>
                                ) : state.result ? (
                                  <span title={state.result.message}>
                                    <CheckStatus check={{ ...state.result, details: {} }} />
                                    {!state.result.ok ? <div className="test-fail wrap">{state.result.message}</div> : null}
                                  </span>
                                ) : (
                                  <span className="test-fail">{state.error}</span>
                                )}
                              </div>
                            ) : null}
                          </td>
                          <td>
                            <CapabilityBadges capabilities={s.capabilities} />
                          </td>
                          <td className="small">
                            <Location store={s} />
                          </td>
                          <td className="right">
                            <span className="row-actions">
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={state?.pending === true}
                                onClick={() => runTest(s.name)}
                              >
                                <Icon name="bolt" size={12} /> Test
                              </button>
                              {s.primary ? null : (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => {
                                    setDefault.reset();
                                    setPromoting(s);
                                  }}
                                >
                                  Make primary
                                </button>
                              )}
                              <button
                                type="button"
                                className="btn btn-sm btn-ghost btn-icon"
                                aria-label={`Remove store ${s.name}`}
                                title={s.primary ? "The primary store cannot be removed" : "Remove"}
                                disabled={s.primary}
                                onClick={() => {
                                  remove.reset();
                                  setRemoving(s);
                                }}
                              >
                                <Icon name="trash" size={12} />
                              </button>
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )
        }
      </QueryState>

      <Dialog open={adding} onClose={() => setAdding(false)} title="Add store" size="lg">
        <QueryState query={services} feature="Services">
          {(catalog) => (
            <AddStore types={catalog.stores} taken={new Set(list.map((s) => s.name))} onDone={() => setAdding(false)} />
          )}
        </QueryState>
      </Dialog>

      <ConfirmDialog
        open={promoting !== null}
        title="Change the primary store"
        confirmLabel="Make primary"
        pending={setDefault.isPending}
        error={setDefault.error ? <ErrorState error={setDefault.error} title="Could not change it" compact /> : null}
        onClose={() => setPromoting(null)}
        onConfirm={() => promoting && setDefault.mutate(promoting.name, { onSuccess: () => setPromoting(null) })}
      >
        <p>
          Make <span className="mono strong">{promoting?.name}</span> the primary store? Unqualified table names in SQL,
          models and new loads will point to it
          {primary ? (
            <>
              ; tables of <span className="mono">{primary.name}</span> are then addressed as{" "}
              <code>{primary.name}.schema.table</code>
            </>
          ) : null}
          . Existing tables are not moved, and run history (watermarks of incremental loads) starts fresh in the new
          store. The project is reopened.
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={removing !== null}
        title="Remove store"
        confirmLabel="Remove"
        danger
        pending={remove.isPending}
        error={
          remove.error ? (
<ErrorState error={remove.error} title="Could not remove" compact />
          ) : null
        }
        onClose={() => setRemoving(null)}
        onConfirm={() => removing && remove.mutate(removing.name, { onSuccess: () => setRemoving(null) })}
      >
        <p>
          Detach <span className="mono strong">{removing?.name}</span> and remove it from <code>stores.yml</code>? The data
          itself is not deleted; add the store again to see it.
        </p>
      </ConfirmDialog>
    </div>
  );
}
