import Link from "next/link";

import { NewAuditForm } from "@/components/NewAuditForm";
import { OnboardingPanel } from "@/components/OnboardingPanel";
import { serverFetch } from "@/lib/server-api";
import {
  AUDIT_STATUS_LABELS,
  type ControlDefinitionResponse,
  type CurrentUser,
  type AuditSummary,
  type Page,
} from "@/types/api";

import "./audits.css";

export const metadata = { title: "Audits · AuditLens" };

export default async function AuditsPage() {
  const [page, user, controls] = await Promise.all([
    serverFetch<Page<AuditSummary>>("/api/audits"),
    serverFetch<CurrentUser>("/api/auth/me"),
    // ponytail: the whole visible corpus just to count owned rows. Add an
    // owned-only filter to the endpoint if this page ever feels slow.
    serverFetch<ControlDefinitionResponse[]>("/api/control-definitions"),
  ]);

  // 04_API_CONTRACT.md restricts creation to auditor and reviewer. Hiding the
  // control for an Admin is a courtesy — the endpoint refuses them regardless,
  // and that refusal is the actual boundary (02_ARCHITECTURE.md §7.4).
  const canCreate = user.role === "auditor" || user.role === "reviewer";

  // ADR-017: first run. Gated on having no audits as well as no controls, so
  // someone who already has audits is never locked out of them.
  const needsOnboarding =
    canCreate && page.total === 0 && !controls.some((c) => !c.is_template);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Audits</h1>
          {/* ADR-016: assignment is the only path to an audit, for every role. */}
          <p className="page-sub">Audits you are assigned to</p>
        </div>
        {canCreate && !needsOnboarding && <NewAuditForm />}
      </div>

      {needsOnboarding ? (
        <OnboardingPanel />
      ) : (

      <div className="panel">
        {page.items.length === 0 ? (
          <div className="empty">
            <p>
              {user.role === "auditor"
                ? "No audits are assigned to you."
                : "No audits yet."}
            </p>
            <p className="small" style={{ marginTop: "0.4rem" }}>
              {canCreate
                ? "Create one to begin scoping a client against PCI DSS v4.0.1."
                : "A Reviewer can assign you to an audit."}
            </p>
          </div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Client</th>
                <th style={{ width: "12rem" }}>Type</th>
                <th style={{ width: "8rem" }}>Status</th>
                <th style={{ width: "7rem" }}>Opened</th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((audit) => (
                <tr key={audit.id}>
                  <td>
                    <Link href={`/audits/${audit.id}`} className="row-link">
                      {audit.client_name}
                    </Link>
                  </td>
                  <td className="small muted">
                    {audit.entity_type === "merchant"
                      ? `Merchant${audit.merchant_level ? ` · Level ${audit.merchant_level}` : ""}`
                      : "Service provider"}
                  </td>
                  <td>
                    <span
                      className={
                        audit.status === "finalized"
                          ? "pill pill-satisfied"
                          : "pill pill-neutral"
                      }
                    >
                      {AUDIT_STATUS_LABELS[audit.status]}
                    </span>
                  </td>
                  <td className="small muted mono">{audit.created_at.slice(0, 10)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      )}
    </>
  );
}
