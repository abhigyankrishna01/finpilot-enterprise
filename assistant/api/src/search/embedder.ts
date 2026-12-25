/** Turns text into unit-length vectors, so a dot product is the cosine similarity. */
export interface Embedder {
  embed(texts: string[]): Promise<Float32Array[]>;
}

/** all-MiniLM-L6-v2, 384 dimensions, on the CPU. Contract text never leaves the server. */
export class MiniLmEmbedder implements Embedder {
  private constructor(
    private readonly run: (texts: string[]) => Promise<{ data: Float32Array; size: number }>,
  ) {}

  static async load(cacheDir: string): Promise<MiniLmEmbedder> {
    const { env, pipeline } = await import("@huggingface/transformers");
    env.cacheDir = cacheDir;
    const extract = await pipeline("feature-extraction", "Xenova/all-MiniLM-L6-v2", { dtype: "q8" });
    return new MiniLmEmbedder(async (texts) => {
      const out = await extract(texts, { pooling: "mean", normalize: true });
      return { data: Float32Array.from(out.data as Float32Array), size: out.dims.at(-1) ?? 0 };
    });
  }

  async embed(texts: string[]): Promise<Float32Array[]> {
    const vectors: Float32Array[] = [];
    // Small batches: padding every clause to the longest one wastes time.
    for (let i = 0; i < texts.length; i += 16) {
      const { data, size } = await this.run(texts.slice(i, i + 16));
      for (let at = 0; at < data.length; at += size) vectors.push(data.slice(at, at + size));
    }
    return vectors;
  }
}
