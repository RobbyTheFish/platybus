# Web-view dashboards (Superset, Redash)

The `superset` and `redash` dashboard plugins do not render anything themselves: they
list the dashboards of a tool you already run and show each one inside Platybus in an
`<iframe>` — next to the native YAML dashboards, under **Dashboards → provider tabs**.

```
Dashboards   [ Platybus ] [ Superset · web view ] [ Redash · web view ]
```

## Trying it locally

The [sandbox](../sandbox.md) runs both tools on demand, already set up with sample data:

```bash
platybus sandbox up superset     # http://127.0.0.1:18088, user platybus / platybus-sandbox
platybus sandbox up redash       # http://127.0.0.1:18500, platybus@example.com
```

Then **Plugins → Dashboards → Configure → Use sandbox** fills in the URL and credentials.
Open Platybus as `http://127.0.0.1:8765` so the tools are on the same site as the UI.

## Enabling a provider

1. Install the plugin: `pip install 'platybus[superset]'` or `'platybus[redash]'`
   (`'platybus[all]'` ships both; the `standard` extra does not include them).
2. Open **Plugins → Dashboards**, tick the provider and press **Configure**.
   At minimum set **URL** — the address of the tool *as your browser reaches it*
   (the frame is loaded by the browser, not by the Platybus server).
3. Optional: credentials (`username`/`password` for Superset, `api_key` for Redash) let
   Platybus list the dashboards through the tool's API. Secrets typed in the form are
   written to the project's `.env` and never shown again. Without credentials — or when
   the API is not reachable from the Platybus server — list the dashboards by hand in the
   **Dashboards** table of the form (`title`, `path`, `description`).

The same settings as YAML (`platybus.yml`; the UI saves its changes to `plugins.yml`):

```yaml
plugins:
  dashboards: [native, superset, redash]   # tab order
  settings:
    superset:
      url: http://localhost:8088
      username: admin
      password: ${SUPERSET_PASSWORD}
      standalone: 1                        # 1 hides Superset's navigation, 3 also the title
      dashboards:                          # optional static list instead of the API
        - { title: KPIs, path: /superset/dashboard/1/ }
    redash:
      url: http://localhost:5000
      api_key: ${REDASH_API_KEY}
```

A provider that is enabled but not configured still gets a tab; it shows the reason and a
**Configure** button that leads to its settings form.

## The tool must allow framing

Browsers refuse to show a page in a frame when the page forbids it
(`X-Frame-Options`, or `Content-Security-Policy: frame-ancestors`). Platybus cannot
override that — it has to be allowed on the tool's side. The frame is sandboxed with
`allow-scripts allow-same-origin allow-forms allow-popups allow-downloads` and sends no
referrer.

### Apache Superset

Superset ships with [Talisman](https://superset.apache.org/docs/security/#content-security-policy-csp)
enabled, which forbids framing by other origins. In `superset_config.py`:

```python
# Allow the Platybus origin to frame Superset (keep the rest of your CSP as it is).
TALISMAN_ENABLED = True
TALISMAN_CONFIG = {
    "content_security_policy": {
        # ... your existing directives ...
        "frame-ancestors": ["'self'", "http://localhost:8765", "https://platybus.example.com"],
    },
    "frame_options": None,  # do not send X-Frame-Options: SAMEORIGIN
    "force_https": False,  # only when Superset itself is served over http
}

# The login session must survive inside a third-party frame.
SESSION_COOKIE_SAMESITE = "None"  # requires https: SameSite=None cookies must be Secure
SESSION_COOKIE_SECURE = True
```

Notes:

- `TALISMAN_ENABLED = False` also "works" but removes every security header; prefer the
  `frame-ancestors` allow-list.
- **Session cookie.** With the default `SameSite=Lax` the browser does not send
  Superset's session cookie inside a frame on another site, so the frame shows the login
  page forever. Either serve both tools from the same site (same registrable domain, e.g.
  `platybus.example.com` and `bi.example.com`), or set `SameSite=None; Secure` as above
  (https only).
- **`standalone` mode.** Platybus appends `?standalone=<n>` to dashboards it found
  through the API: `1` hides Superset's top navigation, `3` also hides the dashboard
  title, `0` keeps the full Superset UI. For hand-listed dashboards put the parameter in
  `path` yourself.
- The user still signs in to Superset (in the frame or in another tab); Platybus does not
  forward credentials to the browser. For login-free embedding use Superset's guest
  tokens / "embedded dashboards", which are outside the scope of this plugin.

### Redash

Redash sends `X-Frame-Options: deny` for the application itself. Only **shared**
dashboards can be framed: open the dashboard in Redash → **Share** → enable *Allow public
access*; the resulting public URL (`/public/dashboards/<token>`) is embeddable and needs
no sign-in. With an `api_key` the plugin picks that public URL automatically; dashboards
that are not shared are still listed, marked "not shared: opens in a new tab".

Anyone who has the public URL can see the dashboard — share only what may be seen
without authentication.

## "Open in new tab" fallback

A browser does not tell the embedding page *why* a frame stayed empty, so Platybus cannot
detect a blocked frame reliably. Therefore every web-view page always shows:

- a toolbar with **Reload** and **Open in new tab**;
- a hint line under it with the same link; it turns into a warning when the frame has not
  finished loading after 8 seconds, or when Platybus is served over `https` and the tool
  over `http` (browsers block such mixed content outright).

If you see a blank frame or "refused to connect", the tool forbids framing (fix the
headers as described above) or needs a sign-in that its cookies cannot complete inside a
frame — use **Open in new tab**.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| "refused to connect" / blank frame | `X-Frame-Options` or CSP `frame-ancestors` | Allow the Platybus origin (Superset), share the dashboard (Redash) |
| Login page reloads in a loop | Session cookie is `SameSite=Lax` | Same site for both tools, or `SameSite=None; Secure` over https |
| Nothing loads, console says "mixed content" | Platybus on https, tool on http | Serve the tool over https |
| Provider tab says "not configured" | No `url` in its settings | **Plugins → Configure** |
| The list is empty | API not reachable / no credentials | Add credentials or list dashboards by hand |
| The frame works for you, not for a colleague | `url` points to `localhost` | Use an address every browser can reach |
