#!/usr/bin/env bash
# Read-only snapshot of the live DustTrack environment for the ESE demo.
# Changes nothing; prints each section with a timestamp and saves the output to
# docs/evidence/14-live-redeployment/<date>-ese-snapshot.txt.
#   scripts/eks/ese-demo.sh
source "$(dirname "$0")/common.sh"
need kubectl aws
load_outputs
OUT="$ROOT/docs/evidence/14-live-redeployment"; mkdir -p "$OUT"
file="$OUT/$(date +%Y-%m-%d-%H%M)-ese-snapshot.txt"

section() { printf '\n### %s  (%s)\n$ %s\n' "$1" "$(date -u +%H:%M:%SZ)" "$2"; eval "$2" || echo "(command failed: exit $?)"; }

{
echo "# DustTrack ESE snapshot - cluster $CLUSTER_NAME, region $AWS_REGION, $(date -u +%Y-%m-%dT%H:%M:%SZ)"

section "EKS cluster" \
  "aws eks describe-cluster --name $CLUSTER_NAME --region $AWS_REGION --query 'cluster.{Name:name,Version:version,Status:status,Endpoint:endpoint,PublicCIDRs:join(\`,\`,resourcesVpcConfig.publicAccessCidrs),SecretsEncryption:encryptionConfig[0].resources[0],Logging:join(\`,\`,logging.clusterLogging[?enabled].types[])}' --output table"
section "Managed node group" \
  "aws eks describe-nodegroup --cluster-name $CLUSTER_NAME --nodegroup-name \$(aws eks list-nodegroups --cluster-name $CLUSTER_NAME --region $AWS_REGION --query 'nodegroups[0]' --output text) --region $AWS_REGION --query 'nodegroup.{Name:nodegroupName,Status:status,Types:join(\`,\`,instanceTypes),Capacity:capacityType,Min:scalingConfig.minSize,Desired:scalingConfig.desiredSize,Max:scalingConfig.maxSize,AMI:amiType}' --output table"
section "EKS add-ons" "aws eks list-addons --cluster-name $CLUSTER_NAME --region $AWS_REGION --output text"
section "Nodes (spread over AZs)" "kubectl get nodes -L topology.kubernetes.io/zone,node.kubernetes.io/instance-type -o wide"
section "ECR images" \
  "for r in frontend backend ai; do aws ecr describe-images --repository-name dusttrack-\$r --region $AWS_REGION --query 'imageDetails[].{Repo:repositoryName,Tags:join(\`,\`,imageTags),Pushed:imagePushedAt,Scan:imageScanStatus.status}' --output table; done"
section "Workloads" "kubectl -n $NS get deploy,rs,pods -o wide"
section "Rollout status" "for d in frontend backend ai-service ollama; do kubectl -n $NS rollout status deployment/\$d --timeout=10s; done"
section "Services (all ClusterIP)" "kubectl -n $NS get svc -o wide"
section "Ingress (the only public entry point)" "kubectl -n $NS get ingress -o wide"
section "HPA" "kubectl -n $NS get hpa"
section "Resource usage (metrics-server)" "kubectl top nodes; kubectl -n $NS top pods"
section "PodDisruptionBudgets" "kubectl -n $NS get pdb"
section "NetworkPolicies" "kubectl -n $NS get networkpolicy"
section "Storage" "kubectl -n $NS get pvc; kubectl get storageclass"
section "Secrets from AWS Secrets Manager" "kubectl -n $NS get externalsecret,secretstore"
section "ResourceQuota and LimitRange" "kubectl -n $NS describe resourcequota; kubectl -n $NS get limitrange"
section "Pod Security Admission labels" "kubectl get ns $NS --show-labels"
section "Rollout history" "for d in frontend backend ai-service; do kubectl -n $NS rollout history deployment/\$d; done"
section "Recent events" "kubectl -n $NS get events --sort-by=.lastTimestamp | tail -25"
section "CloudWatch alarms" "aws cloudwatch describe-alarms --alarm-name-prefix $CLUSTER_NAME --region $AWS_REGION --query 'MetricAlarms[?length(AlarmActions) > \`0\`].{Alarm:AlarmName,State:StateValue}' --output table"
} 2>&1 | tee "$file"
log "Saved $file"
