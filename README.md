# homelab
Clúster single/multi-nodo K3s en fase de consolidación sobre Debian, orientado a reproducibilidad y control de estado. El tráfico externo se resuelve mediante Cloudflare y Traefik; el almacenamiento se provisiona dinámicamente sobre un pool ZFS mediante OpenEBS; y la capa de datos unifica PostgreSQL 17 y pgvector. Los manifiestos se estructuran con Helm y Kustomize, con procedimientos documentados de provisioning, backup/restore y respuesta a incidencias.

## Repository layout

```
clusters/homelab/   # GitOps entry point for the cluster
infrastructure/     # cluster-wide components applied before apps
  storage/          # OpenEBS ZFS LocalPV and StorageClasses
  ingress/          # Traefik config and certificates
apps/               # self-hosted services, grouped by area
  automation/       # n8n and other workflow tools
  bd/               # databases
  presupuestos/     # stt-api (audio->texto con hablantes) y presupuesto-api (catalogo + Excel)
  media/            # media services
  monitoring/       # metrics, logs and alerting
charts/             # Helm charts maintained in this repo
```
