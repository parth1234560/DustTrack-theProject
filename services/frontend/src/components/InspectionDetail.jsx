import { useState } from "react";
import { api } from "../api";
import { DUST_RATING_LABELS, SEVERITIES, formatDate, titleCase } from "../lib/format";
import { AuthImage, ErrorBanner, PriorityPill, SeverityBadge, SimulatedTag, StatusBadge } from "./ui";

export function AssessmentPanel({ inspection }) {
  const { status, assessment } = inspection;
  if (status === "PENDING" || status === "PROCESSING") {
    return (
      <div className="callout callout-info">
        <strong>{status === "PENDING" ? "Queued for analysis" : "Analysing photo…"}</strong>
        <p>The AI visual assessment usually takes a few seconds. This view updates automatically.</p>
      </div>
    );
  }
  if (status === "FAILED") {
    return (
      <div className="callout callout-error">
        <strong>AI assessment failed</strong>
        <p>
          {inspection.failure_reason} <code>{inspection.failure_code}</code>
        </p>
        <p className="muted">The inspection and photo are saved. You can retry the assessment.</p>
      </div>
    );
  }
  if (!assessment) return null;
  return (
    <section className="assessment">
      <div className="assessment-head">
        <h3>AI visual assessment</h3>
        <SimulatedTag assessment={assessment} />
      </div>
      <div className="kv-grid">
        <div>
          <span className="kv-label">Severity</span>
          <SeverityBadge severity={assessment.severity} />
        </div>
        <div>
          <span className="kv-label">Confidence</span>
          <span>{titleCase(assessment.assessment_confidence)}</span>
        </div>
        <div>
          <span className="kv-label">Human review</span>
          <span>{assessment.requires_human_review ? "Flagged" : "Recommended"}</span>
        </div>
        <div>
          <span className="kv-label">Model</span>
          <span className="mono small">{assessment.model}</span>
        </div>
      </div>
      <h4>Observations</h4>
      <ul className="obs-list">
        {assessment.observations.map((o, i) => (
          <li key={i}>{o}</li>
        ))}
      </ul>
      {assessment.explanation && (
        <>
          <h4>Why this severity</h4>
          <p>{assessment.explanation}</p>
        </>
      )}
      <h4>Recommended action</h4>
      <p>{assessment.recommended_action}</p>
      <p className={`disclaimer ${assessment.simulated ? "disclaimer-sim" : ""}`}>{assessment.disclaimer}</p>
    </section>
  );
}

export function PriorityBreakdown({ priority }) {
  if (!priority) return null;
  return (
    <section className="priority-box">
      <div className="assessment-head">
        <h3>Cleaning priority</h3>
        <PriorityPill priority={priority} />
      </div>
      <table className="factor-table">
        <tbody>
          {priority.factors.map((f) => (
            <tr key={f.name}>
              <td>{titleCase(f.name.replace(/_/g, " "))}</td>
              <td className="mono">{f.value}</td>
              <td className="num">{f.points > 0 ? `+${f.points}` : f.points}</td>
              <td className="muted small">{f.explanation}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">{priority.note}</p>
    </section>
  );
}

function ReviewForm({ inspection, onUpdated }) {
  const [severity, setSeverity] = useState(inspection.review?.severity || inspection.assessment?.severity || "MEDIUM");
  const [notes, setNotes] = useState(inspection.review?.notes || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onUpdated(await api.review(inspection.id, severity, notes));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="review-form" onSubmit={submit}>
      <h3>{inspection.review ? "Update supervisor review" : "Supervisor review"}</h3>
      <ErrorBanner error={error} />
      <div className="seg-control" role="radiogroup" aria-label="Confirmed severity">
        {SEVERITIES.map((s) => (
          <label key={s} className={severity === s ? "active" : ""}>
            <input type="radio" name="severity" value={s} checked={severity === s} onChange={() => setSeverity(s)} />
            {titleCase(s)}
          </label>
        ))}
      </div>
      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        maxLength={1000}
        rows={2}
        placeholder="Review notes (optional)"
      />
      <button className="btn btn-primary" disabled={busy}>
        {busy ? "Saving…" : inspection.review ? "Update review" : "Confirm severity"}
      </button>
    </form>
  );
}

export default function InspectionDetail({ inspection, role, onUpdated }) {
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState("");

  async function retry() {
    setRetrying(true);
    setError("");
    try {
      onUpdated(await api.retry(inspection.id));
    } catch (err) {
      setError(err.message);
    } finally {
      setRetrying(false);
    }
  }

  return (
    <div className="detail">
      <ErrorBanner error={error} />
      <div className="detail-grid">
        <div>
          <AuthImage path={inspection.image_url} alt={`Inspection photo for ${inspection.segment_name}`} className="detail-img" />
          <dl className="meta">
            <dt>Road</dt>
            <dd>
              {inspection.segment_name} <span className="muted">({inspection.segment_id})</span>
            </dd>
            <dt>Status</dt>
            <dd>
              <StatusBadge status={inspection.status} />
            </dd>
            <dt>Submitted</dt>
            <dd>{formatDate(inspection.created_at)}</dd>
            <dt>Inspector estimate</dt>
            <dd>{inspection.inspector_dust_rating != null ? DUST_RATING_LABELS[inspection.inspector_dust_rating] : "—"}</dd>
            {inspection.latitude != null && (
              <>
                <dt>GPS</dt>
                <dd className="mono small">
                  {inspection.latitude.toFixed(5)}, {inspection.longitude.toFixed(5)}
                </dd>
              </>
            )}
            <dt>Notes</dt>
            <dd>{inspection.notes || "—"}</dd>
            <dt>Attempts</dt>
            <dd>{inspection.attempts}</dd>
          </dl>
          {inspection.status === "FAILED" && (
            <button className="btn btn-secondary" onClick={retry} disabled={retrying}>
              {retrying ? "Retrying…" : "Retry AI assessment"}
            </button>
          )}
        </div>
        <div className="detail-side">
          <AssessmentPanel inspection={inspection} />
          {inspection.review && (
            <div className="callout callout-ok">
              <strong>Supervisor review: {titleCase(inspection.review.severity)}</strong>
              {inspection.review.notes && <p>{inspection.review.notes}</p>}
              <p className="muted small">Reviewed {formatDate(inspection.review.reviewed_at)}</p>
            </div>
          )}
          <PriorityBreakdown priority={inspection.priority} />
          {role === "supervisor" && inspection.status === "COMPLETED" && (
            <ReviewForm inspection={inspection} onUpdated={onUpdated} />
          )}
        </div>
      </div>
    </div>
  );
}
