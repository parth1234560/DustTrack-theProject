#!/usr/bin/env bash
# Runs the UC07 demonstrations non-interactively and saves their output as
# evidence in docs/evidence/<date>-<scenario>.txt:
#   rolling update + rollback (with a zero-downtime probe through the public ALB),
#   self-healing, container crash -> restart, HPA scale-out and scale-in.
#   scripts/eks/evidence.sh [all|rollout|self-heal|crash|hpa]
source "$(dirname "$0")/common.sh"
need kubectl curl
load_outputs
OUT="$ROOT/docs/evidence"; mkdir -p "$OUT"
DAY="$(date +%Y-%m-%d)"
what="${1:-all}"
URL="https://$(kubectl -n "$NS" get ingress dusttrack -o jsonpath='{.status.loadBalancer.ingress[0].hostname}')"

stamp() { printf '\n### %s  (%s)\n' "$*" "$(date -u +%H:%M:%SZ)"; }
current_tag() { kubectl -n "$NS" get deploy "$1" -o jsonpath='{.spec.template.spec.containers[0].image}' | sed 's/.*://'; }

# Probe the public URL every 0.5 s until the flag file disappears; print the status-code tally.
probe_start() { PROBE_FLAG="$(mktemp)"; PROBE_LOG="$(mktemp)"
  curl -sk -o /dev/null --max-time 10 "$URL/healthz" || true   # warm up DNS + TLS before measuring
  ( while [ -f "$PROBE_FLAG" ]; do
      code="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 "$URL/healthz" 2>/dev/null)" || true
      printf '%s %s\n' "$(date -u +%H:%M:%S)" "${code:-000}" >> "$PROBE_LOG"; sleep 0.5
    done ) &
  PROBE_PID=$!; }
probe_stop() { rm -f "$PROBE_FLAG"; wait "$PROBE_PID" 2>/dev/null || true
  echo "Requests to $URL/healthz during the change: $(wc -l < "$PROBE_LOG")"
  awk '{print $2}' "$PROBE_LOG" | sort | uniq -c | sed 's/^/  HTTP /'
  grep -v ' 200$' "$PROBE_LOG" | sed 's/^/  failed at /' || true
  rm -f "$PROBE_LOG"; }

rollout_demo() {
  local d=frontend from to; from="$(current_tag $d)"; to="${ROLLOUT_TO_TAG:-1.1.0}"
  stamp "Rolling update: $d $from -> $to (RollingUpdate maxSurge 1, maxUnavailable 0)"
  probe_start
  kubectl -n "$NS" set image "deployment/$d" "$d=$REGISTRY/dusttrack-$d:$to"
  # change-cause is copied to the newest ReplicaSet, so set it after the change.
  kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=evidence: rolling update $from -> $to"
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=10m
  probe_stop
  kubectl -n "$NS" get rs -l "app.kubernetes.io/name=$d" -o wide
  stamp "Rollout history"
  kubectl -n "$NS" rollout history "deployment/$d"
  stamp "Rollback with kubectl rollout undo"
  probe_start
  kubectl -n "$NS" rollout undo "deployment/$d"
  kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=evidence: rollback with kubectl rollout undo"
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=10m
  probe_stop
  echo "Image after rollback: $(kubectl -n "$NS" get deploy $d -o jsonpath='{.spec.template.spec.containers[0].image}')"
  kubectl -n "$NS" rollout history "deployment/$d"
}

self_heal_demo() {
  local d=frontend pod
  stamp "Self-healing: delete one $d pod; the ReplicaSet replaces it"
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
  pod="$(kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o jsonpath='{.items[0].metadata.name}')"
  probe_start
  kubectl -n "$NS" delete pod "$pod"
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=5m
  sleep 5; probe_stop
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
}

crash_demo() {
  local d=ai-service pod before after
  pod="$(kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o jsonpath='{.items[0].metadata.name}')"
  before="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].restartCount}')"
  stamp "Crash: kill PID 1 in $pod (restarts before: $before); liveness/restart policy brings it back"
  kubectl -n "$NS" exec "$pod" -- sh -c 'kill 1' || true
  for _ in $(seq 1 30); do
    after="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].restartCount}')"
    ready="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].ready}')"
    [ "$after" -gt "$before" ] && [ "$ready" = true ] && break; sleep 5
  done
  kubectl -n "$NS" get pod "$pod" -o wide
  echo "Restart count: $before -> $after (CloudWatch alarm '${CLUSTER_NAME}-$d-restarts' watches this metric)"
}

hpa_demo() {
  local n="${HPA_GENERATORS:-3}"
  stamp "HPA before load"
  kubectl -n "$NS" get hpa
  stamp "Start $n load generators against the frontend"
  kubectl -n "$NS" create deployment load-generator --image=busybox:1.36 --replicas="$n" \
    -- sh -c 'while true; do wget -q -O /dev/null http://frontend/ ; done'
  for i in $(seq 1 24); do   # up to 6 minutes
    sleep 15; printf '%s  ' "$(date -u +%H:%M:%SZ)"; kubectl -n "$NS" get hpa frontend --no-headers
    [ "$(kubectl -n "$NS" get hpa frontend -o jsonpath='{.status.currentReplicas}')" -ge 3 ] && break
  done
  kubectl -n "$NS" get pods -l app.kubernetes.io/name=frontend -o wide
  stamp "Stop the load; HPA scales back in after its stabilisation window (default 5 min)"
  kubectl -n "$NS" delete deployment load-generator --wait=true
  for i in $(seq 1 28); do   # up to 7 minutes
    sleep 15; printf '%s  ' "$(date -u +%H:%M:%SZ)"; kubectl -n "$NS" get hpa frontend --no-headers
    [ "$(kubectl -n "$NS" get hpa frontend -o jsonpath='{.status.currentReplicas}')" -le 2 ] && break
  done
  kubectl -n "$NS" describe hpa frontend | sed -n '/Events:/,$p'
}

run() { local name="$1"; shift; local file="$OUT/$DAY-$name.txt"
  { echo "# DustTrack UC07 evidence: $name"; echo "# cluster $CLUSTER_NAME, namespace $NS, $(date -u)"; "$@"; } 2>&1 | tee "$file"
  log "Saved $file"; }

case "$what" in
  rollout) run rolling-update-rollback rollout_demo ;;
  self-heal) run self-healing self_heal_demo ;;
  crash) run crash-restart crash_demo ;;
  hpa) run hpa-scaling hpa_demo ;;
  all) run rolling-update-rollback rollout_demo; run self-healing self_heal_demo
       run crash-restart crash_demo; run hpa-scaling hpa_demo ;;
  *) sed -n '2,6p' "$0"; exit 1 ;;
esac
