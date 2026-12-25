/** Fails if a change makes any search method clearly worse than the published results. */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { config } from "../config.js";
import type { Scores } from "./metrics.js";

type Report = { methods: Record<string, Scores> };
const file = `${config.library}/results.json`;
const now = JSON.parse(readFileSync(file, "utf8")) as Report;
const published = JSON.parse(
  execFileSync("git", ["show", "HEAD:./results.json"], { cwd: config.library, encoding: "utf8" }),
) as Report;

// Rounding differs a little between processors, so allow two questions of movement.
const worse = Object.entries(published.methods).filter(
  ([method, before]) => (now.methods[method]?.top3 ?? 0) < before.top3 - 2,
);
if (worse.length > 0) {
  console.error(`Search got worse: ${worse.map(([method]) => method).join(", ")}`);
  process.exit(1);
}
console.log("Search is as good as published");
