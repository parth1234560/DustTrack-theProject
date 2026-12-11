#!/usr/bin/env bash
# Runs the UC07 demonstrations non-interactively and saves their real output as
# evidence in docs/evidence/<NN-topic>/<date>-<scenario>.txt.
#
#   scripts/eks/evidence.sh <scenario>
#     rollout        rolling update + rollback (ROLLOUT_TO_TAG must already be in ECR)
#     failed-rollout bad image tag -> rollout stalls, old pods keep serving -> rollout undo
#     self-heal      delete a pod; the ReplicaSet replaces it
#     crash          kill PID 1 in a container; the kubelet restarts it
#     hpa            CPU load -> HPA scale-out -> load stops -> scale-in
#     probes         startup/readiness/liveness probe configuration and current state
#     targets        ALB target group health (AWS API) next to the pod IPs
#     all            every scenario above
#
# rollout, failed-rollout and self-heal probe https://<ALB>/healthz every 0.5 s
# and list every request that did not return HTTP 200.
source "$(dirname "$0")/common.sh"
need kubectl curl aws
load_outputs
EVIDENCE="$ROOT/docs/evidence"
DAY="$(date +%Y-%m-%d-%H%M)"   # time in the name: repeated runs never overwrite earlier evidence
what="${1:-}"
HOST="$(kubectl -n "$NS" get ingress dusttrack -o jsonpath='{.status.loadBalancer.ingress[0].hostname}')"
URL="https://$HOST"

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
  local d=frontend from to; from="$(current_tag $d)"; to="${ROLLOUT_TO_TAG:?set ROLLOUT_TO_TAG to a second tag already pushed to ECR}"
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

failed_rollout_demo() {
  local d=frontend from bad="0.0.0-does-not-exist"; from="$(current_tag $d)"
  stamp "Failed deployment: $d $from -> $bad (tag not in ECR)"
  probe_start
  kubectl -n "$NS" set image "deployment/$d" "$d=$REGISTRY/dusttrack-$d:$bad"
  kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=evidence: failed deploy to $bad"
  if kubectl -n "$NS" rollout status "deployment/$d" --timeout=90s; then echo "UNEXPECTED: rollout succeeded"
  else echo "Rollout did not complete in 90 s (expected): the new pod cannot pull its image"; fi
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
  echo "maxUnavailable 0: the old pods were never removed, so the service kept answering."
  stamp "Recover with kubectl rollout undo"
  kubectl -n "$NS" rollout undo "deployment/$d"
  kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=evidence: rollback after failed deploy"
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=5m
  probe_stop
  echo "Image after rollback: $(kubectl -n "$NS" get deploy $d -o jsonpath='{.spec.template.spec.containers[0].image}')"
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
  kubectl -n "$NS" rollout history "deployment/$d"
}

self_heal_demo() {
  local d=frontend pod
  stamp "Self-healing: delete one $d pod; the ReplicaSet controller creates a replacement"
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
  pod="$(kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o jsonpath='{.items[0].metadata.name}')"
  probe_start
  kubectl -n "$NS" delete pod "$pod"
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=5m
  sleep 5; probe_stop
  kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o wide
  echo "Deleted $pod; the replacement pod has a new name (reconciliation, not a restart)."
}

crash_demo() {
  local d=ai-service pod before after
  pod="$(kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o jsonpath='{.items[0].metadata.name}')"
  before="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].restartCount}')"
  stamp "Crash: kill PID 1 in $pod (restarts before: $before); the kubelet restarts the container in the same pod"
  kubectl -n "$NS" exec "$pod" -- sh -c 'kill 1' || true
  for _ in $(seq 1 30); do
    after="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].restartCount}')"
    ready="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].ready}')"
    [ "$after" -gt "$before" ] && [ "$ready" = true ] && break; sleep 5
  done
  kubectl -n "$NS" get pod "$pod" -o wide
  echo "Restart count: $before -> $after; pod name unchanged (CloudWatch alarm '${CLUSTER_NAME}-$d-restarts' watches this metric)"
}

hpa_demo() {
  local n="${HPA_GENERATORS:-3}"
  stamp "HPA before load"
  kubectl -n "$NS" get hpa
  kubectl top pods -n "$NS" || true
  stamp "Start $n load generators against the frontend"
  kubectl -n "$NS" create deployment load-generator --image=busybox:1.36 --replicas="$n" \
    -- sh -c 'while true; do wget -q -O /dev/null http://frontend/ ; done'
  for _ in $(seq 1 24); do   # up to 6 minutes
    sleep 15; printf '%s  ' "$(date -u +%H:%M:%SZ)"; kubectl -n "$NS" get hpa frontend --no-headers
    [ "$(kubectl -n "$NS" get hpa frontend -o jsonpath='{.status.currentReplicas}')" -ge 3 ] && break
  done
  kubectl -n "$NS" get pods -l app.kubernetes.io/name=frontend -o wide
  stamp "Stop the load; HPA scales back in after its stabilisation window (120 s)"
  kubectl -n "$NS" delete deployment load-generator --wait=true
  for _ in $(seq 1 28); do   # up to 7 minutes
    sleep 15; printf '%s  ' "$(date -u +%H:%M:%SZ)"; kubectl -n "$NS" get hpa frontend --no-headers
    [ "$(kubectl -n "$NS" get hpa frontend -o jsonpath='{.status.currentReplicas}')" -le 2 ] && break
  done
  kubectl -n "$NS" describe hpa frontend | sed -n '/Events:/,$p'
}

