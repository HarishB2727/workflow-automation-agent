# Kubernetes manifests

```bash
kubectl apply -f namespace.yaml
kubectl apply -f configmap.yaml

# Create the secret from your secret manager -- do not apply secret.example.yaml
kubectl -n wfa create secret generic wfa-secrets \
  --from-literal=ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  --from-literal=WFA_DATABASE_URL="$WFA_DATABASE_URL"

kubectl apply -f deployment.yaml -f service.yaml -f hpa.yaml -f pdb.yaml
```

Migrations run as a separate step, not in the container's entrypoint — three
replicas racing `alembic upgrade head` on startup is a bad time:

```bash
kubectl -n wfa run wfa-migrate --rm -it --restart=Never \
  --image=ghcr.io/harishb2727/workflow-automation-agent:latest \
  --env-from=secret/wfa-secrets -- alembic upgrade head
```

Postgres is assumed to be managed (RDS, Cloud SQL) rather than in-cluster.
Run state is the whole point of this system; it should not live on a pod.
