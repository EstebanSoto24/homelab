# Backrest (`backrest`)

Interfaz web y planificador de backups sobre **restic** para el homelab:

- **URL pública:** https://backup.estebansoto.space (Traefik + certificado wildcard `*.estebansoto.space`, DNS CNAME proxied en Cloudflare)
- **Namespace:** `backrest`
- **Imagen:** `ghcr.io/garethgeorge/backrest:v1.15.1` (incluye `restic 0.20.0` en `/bin/restic`)
- **Almacenamiento propio:** dataset ZFS `polonia/backrest-data` (100 GiB) montado en `/data`
  - `/data/config/config.json` → configuración (usuarios, repositorios, planes)
  - `/data/backrest/` → estado interno (`jwt-secret`, `oplog.sqlite`, logs)
  - `/data/cache/` → caché de restic
  - `/data/repos/` → repositorios restic locales (p. ej. `/data/repos/local`)
  - `/data/staging/` → dumps/exportaciones antes de un backup
  - `/data/restore/` → restauraciones manuales
- **Kubernetes:** `ZFSVolume` + `PersistentVolume` + `PersistentVolumeClaim` `backrest-data` (100 GiB, `Retain`, `Prune=false`)
- **Acceso a datos de las apps:** PV/PVC estáticos en el namespace `backrest` que apuntan a los mismos datasets de las apps y se montan en **solo lectura** dentro del contenedor:
  - `/sources/joplin-data` → `polonia/joplin-data`
  - `/sources/n8n-data` → `polonia/n8n`
  - `/sources/photoprism-originals` → `polonia/photoprism-originals`
  - `/sources/photoprism-storage` → `polonia/photoprism-storage`
  - `/sources/vaultwarden-data` → `polonia/vaultwarden-data`
- **Autenticación:** login propio de Backrest (usuario `admin` + contraseña con hash bcrypt). El login se siembra desde el Secret `backrest-bootstrap` solo en el primer arranque; después manda `/data/config/config.json` en el PVC.
- **Credenciales en el servidor:** `/home/ess-debian/.config/homelab/backrest.env` (modo 600, fuera de git)
- **Recursos:** peticiones `50m CPU / 128Mi RAM`, límites `500m CPU / 512Mi RAM`; en reposo consume ~15 MiB.

> **Estado actual:** Backrest está instalado y funcionando, con acceso de lectura a los datasets de las aplicaciones. **No se han creado repositorios ni planes todavía**: la contraseña del repositorio restic es crítica y conviene que la elijas y guardes tú desde la UI. PostgreSQL no está montado en crudo a propósito: debe respaldarse con `pg_dump` (dump lógico), que aún queda como paso pendiente de configurar (hook/sidecar).

## Ficheros

```
apps/backup/backrest/
├── namespace.yaml     # Namespace backrest
├── storage.yaml       # ZFSVolume + PV + PVC propios (polonia/backrest-data, 100 GiB)
├── sources.yaml       # PV + PVC de solo lectura para los datasets de las apps
├── deployment.yaml    # Deployment de Backrest
├── service.yaml       # Service ClusterIP :9898
├── middleware.yaml    # Cabeceras de seguridad de Traefik
├── ingressroute.yaml  # backup.estebansoto.space
├── kustomization.yaml
└── README.md          # Este runbook

clusters/homelab/backrest.yaml   # Application de ArgoCD (sync manual)
```

## 1. Requisitos previos (solo la primera vez)

### Dataset ZFS

Se crea en el host antes de aplicar los manifiestos; el `ZFSVolume` de OpenEBS importa un dataset existente y no lo crea:

```bash
sudo zfs create \
  -o mountpoint=legacy -o quota=100G -o atime=off \
  polonia/backrest-data
zfs list -o name,used,avail,quota,mountpoint,recordsize,atime polonia/backrest-data
```

La cuota de 100 GiB no reserva espacio. Se puede ampliar en caliente:

```bash
sudo zfs set quota=200G polonia/backrest-data
```

