import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, hasToken, setToken, type User } from "./api";
import { Ask } from "./Ask";
import { Results } from "./Results";
import { SignIn } from "./SignIn";
import "./style.css";

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(hasToken());
  const [page, setPage] = useState<"ask" | "results">("ask");

  useEffect(() => {
    if (!hasToken()) return;
    api<User>("/me").then(setUser, () => setToken(null)).finally(() => setChecking(false));
  }, []);

  if (checking) return null;
  if (!user) return <SignIn onDone={setUser} />;
  const tab = (name: typeof page, label: string) => (
    <button className="tab" aria-pressed={page === name} onClick={() => setPage(name)}>{label}</button>
  );
  return (
    <>
      <header className="top">
        <span className="brand"><img src="/icon.svg" alt="" />FinPilot contracts</span>
        <nav aria-label="Main">{tab("ask", "Ask")}{tab("results", "Search quality")}</nav>
        <span className="who">
          {user.name}{" "}
          <button className="link" onClick={() => { setToken(null); setUser(null); }}>Sign out</button>
        </span>
      </header>
      {page === "ask" ? <Ask /> : <Results />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
