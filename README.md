# k8s-counter-app

My visit-counter app (Python + Redis), moved from Docker Compose to Kubernetes on minikube.

The same app runs in [compose-visit-counter](https://github.com/llNitishAnandll/compose-visit-counter) with Docker Compose. This project rebuilds it the Kubernetes way.

## Architecture

```
 laptop ──minikube service──► web Service (NodePort 30081)
                                  │
                       ┌──────────┴──────────┐
                       ▼                     ▼
                   web pod 1             web pod 2      (counter-web:1.0)
                       └──────────┬──────────┘
                                  ▼
                        redis Service (ClusterIP)
                                  ▼
                              redis pod ──► redis-data (PVC)

 web-config (ConfigMap) ──► env vars in the web pods
```

- **web**: my app, 2 replicas, reachable from outside the cluster through a NodePort Service. Its settings come from a ConfigMap.
- **redis**: 1 replica, reachable only inside the cluster at the name `redis`. Its data lives on a PersistentVolumeClaim, so it survives pod restarts.

## Compose vs Kubernetes

| Docker Compose | Kubernetes |
|---|---|
| A service (`web:`, `redis:`) | A **Deployment** to run the pods, plus a **Service** to give them a name and address |
| `build: .` | Not supported. Kubernetes only runs images, so they're built separately |
| `environment:` | `env:`, or a **ConfigMap** loaded with `envFrom:` |
| `command:` | `args:` |
| `healthcheck:` | `readinessProbe:` |
| No `ports:` on Redis | `type: ClusterIP` (inside the cluster only) |
| `ports: "8000:8000"` on web | `type: NodePort` |
| Named volume `redis-data:/data` | A **PersistentVolumeClaim**, mounted at `/data` |

## Files

| File | Purpose |
|---|---|
| `app.py`, `requirements.txt`, `Dockerfile` | The app and how to build its image |
| `k8s/redis.yaml` | Redis PVC, Deployment and ClusterIP Service |
| `k8s/web.yaml` | Web Deployment and NodePort Service |
| `k8s/web-config.yaml` | ConfigMap with the web app's settings |

Related objects share a file, separated by `---`.

## Run it

Kubernetes doesn't build images, and minikube has its own Docker engine, so the image is built locally and then copied into minikube:

```bash
docker build --build-arg APP_RELEASE=1.0 -t counter-web:1.0 .
minikube image load counter-web:1.0
minikube image ls | grep counter-web
```

Deploy everything:

```bash
kubectl apply -f k8s/
kubectl get pods
kubectl rollout status deployment/web
```

Reach the app (keep this terminal open, since it's a tunnel):

```bash
minikube service web --url
```

Then, in another terminal:

```bash
curl http://127.0.0.1:<port>     # This is V1.0, with the counter going up
```

In a real setup the image would be pushed to a registry (GHCR or ECR) by a CI pipeline, and the cluster would pull it from there.

## Step 1: Redis

```yaml
readinessProbe:
  exec:
    command: ["redis-cli", "ping"]
```

The readiness probe runs a command inside the container, the same test as the Compose healthcheck. The Service is named `redis`, which becomes the DNS name other pods use.

Tested from a throwaway pod:

```bash
kubectl run redis-test --rm -it --image=redis:7-alpine --restart=Never -- redis-cli -h redis ping
# PONG
```

## Step 2: The web app

```yaml
spec:
  enableServiceLinks: false
  containers:
    - name: web
      image: counter-web:1.0
      imagePullPolicy: IfNotPresent
      envFrom:
        - configMapRef:
            name: web-config
      readinessProbe:
        tcpSocket:
          port: 8000
```

- `imagePullPolicy: IfNotPresent` uses the image already loaded into minikube instead of trying Docker Hub, where it doesn't exist.
- The readiness probe uses `tcpSocket` (is port 8000 open?) rather than an HTTP check on `/`. The app's `/` page increments the counter, so an HTTP probe every 5 seconds on 2 pods would add 24 fake visits a minute. Health checks should hit something with no side effects, which is why real apps usually have a separate `/health` endpoint.

## Troubleshooting: `CrashLoopBackOff` from an injected env var

**Symptom:** both web pods cycled through `Running → Error → CrashLoopBackOff`, with the restart count climbing.

**Investigation:**

```bash
kubectl logs deploy/web
```

```
port=int(os.environ.get("REDIS_PORT", "6379"))
ValueError: invalid literal for int() with base 10: 'tcp://10.104.37.204:6379'
```

**Cause:** I never set `REDIS_PORT`. Kubernetes did. For every Service in the namespace, it injects environment variables into new pods, named after the Service. A Service called `redis` produces:

```
REDIS_SERVICE_HOST=10.104.37.204
REDIS_SERVICE_PORT=6379
REDIS_PORT=tcp://10.104.37.204:6379
```

The app reads `REDIS_PORT` as a port number, so it got a URL instead and crashed on startup. Compose doesn't inject these variables, which is why the same app worked there.

**Fix:** turn off the injection, since the app finds Redis by DNS name anyway:

```yaml
spec:
  enableServiceLinks: false
```

Setting `REDIS_PORT: "6379"` explicitly in `env:` would also work, but switching the feature off prevents other collisions.

## Step 3: Persistent storage for Redis

**The problem:** Redis stored its data inside its pod. Deleting the pod with `kubectl delete pod -l app=redis` reset the counter to 1.

**The fix:** a PersistentVolumeClaim, which is a request for storage that exists separately from any pod.

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: redis-data
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 1Gi
```

In the Redis Deployment:

```yaml
spec:
  replicas: 1
  strategy:
    type: Recreate
  template:
    spec:
      containers:
        - name: redis
          volumeMounts:
            - name: redis-data
              mountPath: /data
      volumes:
        - name: redis-data
          persistentVolumeClaim:
            claimName: redis-data
```

- When the PVC is applied, minikube's `storage-provisioner` creates the actual disk and the PVC becomes `Bound`. A pod that needs it waits until then.
- The mount uses the same two parts as a ConfigMap: `volumes:` says what, `volumeMounts:` says where.
- `/data` is where the official Redis image saves its files.
- `strategy: Recreate` stops the old Redis pod before starting the new one, so two copies never write to the same disk at once.

**Result:** after deleting the Redis pod, Kubernetes recreated it, the new pod attached the same disk, and the counter carried on.

## Step 4: Settings in a ConfigMap

The web app's settings moved out of the Deployment and into their own object:

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: web-config
data:
  REDIS_HOST: "redis"
  APP_VERSION: "k8s"
```

The Deployment loads every key as an environment variable with `envFrom: configMapRef`.

**Changing a setting:** after changing `APP_VERSION` and applying the ConfigMap, the page didn't change. Environment variables are only read when a pod starts. This is different from a ConfigMap mounted as files, where running pods pick up changes on their own.

```bash
kubectl apply -f k8s/web-config.yaml
kubectl rollout restart deployment/web
```

During the restart, responses alternated between `version: k8s` and `version: configmap`, because old and new pods were both serving behind the Service. Once the rolling update finished, every response showed the new value, with no downtime.

## What I learned

- Kubernetes runs images but never builds them. On minikube they're loaded in with `minikube image load`. In production they come from a registry.
- A Compose service becomes a Deployment plus a Service.
- Several objects can share one YAML file, separated by `---`.
- Readiness probes can be HTTP, TCP or a command. Pick one with no side effects.
- `CrashLoopBackOff` means the app keeps crashing on start. `kubectl logs` (or `--previous`) shows why.
- Kubernetes injects env vars for every Service. `enableServiceLinks: false` turns that off.
- A **PersistentVolumeClaim** keeps data outside the pod, so it survives restarts. A single-disk database should use `strategy: Recreate`.
- A ConfigMap can be mounted as **files** (updated automatically) or loaded as **env vars** (read at startup, so they need `kubectl rollout restart`).