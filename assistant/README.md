# Contract and policy assistant

Ask a question about a vendor contract or a finance policy, and get an answer that cites the
clause. The cited clause opens beside the answer, marked in its contract.

![An answer with its clause marked in the policy](../docs/images/assistant.png)

NestJS API, React screen, and FinPilot's own sign-in. The library holds six fictional vendor
contracts and two policies, 105 clauses in all.

## Run it

Start FinPilot first (`finpilot demo`), then, with Node 22 or newer:

```bash
cd assistant
npm ci --prefix api && npm ci --prefix web
npm run build --prefix web && npm run build --prefix api
npm start --prefix api
```

Open http://127.0.0.1:3100. The first start downloads the embedding model from Hugging Face. Until
it is ready, or if it cannot be fetched, keyword search is used and the screen says so.
`docker compose up --build` in the repository root starts everything together.

To have Claude write the answers, set `FINPILOT_ANTHROPIC_API_KEY`. Without it, the closest clause is
quoted word for word.

## Which search finds the right clause?

50 questions, written before any method was run ([questions](library/questions.json),
[every result](library/results.json)). Vectors come from `all-MiniLM-L6-v2`.

| Method | Right clause first | In the top 3 | In the top 5 |
| --- | --- | --- | --- |
| Keyword (BM25) | 26 | 28 | 33 |
| Vector | **31** | **43** | **46** |
| Hybrid (reciprocal rank fusion) | 29 | 40 | 43 |

| Right clause first | Keyword | Vector | Hybrid |
| --- | --- | --- | --- |
| Uses the clause's own words (16) | 16 | 15 | 16 |
| Says it in other words (19) | 1 | 11 | 5 |
| Describes a situation (15) | 9 | 5 | 8 |

**What this shows**

- Vector search clearly beats keyword search here. The gap comes from reworded questions: "Can I
  keep a present from a vendor?" shares almost no words with a clause about gifts.
- Hybrid did not win. Fusion gives both rankings equal weight, so when keyword search is lost, it
  drags good vector results down. Three questions out of 50 is still too small a gap to call.
- Vector is the default because it scored best. With part numbers or codes in the questions,
  hybrid would be worth measuring again.

**Limits.** One person wrote both the clauses and the questions, and 105 clauses is a small library.
Declining to answer is a weak point: the similarity cutoff refused only 5 of 10 questions the
library cannot answer, and turned away 7 of the 50 it can. So the closest clauses are always
shown, and when Claude is configured it decides instead. Claude's answers have been tested with
scripted replies, not yet measured with a live model.

Run it again with `npm run eval --prefix api`. CI does so on every push and fails if a method gets worse.

## Design notes

- **One clause is one chunk.** Contracts already come in numbered, self-contained clauses. Cutting
  by length would split sentences and blur the citations. The contract's title is indexed with each
  clause, because six contracts have a clause called "payment terms" or similar.
- **Citations are checked, not trusted.** Claude must return a quote with each statement. The
  answer is dropped, and the clause quoted instead, if the clause was not supplied, the quote is not
  in it word for word, or a figure appears in neither the clause nor the question.
- **No second user database.** Each request's token is checked with FinPilot and remembered for 30
  seconds. That is also how long a revoked user can keep reading.
- **Embeddings run locally,** so contract text stays on the server unless Claude is switched on.
- **Vectors are kept in memory.** Comparing 105 clauses takes microseconds. For a large library, or
  several servers, move them to pgvector, since FinPilot already runs on PostgreSQL.
- **The written policy matches the code.** A test fails if the policy document and FinPilot's
  `policy.yaml` state different limits.
