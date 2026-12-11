import { useState } from "react";
import { api } from "../api";
import { ErrorBanner } from "./ui";

export default function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(await api.login(username.trim(), password));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-shell">
      <div className="login-brand">
        <div className="logo-mark" aria-hidden="true" />
        <h1>DustTrack</h1>
        <p>
          Road-dust inspection and cleaning prioritisation. Inspectors photograph road segments; an AI visual assessment
          and a transparent priority rule help supervisors decide where crews go first.
        </p>
        <ul className="login-points">
          <li>Photo-based visual assessment, reviewed by supervisors</li>
          <li>Explainable 0–100 cleaning priority</li>
          <li>Not an air-quality (PM2.5/PM10) measurement</li>
        </ul>
      </div>
      <form className="login-card" onSubmit={submit}>
        <h2>Sign in</h2>
        <ErrorBanner error={error} />
        <label>
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required autoFocus />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="muted small dev-note">
          Demo accounts <code>inspector1</code> and <code>supervisor1</code>. On AWS they are Amazon Cognito users
          (passwords in AWS Secrets Manager); locally they come from environment variables (see LOCAL_SETUP.md).
        </p>
      </form>
    </div>
  );
}
