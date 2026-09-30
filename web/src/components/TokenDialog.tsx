import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { getToken, setToken, UNAUTHORIZED_EVENT } from "../api/client";

/**
 * Bearer token prompt. Opens on demand (`open`) or automatically when the API
 * answers 401. The token is stored in localStorage and sent with every request.
 */
export function TokenDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [auto, setAuto] = useState(false);
  const [value, setValue] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const client = useQueryClient();
  const visible = open || auto;

  useEffect(() => {
    const onUnauthorized = () => setAuto(true);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  useEffect(() => {
    const el = dialog.current;
    if (!el) return;
    if (visible && !el.open) {
      setValue(getToken() ?? "");
      if (typeof el.showModal === "function") el.showModal();
      else el.setAttribute("open", "");
    } else if (!visible && el.open) {
      el.close();
    }
  }, [visible]);

  const close = () => {
    setAuto(false);
    onClose();
  };

  const save = (token: string | null) => {
    setToken(token);
    close();
    void client.invalidateQueries();
  };

  return (
    <dialog ref={dialog} className="dialog" onClose={close} aria-labelledby="token-title">
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          save(value.trim() || null);
        }}
      >
        <h2 id="token-title">API token</h2>
        <p className="muted small">
          This server requires a bearer token (<code>server.token</code> in platybus.yml). It is
          kept in this browser only.
        </p>
        <input
          className="input"
          type="password"
          autoComplete="off"
          aria-label="Token"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          autoFocus
        />
        <div className="dialog-actions">
          <button type="button" className="btn btn-ghost" onClick={() => save(null)}>
            Forget
          </button>
          <button type="button" className="btn" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary">
            Save
          </button>
        </div>
      </form>
    </dialog>
  );
}
