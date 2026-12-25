export interface Ranked {
  id: number;
  kind: string;
  /** Position of the first correct clause, starting at 1, or null if it was not in the top 10. */
  rank: number | null;
}

export interface Scores {
  questions: number;
  first: number;
  top3: number;
  top5: number;
  mrr: number;
}

export function score(rows: Ranked[]): Scores {
  const within = (k: number): number => rows.filter((r) => r.rank !== null && r.rank <= k).length;
  const mrr = rows.reduce((sum, r) => sum + (r.rank ? 1 / r.rank : 0), 0) / Math.max(1, rows.length);
  return { questions: rows.length, first: within(1), top3: within(3), top5: within(5), mrr: Number(mrr.toFixed(3)) };
}
