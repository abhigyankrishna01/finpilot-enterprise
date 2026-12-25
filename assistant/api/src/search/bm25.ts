const STOP = new Set(
  ("a an and any are as at be by can do does for from get had has have how i if in is it its me my of on or our " +
    "should that the their them they this to us was we what when which who will with you your").split(" "),
);

/** Lower-case words and numbers. "₹5,00,000" becomes 500000 and "GSTR-2B" stays findable. */
export function tokenize(text: string): string[] {
  const words = text
    .toLowerCase()
    .replace(/(\d),(?=\d)/g, "$1")
    .match(/[a-z0-9]+(?:\.\d+)?/g);
  return (words ?? []).filter((w) => !STOP.has(w)).map(stem);
}

/** Just enough to join plurals and simple verb forms: invoices, invoiced, invoicing. */
function stem(word: string): string {
  if (word.length < 5 || /\d/.test(word)) return word.replace(/^([a-z]{3,})s$/, "$1");
  return word.replace(/(?:ies)$/, "y").replace(/(?:ing|ed|es|s)$/, "").replace(/e$/, "");
}

/** Okapi BM25 with the usual constants. They were not tuned on the test questions. */
export class Bm25 {
  private readonly docs: Map<string, number>[];
  private readonly lengths: number[];
  private readonly average: number;
  private readonly documentFrequency = new Map<string, number>();

  constructor(texts: string[], private readonly k1 = 1.2, private readonly b = 0.75) {
    const tokens = texts.map(tokenize);
    this.lengths = tokens.map((t) => t.length);
    this.average = this.lengths.reduce((a, n) => a + n, 0) / Math.max(1, texts.length);
    this.docs = tokens.map((list) => {
      const counts = new Map<string, number>();
      for (const t of list) counts.set(t, (counts.get(t) ?? 0) + 1);
      for (const t of counts.keys()) {
        this.documentFrequency.set(t, (this.documentFrequency.get(t) ?? 0) + 1);
      }
      return counts;
    });
  }

  scores(query: string): number[] {
    const terms = [...new Set(tokenize(query))];
    return this.docs.map((counts, i) => {
      let score = 0;
      for (const term of terms) {
        const tf = counts.get(term);
        if (!tf) continue;
        const df = this.documentFrequency.get(term) ?? 0;
        const idf = Math.log(1 + (this.docs.length - df + 0.5) / (df + 0.5));
        const length = (this.lengths[i] ?? 0) / this.average;
        score += (idf * tf * (this.k1 + 1)) / (tf + this.k1 * (1 - this.b + this.b * length));
      }
      return score;
    });
  }
}
