"""Offline structural validation of the rendered Kubernetes manifests.

    kubectl kustomize k8s > rendered.yaml          # offline, no cluster access
    python tests/k8s/validate_manifests.py rendered.yaml docker-compose.yml

Checks the cross-references that schema validation cannot: selectors, ports,
PVC/ConfigMap/Secret references, resources, probes, Ollama initialisation and
that only the frontend is exposed (HTTPS ALB Ingress) and Ollama never is,
HPA targets, and that secrets come from AWS Secrets Manager. Exit code 0 = all checks passed.
Requires PyYAML.
"""

import re
import sys

import yaml

failures: list[str] = []
passed = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global passed
    if condition:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failures.append(name)
        print(f"  [FAIL] {name} {detail}")


def load(path):
    with open(path, encoding="utf-8") as handle:
        return [d for d in yaml.safe_load_all(handle) if d]


def cpu(value) -> float:
    value = str(value)
    return float(value[:-1]) / 1000 if value.endswith("m") else float(value)


def mem(value) -> float:
    units = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30}
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(Ki|Mi|Gi)?", str(value))
    return float(match.group(1)) * units.get(match.group(2) or "", 1)


def main(rendered_path, compose_path) -> int:
    docs = load(rendered_path)
    by_kind: dict[str, dict[str, dict]] = {}
    for doc in docs:
        by_kind.setdefault(doc["kind"], {})[doc["metadata"]["name"]] = doc
    deployments = by_kind.get("Deployment", {})
    services = by_kind.get("Service", {})
    pvcs = by_kind.get("PersistentVolumeClaim", {})
    configmaps = by_kind.get("ConfigMap", {})
    external = by_kind.get("ExternalSecret", {}).get("dusttrack-secrets", {})
    secret_keys = {d["secretKey"] for d in external.get("spec", {}).get("data", [])}
    app_config = configmaps["dusttrack-config"]["data"]

    print("Topology")
    check("exactly four Deployments (frontend, backend, ai-service, ollama)",
          set(deployments) == {"frontend", "backend", "ai-service", "ollama"}, str(sorted(deployments)))
    check("every object is namespaced to dusttrack (namespace itself is created by Terraform)",
          all(d["metadata"].get("namespace") == "dusttrack" for d in docs) and "Namespace" not in by_kind)

    print("Selectors and ports")
    for name, dep in deployments.items():
        labels = dep["spec"]["template"]["metadata"]["labels"]
        selector = dep["spec"]["selector"]["matchLabels"]
        check(f"{name}: selector matches pod labels", all(labels.get(k) == v for k, v in selector.items()))
    for name, svc in services.items():
        matches = [d for d in deployments.values()
                   if all(d["spec"]["template"]["metadata"]["labels"].get(k) == v
                          for k, v in svc["spec"]["selector"].items())]
        check(f"Service {name}: selects exactly one Deployment", len(matches) == 1)
        if matches:
            port_names = {p["name"] for c in matches[0]["spec"]["template"]["spec"]["containers"]
                          for p in c.get("ports", [])}
            check(f"Service {name}: targetPorts exist on the pod",
                  all(p["targetPort"] in port_names for p in svc["spec"]["ports"]))
        check(f"Service {name}: type ClusterIP", svc["spec"].get("type", "ClusterIP") == "ClusterIP")

    print("Ollama exposure")
    ollama_svc = services.get("ollama-inference")
    check("Service ollama-inference exists, ClusterIP, port 11434",
          bool(ollama_svc) and ollama_svc["spec"]["type"] == "ClusterIP"
          and [p["port"] for p in ollama_svc["spec"]["ports"]] == [11434])
    check("no LoadBalancer/NodePort Service anywhere",
          all(s["spec"].get("type", "ClusterIP") == "ClusterIP" for s in services.values()))
    ingresses = by_kind.get("Ingress", {})
    backends = [p["backend"]["service"]["name"] for ing in ingresses.values()
                for rule in ing["spec"]["rules"] for p in rule["http"]["paths"]]
    annotations = ingresses.get("dusttrack", {}).get("metadata", {}).get("annotations", {})
    cert_arn = annotations.get("alb.ingress.kubernetes.io/certificate-arn", "")
    check("one Ingress, routing only to the frontend", list(ingresses) == ["dusttrack"] and set(backends) == {"frontend"})
    check("Ingress: internet-facing ALB, HTTPS 443 with ACM certificate, HTTP redirected",
          ingresses.get("dusttrack", {}).get("spec", {}).get("ingressClassName") == "alb"
          and annotations.get("alb.ingress.kubernetes.io/scheme") == "internet-facing"
          and '"HTTPS": 443' in annotations.get("alb.ingress.kubernetes.io/listen-ports", "")
          and annotations.get("alb.ingress.kubernetes.io/ssl-redirect") == "443"
          and (cert_arn == "<ACM_CERTIFICATE_ARN>" or cert_arn.startswith("arn:aws:acm:")))
    waf_arn = annotations.get("alb.ingress.kubernetes.io/wafv2-acl-arn", "")
    check("Ingress: AWS WAF web ACL attached", waf_arn == "<WAF_ACL_ARN>" or waf_arn.startswith("arn:aws:wafv2:"))
    alb_name = annotations.get("alb.ingress.kubernetes.io/load-balancer-name", "")
    check("Ingress: fixed ALB name (dashboard + clean-up check find it)",
          alb_name.endswith("-alb") and len(alb_name.replace("<CLUSTER_NAME>", "dusttrack-dev")) <= 32)
    policy = by_kind.get("NetworkPolicy", {}).get("ollama-from-ai-only")
    sources = [f["podSelector"]["matchLabels"] for rule in (policy or {}).get("spec", {}).get("ingress", [])
               for f in rule.get("from", [])]
    check("NetworkPolicy: only ai-service pods may reach Ollama", sources == [{"app.kubernetes.io/name": "ai-service"}])
    check("NetworkPolicy: default deny ingress", "default-deny-ingress" in by_kind.get("NetworkPolicy", {}))
    policies = by_kind.get("NetworkPolicy", {})
    check("NetworkPolicy: default deny egress", "default-deny-egress" in policies)
    egress_targets = {
        name: [(f.get("podSelector", {}).get("matchLabels"), f.get("ipBlock"))
               for rule in p["spec"].get("egress", []) for f in rule.get("to", [])]
        for name, p in policies.items() if "Egress" in p["spec"]["policyTypes"] and name not in ("default-deny-egress", "allow-dns-egress")
    }
    internet = [n for n, targets in egress_targets.items() if any(ip for _, ip in targets)]
    internet = sorted(n for n, targets in egress_targets.items() if any(ip for _, ip in targets))
    allowed_internet = ["backend-egress-https-cognito", "ollama-egress-https-internet"]
    check("NetworkPolicy: only Ollama (model pull) and backend (Cognito) may reach the internet",
          internet == allowed_internet, str(internet))
    for name in allowed_internet:
        block = policies.get(name, {}).get("spec", {}).get("egress", [{}])[0]
        excluded = block.get("to", [{}])[0].get("ipBlock", {}).get("except", [])
        check(f"NetworkPolicy: {name} is HTTPS only and excludes private ranges + instance metadata",
              [p["port"] for p in block.get("ports", [])] == [443]
              and "169.254.0.0/16" in excluded and "10.0.0.0/8" in excluded)
    check("Backend uses Amazon Cognito on EKS", app_config.get("AUTH_MODE") == "cognito")
    pdbs = {name: p["spec"]["selector"]["matchLabels"].get("app.kubernetes.io/name")
            for name, p in by_kind.get("PodDisruptionBudget", {}).items()}
    check("PodDisruptionBudgets keep frontend and ai-service available during drains",
          sorted(pdbs.values()) == ["ai-service", "frontend"], str(pdbs))
    fe_container = deployments["frontend"]["spec"]["template"]["spec"]["containers"][0]
    check("Frontend drains before stopping (preStop delay behind the ALB)",
          fe_container.get("lifecycle", {}).get("preStop", {}).get("sleep", {}).get("seconds", 0) >= 10)
    check("ALB deregistration delay is set for fast, clean rollouts",
          "deregistration_delay.timeout_seconds" in annotations.get("alb.ingress.kubernetes.io/target-group-attributes", ""))
    # The CI/CD role has the "edit" ClusterRole (+ External Secrets) in the namespace only.
    # Anything else in the manifests would make the pipeline's "kubectl apply" fail.
    ci_kinds = {"ConfigMap", "Deployment", "Service", "Ingress", "HorizontalPodAutoscaler", "NetworkPolicy",
                "PodDisruptionBudget", "PersistentVolumeClaim", "ExternalSecret", "SecretStore"}
    extra = sorted(set(by_kind) - ci_kinds)
    check("every manifest kind can be applied by the CI/CD role (namespace 'edit')", not extra, f"not allowed: {extra}")
    platform_tf = open("infra/eks/modules/platform/main.tf", encoding="utf-8").read()
    check("namespace ResourceQuota and LimitRange are platform-owned (Terraform)",
          'resource "kubernetes_resource_quota_v1"' in platform_tf and 'resource "kubernetes_limit_range_v1"' in platform_tf)
    for name in ("frontend", "ai-service"):
        spread = deployments[name]["spec"]["template"]["spec"].get("topologySpreadConstraints", [])
        check(f"{name} replicas spread across zones and nodes (per revision)",
              {c["topologyKey"] for c in spread} == {"topology.kubernetes.io/zone", "kubernetes.io/hostname"}
              and all("pod-template-hash" in c.get("matchLabelKeys", []) for c in spread))
    check("AI uses http://ollama-inference:11434", app_config.get("OLLAMA_BASE_URL") == "http://ollama-inference:11434")
    check("AI_PROVIDER is ollama", app_config.get("AI_PROVIDER") == "ollama")

    print("Autoscaling and rollout")
    hpas = by_kind.get("HorizontalPodAutoscaler", {})
    check("HPA for frontend and ai-service only", set(hpas) == {"frontend", "ai-service"}, str(sorted(hpas)))
    for name, hpa in hpas.items():
        target = hpa["spec"]["scaleTargetRef"]["name"]
        check(f"HPA {name}: targets an existing Deployment", target in deployments)
        check(f"HPA {name}: min >= 2, max > min, CPU target",
              2 <= hpa["spec"]["minReplicas"] < hpa["spec"]["maxReplicas"]
              and any(m["resource"]["name"] == "cpu" for m in hpa["spec"]["metrics"]))
        if target in deployments:
            dep = deployments[target]["spec"]
            check(f"{target}: no fixed replicas (owned by HPA)", "replicas" not in dep)
            check(f"{target}: zero-downtime RollingUpdate (maxUnavailable 0)",
                  dep.get("strategy", {}).get("type") == "RollingUpdate"
                  and dep["strategy"]["rollingUpdate"].get("maxUnavailable") == 0)
    print("Secrets")
    store = by_kind.get("SecretStore", {}).get("aws-secrets-manager", {})
    check("SecretStore uses AWS Secrets Manager", store.get("spec", {}).get("provider", {}).get("aws", {}).get("service") == "SecretsManager")
    check("ExternalSecret creates dusttrack-secrets from that store",
          external.get("spec", {}).get("target", {}).get("name") == "dusttrack-secrets"
          and external["spec"]["secretStoreRef"]["name"] == "aws-secrets-manager")
    check("no plain Secret object in the manifests", "Secret" not in by_kind)

    print("References")
    for name, dep in deployments.items():
        spec = dep["spec"]["template"]["spec"]
        for volume in spec.get("volumes", []):
            if "persistentVolumeClaim" in volume:
                claim = volume["persistentVolumeClaim"]["claimName"]
                check(f"{name}: PVC {claim} exists", claim in pvcs)
            if "configMap" in volume:
                check(f"{name}: ConfigMap volume {volume['configMap']['name']} exists",
                      volume["configMap"]["name"] in configmaps)
        for container in spec.get("initContainers", []) + spec["containers"]:
            for source in container.get("envFrom", []):
                if "configMapRef" in source:
                    check(f"{name}/{container['name']}: envFrom ConfigMap exists",
                          source["configMapRef"]["name"] in configmaps)
            for env in container.get("env", []):
                ref = env.get("valueFrom", {})
                if "configMapKeyRef" in ref:
                    r = ref["configMapKeyRef"]
                    check(f"{name}/{container['name']}: {env['name']} -> ConfigMap key {r['key']}",
                          r["name"] in configmaps and r["key"] in configmaps[r["name"]]["data"])
                if "secretKeyRef" in ref:
                    r = ref["secretKeyRef"]
                    check(f"{name}/{container['name']}: {env['name']} -> Secret key {r['key']}",
                          r["name"] == "dusttrack-secrets" and r["key"] in secret_keys)

    print("Resources, probes, security")
    for name, dep in deployments.items():
        spec = dep["spec"]["template"]["spec"]
        for container in spec.get("initContainers", []) + spec["containers"]:
            res = container.get("resources", {})
            req, lim = res.get("requests", {}), res.get("limits", {})
            ok = all(k in req and k in lim for k in ("cpu", "memory"))
            check(f"{name}/{container['name']}: cpu+memory requests and limits",
                  ok and cpu(req["cpu"]) <= cpu(lim["cpu"]) and mem(req["memory"]) <= mem(lim["memory"]))
            sc = container.get("securityContext", {})
            check(f"{name}/{container['name']}: no privilege escalation, capabilities dropped",
                  sc.get("allowPrivilegeEscalation") is False and sc.get("capabilities", {}).get("drop") == ["ALL"])
        for container in spec["containers"]:
            check(f"{name}: readiness and liveness probes",
                  "readinessProbe" in container and "livenessProbe" in container)

    print("Ollama model lifecycle")
    ollama = deployments["ollama"]["spec"]
    pod = ollama["template"]["spec"]
    init = pod.get("initContainers", [])
    check("init container runs ensure-model.sh init",
          bool(init) and init[0]["command"][-2:] == ["/opt/dusttrack/ensure-model.sh", "init"])
    mounts = {m["mountPath"]: m["name"] for m in init[0]["volumeMounts"]} if init else {}
    main_mounts = {m["mountPath"]: m["name"] for m in pod["containers"][0]["volumeMounts"]}
    check("init and server share the model PVC at /root/.ollama",
          mounts.get("/root/.ollama") == main_mounts.get("/root/.ollama") == "models")
    check("readiness requires the model (ollama show)",
          "ollama show" in " ".join(pod["containers"][0]["readinessProbe"]["exec"]["command"]))
    check("Recreate strategy for the RWO model volume", ollama["strategy"]["type"] == "Recreate")
    check("model PVC is ReadWriteOnce and >= 10Gi",
          pvcs["ollama-models"]["spec"]["accessModes"] == ["ReadWriteOnce"]
          and mem(pvcs["ollama-models"]["spec"]["resources"]["requests"]["storage"]) >= 10 * 2**30)
    check("uploads PVC is ReadWriteMany (shared backend -> AI)",
          pvcs["dusttrack-uploads"]["spec"]["accessModes"] == ["ReadWriteMany"])

    print("Images")
    images = {c["name"]: c["image"] for d in deployments.values()
              for c in d["spec"]["template"]["spec"].get("initContainers", []) + d["spec"]["template"]["spec"]["containers"]}
    for app in ("frontend", "backend", "ai-service"):
        repo = {"ai-service": "dusttrack-ai"}.get(app, f"dusttrack-{app}")
        check(f"{app}: ECR image placeholder", images[app].startswith("<AWS_ACCOUNT_ID>.dkr.ecr.<AWS_REGION>.amazonaws.com/"
                                                                         f"{repo}:"))
    tag = images["ollama"].split(":")[-1]
    check("Ollama uses the official image with a pinned tag",
          images["ollama"].startswith("ollama/ollama:") and tag not in ("latest", "") and images["model-init"] == images["ollama"])
    with open(compose_path, encoding="utf-8") as handle:
        compose = handle.read()
    check("Compose and Kubernetes pin the same Ollama version", f"OLLAMA_IMAGE_TAG:-{tag}" in compose)
    check("Compose and Kubernetes use the same model",
          f"OLLAMA_MODEL:-{app_config['OLLAMA_MODEL']}" in compose)

    print(f"\n{passed} checks passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
