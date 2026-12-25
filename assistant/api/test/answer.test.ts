import assert from "node:assert/strict";
import { test } from "node:test";
import { answer, type Writer } from "../src/answer/answer.js";
import { ClaudeWriter, verified } from "../src/answer/claude.js";
import { config } from "../src/config.js";
import { type Clause, Library } from "../src/library/library.js";

const library = Library.fromFolder(config.library);
const clause = library.clause("V001/3.2") as Clause;
const result = { hits: [{ clause, score: 1 }], method: "hybrid" as const, closest: 0.8 };
const good = { text: "Deccan credits 1% for each full week, up to 5%.", clause_id: "V001/3.2", quote: "up to a maximum of 5%" };

test("without a model, the best clause is quoted and cited", async () => {
  const reply = await answer("late delivery?", result, null);
  assert.deepEqual(reply.statements, [{ text: clause.text, clauseId: "V001/3.2" }]);
});

test("a question the library does not cover gets no answer", async () => {
  assert.equal((await answer("wifi?", { ...result, closest: 0.1 }, null)).found, false);
  assert.equal((await answer("wifi?", { ...result, hits: [], closest: null }, null)).found, false);
});

test("Claude, not the similarity cutoff, decides when it is available", async () => {
  const written = { found: true, statements: [{ text: "Yes.", clauseId: "V001/3.2" }], writtenBy: "ai" as const };
  assert.deepEqual(await answer("late?", { ...result, closest: 0.1 }, { write: async () => written }), written);
});

test("a checked answer is accepted", () => {
  const reply = verified({ found: true, statements: [good] }, "late?", [clause]);
  assert.deepEqual(reply?.statements, [{ text: good.text, clauseId: "V001/3.2" }]);
});

for (const [name, bad] of Object.entries({
  "cites a clause we never supplied": { ...good, clause_id: "V001/5.1" },
  "quotes words that are not in the clause": { ...good, quote: "up to a maximum of 50%" },
  "states a figure the clause does not contain": { ...good, text: "Deccan credits 7% for each week." },
})) {
  test(`an answer is refused when it ${name}`, () => {
    assert.equal(verified({ found: true, statements: [good, bad] }, "late?", [clause]), null);
  });
}

test("a broken or refused model answer falls back to quoting the clause", async () => {
  const writers: Writer[] = [
    { write: async () => null },
    { write: async () => { throw new Error("down"); } },
  ];
  for (const writer of writers) assert.equal((await answer("late?", result, writer)).writtenBy, "clause");
});

test("Claude's tool call becomes a cited answer", async () => {
  const create = async () => ({
    content: [{ type: "thinking" }, { type: "tool_use", input: { found: true, statements: [good] } }],
  });
  const writer = new ClaudeWriter({ messages: { create } } as never, "m");
  assert.equal((await writer.write("late?", [clause]))?.writtenBy, "ai");
});
