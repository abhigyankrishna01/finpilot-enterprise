import { type FormEvent, useEffect, useState } from "react";
import { api, type DemoUser, messageOf, setToken, type User } from "./api";

export function SignIn({ onDone }: { onDone: (user: User) => void }) {
  const [people, setPeople] = useState<DemoUser[] | null>(null);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    api<DemoUser[]>("/demo-users").then(setPeople, (error) => { setPeople([]); setProblem(messageOf(error)); });
  }, []);

  async function signIn(username: string, password: string) {
    setProblem("");
    try {
      setToken((await api<{ token: string }>("/login", { username, password })).token);
      onDone(await api<User>("/me"));
    } catch (error) {
      setToken(null);
      setProblem(messageOf(error));
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void signIn(String(form.get("username")), String(form.get("password")));
  }

  if (!people) return null;
  return (
    <main className="door">
      <section className="sheet">
        <span className="brand"><img src="/icon.svg" alt="" />FinPilot contracts</span>
        {people.length > 0 ? (
          <>
            <p>Ask about sample vendor contracts and finance policies. All companies are fictional. Choose who to sign in as.</p>
            {people.map((p) => (
              <button className="person" key={p.username} onClick={() => void signIn(p.username, p.password)}>
                <b>{p.name}</b><span className="muted">{p.role}</span>
              </button>
            ))}
          </>
        ) : (
          <form onSubmit={submit}>
            <label>Username<input name="username" autoComplete="username" required /></label>
            <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
            <button className="main">Sign in</button>
          </form>
        )}
        {problem && <p className="problem" role="alert">{problem}</p>}
      </section>
    </main>
  );
}
