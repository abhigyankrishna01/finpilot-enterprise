/**
 * How often does each search method find the right clause?
 *
 * The questions were fixed before any method was run. No constant in the search code was chosen
 * by looking at these results.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { MIN_SIMILARITY } from "../answer/answer.js";
import { config } from "../config.js";
import { Library } from "../library/library.js";
import { MiniLmEmbedder } from "../search/embedder.js";
import { METHODS, type Method, SearchEngine } from "../search/search.js";
import { type Ranked, score } from "./metrics.js";

interface Questions {
  answerable: { id: number; kind: string; q: string; clauses: string[] }[];
  unanswerable: string[];
}

const library = Library.fromFolder(config.library);
const questions = JSON.parse(readFileSync(`${config.library}/questions.json`, "utf8")) as Questions;
for (const { id, clauses } of questions.answerable) {
  for (const c of clauses) if (!library.clause(c)) throw new Error(`Question ${id} expects ${c}, which does not exist`);
}

const engine = new SearchEngine(library);
await engine.addVectors(await MiniLmEmbedder.load(config.modelCache));

const kinds = [...new Set(questions.answerable.map((q) => q.kind))];
const methods: Record<string, unknown> = {};
const ranks = new Map<Method, Ranked[]>();
for (const method of METHODS) {
  const rows: Ranked[] = [];
  const times: number[] = [];
  for (const { id, kind, q, clauses } of questions.answerable) {
    const started = performance.now();
    const { hits } = await engine.search(q, method, 10);
    times.push(performance.now() - started);
    const at = hits.findIndex((h) => clauses.includes(h.clause.id));
    rows.push({ id, kind, rank: at < 0 ? null : at + 1 });
  }
  ranks.set(method, rows);
  methods[method] = {
    ...score(rows),
    medianMs: Number(times.sort((a, b) => a - b)[Math.floor(times.length / 2)]?.toFixed(1)),
    byKind: Object.fromEntries(kinds.map((k) => [k, score(rows.filter((r) => r.kind === k))])),
  };
}

const similarity = async (q: string): Promise<number> => (await engine.search(q, "vector", 1)).closest ?? 0;
const refused = await Promise.all(questions.unanswerable.map(similarity));
const kept = await Promise.all(questions.answerable.map((q) => similarity(q.q)));

const report = {
  model: "all-MiniLM-L6-v2 (q8)",
  documents: library.documents.length,
  clauses: library.clauses.length,
  methods,
  notFound: {
    threshold: MIN_SIMILARITY,
    unanswerable: refused.length,
    correctlyRefused: refused.filter((s) => s < MIN_SIMILARITY).length,
    answerable: kept.length,
    wronglyRefused: kept.filter((s) => s < MIN_SIMILARITY).length,
  },
  // Where each method put the right clause, so every miss can be looked up.
  questions: questions.answerable.map(({ id, kind, q, clauses }, i) => ({
    id, kind, q, clauses, ranks: Object.fromEntries(METHODS.map((m) => [m, ranks.get(m)?.[i]?.rank ?? null])),
  })),
};
writeFileSync(`${config.library}/results.json`, `${JSON.stringify(report, null, 1)}\n`);
console.table(
  Object.fromEntries(METHODS.map((m) => {
    const { byKind: _, ...row } = methods[m] as Record<string, unknown>;
    return [m, row];
  })),
);
console.log(JSON.stringify(report.notFound));
