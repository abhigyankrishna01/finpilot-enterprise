import { type FormEvent, useEffect, useRef, useState } from "react";
import { api, type DocumentInfo, type LibraryDocument, messageOf, type Method, type Reply } from "./api";

const EXAMPLES = [
  "Sahyadri's contract says 60 days but they are a small enterprise. When must we pay?",
  "The lorry never showed up and we had to hire another one. Who pays the extra?",
  "A Coromandel email says to pay into a new account from now on. What should happen?",
];
const METHOD_NAMES: Record<Method, string> = {
  vector: "Meaning", hybrid: "Meaning and words", keyword: "Words",
};

export function Ask() {
  const [documents, setDocuments] = useState<DocumentInfo[]>([]);
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState("");
  const [method, setMethod] = useState<Method>("vector");
  const [reply, setReply] = useState<Reply | null>(null);
  const [asked, setAsked] = useState("");
  const [open, setOpen] = useState<LibraryDocument | null>(null);
  const [marked, setMarked] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const latest = useRef(0);

  useEffect(() => {
    api<DocumentInfo[]>("/documents").then(setDocuments, (e) => setProblem(messageOf(e)));
  }, []);

  async function show(clauseId: string) {
    const [documentId = ""] = clauseId.split("/");
    try {
      if (open?.id !== documentId) setOpen(await api<LibraryDocument>(`/documents/${documentId}`));
      setMarked(clauseId);
    } catch (error) {
      setProblem(messageOf(error));
    }
  }

  async function ask(text: string) {
    const turn = ++latest.current;
    setQuestion(text);
    setBusy(true);
    setProblem("");
    try {
      const answer = await api<Reply>("/ask", { question: text, method, ...(scope && { documentId: scope }) });
      if (turn !== latest.current) return; // a newer question was asked meanwhile
      setReply(answer);
      setAsked(text);
      const [first] = answer.statements;
      if (first) await show(first.clauseId);
    } catch (error) {
      if (turn === latest.current) setProblem(messageOf(error));
    } finally {
      if (turn === latest.current) setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void ask(question);
  }

  const cited = new Set(reply?.statements.map((s) => s.clauseId));
  const others = reply?.sources.filter((s) => !cited.has(s.id)) ?? [];
  return (
    <main className="desk">
      <div>
        <form className="sheet question" onSubmit={submit}>
          <label htmlFor="question">What do you want to know?</label>
          <textarea
            id="question" rows={3} maxLength={500} required minLength={3} value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <div className="row">
            <label>Look in
              <select value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="">All documents</option>
                {documents.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
              </select>
            </label>
            <label>Search by
              <select value={method} onChange={(e) => setMethod(e.target.value as Method)}>
                {Object.entries(METHOD_NAMES).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
              </select>
            </label>
            <button className="main" disabled={busy}>{busy ? "Looking" : "Ask"}</button>
          </div>
        </form>

        {problem && <p className="problem" role="alert">{problem}</p>}

        {!reply && (
          <section className="examples">
            <h2>Try one of these</h2>
            {EXAMPLES.map((e) => <button key={e} className="link" onClick={() => void ask(e)}>{e}</button>)}
          </section>
        )}

        {reply && (
          <section className="sheet answer" aria-live="polite">
            <p className="muted">{asked}</p>
            {reply.found ? reply.statements.map((s) => (
              <p key={s.clauseId + s.text} className="statement">
                {s.text}{" "}
                <Cite id={s.clauseId} active={marked === s.clauseId} onOpen={show} />
                <span className="muted small"> {reply.sources.find((c) => c.id === s.clauseId)?.documentTitle}</span>
              </p>
            )) : (
              <p className="statement">
                {reply.writtenBy === "ai" ? "The library does not answer this." : "No clause is a clear match. The closest ones are below."}
              </p>
            )}
            {reply.found && <p className="muted small">
              {reply.writtenBy === "ai"
                ? "Written by AI. Each citation was checked against the clause."
                : "This is the closest clause, word for word."}
              {reply.method !== method && " The meaning-based search is not available right now, so only words were matched."}
            </p>}
            {others.length > 0 && <>
              <h2>{reply.found ? "Also worth reading" : "Closest clauses"}</h2>
              <ul>{others.map((s) => (
                <li key={s.id}>
                  <Cite id={s.id} active={marked === s.id} onOpen={show} /> {s.heading}
                  <span className="muted">, {s.documentTitle}</span>
                </li>
              ))}</ul>
            </>}
          </section>
        )}
      </div>
      <Page document={open} marked={marked} />
    </main>
  );
}

function Cite({ id, active, onOpen }: { id: string; active: boolean; onOpen: (id: string) => Promise<void> }) {
  return (
    <button className="cite" aria-pressed={active} onClick={() => void onOpen(id)}>
      Clause {id.split("/")[1]}
    </button>
  );
}

function Page({ document, marked }: { document: LibraryDocument | null; marked: string }) {
  const target = useRef<HTMLElement>(null);
  useEffect(() => {
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const [clause, page] = [target.current, target.current?.parentElement];
    // Scroll the contract, not the window, so the question stays where it is.
    if (clause && page) page.scrollTo({ top: clause.offsetTop - 60, behavior: calm ? "auto" : "smooth" });
  }, [marked, document]);

  if (!document) return <aside className="page empty"><p>The cited clause opens here, in its contract.</p></aside>;
  return (
    <aside className="page" aria-label={document.title} tabIndex={0}>
      <h1>{document.title}</h1>
      {document.clauses.map((c) => (
        <section key={c.id} className={c.id === marked ? "clause marked" : "clause"} ref={c.id === marked ? target : null}>
          <span className="number">{c.number}</span>
          <div><h3>{c.heading}</h3><p>{c.text}</p></div>
        </section>
      ))}
    </aside>
  );
}