El tamaño del PVC/PV es informativo y `openebs-zfs` no soporta expansión online; si quieres reflejarlo en `storage.yaml`, actualiza también la capacidad del `ZFSVolume` en bytes, el PV y el PVC.

### Secret `backrest-bootstrap`

Contiene la configuración inicial (`config.json`) con el usuario `admin` y su hash bcrypt. Solo se copia al PVC si `/data/config/config.json` no existe; en Kubernetes no queda la contraseña en claro.

```bash
# Generar hash bcrypt (pide la contraseña por stdin)
read -rsp "Contraseña de admin para Backrest: " BR_ADMIN_PASS; echo
BCRYPT_HASH="$(printf '%s' "$BR_ADMIN_PASS" | htpasswd -binBC 12 admin | cut -d: -f2)"
CONFIG_JSON="$(python3 -c 'import json,sys; print(json.dumps({"version":7,"modno":0,"instance":"server-debian","auth":{"disabled":False,"users":[{"name":"admin","passwordBcrypt":sys.argv[1]}]}}, separators=(",",":")))' "$BCRYPT_HASH")"

kubectl apply -f apps/backup/backrest/namespace.yaml
kubectl -n backrest create secret generic backrest-bootstrap \
  --from-literal=config.json="$CONFIG_JSON"
```

Guarda la contraseña en tu gestor de contraseñas o en `~/.config/homelab/backrest.env` (modo 600). Si cambias la contraseña desde la UI de Backrest, el cambio se guarda en el PVC y el Secret ya no se usa. Para resetear el acceso habría que borrar `"users"` de `config.json` (o restaurar una copia) y reiniciar.

Los PV/PVC de `sources.yaml` apuntan a los `ZFSVolume` que ya crean las apps (`joplin-data`, `n8n`, `photoprism-originals`, `photoprism-storage`, `vaultwarden-data`); no hay que crear nada más. La StorageClass `openebs-zfs` tiene `shared: "yes"`.

> **Nota sobre los montajes de solo lectura:** en `deployment.yaml` los `volumeMount` de `/sources/*` son `readOnly: true`, pero el volumen CSI/PVC de origen no lleva `readOnly: true`. ZFS no permite un segundo montaje en solo lectura de un dataset ya montado en lectura/escritura; con el montaje CSI en `rw` compartido y el `volumeMount` en solo lectura, Backrest no puede escribir en `/sources` (comprobado: `touch` falla con `Read-only file system`). No añadas `readOnly: true` al volumen CSI o el pod se quedará en `Init`/`ContainerCreating`.

### DNS

El registro `backup.estebansoto.space` debe existir en Cloudflare como CNAME proxied a `estebansoto.space`. Traefik usa el certificado wildcard del entrypoint `websecure`.

## 2. Despliegue

Con ArgoCD (manual, sin auto-sync):

```bash
kubectl apply -f clusters/homelab/backrest.yaml
kubectl -n argocd patch application backrest --type merge -p '{"operation":{"sync":{}}}'
```

Equivalente directo con Kustomize para pruebas:

```bash
kubectl apply -k apps/backup/backrest
```

## 3. Verificación

```bash
kubectl -n argocd get application backrest
kubectl -n backrest get deploy,svc,pod,pvc
kubectl -n backrest get ingressroute,middleware
kubectl -n openebs get zfsvolume backrest-data
kubectl -n backrest logs deploy/backrest -c backrest --tail=100
kubectl -n backrest top pod

curl -fsS https://backup.estebansoto.space/readyz   # {"status":"READY"}
curl -fsS https://backup.estebansoto.space/healthz  # OK

# Datasets visibles en solo lectura dentro del pod
kubectl -n backrest exec deploy/backrest -c backrest -- ls -la /sources
kubectl -n backrest exec deploy/backrest -c backrest -- sh -c 'touch /sources/vaultwarden-data/prueba'  # debe fallar: Read-only file system
```

Credenciales de acceso:

```bash
ssh 192.168.1.220 'grep -E "^BACKREST_(USER|PASSWORD)=" ~/.config/homelab/backrest.env'
```