probes_demo() {
  stamp "Probe configuration per Deployment"
  for d in frontend backend ai-service ollama; do
    echo "--- $d"
    kubectl -n "$NS" get deploy "$d" -o jsonpath='{range .spec.template.spec.containers[*]}{.name}{"\n  startup:   "}{.startupProbe}{"\n  readiness: "}{.readinessProbe}{"\n  liveness:  "}{.livenessProbe}{"\n"}{end}'
  done
  stamp "Pod readiness (including the ALB readiness gate on frontend pods)"
  kubectl -n "$NS" get pods -o wide
  kubectl -n "$NS" get pods -l app.kubernetes.io/name=frontend \
    -o jsonpath='{range .items[*]}{.metadata.name}{": "}{range .status.conditions[*]}{.type}={.status} {end}{"\n"}{end}'
  stamp "Health endpoints through the ALB"
  for p in /healthz /api/health; do printf '%s -> HTTP %s\n' "$p" "$(curl -sk -o /dev/null -w '%{http_code}' --max-time 10 "$URL$p")"; done
}

targets_demo() {
  local lb tg
  stamp "ALB $HOST"
  lb="$(aws elbv2 describe-load-balancers --region "$AWS_REGION" --query "LoadBalancers[?DNSName=='$HOST'].LoadBalancerArn" --output text)"
  aws elbv2 describe-load-balancers --region "$AWS_REGION" --load-balancer-arns "$lb" \
    --query 'LoadBalancers[].{Name:LoadBalancerName,Scheme:Scheme,State:State.Code,AZs:join(`,`,AvailabilityZones[].ZoneName)}' --output table
  aws elbv2 describe-listeners --region "$AWS_REGION" --load-balancer-arn "$lb" \
    --query 'Listeners[].{Port:Port,Protocol:Protocol,SslPolicy:SslPolicy}' --output table
  for tg in $(aws elbv2 describe-target-groups --region "$AWS_REGION" --load-balancer-arn "$lb" --query 'TargetGroups[].TargetGroupArn' --output text); do
    stamp "Target health: ${tg##*/targetgroup/}"
    aws elbv2 describe-target-health --region "$AWS_REGION" --target-group-arn "$tg" \
      --query 'TargetHealthDescriptions[].{IP:Target.Id,Port:Target.Port,AZ:Target.AvailabilityZone,State:TargetHealth.State}' --output table
  done
  stamp "Frontend pod IPs (target-type ip: the ALB sends traffic straight to these pods)"
  kubectl -n "$NS" get pods -l app.kubernetes.io/name=frontend -o wide
  stamp "WAF web ACL on the ALB"
  aws wafv2 get-web-acl-for-resource --region "$AWS_REGION" --resource-arn "$lb" --query 'WebACL.{Name:Name,Rules:join(`, `,Rules[].Name)}' --output table
}

run() { local dir="$1" name="$2"; shift 2; mkdir -p "$EVIDENCE/$dir"; local file="$EVIDENCE/$dir/$DAY-$name.txt"
  { echo "# DustTrack UC07 evidence: $name"; echo "# cluster $CLUSTER_NAME, namespace $NS, $(date -u)"; echo "# command: scripts/eks/evidence.sh $what"; "$@"; } 2>&1 | tee "$file"
  log "Saved $file"; }

case "$what" in
  rollout)        run 09-rolling-update rolling-update-rollback rollout_demo ;;
  failed-rollout) run 10-rollback failed-deploy-rollback failed_rollout_demo ;;
  self-heal)      run 11-self-healing self-healing self_heal_demo ;;
  crash)          run 11-self-healing crash-restart crash_demo ;;
  hpa)            run 08-hpa hpa-scaling hpa_demo ;;
  probes)         run 04-kubernetes probes probes_demo ;;
  targets)        run 02-aws-infrastructure alb-target-health targets_demo ;;
  all) run 04-kubernetes probes probes_demo; run 02-aws-infrastructure alb-target-health targets_demo
       run 09-rolling-update rolling-update-rollback rollout_demo; run 10-rollback failed-deploy-rollback failed_rollout_demo
       run 11-self-healing self-healing self_heal_demo; run 11-self-healing crash-restart crash_demo
       run 08-hpa hpa-scaling hpa_demo ;;
  *) sed -n '2,16p' "$0"; exit 1 ;;
esac
