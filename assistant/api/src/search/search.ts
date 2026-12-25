import { type Clause, type Library, searchText } from "../library/library.js";
import { Bm25 } from "./bm25.js";
import type { Embedder } from "./embedder.js";

export const METHODS = ["keyword", "vector", "hybrid"] as const;
export type Method = (typeof METHODS)[number];

export interface Hit {
  clause: Clause;
  score: number;
}

export interface SearchResult {
  hits: Hit[];
  method: Method;
  /** Cosine similarity of the closest clause, or null when vectors were not used. */
  closest: number | null;
}

const RRF_K = 60; // the value from the original paper, not tuned here

/**
 * Reciprocal rank fusion. BM25 and cosine scores are on different scales, so hybrid search adds
 * up ranks, which needs no weights to tune.
 */
export function fuse(rankings: number[][]): Map<number, number> {
  const total = new Map<number, number>();
  for (const ranking of rankings) {
    ranking.forEach((item, rank) => total.set(item, (total.get(item) ?? 0) + 1 / (RRF_K + rank + 1)));
  }
  return total;
}

const ranked = (scores: Map<number, number>): number[] =>
  [...scores].sort((a, b) => b[1] - a[1] || a[0] - b[0]).map(([i]) => i);

export class SearchEngine {
  private readonly bm25: Bm25;
  private vectors: Float32Array[] | null = null;
  private embedder: Embedder | null = null;

  constructor(private readonly library: Library) {
    this.bm25 = new Bm25(library.clauses.map(searchText));
  }

  /** A hundred clauses are compared one by one in microseconds. Past ~100k, use pgvector. */
  async addVectors(embedder: Embedder): Promise<void> {
    const vectors = await embedder.embed(this.library.clauses.map(searchText));
    if (vectors.length !== this.library.clauses.length) throw new Error("A clause has no vector");
    this.vectors = vectors;
    this.embedder = embedder;
  }

  get hasVectors(): boolean {
    return this.vectors !== null;
  }

  /** Falls back to keyword search while the model is loading or if it could not be loaded. */
  async search(query: string, wanted: Method, limit = 5, documentId?: string): Promise<SearchResult> {
    const method = this.hasVectors ? wanted : "keyword";
    const { clauses } = this.library;
    const inScope = (i: number): boolean => !documentId || clauses[i]?.documentId === documentId;

    const keyword = new Map<number, number>();
    if (method !== "vector") {
      this.bm25.scores(query).forEach((s, i) => s > 0 && inScope(i) && keyword.set(i, s));
    }
    const vector = new Map<number, number>();
    if (method !== "keyword" && this.vectors && this.embedder) {
      const [q] = await this.embedder.embed([query]);
      this.vectors.forEach((v, i) => q && inScope(i) && vector.set(i, dot(q, v)));
    }

    const scores =
      method === "keyword" ? keyword
      : method === "vector" ? vector
      : fuse([ranked(keyword), ranked(vector)]);
    const hits = ranked(scores)
      .slice(0, limit)
      .map((i) => ({ clause: clauses[i] as Clause, score: scores.get(i) ?? 0 }));
    return { hits, method, closest: vector.size ? Math.max(...vector.values()) : null };
  }
}

function dot(a: Float32Array, b: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += (a[i] ?? 0) * (b[i] ?? 0);
  return sum;
}
