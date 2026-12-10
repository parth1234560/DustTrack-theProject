import { useEffect, useState } from "react";
import { api } from "../api";
import { titleCase } from "../lib/format";

export function SeverityBadge({ severity }) {
  if (!severity) return <span className="badge badge-muted">Not assessed</span>;
  return <span className={`badge sev-${severity.toLowerCase()}`}>{titleCase(severity)}</span>;
}

export function StatusBadge({ status }) {
  return (
    <span className={`status status-${status.toLowerCase()}`}>
      {(status === "PENDING" || status === "PROCESSING") && <span className="dot-pulse" aria-hidden="true" />}
      {titleCase(status)}
    </span>
  );
}

export function PriorityPill({ priority }) {
  if (!priority) return <span className="muted">—</span>;
  return (
    <span className={`priority prio-${priority.category.toLowerCase()}`} title="Rule-based priority score (0–100)">
      <strong>{priority.score}</strong>
      <span>{titleCase(priority.category)}</span>
    </span>
  );
}

export function SimulatedTag({ assessment }) {
  if (!assessment) return null;
  if (assessment.simulated) {
    return (
      <span className="tag tag-sim" title="Development mock provider — no AI model analysed this image">
        Simulated
      </span>
    );
  }
  // "ollama" is the only live provider; other names can appear on records created before the switch.
  const label = { ollama: "Qwen2.5-VL", openrouter: "OpenRouter", bedrock: "Bedrock" }[assessment.provider] || assessment.provider;
  return (
    <span className="tag tag-ai" title={assessment.model}>
      {label}
    </span>
  );
}

export function ErrorBanner({ error, onDismiss }) {
  if (!error) return null;
  return (
    <div className="alert alert-error" role="alert">
      <span>{error}</span>
      {onDismiss && (
        <button type="button" className="link-btn" onClick={onDismiss} aria-label="Dismiss">
          ✕
        </button>
      )}
    </div>
  );
}

export function Spinner({ label = "Loading…" }) {
  return (
    <div className="spinner-row" role="status">
      <span className="spinner" aria-hidden="true" /> {label}
    </div>
  );
}

/** Loads an image through the authenticated API (an <img src> cannot send a bearer token). */
export function AuthImage({ path, alt, className }) {
  const [url, setUrl] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let objectUrl;
    let cancelled = false;
    setFailed(false);
    api
      .imageBlob(path)
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path]);
  if (failed) return <div className={`img-placeholder ${className || ""}`}>Image unavailable</div>;
  if (!url) return <div className={`img-placeholder ${className || ""}`}>Loading image…</div>;
  return <img src={url} alt={alt} className={className} />;
}

export function Modal({ title, onClose, children }) {
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={title}>
        <header className="modal-head">
          <h2>{title}</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </header>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}
