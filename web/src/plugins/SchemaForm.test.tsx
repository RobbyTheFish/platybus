import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { JsonSchema, PluginSettings } from "../api/types";
import { SchemaForm } from "./SchemaForm";
import { isSecretKey, parseServerErrors, schemaFields } from "./schema";

/** The Superset settings schema as Pydantic emits it (trimmed). */
const schema: JsonSchema = {
  $defs: {
    StaticDashboard: {
      type: "object",
      properties: {
        title: { title: "Title", type: "string" },
        path: { title: "Path", type: "string", description: "Path or full URL of the page to embed." },
        description: { anyOf: [{ type: "string" }, { type: "null" }], default: null, title: "Description" },
      },
      required: ["title", "path"],
    },
  },
  type: "object",
  properties: {
    url: { title: "Url", type: "string", description: "Base URL of the tool." },
    title: { anyOf: [{ type: "string" }, { type: "null" }], default: null, title: "Title" },
    dashboards: { type: "array", items: { $ref: "#/$defs/StaticDashboard" }, description: "Dashboards to list explicitly." },
    timeout: { type: "number", default: 5, exclusiveMinimum: 0, maximum: 60, description: "API timeout in seconds." },
    username: { anyOf: [{ type: "string" }, { type: "null" }], default: null },
    password: { anyOf: [{ type: "string" }, { type: "null" }], default: null, description: "Its password." },
    provider: { type: "string", enum: ["db", "ldap"], default: "db" },
    standalone: { type: "integer", default: 1, minimum: 0, maximum: 3 },
    verify_tls: { type: "boolean", default: true },
    headers: { type: "object", default: null },
  },
  required: ["url"],
};

function renderForm(settings: PluginSettings = {}, serverError: string | null = null) {
  const onSubmit = vi.fn<(settings: PluginSettings) => void>();
  render(
    <SchemaForm
      idPrefix="t"
      schema={schema}
      settings={settings}
      pending={false}
      serverError={serverError}
      onSubmit={onSubmit}
    />,
  );
  return onSubmit;
}

const save = () => userEvent.click(screen.getByRole("button", { name: "Save settings" }));

