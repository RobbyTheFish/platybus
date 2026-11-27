/**
 * Types for assistant skills (`/api/projects/{id}/skills`) and the skills marketplace
 * (`/api/skills/marketplace`).
 *
 * Hand-written from the API contract: the endpoints are not in `openapi.json` yet.
 * Replace with aliases of the generated schema once they are.
 */

export type SkillSource = "bundled" | "remote" | (string & {});

/** A skill offered by the marketplace (bundled with a plugin or from the remote index). */
export interface MarketplaceSkill {
  name: string;
  title: string;
  description: string;
  version: string;
  tags: string[];
  author: string | null;
  source: SkillSource;
  plugin: string | null;
  /** Installed in the project given as `?project=`. */
  installed: boolean;
}

/** A skill installed in a project. */
export interface Skill {
  name: string;
  title: string;
  description: string;
  version: string;
  tags: string[];
  source: string;
  enabled: boolean;
}

export interface SkillDetail extends Skill {
  /** The skill's `SKILL.md` text. */
  content: string;
}

/** `POST /api/projects/{id}/skills`: from the marketplace (`name`) or custom (`content`). */
export interface SkillCreate {
  name: string;
  content?: string;
}

export interface SkillUpdate {
  enabled?: boolean;
  content?: string;
}
