import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { SEVERITIES, STATUSES, formatDate, titleCase } from "../lib/format";
import { useInspection } from "../lib/useInspection";
import InspectionDetail from "./InspectionDetail";
import { ErrorBanner, Modal, PriorityPill, SeverityBadge, SimulatedTag, Spinner, StatusBadge } from "./ui";

function StatCard({ label, value, hint, tone }) {
  return (
    <div className={`stat ${tone ? `stat-${tone}` : ""}`}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value ?? "—"}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

function Distribution({ title, counts }) {
  const total = SEVERITIES.reduce((sum, s) => sum + (counts?.[s] || 0), 0);
  return (
    <div className="dist">
      <div className="dist-head">
        <span>{title}</span>
        <span className="muted small">{total} assessed</span>
      </div>
      <div className="dist-bar" role="img" aria-label={`${title}: ${SEVERITIES.map((s) => `${s} ${counts?.[s] || 0}`).join(", ")}`}>
        {total === 0 ? (
          <span className="dist-empty" />
        ) : (
          SEVERITIES.map((s) =>
            counts[s] ? <span key={s} className={`dist-seg sev-bg-${s.toLowerCase()}`} style={{ flexGrow: counts[s] }} /> : null
          )
        )}
      </div>
      <div className="dist-legend">
        {SEVERITIES.map((s) => (
          <span key={s}>
            <i className={`sev-bg-${s.toLowerCase()}`} /> {titleCase(s)} {counts?.[s] || 0}
          </span>
        ))}
      </div>
    </div>
  );
}

function StatsPanel({ stats }) {
  if (!stats) return <Spinner label="Loading statistics…" />;
  return (
    <>
      <div className="stats-grid">
        <StatCard label="Inspections" value={stats.total_inspections} hint={`${stats.segments_inspected}/${stats.segments_total} roads inspected`} />
        <StatCard label="Completed" value={stats.by_status.COMPLETED} hint={`${stats.by_status.PENDING + stats.by_status.PROCESSING} in progress`} />
        <StatCard label="High priority" value={stats.by_priority.HIGH} tone="high" hint="Score ≥ 65" />
        <StatCard label="Awaiting review" value={stats.awaiting_review} tone="warn" hint="AI output not yet confirmed" />
        <StatCard label="Failed" value={stats.by_status.FAILED} tone={stats.by_status.FAILED ? "error" : ""} hint="Retry available" />
        <StatCard label="Avg. priority" value={stats.average_priority_score} hint="0–100, rule-based" />
      </div>
      <div className="grid-2 compact">
        <section className="card">
          <Distribution title="Dust severity (reviewed or AI)" counts={stats.by_severity} />
          <Distribution title="Cleaning priority category" counts={stats.by_priority} />
          {Object.keys(stats.ai_provider_counts).length > 0 && (
            <p className="muted small">
              Assessment source:{" "}
              {Object.entries(stats.ai_provider_counts)
                .map(([p, n]) => `${{ ollama: "Qwen2.5-VL (Ollama)", mock: "mock (simulated)", openrouter: "OpenRouter", bedrock: "Bedrock" }[p] || p} ${n}`)
                .join(" · ")}
            </p>
          )}
        </section>
        <section className="card">
          <div className="card-head">
            <h2>Top priority roads</h2>
            <span className="muted small">by latest inspection per road</span>
          </div>
          {stats.top_priority_segments.length === 0 ? (
            <p className="muted empty">No completed assessments yet.</p>
          ) : (
            <ol className="top-list">
              {stats.top_priority_segments.map((s) => (
                <li key={s.segment_id}>
                  <div>
                    <strong>{s.segment_name}</strong>
                    <span className="muted small">
                      {s.segment_id} · {s.ward}
                    </span>
                  </div>
                  <PriorityPill priority={{ score: s.priority_score, category: s.priority_category }} />
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </>
  );
}

export default function SupervisorDashboard({ user }) {
  const [stats, setStats] = useState(null);
  const [list, setList] = useState({ items: [], total: 0 });
  const [filters, setFilters] = useState({ severity: "", status: "", priority_category: "", sort: "priority" });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState(null);
  const [openInspection, updateOpenInspection] = useInspection(openId, setError);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [s, l] = await Promise.all([api.stats(), api.inspections({ ...filters, limit: 200 })]);
      setStats(s);
      setList(l);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    // Keep in-progress rows fresh without manual reloads.
    if (!list.items.some((i) => i.status === "PENDING" || i.status === "PROCESSING")) return undefined;
    const timer = setTimeout(refresh, 3000);
    return () => clearTimeout(timer);
  }, [list, refresh]);

  const setFilter = (key) => (e) => setFilters((f) => ({ ...f, [key]: e.target.value }));

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Supervisor dashboard</h1>
          <p className="muted">
            Review AI visual assessments and prioritise cleaning. AI severity is an aid, not a measurement — confirm
            before dispatching crews.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={refresh} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <ErrorBanner error={error} onDismiss={() => setError("")} />
      <StatsPanel stats={stats} />

      <section className="card">
        <div className="card-head">
          <h2>Inspection history</h2>
          <span className="muted small">{list.total} shown</span>
        </div>
        <div className="filters">
          <div className="seg-control" role="radiogroup" aria-label="Filter by severity">
            {["", ...SEVERITIES].map((s) => (
              <label key={s || "all"} className={filters.severity === s ? "active" : ""}>
                <input
                  type="radio"
                  name="sev"
                  checked={filters.severity === s}
                  onChange={() => setFilters((f) => ({ ...f, severity: s }))}
                />
                {s ? titleCase(s) : "All severities"}
              </label>
            ))}
          </div>
          <select value={filters.status} onChange={setFilter("status")} aria-label="Filter by status">
            <option value="">All statuses</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {titleCase(s)}
              </option>
            ))}
          </select>
          <select value={filters.priority_category} onChange={setFilter("priority_category")} aria-label="Filter by priority">
            <option value="">All priorities</option>
            {SEVERITIES.map((s) => (
              <option key={s} value={s}>
                {titleCase(s)} priority
              </option>
            ))}
          </select>
          <select value={filters.sort} onChange={setFilter("sort")} aria-label="Sort order">
            <option value="priority">Highest priority first</option>
            <option value="newest">Newest first</option>
          </select>
        </div>

        {list.items.length === 0 ? (
          <p className="muted empty">{loading ? "Loading…" : "No inspections match these filters."}</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Inspection</th>
                  <th>Road</th>
                  <th>Status</th>
                  <th>Severity</th>
                  <th>Priority</th>
                  <th>Source</th>
                  <th>Reviewed</th>
                  <th>Submitted</th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((i) => (
                  <tr key={i.id} onClick={() => setOpenId(i.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpenId(i.id)}>
                    <td className="mono small">{i.id}</td>
                    <td>
                      {i.segment_name}
                      <div className="muted small">{i.segment_id}</div>
                    </td>
                    <td>
                      <StatusBadge status={i.status} />
                    </td>
                    <td>
                      <SeverityBadge severity={i.effective_severity} />
                    </td>
                    <td>
                      <PriorityPill priority={i.priority} />
                    </td>
                    <td>
                      <SimulatedTag assessment={i.assessment} />
                    </td>
                    <td>{i.review ? "✓" : i.status === "COMPLETED" ? <span className="muted">Pending</span> : "—"}</td>
                    <td className="small">{formatDate(i.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {openId && openInspection?.id === openId && (
        <Modal title={`Inspection ${openInspection.id}`} onClose={() => setOpenId(null)}>
          <InspectionDetail
            inspection={openInspection}
            role={user.role}
            onUpdated={(updated) => {
              updateOpenInspection(updated);
              refresh();
            }}
          />
        </Modal>
      )}
    </div>
  );
}
