"use client";

import { useEffect, useMemo, useRef, useState } from "react";

const config = {
  apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL || "https://4e7bzdbb6g.execute-api.ap-south-1.amazonaws.com",
  region: process.env.NEXT_PUBLIC_AWS_REGION || "ap-south-1",
  clientId: process.env.NEXT_PUBLIC_COGNITO_APP_CLIENT_ID || "5ppg0e92dkbp6bbblsos3g312f",
  judgeAgentEmail: process.env.NEXT_PUBLIC_JUDGE_AGENT_EMAIL || "judge-demo@dusttrack.local",
  judgeSupervisorEmail: process.env.NEXT_PUBLIC_JUDGE_SUPERVISOR_EMAIL || "judge-demo@dusttrack.local"
};

const finalStatuses = new Set(["COMPLETED", "REJECTED", "FAILED"]);
const ratingLabels = ["Clean", "Light", "Medium", "Heavy"];
const priorityClass = { HIGH: "high", MEDIUM: "medium", LOW: "low" };

function formatDate(value) {
  if (!value) return "Not recorded";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      dateStyle: "medium",
      timeStyle: "short"
    }).format(new Date(value));
  } catch {
    return value;
  }
}

function priorityText(item) {
  const score = typeof item?.priorityScore === "number" ? item.priorityScore.toFixed(2) : item?.priorityScore ?? "0";
  return `${item?.priorityLevel || "LOW"} - ${score}`;
}

async function parseJson(response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body?.error?.message || body?.message || `HTTP ${response.status}`);
  }
  return body;
}

function decodeJwt(token) {
  try {
    const payload = token.split(".")[1];
    const padded = payload + "=".repeat((4 - (payload.length % 4)) % 4);
    return JSON.parse(atob(padded.replace(/-/g, "+").replace(/_/g, "/")));
  } catch {
    return {};
  }
}

function firstCoordinate(segment) {
  const point = segment?.geometry?.coordinates?.[0];
  if (Array.isArray(point) && point.length >= 2) return { longitude: point[0], latitude: point[1] };
  return { longitude: 77.1169, latitude: 28.7501 };
}

function toRadians(value) {
  return (Number(value) * Math.PI) / 180;
}

function distanceMeters(a, b) {
  const earthRadius = 6371000;
  const dLat = toRadians(b.latitude - a.latitude);
  const dLng = toRadians(b.longitude - a.longitude);
  const lat1 = toRadians(a.latitude);
  const lat2 = toRadians(b.latitude);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
  return 2 * earthRadius * Math.asin(Math.min(1, Math.sqrt(h)));
}

function distanceToRoadMeters(location, segment) {
  const coordinates = segment?.geometry?.coordinates || [];
  if (!location || !coordinates.length) return Number.POSITIVE_INFINITY;
  return coordinates.reduce((nearest, coordinate) => {
    if (!Array.isArray(coordinate) || coordinate.length < 2) return nearest;
    const point = { longitude: Number(coordinate[0]), latitude: Number(coordinate[1]) };
    return Math.min(nearest, distanceMeters(location, point));
  }, Number.POSITIVE_INFINITY);
}

function findNearbyRoads(location, roadList) {
  if (!location) return [];
  return roadList
    .map((segment) => ({
      ...segment,
      distanceMeters: distanceToRoadMeters(location, segment)
    }))
    .filter((segment) => Number.isFinite(segment.distanceMeters))
    .sort((a, b) => a.distanceMeters - b.distanceMeters);
}

function osmRoadName(tags = {}, id) {
  return tags.name || tags.ref || tags["addr:street"] || `${tags.highway || "Road"} ${id}`;
}

function normalizeOsmRoad(element) {
  const coordinates = (element.geometry || [])
    .map((point) => [Number(point.lon), Number(point.lat)])
    .filter(([longitude, latitude]) => Number.isFinite(longitude) && Number.isFinite(latitude));
  if (coordinates.length < 2) return null;
  return {
    segmentId: `osm-way-${element.id}`,
    roadName: osmRoadName(element.tags || {}, element.id),
    wardId: "GPS-DETECTED",
    osmWayId: String(element.id),
    source: "openstreetmap",
    geometry: { type: "LineString", coordinates }
  };
}

