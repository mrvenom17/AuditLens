"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { ControlDefinitionResponse } from "@/types/api";

/**
 * First-run step for someone with no audits and no controls of their own
 * (ADR-017).
 *
 * Both actions call ADR-016 endpoints unchanged. On success, router.refresh()
 * re-renders the server page, which now sees owned controls and shows the
 * normal dashboard in this panel's place — no manual reload.
 */
export function OnboardingPanel() {
  const router = useRouter();
  const fileInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"clone" | "import" | null>(null);
  const [errors, setErrors] = useState<string[]>([]);

  async function run(kind: "clone" | "import", call: () => Promise<ControlDefinitionResponse[]>, ruleset?: unknown) {
    setBusy(kind);
    setErrors([]);
    try {
      const created = await call();
      if (created.length === 0) {
        setErrors([
          kind === "clone"
            ? "No starter set is loaded on this server yet."
            : "That file contained no controls.",
        ]);
      }
      router.refresh();
    } catch (caught) {
      setErrors(
        caught instanceof ApiError
          ? describe(caught, ruleset)
          : ["Could not reach the server. Try again."],
      );
    } finally {
      setBusy(null);
    }
  }

  async function importFile(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    // Cleared so the same file can be chosen again after fixing it.
    event.target.value = "";
    if (!file) return;

    let ruleset: unknown;
    try {
      ruleset = JSON.parse(await file.text());
    } catch {
      setErrors([`${file.name} is not valid JSON.`]);
      return;
    }
    await run("import", () => api.post("/api/control-definitions/import", ruleset), ruleset);
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Get started</h2>
      </div>
      <div className="panel-body">
        <p>
          Audits are scoped against a set of controls that belongs to you. Choose where
          yours come from &mdash; nobody else can see or change them.
        </p>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(16rem, 1fr))",
            gap: "1.25rem",
            margin: "1rem 0",
          }}
        >
          <div>
            <h3>Use the PCI DSS v4.0.1 starter set</h3>
            <p className="small muted">
              Copies the shared controls into your account. Changing your copy never
              touches anyone else&rsquo;s.
            </p>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy !== null}
              onClick={() =>
                run("clone", () =>
                  api.post("/api/control-definitions/clone-template", { all: true }),
                )
              }
            >
              {busy === "clone" ? "Copying…" : "Use the starter set"}
            </button>
          </div>

          <div>
            <h3>Import your own ruleset</h3>
            <p className="small muted">
              A JSON file in the corpus format. It is checked as a whole: if any control
              is invalid, nothing is imported.
            </p>
            <input
              ref={fileInput}
              type="file"
              accept="application/json,.json"
              hidden
              onChange={importFile}
            />
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy !== null}
              onClick={() => fileInput.current?.click()}
            >
              {busy === "import" ? "Importing…" : "Choose a file"}
            </button>
          </div>
        </div>

        {errors.length > 0 && (
          <div className="note note-failed" role="alert">
            {errors.length === 1 ? (
              errors[0]
            ) : (
              <ul>
                {errors.map((e) => (
                  <li key={e}>{e}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/** Name the failing control rather than its array index: the server reports
 *  `requirements.3.rules`, but the person fixing the file thinks in control ids. */
function describe(error: ApiError, ruleset: unknown): string[] {
  const rows = (ruleset as { requirements?: Array<{ control_id?: unknown }> } | undefined)
    ?.requirements;
  if (error.fields.length === 0 || !Array.isArray(rows)) {
    return [error.displayMessage];
  }
  return error.fields.map(({ field, reason }) => {
    const [head, index, ...rest] = field.split(".");
    const id = head === "requirements" ? rows[Number(index)]?.control_id : undefined;
    if (typeof id !== "string") return `${field}: ${reason}`;
    return `Control ${id}${rest.length ? ` (${rest.join(".")})` : ""}: ${reason}`;
  });
}
