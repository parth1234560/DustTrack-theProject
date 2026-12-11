#!/usr/bin/env bash
# UC07 demonstration helpers (run as the cluster admin).
#   scripts/eks/demo.sh status
#   scripts/eks/demo.sh rollout <deployment> <tag>     rolling update with kubectl
#   scripts/eks/demo.sh rollback <deployment> [rev]    kubectl rollout undo
#   scripts/eks/demo.sh history <deployment>
#   scripts/eks/demo.sh hpa-load [generators]          CPU load on the frontend -> HPA scales out
#   scripts/eks/demo.sh hpa-stop                       remove the load -> HPA scales in
#   scripts/eks/demo.sh self-heal <deployment>         delete a pod -> ReplicaSet replaces it
#   scripts/eks/demo.sh crash <deployment>             kill PID 1 -> container restart -> CloudWatch alarm
#   scripts/eks/demo.sh secrets                        show the secret is synced (keys only)
source "$(dirname "$0")/common.sh"
need kubectl
cmd="${1:-status}"; shift || true

image_of() { case "$1" in ai-service) echo dusttrack-ai ;; *) echo "dusttrack-$1" ;; esac; }

case "$cmd" in
  status)
    kubectl -n "$NS" get deploy,rs,pods,hpa,svc,ingress,pvc -o wide ;;
  rollout)
    d="${1:?deployment}"; tag="${2:?image tag that exists in ECR}"; load_outputs
    kubectl -n "$NS" set image "deployment/$d" "$d=$REGISTRY/$(image_of "$d"):$tag"
    # change-cause is copied to the newest ReplicaSet, so set it after the change.
    kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=demo: $d -> $tag"
    kubectl -n "$NS" rollout status "deployment/$d" --timeout=10m
    kubectl -n "$NS" rollout history "deployment/$d" ;;
  rollback)
    d="${1:?deployment}"
    if [ -n "${2:-}" ]; then kubectl -n "$NS" rollout undo "deployment/$d" --to-revision="$2"
    else kubectl -n "$NS" rollout undo "deployment/$d"; fi
    kubectl -n "$NS" annotate "deployment/$d" --overwrite "kubernetes.io/change-cause=demo: rollback (kubectl rollout undo${2:+ --to-revision=$2})"
    kubectl -n "$NS" rollout status "deployment/$d" --timeout=10m
    kubectl -n "$NS" rollout history "deployment/$d"
    kubectl -n "$NS" get "deployment/$d" -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}' ;;
  history)
    kubectl -n "$NS" rollout history "deployment/${1:?deployment}" ;;
  hpa-load)
    n="${1:-4}"
    kubectl -n "$NS" create deployment load-generator --image=busybox:1.36 --replicas="$n" \
      -- sh -c 'while true; do wget -q -O /dev/null http://frontend/ ; done' 2>/dev/null \
      || kubectl -n "$NS" scale deployment/load-generator --replicas="$n"
    echo "Watching the HPA (Ctrl+C to stop watching; load keeps running until 'hpa-stop')"
    kubectl -n "$NS" get hpa frontend -w ;;
  hpa-stop)
    kubectl -n "$NS" delete deployment load-generator --ignore-not-found
    kubectl -n "$NS" get hpa ;;
  self-heal)
    d="${1:-backend}"
    pod="$(kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -o jsonpath='{.items[0].metadata.name}')"
    echo "Deleting pod $pod"; kubectl -n "$NS" delete pod "$pod" --wait=false
    kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -w ;;
  crash)
    d="${1:-ai-service}"
    kubectl -n "$NS" exec "deployment/$d" -- sh -c 'kill 1' || true
    echo "Container killed: Kubernetes restarts it; CloudWatch alarm '<name>-$d-restarts' fires within ~2-5 min."
    kubectl -n "$NS" get pods -l "app.kubernetes.io/name=$d" -w ;;
  secrets)
    kubectl -n "$NS" get externalsecret dusttrack-secrets
    kubectl -n "$NS" get secret dusttrack-secrets -o go-template='{{range $k, $v := .data}}{{$k}}{{"\n"}}{{end}}' ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
