import { Inject, Injectable, Logger, type OnModuleInit } from "@nestjs/common";
import { type Answer, answer, type Writer } from "./answer/answer.js";
import type { Clause, Library } from "./library/library.js";
import type { Embedder } from "./search/embedder.js";
import { type Method, SearchEngine } from "./search/search.js";

export const LIBRARY = Symbol("library");
export const WRITER = Symbol("writer");
export const EMBEDDER = Symbol("embedder");
export type LoadEmbedder = () => Promise<Embedder>;

export interface Reply extends Answer {
  method: Method;
  sources: Clause[];
}

@Injectable()
export class AssistantService implements OnModuleInit {
  private readonly log = new Logger(AssistantService.name);
  readonly engine: SearchEngine;
  vectors: "loading" | "ready" | "unavailable" = "loading";

  constructor(
    @Inject(LIBRARY) readonly library: Library,
    @Inject(WRITER) private readonly writer: Writer | null,
    @Inject(EMBEDDER) private readonly loadEmbedder: LoadEmbedder,
  ) {
    this.engine = new SearchEngine(library);
  }

  /** Not awaited: keyword search works at once, and vectors join when the model is ready. */
  onModuleInit(): void {
    void this.addVectors();
  }

  async addVectors(): Promise<void> {
    try {
      await this.engine.addVectors(await this.loadEmbedder());
      this.vectors = "ready";
      this.log.log(`Indexed ${this.library.clauses.length} clauses`);
    } catch (error) {
      this.vectors = "unavailable";
      this.log.error(`No embedding model, using keyword search only: ${String(error)}`);
    }
  }

  async ask(question: string, method: Method, documentId?: string): Promise<Reply> {
    const started = performance.now();
    const result = await this.engine.search(question, method, 5, documentId);
    const reply = await answer(question, result, this.writer);
    // The question itself is not logged: it can contain names and amounts.
    this.log.log(
      JSON.stringify({
        method: result.method, found: reply.found, writtenBy: reply.writtenBy,
        clauses: reply.statements.map((s) => s.clauseId), ms: Math.round(performance.now() - started),
      }),
    );
    return { ...reply, method: result.method, sources: result.hits.map((h) => h.clause) };
  }
}
