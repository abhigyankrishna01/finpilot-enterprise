import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

export interface Clause {
  id: string; // "V001/5.1"
  documentId: string;
  documentTitle: string;
  number: string;
  heading: string;
  text: string;
}

export interface LibraryDocument {
  id: string;
  title: string;
  vendor: string | null;
  clauses: Clause[];
}

/**
 * One clause is one chunk. Contracts are already divided into self-contained numbered clauses, so
 * splitting by length would only cut sentences apart and make citations vague.
 */
export function parseDocument(source: string): LibraryDocument {
  const [, header = "", body = ""] = source.split(/^---\s*$/m);
  const meta = Object.fromEntries(
    [...header.matchAll(/^(\w+):\s*(.+)$/gm)].map(([, key, value]) => [key, value?.trim()]),
  );
  const { id, title, vendor } = meta;
  if (!id || !title) throw new Error("A library document needs an id and a title");
  const clauses = body
    .split(/^## /m)
    .slice(1)
    .map((part): Clause => {
      const [first = "", ...rest] = part.split("\n");
      const heading = /^(\S+)\s+(.+)$/.exec(first.trim());
      if (!heading) throw new Error(`${id}: a clause needs a number and a heading: "${first}"`);
      const [, number = "", name = ""] = heading;
      return {
        id: `${id}/${number}`,
        documentId: id,
        documentTitle: title,
        number,
        heading: name,
        text: rest.join(" ").replace(/\s+/g, " ").trim(),
      };
    });
  return { id, title, vendor: vendor ?? null, clauses };
}

export class Library {
  readonly documents: LibraryDocument[];
  readonly clauses: Clause[];
  private readonly byId: Map<string, Clause>;

  constructor(documents: LibraryDocument[]) {
    this.documents = documents;
    this.clauses = documents.flatMap((d) => d.clauses);
    this.byId = new Map(this.clauses.map((c) => [c.id, c]));
    if (this.byId.size !== this.clauses.length) throw new Error("Two clauses share an id");
  }

  static fromFolder(folder: string): Library {
    const files = readdirSync(folder).filter((f) => f.endsWith(".md")).sort();
    return new Library(files.map((f) => parseDocument(readFileSync(join(folder, f), "utf8"))));
  }

  document(id: string): LibraryDocument | undefined {
    return this.documents.find((d) => d.id === id);
  }

  clause(id: string): Clause | undefined {
    return this.byId.get(id);
  }
}

/** What gets indexed. The title matters: "payment terms" alone appears in six contracts. */
export const searchText = (c: Clause): string => `${c.documentTitle}. ${c.heading}. ${c.text}`;
