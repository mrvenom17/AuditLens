"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { LoginResult, SignupRequest } from "@/types/api";
import "../login/login.css";

/**
 * Invite-gated self-registration (ADR-017).
 *
 * There is no role picker, on purpose: every pilot account is a Reviewer and
 * the server decides that. Signup opens a session, so success goes straight to
 * the dashboard's onboarding step.
 */
export default function SignupPage() {
  const router = useRouter();
  const [form, setForm] = useState<SignupRequest>({
    name: "",
    email: "",
    password: "",
    invite_code: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const bind = (field: keyof SignupRequest) => ({
    id: field,
    name: field,
    required: true,
    value: form[field],
    disabled: submitting,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
      setForm({ ...form, [field]: e.target.value }),
  });

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);

    try {
      await api.post<LoginResult>("/api/auth/signup", form);
      router.push("/audits");
      router.refresh();
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.displayMessage
          : "Could not reach the server. Check your connection and try again.",
      );
      setSubmitting(false);
    }
  }

  return (
    <main className="login">
      <div className="login-card">
        <header className="login-head">
          <h1>AuditLens</h1>
          <p className="muted small">Create your pilot account</p>
        </header>

        <form onSubmit={onSubmit} noValidate>
          <div className="field">
            <label htmlFor="invite_code">Invite code</label>
            <input {...bind("invite_code")} autoComplete="off" autoFocus />
          </div>

          <div className="field">
            <label htmlFor="name">Name</label>
            <input {...bind("name")} autoComplete="name" maxLength={200} />
          </div>

          <div className="field">
            <label htmlFor="email">Email</label>
            <input {...bind("email")} type="email" autoComplete="username" />
          </div>

          <div className="field">
            <label htmlFor="password">Password</label>
            <input {...bind("password")} type="password" autoComplete="new-password" />
            <p className="hint">At least 12 characters.</p>
          </div>

          {error && (
            <div className="note note-failed" role="alert">
              {error}
            </div>
          )}

          <button
            type="submit"
            className="btn btn-primary login-submit"
            disabled={submitting || Object.values(form).some((v) => !v)}
          >
            {submitting ? "Creating account…" : "Create account"}
          </button>
        </form>

        <p className="login-foot tiny muted">
          Already have an account? <Link href="/login">Sign in</Link>
        </p>
      </div>
    </main>
  );
}
