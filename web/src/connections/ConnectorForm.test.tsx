import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { Connector, ConnectorValues } from "../api/types";
import { ConnectorForm } from "./ConnectorForm";
import { initialValues, starterSql, toPayloadValues, validateConnectionName, validateValues } from "./form";

const connector: Connector = {
  key: "demo",
  plugin: "demo",
  title: "Demo DB",
  description: "Every field kind",
  schemes: ["demo"],
  strategy: "attach",
  fields: [
    { name: "host", label: "Host", kind: "text", required: true, default: null, placeholder: "db.example.com", help: "Server name", options: [], secret: false },
    { name: "port", label: "Port", kind: "number", required: false, default: "5432", placeholder: null, help: null, options: [], secret: false },
    { name: "password", label: "Password", kind: "password", required: false, default: null, placeholder: null, help: null, options: [], secret: true },
    { name: "sslmode", label: "SSL mode", kind: "select", required: false, default: null, placeholder: null, help: null, options: ["disable", "require"], secret: false },
    { name: "readonly", label: "Read only", kind: "checkbox", required: false, default: "true", placeholder: null, help: "Never write", options: [], secret: false },
  ],
};

function Harness({ showErrors = false }: { showErrors?: boolean }) {
  const [values, setValues] = useState<ConnectorValues>(() => initialValues(connector));
  return (
    <>
      <ConnectorForm
        connector={connector}
        values={values}
        errors={showErrors ? validateValues(connector, values) : {}}
        onChange={(name, value) => setValues((v) => ({ ...v, [name]: value }))}
      />
      <output data-testid="payload">{JSON.stringify(toPayloadValues(connector, values))}</output>
    </>
  );
}

describe("ConnectorForm", () => {
  it("renders every field kind from the definitions with defaults, placeholders and help", () => {
    render(<Harness />);
    const host = screen.getByLabelText(/^Host/);
    expect(host).toHaveAttribute("type", "text");
    expect(host).toHaveAttribute("placeholder", "db.example.com");
    expect(host).toHaveAttribute("aria-required", "true");
    expect(host).toHaveAccessibleDescription("Server name");
    expect(screen.getByLabelText("Port")).toHaveValue("5432");
    expect(screen.getByLabelText("Port")).toHaveAttribute("inputmode", "numeric");
    expect(screen.getByLabelText("SSL mode")).toHaveDisplayValue("(default)");
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["(default)", "disable", "require"]);
    expect(screen.getByLabelText("Read only")).toBeChecked();
    // required marker only on required fields
    expect(screen.getAllByTitle("Required")).toHaveLength(1);
  });

  it("masks a secret field, toggles its visibility and says where it is stored", async () => {
    render(<Harness />);
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("autocomplete", "new-password");
    expect(password).toHaveAccessibleDescription(/Stored in the project's \.env ?, never shown again/);
    await userEvent.type(password, "hunter2");
    await userEvent.click(screen.getByRole("button", { name: "Show value" }));
    expect(password).toHaveAttribute("type", "text");
    await userEvent.click(screen.getByRole("button", { name: "Hide value" }));
    expect(password).toHaveAttribute("type", "password");
  });

  it("shows required and number validation errors next to the fields", async () => {
    render(<Harness showErrors />);
    expect(screen.getByText("Host is required.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Host/)).toHaveAttribute("aria-invalid", "true");
    await userEvent.type(screen.getByLabelText(/^Host/), "db1");
    expect(screen.queryByText("Host is required.")).not.toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Port"));
    await userEvent.type(screen.getByLabelText("Port"), "54x");
    expect(screen.getByText("Port must be a number.")).toBeInTheDocument();
  });

  it("builds the payload: trimmed text, untouched secret, no empty optionals", async () => {
    render(<Harness />);
    await userEvent.type(screen.getByLabelText(/^Host/), " db1 ");
    await userEvent.type(screen.getByLabelText("Password"), " p w ");
    await userEvent.selectOptions(screen.getByLabelText("SSL mode"), "require");
    await userEvent.click(screen.getByLabelText("Read only"));
    expect(JSON.parse(screen.getByTestId("payload").textContent ?? "")).toEqual({
      host: "db1",
      port: "5432",
      password: " p w ",
      sslmode: "require",
      readonly: false,
    });
  });
});

describe("connection name", () => {
  it("accepts SQL-alias names and explains what is wrong with the others", () => {
    expect(validateConnectionName("warehouse_2")).toBeNull();
    expect(validateConnectionName("_x")).toBeNull();
    expect(validateConnectionName("")).toMatch(/Enter a name/);
    expect(validateConnectionName("Bad-Name")).toMatch(/lowercase letters, digits and underscores/);
    expect(validateConnectionName("has space")).toMatch(/lowercase/);
    expect(validateConnectionName("1abc")).toMatch(/cannot start with a digit/);
    expect(validateConnectionName("a".repeat(63))).toBeNull();
    expect(validateConnectionName("a".repeat(64))).toMatch(/At most 63/);
  });

  it("prefills a query on the connection's catalog", () => {
    expect(starterSql("shop")).toBe("select * from shop.");
  });
});
