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

/** Below this similarity nothing in the library is about the question. Set in advance, not tuned. */
export const MIN_SIMILARITY = 0.35;

const NOT_FOUND: Answer = { found: false, statements: [], writtenBy: "clause" };

export async function answer(
  question: string,
  result: SearchResult,
  writer: Writer | null,
): Promise<Answer> {
  const [best] = result.hits;
  if (!best || (result.closest !== null && result.closest < MIN_SIMILARITY)) return NOT_FOUND;
  const written = await writer?.write(question, result.hits.map((h) => h.clause)).catch((error) => {
    console.error(JSON.stringify({ msg: "writer failed, quoting the clause", error: String(error) }));
    return null;
  });
  return written ?? {
    found: true,
    statements: [{ text: best.clause.text, clauseId: best.clause.id }],
    writtenBy: "clause",
  };
}
