import { useEffect, useState } from "react";
import { api, type Evaluation, messageOf, type Method } from "./api";

const NAMES: Record<Method, string> = { keyword: "Words only (BM25)", vector: "Meaning only (vectors)", hybrid: "Both (hybrid)" };
const KINDS: Record<string, string> = {
  exact: "Uses the clause's own words", reworded: "Says it in other words", situation: "Describes a situation",
};

export function Results() {
  const [data, setData] = useState<Evaluation | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => { api<Evaluation>("/evaluation").then(setData, (e) => setProblem(messageOf(e))); }, []);

  if (problem) return <main className="wide"><p className="problem">{problem}</p></main>;
  if (!data) return null;
  const methods = Object.keys(NAMES) as Method[];
  const total = data.methods.keyword.questions;
  return (
    <main className="wide">
      <h1>How often does search find the right clause?</h1>
      <p>{total} questions over {data.clauses} clauses. The questions were written before any method was tried.</p>
      <section className="sheet"><table>
        <thead><tr><th>Search method</th><th>Right clause first</th><th>In the top 3</th><th>In the top 5</th></tr></thead>
        <tbody>{methods.map((m) => (
          <tr key={m}><th scope="row">{NAMES[m]}</th>
            {(["first", "top3", "top5"] as const).map((k) => <td key={k}><Bar value={data.methods[m][k]} of={total} /></td>)}
          </tr>
        ))}</tbody>
      </table></section>
      <h2>Right clause first, by type of question</h2>
      <section className="sheet"><table>
        <thead><tr><th>Question</th>{methods.map((m) => <th key={m}>{NAMES[m]}</th>)}</tr></thead>
        <tbody>{Object.entries(KINDS).map(([kind, label]) => (
          <tr key={kind}><th scope="row">{label}</th>{methods.map((m) => {
            const s = data.methods[m].byKind[kind];
            return <td key={m}>{s && <Bar value={s.first} of={s.questions} />}</td>;
          })}</tr>
        ))}</tbody>
      </table></section>
      <p className="muted">With this few questions, a gap of two or three is not evidence that one method is better.</p>
    </main>
  );
}

function Bar({ value, of }: { value: number; of: number }) {
  return <span className="bar"><meter value={value} max={of} aria-hidden="true" />{value} of {of}</span>;
}
