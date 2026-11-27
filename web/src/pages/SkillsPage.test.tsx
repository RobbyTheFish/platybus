import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Skill, SkillDetail } from "../api/skills";
import { apiError, json, mockApi, renderApp } from "../test/utils";
import { SkillsPage } from "./SkillsPage";

vi.mock("../editor/CodeEditor", () => ({
  default: ({ path, value, onChange }: { path: string; value: string; onChange: (v: string) => void }) => (
    <textarea aria-label={`Editor ${path}`} value={value} onChange={(e) => onChange(e.target.value)} />
  ),
}));

function skill(name: string, over: Partial<Skill> = {}): Skill {
  return {
    name,
    title: name.replace(/-/g, " "),
    description: `${name} description`,
    version: "1.0.0",
    tags: ["sql"],
    source: "bundled",
    enabled: true,
    ...over,
  };
}

function serve(initial: Skill[]) {
  let skills = initial;
  const contents: Record<string, string> = Object.fromEntries(initial.map((s) => [s.name, `# ${s.title}\n\nDo things.`]));
  const calls = mockApi((call) => {
    if (call.path === "/api/skills" && call.method === "GET") return json(skills);
    if (call.path === "/api/skills" && call.method === "POST") {
      const body = call.body as { name: string; content?: string };
      if (skills.some((s) => s.name === body.name)) return apiError(409, `skill '${body.name}' exists`, "conflict");
      const created = skill(body.name, { source: "custom", tags: [] });
      skills = [...skills, created];
      contents[body.name] = body.content ?? "";
      return json({ ...created, content: body.content ?? "" } satisfies SkillDetail, 201);
    }
    const one = /^\/api\/skills\/([^/]+)$/.exec(call.path);
    if (one) {
      const name = decodeURIComponent(one[1] ?? "");
      const found = skills.find((s) => s.name === name);
      if (!found) return apiError(404, "no such skill", "not_found");
      if (call.method === "GET") return json({ ...found, content: contents[name] ?? "" });
      if (call.method === "PATCH") {
        const body = call.body as { enabled?: boolean; content?: string };
        const next = { ...found, ...(body.enabled === undefined ? {} : { enabled: body.enabled }) };
        if (body.content !== undefined) contents[name] = body.content;
        skills = skills.map((s) => (s.name === name ? next : s));
        return json(next);
      }
      if (call.method === "DELETE") {
        skills = skills.filter((s) => s.name !== name);
        return json(null, 204);
      }
    }
    return undefined;
  });
  return { calls, contents };
}

describe("skills page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists installed skills and enables or disables them", async () => {
    const { calls } = serve([skill("sql-analyst"), skill("data-quality", { enabled: false, source: "remote" })]);
    renderApp(<SkillsPage />, "/p/test/skills");

    const list = await screen.findByRole("list", { name: "Installed skills" });
    const sql = within(list).getByRole("switch", { name: "Enable sql analyst" });
    const quality = within(list).getByRole("switch", { name: "Enable data quality" });
    expect(sql).toBeChecked();
    expect(quality).not.toBeChecked();
    expect(within(list).getByText("remote")).toBeInTheDocument();

    await userEvent.click(sql);
    await waitFor(() => expect(within(list).getByRole("switch", { name: "Enable sql analyst" })).not.toBeChecked());
    await userEvent.click(quality);
    await waitFor(() => expect(within(list).getByRole("switch", { name: "Enable data quality" })).toBeChecked());
    expect(calls.filter((c) => c.method === "PATCH").map((c) => [c.raw, c.body])).toEqual([
      ["/api/projects/test/skills/sql-analyst", { enabled: false }],
      ["/api/projects/test/skills/data-quality", { enabled: true }],
    ]);
    expect(screen.getByRole("link", { name: /Marketplace/ })).toHaveAttribute("href", "/marketplace?project=test");
  });

  it("opens a skill's content in the editor and saves changes", async () => {
    const { calls, contents } = serve([skill("sql-analyst")]);
    renderApp(<SkillsPage />, "/p/test/skills");
    await userEvent.click(await screen.findByRole("button", { name: "Edit sql analyst" }));
    const dialog = screen.getByRole("dialog");
    const editor = await within(dialog).findByLabelText("Editor skills/sql-analyst/SKILL.md");
    expect(editor).toHaveValue("# sql analyst\n\nDo things.");
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await userEvent.type(editor, " Always quote identifiers.");
    await userEvent.click(save);
    await waitFor(() => expect(contents["sql-analyst"]).toBe("# sql analyst\n\nDo things. Always quote identifiers."));
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      content: "# sql analyst\n\nDo things. Always quote identifiers.",
    });
    expect(await within(dialog).findByText("Saved")).toBeInTheDocument();
  });

  it("creates a skill from the template and opens it", async () => {
    const { calls } = serve([]);
    renderApp(<SkillsPage />, "/p/test/skills");
    expect(await screen.findByText("No skills yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /New skill/ }));
    const dialog = screen.getByRole("dialog", { name: "New skill" });
    await userEvent.type(within(dialog).getByLabelText(/Name/), "Bad Name!");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(within(dialog).getByText(/lowercase letters, digits and hyphens/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.clear(within(dialog).getByLabelText(/Name/));
    await userEvent.type(within(dialog).getByLabelText(/Name/), "revenue-metrics");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create" }));
    const editor = await screen.findByLabelText("Editor skills/revenue-metrics/SKILL.md");
    const post = calls.find((c) => c.method === "POST");
    expect(post?.raw).toBe("/api/projects/test/skills");
    const body = post?.body as { name: string; content: string };
    expect(body.name).toBe("revenue-metrics");
    expect(body.content).toMatch(/^---\nname: revenue-metrics\ntitle: Revenue metrics\n/);
    expect((editor as HTMLTextAreaElement).value).toBe(body.content);
  });

  it("removes a skill after confirmation", async () => {
    const { calls } = serve([skill("sql-analyst"), skill("dbt-modeling")]);
    renderApp(<SkillsPage />, "/p/test/skills");
    await userEvent.click(await screen.findByRole("button", { name: "Remove dbt modeling" }));
    const confirm = screen.getByRole("dialog", { name: "Remove skill" });
    expect(confirm).toHaveTextContent("skills/dbt-modeling/");
    await userEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Remove dbt modeling" }));
    await userEvent.click(within(screen.getByRole("dialog", { name: "Remove skill" })).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("switch", { name: "Enable dbt modeling" })).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "DELETE")?.raw).toBe("/api/projects/test/skills/dbt-modeling");
  });
});