function formatDistance(meters) {
  if (!Number.isFinite(meters)) return "";
  if (meters < 1000) return `${Math.round(meters)} m`;
  return `${(meters / 1000).toFixed(1)} km`;
}

function buildFallbackSvg(segments, selectedId) {
  const points = segments.flatMap((segment) => segment?.geometry?.coordinates || []);
  const longs = points.map((point) => point[0]);
  const lats = points.map((point) => point[1]);
  const minLng = Math.min(...longs, 77.11);
  const maxLng = Math.max(...longs, 77.13);
  const minLat = Math.min(...lats, 28.74);
  const maxLat = Math.max(...lats, 28.76);
  const spanLng = maxLng - minLng || 0.01;
  const spanLat = maxLat - minLat || 0.01;

  const toPoint = ([lng, lat]) => {
    const x = 28 + ((lng - minLng) / spanLng) * 404;
    const y = 232 - ((lat - minLat) / spanLat) * 184;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  };

  return (
    <svg className="fallback-map" viewBox="0 0 460 260" role="img" aria-label="Road segment map">
      <rect x="0" y="0" width="460" height="260" rx="8" />
      <g>
        {segments.map((segment) => {
          const coordinates = segment?.geometry?.coordinates || [];
          if (coordinates.length < 2) return null;
          const level = priorityClass[segment.priorityLevel] || "low";
          return (
            <polyline
              key={segment.segmentId}
              className={`route ${level} ${segment.segmentId === selectedId ? "selected" : ""}`}
              points={coordinates.map(toPoint).join(" ")}
            />
          );
        })}
      </g>
    </svg>
  );
}

function RoadMap({ segments, selectedId, onSelect }) {
  const mapNode = useRef(null);
  const mapRef = useRef(null);
  const layerRef = useRef([]);
  const [leafletReady, setLeafletReady] = useState(false);
  const [leafletFailed, setLeafletFailed] = useState(false);

  useEffect(() => {
    if (window.L) {
      setLeafletReady(true);
      return;
    }

    const cssId = "leaflet-css";
    if (!document.getElementById(cssId)) {
      const link = document.createElement("link");
      link.id = cssId;
      link.rel = "stylesheet";
      link.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
      document.head.appendChild(link);
    }

    const scriptId = "leaflet-js";
    const existing = document.getElementById(scriptId);
    if (existing) {
      existing.addEventListener("load", () => setLeafletReady(true), { once: true });
      existing.addEventListener("error", () => setLeafletFailed(true), { once: true });
      return;
    }

    const script = document.createElement("script");
    script.id = scriptId;
    script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    script.async = true;
    script.onload = () => setLeafletReady(true);
    script.onerror = () => setLeafletFailed(true);
    document.body.appendChild(script);
  }, []);

  useEffect(() => {
    if (!leafletReady || !mapNode.current || !segments.length || !window.L) return;
    const L = window.L;

    if (!mapRef.current) {
      mapRef.current = L.map(mapNode.current, {
        zoomControl: false,
        attributionControl: true
      });
      L.control.zoom({ position: "bottomright" }).addTo(mapRef.current);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
      }).addTo(mapRef.current);
    }

    layerRef.current.forEach((layer) => layer.remove());
    layerRef.current = [];
    const bounds = [];

    segments.forEach((segment) => {
      const coordinates = segment?.geometry?.coordinates || [];
      if (coordinates.length < 2) return;
      const latLngs = coordinates.map(([lng, lat]) => [lat, lng]);
      const level = priorityClass[segment.priorityLevel] || "low";
      const color = level === "high" ? "#c0392b" : level === "medium" ? "#b7791f" : "#2f855a";
      const line = L.polyline(latLngs, {
        color,
        weight: segment.segmentId === selectedId ? 8 : 5,
        opacity: 0.9
      }).addTo(mapRef.current);
      line.bindTooltip(`${segment.roadName || segment.segmentId} - ${priorityText(segment)}`);
      line.on("click", () => onSelect(segment.segmentId));
      layerRef.current.push(line);
      latLngs.forEach((point) => bounds.push(point));
    });

    if (bounds.length) mapRef.current.fitBounds(bounds, { padding: [28, 28], maxZoom: 16 });
  }, [leafletReady, segments, selectedId, onSelect]);

  if (leafletFailed) {
    return (
      <div className="map-wrap">
        {buildFallbackSvg(segments, selectedId)}
        <span className="map-credit">Map fallback - OpenStreetMap tiles unavailable</span>
      </div>
    );
  }

  return (
    <div className="map-wrap">
      <div ref={mapNode} className="leaflet-host" />
      {!leafletReady && buildFallbackSvg(segments, selectedId)}
    </div>
  );
}

