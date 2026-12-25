import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import "reflect-metadata";
import type { INestApplication } from "@nestjs/common";
import { Test } from "@nestjs/testing";

/** Stands in for FinPilot: two known tokens, one of them without the right to read. */
const finpilot = createServer((request, response) => {
  const users: Record<string, object> = {
    "Bearer good": { username: "asha", name: "Asha", role: "clerk", permissions: ["view"] },
    "Bearer noview": { username: "x", name: "X", role: "none", permissions: [] },
  };
  const user = users[request.headers.authorization ?? ""];
  response.writeHead(user ? 200 : 401, { "Content-Type": "application/json" }).end(JSON.stringify(user ?? {}));
});
let app: INestApplication;
let url = "";

before(async () => {
  await new Promise<void>((done) => finpilot.listen(0, "127.0.0.1", done));
  process.env.FINPILOT_URL = `http://127.0.0.1:${(finpilot.address() as AddressInfo).port}`;
  const { AppModule } = await import("../src/app.module.js");
  const { EMBEDDER, WRITER } = await import("../src/assistant.service.js");
  const module = await Test.createTestingModule({ imports: [AppModule] })
    .overrideProvider(EMBEDDER).useValue(async () => { throw new Error("no model in tests"); })
    .overrideProvider(WRITER).useValue(null)
    .compile();
  app = module.createNestApplication({ logger: false });
  await app.listen(0, "127.0.0.1");
  url = `http://127.0.0.1:${(app.getHttpServer().address() as AddressInfo).port}`;
});
after(async () => {
  await app.close();
  finpilot.close();
});

const ask = (body: object, token = "good") =>
  fetch(`${url}/api/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });

test("nothing is readable without a FinPilot sign-in", async () => {
  assert.equal((await fetch(`${url}/api/documents`)).status, 401);
  assert.equal((await ask({ question: "terms?" }, "forged")).status, 401);
  assert.equal((await ask({ question: "terms?" }, "noview")).status, 403);
});

test("an answer cites its clause and lists its sources", async () => {
  const response = await ask({ question: "What detention does Nilgiri charge?" });
  assert.equal(response.status, 200);
  const reply = (await response.json()) as { statements: { clauseId: string }[]; sources: { id: string }[]; method: string };
  assert.equal(reply.statements[0]?.clauseId, "V003/3.2");
  assert.ok(reply.sources.some((s) => s.id === "V003/3.2"));
  assert.equal(reply.method, "keyword"); // the model did not load, and the service still answers
});

test("bad requests are explained", async () => {
  for (const [body, status] of [[{}, 400], [{ question: "x".repeat(501) }, 400], [{ question: "terms?", method: "magic" }, 400], [{ question: "terms?", documentId: "V999" }, 404]] as const) {
    assert.equal((await ask(body)).status, status);
  }
});

test("health says whether vectors are in use", async () => {
  assert.deepEqual(await (await fetch(`${url}/healthz`)).json(), { status: "ok", vectors: "unavailable" });
});
