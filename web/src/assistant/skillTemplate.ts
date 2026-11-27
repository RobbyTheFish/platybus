/** Names of project skills: the folder under `skills/`. */
const SKILL_NAME = /^[a-z0-9][a-z0-9-]{0,62}$/;

export function skillNameError(name: string): string | null {
  if (!name) return "Name is required.";
  if (!SKILL_NAME.test(name)) return "Use lowercase letters, digits and hyphens (start with a letter or digit).";
  return null;
}

function titleOf(name: string): string {
  const text = name.replace(/-+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** `SKILL.md` of a new custom skill: front matter, then the instructions. */
export function skillTemplate(name: string): string {
  const title = titleOf(name);
  return `---
name: ${name}
title: ${title}
description: When the assistant should use this skill, in one sentence.
version: 0.1.0
tags: []
---

# ${title}

Instructions for the assistant. Be specific about this project:

- which tables hold the facts and which hold the dimensions;
- how the key metrics are defined (filters, currencies, time zones);
- what to check before answering, and how to present the result.
`;
}