export default function DustTrackPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [session, setSession] = useState(null);
  const [mode, setMode] = useState("inspector");
  const [segments, setSegments] = useState([]);
  const [gpsRoads, setGpsRoads] = useState([]);
  const [worklist, setWorklist] = useState([]);
  const [selectedSegmentId, setSelectedSegmentId] = useState("SEG-001");
  const [selectedDetail, setSelectedDetail] = useState(null);
  const [dustRating, setDustRating] = useState(2);
  const [photo, setPhoto] = useState(null);
  const [location, setLocation] = useState(null);
  const [inspection, setInspection] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("Ready for field inspection.");
  const [error, setError] = useState("");
  const [cleaningMethod, setCleaningMethod] = useState("MANUAL");

  const token = session?.idToken || "";
  const userClaims = useMemo(() => decodeJwt(token), [token]);
  const groups = useMemo(() => {
    const raw = userClaims["cognito:groups"];
    return Array.isArray(raw) ? raw : typeof raw === "string" ? raw.split(/[,\s]+/).filter(Boolean) : [];
  }, [userClaims]);
  const selectedSegment = useMemo(
    () => segments.find((segment) => segment.segmentId === selectedSegmentId) || segments[0],
    [segments, selectedSegmentId]
  );
  const selectedGpsRoad = useMemo(
    () => gpsRoads.find((segment) => segment.segmentId === selectedSegmentId),
    [gpsRoads, selectedSegmentId]
  );
  const mergedMapSegments = useMemo(() => {
    const byId = new Map();
    [...segments, ...worklist].forEach((item) => {
      if (item?.segmentId) byId.set(item.segmentId, { ...(byId.get(item.segmentId) || {}), ...item });
    });
    return [...byId.values()];
  }, [segments, worklist]);

  const authHeaders = useMemo(
    () => ({
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json"
    }),
    [token]
  );

  useEffect(() => {
    const saved = localStorage.getItem("dusttrackSession");
    if (!saved) return;
    try {
      const parsed = JSON.parse(saved);
      if (parsed?.idToken) setSession(parsed);
    } catch {
      localStorage.removeItem("dusttrackSession");
    }
  }, []);

  useEffect(() => {
    if (token) refreshAll();
  }, [token]);

  async function loginWith(username, userPassword, label = "Signing in...", nextMode = mode) {
    setBusy(true);
    setError("");
    setMessage(label);
    try {
      const response = await fetch(`https://cognito-idp.${config.region}.amazonaws.com/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/x-amz-json-1.1",
          "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth"
        },
        body: JSON.stringify({
          AuthFlow: "USER_PASSWORD_AUTH",
          ClientId: config.clientId,
          AuthParameters: { USERNAME: username, PASSWORD: userPassword }
        })
      });
      const data = await parseJson(response);
      const nextSession = {
        idToken: data.AuthenticationResult.IdToken,
        accessToken: data.AuthenticationResult.AccessToken,
        email: username
      };
      setSession(nextSession);
      setMode(nextMode);
      localStorage.setItem("dusttrackSession", JSON.stringify(nextSession));
      setMessage("Signed in. Loading live DustTrack data...");
    } catch (loginError) {
      setError(loginError.message);
      setMessage("Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleLogin(event) {
    event.preventDefault();
    await loginWith(email, password);
  }

  async function judgeLogin(nextMode) {
    const demoEmail = nextMode === "supervisor" ? config.judgeSupervisorEmail : config.judgeAgentEmail;
    if (!demoEmail) {
      setError("Judge demo email is not configured on this deployment.");
      return;
    }
    setEmail(demoEmail);
    setError("");
    const roleLabel = nextMode === "supervisor" ? "supervisor dashboard" : "agent inspection app";
    if (!password) {
      setMode(nextMode);
      setMessage(`Selected judge ${roleLabel}. Enter the judge password to continue.`);
      return;
    }
    await loginWith(demoEmail, password, `Opening judge ${roleLabel}...`, nextMode);
  }

  function signOut() {
    setSession(null);
    setSegments([]);
    setWorklist([]);
    setInspection(null);
    setSelectedDetail(null);
    localStorage.removeItem("dusttrackSession");
    setMessage("Signed out.");
  }

  async function api(path, options = {}) {
    const response = await fetch(`${config.apiBaseUrl}${path}`, {
      ...options,
      headers: { ...authHeaders, ...(options.headers || {}) }
    });
    return parseJson(response);
  }

  async function refreshAll() {
    if (!token) return;
    setBusy(true);
    setError("");
    try {
      const [segmentData, workData] = await Promise.all([
        api("/v1/segments?limit=100"),
        api("/v1/worklist?limit=100")
      ]);
      setSegments(segmentData.items || []);
      setWorklist(workData.items || []);
      const nextSelected = selectedSegmentId || segmentData.items?.[0]?.segmentId;
      if (nextSelected) await loadSegment(nextSelected, false);
      setMessage("Live worklist refreshed.");
    } catch (refreshError) {
      setError(refreshError.message);
      setMessage("Could not refresh data.");
    } finally {
      setBusy(false);
    }
  }

  async function loadSegment(segmentId, showBusy = true) {
    if (!token || !segmentId) return;
    if (showBusy) setBusy(true);
    setError("");
    try {
      const detail = await api(`/v1/segments/${segmentId}`);
      setSelectedSegmentId(segmentId);
      setSelectedDetail(detail);
    } catch (detailError) {
      setError(detailError.message);
    } finally {
      if (showBusy) setBusy(false);
    }
  }

  async function fetchRoadsFromGps(location) {
    const data = await api(
      `/v1/roads/nearby?lat=${encodeURIComponent(location.latitude)}&lon=${encodeURIComponent(location.longitude)}`
    );
    return findNearbyRoads(location, data.items || []);
  }

  async function captureLocation() {
    setError("");
    if (!navigator.geolocation) {
      setLocation(null);
      setError("GPS is not available in this browser. Use a browser/device with location support.");
      setMessage("GPS is required before submitting an inspection.");
      return;
    }
    setMessage("Requesting GPS permission...");
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        const nextLocation = {
          latitude: position.coords.latitude,
          longitude: position.coords.longitude
        };
        setLocation(nextLocation);
        setGpsRoads([]);
        setMessage("GPS captured. Fetching nearby roads from OpenStreetMap...");
        try {
          const roads = await fetchRoadsFromGps(nextLocation);
          setGpsRoads(roads);
          if (roads.length) {
            setSelectedSegmentId(roads[0].segmentId);
            setMessage(`${roads.length} nearby road option${roads.length === 1 ? "" : "s"} found from OpenStreetMap.`);
          } else {
            setSelectedSegmentId("");
            setMessage("GPS captured, but OpenStreetMap did not return a nearby road.");
          }
        } catch (roadError) {
          setSelectedSegmentId("");
          setError(`Could not fetch roads from OpenStreetMap: ${roadError.message}`);
          setMessage("GPS captured, but nearby road lookup failed.");
        }
      },
      () => {
        setLocation(null);
        setGpsRoads([]);
        setError("GPS permission was denied or timed out. Allow location access and try again.");
        setMessage("GPS is required before submitting an inspection.");
      },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 30000 }
    );
  }

  async function submitInspection(event) {
    event.preventDefault();
    if (!token) {
      setError("Sign in first.");
      return;
    }
    if (!photo) {
      setError("Choose a road photo before submitting.");
      return;
    }
    if (!location) {
      setError("Capture GPS before submitting. DustTrack does not use road-coordinate fallback for inspections.");
      setMessage("GPS is required before submitting an inspection.");
      return;
    }
    if (!selectedGpsRoad) {
      setError("Select a nearby road fetched from GPS before submitting.");
      setMessage("No matching road selected for this GPS location.");
      return;
    }

    const gps = location;
    setBusy(true);
    setError("");
    setInspection(null);
    try {
      setMessage("Creating inspection record...");
      const created = await api("/v1/inspections", {
        method: "POST",
        body: JSON.stringify({
          segmentId: selectedSegmentId,
          dynamicSegment: selectedGpsRoad,
          latitude: Number(gps.latitude),
          longitude: Number(gps.longitude),
          dustRating: Number(dustRating),
          fileType: photo.type || "image/jpeg"
        })
      });
      setInspection(created);

      setMessage("Uploading photo directly to private S3...");
      const upload = await fetch(created.upload.url, {
        method: created.upload.method,
        headers: { "Content-Type": created.upload.contentType },
        body: photo
      });
      if (!upload.ok) throw new Error("Photo upload failed. The upload URL may have expired.");

      setMessage("Processing inspection through Step Functions...");
      for (let attempt = 0; attempt < 24; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2500));
        const latest = await api(`/v1/inspections/${created.inspectionId}`);
        setInspection(latest);
        if (finalStatuses.has(latest.status)) {
          await refreshAll();
          setMessage(`Inspection ${latest.status}.`);
          return;
        }
      }
      setMessage("Inspection is still processing. Refresh in a moment.");
    } catch (submitError) {
      setError(submitError.message);
      setMessage("Inspection submission failed.");
    } finally {
      setBusy(false);
    }
  }

  async function markCleaned(segmentId) {
    setBusy(true);
    setError("");
    try {
      setMessage("Recording cleaning event...");
      await api(`/v1/segments/${segmentId}/cleaned`, {
        method: "POST",
        body: JSON.stringify({
          cleanedAt: new Date().toISOString(),
          squadId: "JUDGE-DEMO-SQUAD",
          method: cleaningMethod,
          remarks: "Marked from DustTrack supervisor dashboard"
        })
      });
      await refreshAll();
      setMessage("Cleaning recorded. Worklist updated.");
    } catch (cleanError) {
      setError(cleanError.message);
      setMessage("Could not record cleaning.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="app-shell">
      <header className="app-header">
        <div>
          <div className="kicker">Demo data - Condition-based road dust operations</div>
          <h1>DustTrack</h1>
          <p className="header-subtitle">AI-assisted inspection, priority routing and squad action for cleaner municipal roads.</p>
        </div>
        <div className="header-actions">
          <button className="ghost" type="button" onClick={refreshAll} disabled={!token || busy}>Refresh</button>
          {token ? <button type="button" onClick={signOut}>Sign out</button> : null}
        </div>
      </header>

      <section className="status-line">
        <span>{busy ? "Working..." : message}</span>
        {error ? <strong>{error}</strong> : null}
      </section>

      {!token ? (
        <section className="login-screen">
          <div className="login-copy">
            <div className="award-badge">Environmental hackathon MVP</div>
            <h2>Cleaner roads, fewer blind sweeps.</h2>
            <p>DustTrack turns field photos, GPS and road priority into a live cleaning worklist for municipal teams.</p>
            <div className="criteria-strip">
              <span>Photo evidence</span>
              <span>Priority map</span>
              <span>Squad dispatch</span>
              <span>Impact ready</span>
            </div>
            <div className="impact-grid">
              <div>
                <strong>60 sec</strong>
                <span>field submission target</span>
              </div>
              <div>
                <strong>3</strong>
                <span>seeded road stretches</span>
              </div>
              <div>
                <strong>Live</strong>
                <span>AWS-backed workflow</span>
              </div>
            </div>
          </div>
          <form className="panel login-panel" onSubmit={handleLogin}>
            <div className="panel-heading vertical">
              <span>Choose demo role</span>
              <h2>Open DustTrack</h2>
            </div>
            <div className="role-cards" aria-label="Judge demo login options">
              <button className="role-card" type="button" onClick={() => judgeLogin("inspector")} disabled={busy}>
                <span>Agent</span>
                <strong>Submit road inspection</strong>
                <small>Camera, GPS, dust score and upload</small>
              </button>
              <button className="role-card supervisor" type="button" onClick={() => judgeLogin("supervisor")} disabled={busy}>
                <span>Supervisor</span>
                <strong>Review cleaning queue</strong>
                <small>Priority map, ranked list and mark-cleaned</small>
              </button>
            </div>
            <div className="login-divider"><span>or sign in manually</span></div>
            <label>
              Email
              <input autoComplete="username" value={email} onChange={(event) => setEmail(event.target.value)} />
            </label>
            <label>
              Password
              <input autoComplete="current-password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} />
            </label>
            <button type="submit" disabled={busy}>Sign in</button>
          </form>
        </section>
      ) : (
        <>
          <nav className="tabs" aria-label="DustTrack views">
            <button className={mode === "inspector" ? "active" : ""} type="button" onClick={() => setMode("inspector")}>Inspector</button>
            <button className={mode === "supervisor" ? "active" : ""} type="button" onClick={() => setMode("supervisor")}>Supervisor</button>
          </nav>

          <section className="identity-bar">
            <span>{session.email || userClaims.email || "Signed in"}</span>
            <span>{groups.length ? groups.join(" - ") : "role from Cognito"}</span>
          </section>

          {mode === "inspector" ? (
            <section className="workspace inspector-grid">
              <form className="panel form-panel" onSubmit={submitInspection}>
                <div className="panel-heading">
                  <h2>Inspection capture</h2>
                  <span>Target: under one minute</span>
                </div>

                <label>
                  Nearby road from GPS
                  <select
                    value={selectedGpsRoad ? selectedSegmentId : ""}
                    onChange={(event) => setSelectedSegmentId(event.target.value)}
                    disabled={!location || !gpsRoads.length}
                  >
                    {!location ? <option value="">Capture GPS first</option> : null}
                    {location && !gpsRoads.length ? <option value="">No OpenStreetMap road nearby</option> : null}
                    {gpsRoads.map((segment) => (
                      <option key={segment.segmentId} value={segment.segmentId}>
                        {segment.roadName || segment.segmentId} - {formatDistance(segment.distanceMeters)}
                      </option>
                    ))}
                  </select>
                </label>

                <div className="rating-grid" role="radiogroup" aria-label="Dust rating">
                  {ratingLabels.map((label, index) => (
                    <button
                      key={label}
                      className={Number(dustRating) === index ? "rating active" : "rating"}
                      type="button"
                      onClick={() => setDustRating(index)}
                    >
                      <strong>{index}</strong>
                      <span>{label}</span>
                    </button>
                  ))}
                </div>

                <label>
                  Road photo
                  <input type="file" accept="image/jpeg,image/png,image/webp" capture="environment" onChange={(event) => setPhoto(event.target.files?.[0] || null)} />
                </label>

                <div className="gps-row">
                  <button className="secondary" type="button" onClick={captureLocation}>Capture GPS</button>
                  <span>{location ? `${Number(location.latitude).toFixed(5)}, ${Number(location.longitude).toFixed(5)} - ${gpsRoads.length} road option${gpsRoads.length === 1 ? "" : "s"}` : "GPS required before upload"}</span>
                </div>

                <button type="submit" disabled={busy || !location || !selectedGpsRoad}>Submit inspection</button>
              </form>

              <section className="panel inspection-panel">
                <div className="panel-heading">
                  <h2>Processing result</h2>
                  <span>{inspection?.status || "No active inspection"}</span>
                </div>
                {inspection ? (
                  <div className="inspection-result">
                    <div>
                      <span>Inspection ID</span>
                      <strong>{inspection.inspectionId}</strong>
                    </div>
                    <div>
                      <span>Status</span>
                      <strong>{inspection.status}</strong>
                    </div>
                    <div>
                      <span>Inspector rating</span>
                      <strong>{inspection.inspectorDustRating ?? dustRating}</strong>
                    </div>
                    <div>
                      <span>Priority</span>
                      <strong>{inspection.priorityLevel || "Pending"} {inspection.priorityScore ?? ""}</strong>
                    </div>
                    <div className="wide-result">
                      <span>Workflow</span>
                      <p>{inspection.workflowResult || inspection.failureReason || "Waiting for validation and scoring."}</p>
                    </div>
                    {inspection.imageUrl ? <img src={inspection.imageUrl} alt="Latest inspected road" /> : null}
                  </div>
                ) : (
                  <div className="empty-state">Submit a photo to see validation, scoring, weather and fallback status.</div>
                )}
              </section>
            </section>
          ) : (
            <section className="workspace supervisor-grid">
              <section className="panel map-panel">
                <div className="panel-heading">
                  <h2>Ward priority map</h2>
                  <span>{mergedMapSegments.length} stretches</span>
                </div>
                <RoadMap segments={mergedMapSegments} selectedId={selectedSegmentId} onSelect={loadSegment} />
              </section>

              <section className="panel worklist-panel">
                <div className="panel-heading">
                  <h2>Ranked worklist</h2>
                  <span>{worklist.length} active</span>
                </div>
                <div className="worklist">
                  {worklist.map((item, index) => (
                    <button key={item.segmentId} className="work-item" type="button" onClick={() => loadSegment(item.segmentId)}>
                      <span className={`priority-dot ${priorityClass[item.priorityLevel] || "low"}`} />
                      <span className="rank">{index + 1}</span>
                      <strong>{item.roadName || item.segmentId}</strong>
                      <small>{priorityText(item)}</small>
                    </button>
                  ))}
                  {!worklist.length ? <div className="empty-state">No roads currently need cleaning.</div> : null}
                </div>
              </section>

              <section className="panel detail-panel">
                <div className="panel-heading">
                  <h2>Stretch detail</h2>
                  <span>{selectedDetail?.segmentId || selectedSegmentId}</span>
                </div>
                {selectedDetail ? (
                  <>
                    <div className="detail-grid">
                      <div>
                        <span>Road</span>
                        <strong>{selectedDetail.roadName || selectedDetail.segmentId}</strong>
                      </div>
                      <div>
                        <span>Priority</span>
                        <strong>{priorityText(selectedDetail)}</strong>
                      </div>
                      <div>
                        <span>Dust rating</span>
                        <strong>{selectedDetail.dustRating ?? "Not scored"}</strong>
                      </div>
                      <div>
                        <span>Cadence</span>
                        <strong>{selectedDetail.cleaningCadenceDays || 8} days</strong>
                      </div>
                      <div>
                        <span>Last cleaned</span>
                        <strong>{formatDate(selectedDetail.lastCleanedAt)}</strong>
                      </div>
                      <div>
                        <span>Ward</span>
                        <strong>{selectedDetail.wardId || "Demo ward"}</strong>
                      </div>
                    </div>
                    <div className="cleaning-box">
                      <select value={cleaningMethod} onChange={(event) => setCleaningMethod(event.target.value)}>
                        <option value="MANUAL">Manual squad</option>
                        <option value="MECHANICAL">Mechanical sweeper</option>
                      </select>
                      <button type="button" onClick={() => markCleaned(selectedDetail.segmentId)} disabled={busy}>Mark cleaned</button>
                    </div>
                  </>
                ) : (
                  <div className="empty-state">Select a road from the map or worklist.</div>
                )}
              </section>
            </section>
          )}
        </>
      )}
    </main>
  );
}
