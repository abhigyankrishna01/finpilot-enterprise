import type { Clause } from "../library/library.js";
import type { SearchResult } from "../search/search.js";

export interface Statement {
  text: string;
  clauseId: string;
}

export interface Answer {
  found: boolean;
  statements: Statement[];
  /** "clause" quotes the best clause as it stands; "ai" was written by Claude and checked. */
  writtenBy: "clause" | "ai";
}

export interface Writer {
  /** Returns null when there is no answer that passes the checks. */
  write(question: string, clauses: Clause[]): Promise<Answer | null>;
}

/**
 * Without a model to judge, a best match below this similarity is shown as "no clear match". Set
 * before measuring, and it measures poorly (see the README), so it never hides the clauses and it
 * is not used when Claude can read them and decide.
 */
export const MIN_SIMILARITY = 0.35;

const NOT_FOUND: Answer = { found: false, statements: [], writtenBy: "clause" };

export async function answer(
  question: string,
  result: SearchResult,
  writer: Writer | null,
): Promise<Answer> {
  const [best] = result.hits;
  if (!best) return NOT_FOUND;
  const written = await writer?.write(question, result.hits.map((h) => h.clause)).catch((error) => {
    console.error(JSON.stringify({ msg: "writer failed, quoting the clause", error: String(error) }));
    return null;
  });
  if (written) return written;
  if (result.closest !== null && result.closest < MIN_SIMILARITY) return NOT_FOUND;
  return {
    found: true,
    statements: [{ text: best.clause.text, clauseId: best.clause.id }],
    writtenBy: "clause",
  };
}
