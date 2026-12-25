import assert from "node:assert/strict";
import { test } from "node:test";
import { config } from "../src/config.js";
import { score } from "../src/eval/metrics.js";
import { Library, parseDocument } from "../src/library/library.js";
import { Bm25, tokenize } from "../src/search/bm25.js";
import type { Embedder } from "../src/search/embedder.js";
import { fuse, SearchEngine } from "../src/search/search.js";

const library = Library.fromFolder(config.library);

/** Similar only to clauses that contain the given word, whatever the question says. */
export const pointsAt = (word: string): Embedder => ({
  embed: async (texts) =>
    texts.map((t) => (t.toLowerCase().includes(word) || texts.length === 1 ? Float32Array.of(1, 0) : Float32Array.of(0, 1))),
});

test("every sample document is read into numbered clauses", () => {
  assert.equal(library.documents.length, 8);
  assert.equal(library.clause("V002/5.1")?.heading, "Credit period");
  assert.match(library.clause("V002/5.1")?.text ?? "", /60 days/);
  assert.ok(library.clauses.every((c) => c.text.length > 20));
});

test("a document without an id is refused", () => {
  assert.throws(() => parseDocument("---\ntitle: X\n---\n## 1 A\ntext"), /needs an id/);
});

test("amounts and word endings match however they are written", () => {
  assert.deepEqual(tokenize("₹5,00,000"), ["500000"]);
  assert.deepEqual(tokenize("invoices invoiced invoicing"), ["invoic", "invoic", "invoic"]);
});

test("BM25 prefers the rarer word", () => {
  const [a = 0, b = 0, c = 0] = new Bm25(["steel price", "price list", "price price"]).scores("steel price");
  assert.ok(a > b && a > c);
});

test("fusion rewards agreement between methods", () => {
  const total = fuse([[1, 2, 3], [2, 4, 1]]);
  assert.equal([...total].sort((a, b) => b[1] - a[1])[0]?.[0], 2);
});

test("search falls back to keywords until vectors are ready", async () => {
  const engine = new SearchEngine(library);
  const before = await engine.search("Konkan credit period", "hybrid");
  assert.equal(before.method, "keyword");
  assert.equal(before.hits[0]?.clause.id, "V002/5.1");
  await engine.addVectors(pointsAt("cricket"));
  assert.equal((await engine.search("Konkan credit period", "hybrid")).method, "hybrid");
});

test("vector search uses meaning, not words", async () => {
  const engine = new SearchEngine(library);
  await engine.addVectors(pointsAt("detention"));
  assert.equal((await engine.search("zzz", "keyword")).hits.length, 0);
  assert.equal((await engine.search("zzz", "vector")).hits[0]?.clause.id, "V003/3.2");
});

test("a search can be limited to one document", async () => {
  const { hits } = await new SearchEngine(library).search("payment due", "keyword", 5, "V003");
  assert.ok(hits.length > 0 && hits.every((h) => h.clause.documentId === "V003"));
});

test("scores count ranks correctly", () => {
  const rows = [1, 2, 4, null].map((rank, id) => ({ id, kind: "k", rank }));
  assert.deepEqual(score(rows), { questions: 4, first: 1, top3: 2, top5: 3, mrr: 0.438 });
});
