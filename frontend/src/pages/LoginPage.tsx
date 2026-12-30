import { type FormEvent, useState } from "react";
import { api, ApiError, type UserProfile } from "../api/client";

interface LoginPageProps {
  onSuccess: (user: UserProfile) => void;
}

export function LoginPage({ onSuccess }: LoginPageProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const user = await api.login(email.trim(), password);
      onSuccess(user);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        setError("Too many failed login attempts. Please wait a minute before trying again.");
      } else {
        setError("Invalid email or password. Check your credentials and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="login-shell">
      <aside className="login-brand-panel">
        <div className="brand-mark">
          <span className="brand-square" aria-hidden="true" />
          <span>ShelfSense</span>
        </div>

        <div className="login-brand-copy">
          <h1>Local store traffic and shelf operations.</h1>
          <p>
            Anonymous entrance counts, zone dwell summaries, and shelf availability alerts —
            processed locally on this store computer.
          </p>
        </div>

        <div className="login-privacy-note">
          No facial recognition, individual identification, or raw video storage. Any saved
          reference or alert image blurs people automatically.
        </div>
      </aside>

      <section className="login-form-panel">
        <form className="login-card" onSubmit={handleSubmit}>
          <h2>Sign in</h2>
          <p className="login-subtitle">Use your store owner or staff account.</p>

          {error && (
            <div className="alert-error" role="alert">
              {error}
            </div>
          )}

          <div className="field">
            <label htmlFor="login-email">Email</label>
            <input
              id="login-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <button type="submit" className="btn-primary" disabled={submitting}>
            {submitting ? "Signing in..." : "Sign in"}
          </button>
        </form>
      </section>
    </div>
  );
}