describe("SchemaForm", () => {
  it("maps JSON Schema types to controls with defaults, descriptions and required markers", () => {
    renderForm();
    expect(schemaFields(schema).map((f) => `${f.name}:${f.kind}`)).toEqual([
      "url:string",
      "title:string",
      "dashboards:list",
      "timeout:number",
      "username:string",
      "password:secret",
      "provider:enum",
      "standalone:integer",
      "verify_tls:boolean",
      "headers:json",
    ]);
    const url = screen.getByLabelText(/^URL/);
    expect(url).toHaveAttribute("aria-required", "true");
    expect(url).toHaveAccessibleDescription("Base URL of the tool.");
    expect(screen.getByLabelText("Timeout")).toHaveAttribute("placeholder", "5 (default)");
    expect(screen.getByLabelText("Standalone")).toHaveAttribute("placeholder", "1 (default)");
    expect(screen.getByLabelText("Provider")).toHaveDisplayValue("db (default)");
    expect(screen.getByLabelText("Verify tls")).toBeChecked();
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
    expect(screen.getByLabelText("Headers").tagName).toBe("TEXTAREA");
  });

  it("validates on the client before submitting", async () => {
    const onSubmit = renderForm();
    await userEvent.type(screen.getByLabelText("Timeout"), "0");
    await userEvent.type(screen.getByLabelText("Standalone"), "1.5");
    await userEvent.type(screen.getByLabelText("Headers"), "{{nope");
    await save();
    expect(screen.getByText("URL is required.")).toBeInTheDocument();
    expect(screen.getByText("Must be greater than 0.")).toBeInTheDocument();
    expect(screen.getByText("Standalone must be a whole number.")).toBeInTheDocument();
    expect(screen.getByText("Not valid JSON.")).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits typed values, leaving unset optionals to the server defaults", async () => {
    const onSubmit = renderForm();
    await userEvent.type(screen.getByLabelText(/^URL/), " http://localhost:8088 ");
    await userEvent.type(screen.getByLabelText("Timeout"), "2.5");
    await userEvent.selectOptions(screen.getByLabelText("Provider"), "ldap");
    await userEvent.click(screen.getByLabelText("Verify tls"));
    await userEvent.type(screen.getByLabelText("Password"), "s3cret");
    await save();
    expect(onSubmit).toHaveBeenCalledWith({
      url: "http://localhost:8088",
      dashboards: [],
      timeout: 2.5,
      password: "s3cret",
      provider: "ldap",
      verify_tls: false,
    });
  });

  it("never shows a stored secret and sends it back masked so the server keeps it", async () => {
    const onSubmit = renderForm({ url: "http://bi", username: "admin", password: "***" });
    const password = screen.getByLabelText("Password");
    expect(password).toHaveValue("");
    expect(password).toHaveAttribute("placeholder", expect.stringMatching(/stored — leave empty to keep/));
    expect(password).toHaveAccessibleDescription(/A value is stored; type a new one to replace it/);
    await save();
    expect(onSubmit).toHaveBeenLastCalledWith(
      expect.objectContaining({ url: "http://bi", username: "admin", password: "***" }),
    );
    // typing a new value replaces the stored one
    await userEvent.type(password, "new-pass");
    await save();
    expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ password: "new-pass" }));
  });

  it("edits the dashboards list: add, fill, validate and remove rows", async () => {
    const onSubmit = renderForm({
      url: "http://bi",
      dashboards: [{ title: "KPIs", path: "/superset/dashboard/1/" }],
    });
    const first = screen.getByRole("group", { name: "Dashboards 1" });
    expect(within(first).getByLabelText("Title")).toHaveValue("KPIs");
    expect(within(first).getByLabelText("Path")).toHaveValue("/superset/dashboard/1/");

    await userEvent.click(screen.getByRole("button", { name: /Add dashboard/ }));
    const second = screen.getByRole("group", { name: "Dashboards 2" });
    await userEvent.type(within(second).getByLabelText("Title"), "Sales");
    await save();
    expect(within(second).getByRole("alert")).toHaveTextContent("Path is required.");
    expect(onSubmit).not.toHaveBeenCalled();

    await userEvent.type(within(second).getByLabelText("Path"), "/superset/dashboard/2/");
    await userEvent.type(within(second).getByLabelText("Description"), "Weekly");
    await userEvent.click(screen.getByRole("button", { name: "Remove dashboard 1" }));
    await save();
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({
        dashboards: [{ title: "Sales", path: "/superset/dashboard/2/", description: "Weekly" }],
      }),
    );
  });

  it("shows server validation errors next to the fields until the form changes", async () => {
    const message = "platybus.yml: plugins.settings.superset: invalid configuration\n  - url: must start with http:// or https://";
    renderForm({ url: "nope" }, message);
    const url = screen.getByLabelText(/^URL/);
    expect(screen.getByText("must start with http:// or https://")).toBeInTheDocument();
    expect(url).toHaveAttribute("aria-invalid", "true");
    await userEvent.type(url, "x");
    expect(screen.queryByText("must start with http:// or https://")).not.toBeInTheDocument();
  });

  it("falls back to a general error when the message names no field", () => {
    renderForm({ url: "http://bi" }, "plugin 'superset' cannot be configured right now");
    expect(screen.getByRole("alert")).toHaveTextContent("plugin 'superset' cannot be configured right now");
  });
});

describe("schema helpers", () => {
  it("recognises secret-looking keys", () => {
    expect(["password", "api_key", "client_secret", "access_token", "apiKey"].every(isSecretKey)).toBe(true);
    expect(["url", "username", "provider", "timeout"].some(isSecretKey)).toBe(false);
  });

  it("splits server messages per field", () => {
    const fields = schemaFields(schema);
    expect(parseServerErrors("bad\n  - url: Field required\n  - dashboards.0.path: Field required", fields)).toEqual({
      byField: { url: "Field required", dashboards: "dashboards.0.path: Field required" },
      rest: "",
    });
    expect(parseServerErrors("boom", fields)).toEqual({ byField: {}, rest: "boom" });
  });
});
