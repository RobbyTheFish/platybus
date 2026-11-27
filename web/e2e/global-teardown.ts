/** Stop the end-to-end hub (`platybus down`) and remove its temporary directory. */
import { rmSync } from "node:fs";

import { HUB_ENV, platybus } from "./env";

export default async function globalTeardown(): Promise<void> {
  const hub = process.env[HUB_ENV];
  if (!hub) return;
  try {
    platybus(["down"], hub);
  } finally {
    try {
      rmSync(hub, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
    } catch (error) {
      // Windows may hold a file for a moment after the server exits: leave the temp dir
      console.warn(`could not remove ${hub}: ${String(error)}`);
    }
  }
}
