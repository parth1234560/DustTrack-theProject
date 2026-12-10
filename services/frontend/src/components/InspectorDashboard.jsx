import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { ACCEPTED_TYPES, prepareImage } from "../lib/image";
import { useInspection } from "../lib/useInspection";
import { DUST_RATING_LABELS, FINAL_STATUSES, formatDate, titleCase } from "../lib/format";
import InspectionDetail, { AssessmentPanel } from "./InspectionDetail";
import { ErrorBanner, Modal, PriorityPill, SeverityBadge, Spinner, StatusBadge } from "./ui";

const STEPS = ["Preparing photo", "Uploading", "Submitting", "AI analysis", "Done"];
const POLL_MS = 1500;
const POLL_LIMIT_MS = 120_000;

function SegmentList({ segments, selectedId, onSelect, filter, setFilter }) {
  const visible = segments.filter((s) =>
    `${s.name} ${s.ward} ${s.id}`.toLowerCase().includes(filter.trim().toLowerCase())
  );
  return (
    <section className="card">
      <div className="card-head">
        <h2>Road segments</h2>
        <span className="muted small">{segments.length} total</span>
      </div>
      <input
        className="search"
        type="search"
        placeholder="Search road, ward or ID"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        aria-label="Search road segments"
      />
      <ul className="segment-list">
        {visible.map((s) => (
          <li key={s.id}>
            <button
              type="button"
              className={`segment-item ${selectedId === s.id ? "selected" : ""}`}
              onClick={() => onSelect(s.id)}
              aria-pressed={selectedId === s.id}
            >
              <div className="segment-top">
                <strong>{s.name}</strong>
                <SeverityBadge severity={s.latest_inspection?.severity} />
              </div>
              <div className="segment-meta">
                <span>{s.id}</span>
                <span>{s.ward}</span>
                <span>{titleCase(s.road_category)}</span>
                <span>{s.length_km} km</span>
              </div>
            </button>
          </li>
        ))}
        {visible.length === 0 && <li className="muted empty">No segments match.</li>}
      </ul>
    </section>
  );
}