Entra en https://backup.estebansoto.space con usuario `admin` y esa contraseña.

## 4. Primeros pasos en la UI

1. **Crear repositorio local:** *Add Repo* → nombre `local`, URI `/data/repos/local`, contraseña fuerte. Es la contraseña de cifrado del repositorio restic: si se pierde, los backups no se pueden recuperar. Para copia fuera del servidor, crea otro repositorio (Backblaze B2, S3/R2, SFTP, etc.) y añade sus credenciales en las variables de entorno del repo.
2. **Crear planes:** *Add Plan* → elige repositorio, rutas de `/sources/...`, exclusiones, calendario y retención. Recomendaciones:
   - **Vaultwarden:** `/sources/vaultwarden-data` + dump de la base `vaultwarden` (pendiente de hook).
   - **Joplin:** `/sources/joplin-data` + dump de la base `joplin` (pendiente de hook).
   - **n8n:** `/sources/n8n-data` + copia consistente de `database.sqlite`/export de n8n; contiene ~5 GiB de `binaryData`.
   - **PhotoPrism:** `/sources/photoprism-originals` + `/sources/photoprism-storage`; excluye caché y miniaturas regenerables de `photoprism-storage` para no respaldar basura (p. ej. `cache/**`, `thumbnails/**`; conserva `sidecar/**`, `config/**` y `backup/**` si te interesan). El dump de la base `photoprism` también queda pendiente de hook.
3. **PostgreSQL:** el datadir `polonia/postgres` no se monta. Los backups de las bases deben ser lógicos (`pg_dump -Fc` por base + `pg_dumpall --globals-only` para roles), generados antes del snapshot de restic mediante un hook o sidecar. La imagen de Backrest no trae `pg_dump` ni `kubectl`; queda pendiente decidir e instalar el método (por ejemplo, un sidecar/cliente de PostgreSQL o un CronJob que deje los dumps en `/data/staging`).

## 5. Operación y backups

- **Un solo réplica:** PVC `ReadWriteOnce` y estrategia `Recreate`; Backrest usa SQLite interno (`oplog.sqlite`, `kvdb.sqlite`), nunca escalar a más de 1.
- **Ampliar cuota ZFS:** `sudo zfs set quota=200G polonia/backrest-data`. El volumen CSI no se puede expandir online; el tamaño del PVC es informativo.
- **Backup del propio Backrest:** guarda una copia de `/data/config/config.json` (contiene usuarios y credenciales de repositorios) y de `jwt-secret`; el repositorio restic local vive en `/data/repos/`. No guardes esas copias dentro del mismo dataset.
- **Restaurar:** desde la UI de Backrest puedes explorar snapshots y restaurar a `/data/restore` o a otra ruta; para restaurar sobre un dataset de app, hazlo con la app parada y desde el pod/volumen correspondiente. El repositorio es restic estándar: también puedes usar `restic` a mano con la contraseña del repo.
- **Montajes de origen:** si una app se reinicia, su dataset sigue montado por Backrest (ZFS `shared: "yes"`); no hace falta reiniciar Backrest. Si se añade otro dataset a respaldar, hay que añadir su PV/PVC en `sources.yaml` y su `volumeMount` en `deployment.yaml`.
- **Seguridad del contenedor:** Backrest corre como UID 0 con todas las capabilities menos `DAC_READ_SEARCH`, que necesita para leer datasets de otras apps con permisos `0700` (p. ej. Joplin es `1001:1001`). El sistema de ficheros del contenedor es de solo lectura y los datasets de origen están montados en solo lectura a nivel de contenedor.
- **Secretos:** `backrest-bootstrap` se crea manualmente y no está en git; `config.json` en el PVC puede contener contraseñas de repositorios restic, así que el dataset debe tratarse como sensible.
- **Actualizaciones:** cambia la etiqueta de imagen en `deployment.yaml`, haz copia de seguridad de `/data/config/config.json` y del repositorio, y sincroniza con ArgoCD.