function SubmissionForm({ segment, onSubmitted }) {
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [rating, setRating] = useState("");
  const [notes, setNotes] = useState("");
  const [coords, setCoords] = useState(null);
  const [locating, setLocating] = useState(false);
  const [step, setStep] = useState(-1);
  const [error, setError] = useState("");
  const [current, setCurrent] = useState(null);
  const fileInput = useRef(null);
  const cancelled = useRef(false);

  useEffect(() => {
    cancelled.current = false; // reset on (re)mount; StrictMode mounts twice in dev
    return () => {
      cancelled.current = true;
    };
  }, []);
  useEffect(() => {
    if (!file) return setPreview(null);
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function reset() {
    setFile(null);
    setRating("");
    setNotes("");
    setCoords(null);
    setStep(-1);
    if (fileInput.current) fileInput.current.value = "";
  }

  function locate() {
    if (!navigator.geolocation) return setError("Geolocation is not available in this browser.");
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({ latitude: pos.coords.latitude, longitude: pos.coords.longitude });
        setLocating(false);
      },
      () => {
        setError("Location permission denied or unavailable. GPS is optional.");
        setLocating(false);
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  }

  async function poll(id) {
    const started = Date.now();
    while (!cancelled.current && Date.now() - started < POLL_LIMIT_MS) {
      const latest = await api.inspection(id);
      setCurrent(latest);
      if (FINAL_STATUSES.has(latest.status)) return latest;
      await new Promise((r) => setTimeout(r, POLL_MS));
    }
    throw new Error("Analysis is taking longer than expected. Check 'My inspections' shortly.");
  }

  async function submit(e) {
    e.preventDefault();
    if (!file) return setError("Choose a photo of the road segment.");
    setError("");
    setCurrent(null);
    try {
      setStep(0);
      const { blob, contentType } = await prepareImage(file);
      setStep(1);
      const slot = await api.createUploadUrl(contentType);
      await api.uploadImage(slot.upload_url, blob, contentType);
      setStep(2);
      const created = await api.createInspection({
        segment_id: segment.id,
        upload_id: slot.upload_id,
        notes,
        inspector_dust_rating: rating === "" ? null : Number(rating),
        ...(coords || {})
      });
      setCurrent(created);
      onSubmitted();
      setStep(3);
      await poll(created.id);
      setStep(4);
      onSubmitted();
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
    } catch (err) {
      setError(err.message);
      setStep(-1);
    }
  }

  const busy = step >= 0 && step < 4;
  return (
    <section className="card">
      <div className="card-head">
        <h2>New inspection</h2>
        {segment && <span className="muted small">{segment.id}</span>}
      </div>
      {!segment ? (
        <p className="muted empty">Select a road segment to start an inspection.</p>
      ) : (
        <form onSubmit={submit} className="form">
          <div className="selected-road">
            <strong>{segment.name}</strong>
            <span className="muted small">
              {segment.ward} · {titleCase(segment.road_category)} · {segment.description}
            </span>
          </div>

          <label className="dropzone">
            {preview ? (
              <img src={preview} alt="Selected road photo preview" />
            ) : (
              <span>
                <strong>Choose or take a photo</strong>
                <br />
                <span className="muted small">JPEG, PNG or WebP · large photos are resized automatically</span>
              </span>
            )}
            <input
              ref={fileInput}
              type="file"
              accept={ACCEPTED_TYPES.join(",")}
              capture="environment"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              disabled={busy}
            />
          </label>

          <div className="form-row">
            <label>
              Your dust estimate <span className="muted">(optional)</span>
              <select value={rating} onChange={(e) => setRating(e.target.value)} disabled={busy}>
                <option value="">Not specified</option>
                {DUST_RATING_LABELS.map((label, i) => (
                  <option key={i} value={i}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Location <span className="muted">(optional)</span>
              <button type="button" className="btn btn-secondary" onClick={locate} disabled={busy || locating}>
                {locating ? "Locating…" : coords ? `${coords.latitude.toFixed(4)}, ${coords.longitude.toFixed(4)}` : "Use my GPS"}
              </button>
            </label>
          </div>
          <label>
            Notes <span className="muted">(optional)</span>
            <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} maxLength={1000} disabled={busy}
              placeholder="e.g. construction debris near the bus stop" />
          </label>

          <ErrorBanner error={error} onDismiss={() => setError("")} />

          {step >= 0 && (
            <ol className="steps" aria-label="Submission progress">
              {STEPS.map((label, i) => (
                <li key={label} className={i < step ? "done" : i === step ? "active" : ""}>
                  {label}
                </li>
              ))}
            </ol>
          )}

          <div className="form-actions">
            <button className="btn btn-primary" disabled={busy || !file}>
              {busy ? "Working…" : "Submit inspection"}
            </button>
            {step === 4 && (
              <button type="button" className="btn btn-ghost" onClick={reset}>
                Start another
              </button>
            )}
          </div>

          {current && (
            <div className="live-result">
              <div className="assessment-head">
                <span className="mono small">{current.id}</span>
                <StatusBadge status={current.status} />
              </div>
              <AssessmentPanel inspection={current} />
              {current.priority && (
                <p>
                  Cleaning priority: <PriorityPill priority={current.priority} />
                </p>
              )}
            </div>
          )}
        </form>
      )}
    </section>
  );
}

function MyInspections({ items, loading, onOpen }) {
  return (
    <section className="card">
      <div className="card-head">
        <h2>My inspections</h2>
        <span className="muted small">{items.length}</span>
      </div>
      {loading && !items.length ? (
        <Spinner />
      ) : items.length === 0 ? (
        <p className="muted empty">No inspections submitted yet.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Inspection</th>
                <th>Road</th>
                <th>Status</th>
                <th>Severity</th>
                <th>Submitted</th>
              </tr>
            </thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.id} onClick={() => onOpen(i.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && onOpen(i.id)}>
                  <td className="mono small">{i.id}</td>
                  <td>{i.segment_name}</td>
                  <td>
                    <StatusBadge status={i.status} />
                  </td>
                  <td>
                    <SeverityBadge severity={i.effective_severity} />
                  </td>
                  <td className="small">{formatDate(i.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function InspectorDashboard({ user }) {
  const [segments, setSegments] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [filter, setFilter] = useState("");
  const [inspections, setInspections] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState(null);
  const [openInspection, updateOpenInspection] = useInspection(openId, setError);

  const refresh = useCallback(async () => {
    try {
      const [seg, list] = await Promise.all([api.segments(), api.inspections({ limit: 100 })]);
      setSegments(seg.items);
      setInspections(list.items);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const selected = segments.find((s) => s.id === selectedId);
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Inspector workspace</h1>
          <p className="muted">Select a road, upload a photo, and get an AI visual assessment for supervisor review.</p>
        </div>
      </div>
      <ErrorBanner error={error} onDismiss={() => setError("")} />
      {loading && !segments.length ? (
        <Spinner label="Loading road segments…" />
      ) : (
        <div className="grid-2">
          <SegmentList segments={segments} selectedId={selectedId} onSelect={setSelectedId} filter={filter} setFilter={setFilter} />
          <SubmissionForm key={selectedId || "none"} segment={selected} onSubmitted={refresh} />
        </div>
      )}
      <MyInspections items={inspections} loading={loading} onOpen={setOpenId} />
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
