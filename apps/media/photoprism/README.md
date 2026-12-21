# PhotoPrism (`photoprism`)

Galería de fotos self-hosted sobre k3s:

- **URL pública:** https://photoprism.estebansoto.space (Traefik + certificado wildcard `*.estebansoto.space`)
- **Namespace:** `photoprism`
- **Imagen:** `docker.io/photoprism/photoprism:261029`, ejecutada como UID/GID `1000:1000`
- **Base de datos:** PostgreSQL central `postgres.postgre-vyr.svc.cluster.local:5432`, base y rol `photoprism`
- **Originales:** dataset ZFS `polonia/photoprism-originals` (200 GiB) montado en `/photoprism/originals`
- **Storage:** dataset ZFS `polonia/photoprism-storage` (100 GiB) montado en `/photoprism/storage` (miniaturas, caché, sidecars, logs y backups en `/photoprism/storage/backup`)
- **Kubernetes:** `ZFSVolume` + `PersistentVolume` + `PersistentVolumeClaim` para `photoprism-originals` y `photoprism-storage` (`Retain`, `Prune=false`)
- **Ingress:** `IngressRoute` `photoprism` con `Host(\`photoprism.estebansoto.space\`)` y cabeceras de seguridad; sin BasicAuth
- **Cuenta admin inicial:** `admin`; contraseña generada en el Secret `photoprism-secrets` (clave `admin-password`) y en `~/.config/homelab/photoprism.env` del servidor
- **Workers de indexado:** `PHOTOPRISM_WORKERS=2` para limitar el pico de CPU/RAM en el host compartido

> **PostgreSQL es experimental en PhotoPrism.** La versión `261029` es la primera
> estable que incluye el driver `postgres` (PostgreSQL 16+, probado con 18). La
> documentación oficial advierte de que el esquema aún puede cambiar sin
> migraciones. Mantén backups de originales, storage (sidecars) y de la base antes
> de actualizar la imagen. SQLite y MariaDB siguen siendo los motores con soporte
> estable; `photoprism database transfer` permite migrar el índice más adelante.

## Dimensionado y ampliación

- **200 GiB para originales** es un tamaño razonable para una biblioteca personal
  (decenas de miles de fotos JPEG; menos si son RAW/vídeo de gran tamaño).
- **100 GiB de cuota para storage**: la recomendación oficial es reservar ~50 %
  del tamaño de originals para miniaturas/caché/sidecars, aunque el uso real
  suele ser ~25 % o menos. La cuota ZFS no reserva espacio físico: solo limita
  cuánto puede crecer.
- Ambas cuotas se pueden **ampliar en caliente sin perder datos**:

  ```bash
  # En el host (o vía el pod privilegiado de OpenEBS si no usas sudo)
  sudo zfs set quota=300G polonia/photoprism-originals
  sudo zfs set quota=150G polonia/photoprism-storage
  ```

  El pod verá el nuevo espacio disponible inmediatamente (`df -h` dentro del
  contenedor). El tamaño de PVC/PV es informativo y `openebs-zfs` no permite
  expansión online del PVC (`allowVolumeExpansion: false`): para reflejarlo en
  Kubernetes hay que actualizar `storage.yaml` (capacidad del `ZFSVolume` en
  bytes, PV y PVC); si el PVC no admite cambio de tamaño in-place, se pueden
  recrear los objetos de almacenamiento sin borrar el dataset. La cuota ZFS es
  la que manda.

## Ficheros

```
apps/media/photoprism/
├── namespace.yaml     # Namespace photoprism
├── storage.yaml       # ZFSVolume + PV + PVC de originals y storage
├── deployment.yaml    # Deployment de PhotoPrism
├── service.yaml       # Service ClusterIP :2342
├── middleware.yaml    # Cabeceras de seguridad de Traefik
├── ingressroute.yaml  # photoprism.estebansoto.space
├── kustomization.yaml
└── README.md          # Este runbook

clusters/homelab/photoprism.yaml   # Application de ArgoCD (sync manual)
```

## 1. Requisitos previos (solo la primera vez)

### Datasets ZFS

Se crean en el host antes de aplicar los manifiestos (el `ZFSVolume` de OpenEBS
importa datasets existentes):

```bash
sudo zfs create -o mountpoint=legacy -o quota=200G -o atime=off polonia/photoprism-originals
sudo zfs create -o mountpoint=legacy -o quota=100G -o atime=off polonia/photoprism-storage
zfs list -o name,used,avail,quota,mountpoint,recordsize,atime polonia/photoprism-originals polonia/photoprism-storage
```

### Base de datos y rol en PostgreSQL

```bash
APP_DB_PASS="$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)"
printf 'photoprism db -> %s\n' "$APP_DB_PASS"

kubectl -n postgre-vyr exec -i deploy/postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE photoprism LOGIN PASSWORD :'pw';
CREATE DATABASE photoprism
  OWNER photoprism
  ENCODING 'UTF8'
  LOCALE_PROVIDER icu
  ICU_LOCALE 'und'
  TEMPLATE template0;
REVOKE ALL ON DATABASE photoprism FROM PUBLIC;
SQL
```

`ICU_LOCALE 'und'` es la recomendación de PhotoPrism para que el orden de
búsqueda sea coherente; en el homelab la base se creó con locale ICU `und`.

### Secret de Kubernetes

```bash
kubectl apply -f apps/media/photoprism/namespace.yaml

kubectl -n photoprism create secret generic photoprism-secrets \
  --from-literal=db-password="$APP_DB_PASS" \
  --from-literal=admin-password="$ADMIN_PASS"
```

Claves:

- `db-password` → contraseña del rol `photoprism` en PostgreSQL.
- `admin-password` → contraseña inicial del usuario `admin` (`PHOTOPRISM_ADMIN_PASSWORD`).

> `PHOTOPRISM_ADMIN_PASSWORD` solo se aplica al crear la cuenta admin la primera
> vez. Para cambiarla después: `kubectl -n photoprism exec deploy/photoprism -- photoprism passwd admin`.

### DNS

El registro DNS `photoprism.estebansoto.space` debe existir en Cloudflare
(proxy activado, igual que `joplin`/`n8n`). Traefik usa el certificado wildcard
del entrypoint `websecure`; no hace falta crear certificado ni Ingress adicional.

## 2. Despliegue

Con ArgoCD (manual, sin auto-sync):

```bash
kubectl apply -f clusters/homelab/photoprism.yaml
kubectl -n argocd patch application photoprism --type merge -p '{"operation":{"sync":{}}}'
```

Equivalente directo con Kustomize para pruebas:

```bash
kubectl apply -k apps/media/photoprism
```

## 3. Verificación

```bash
kubectl -n argocd get application photoprism
kubectl -n photoprism get deploy,svc,pod,pvc
kubectl -n photoprism get ingressroute,middleware
kubectl -n openebs get zfsvolume photoprism-originals photoprism-storage
kubectl -n photoprism logs deploy/photoprism --tail=100

curl -fsS https://photoprism.estebansoto.space/api/v1/status

# Comprobar que PhotoPrism usa PostgreSQL y los paths persistentes
kubectl -n photoprism exec deploy/photoprism -- \
  photoprism show config | grep -Ei 'database|originals|storage|workers'

# Tablas creadas por PhotoPrism en PostgreSQL
kubectl -n postgre-vyr exec deploy/postgres -- \
  psql -U postgres -d photoprism -c '\dt'
```

## 4. Uso

1. Entra en https://photoprism.estebansoto.space con `admin` y la contraseña
   inicial (`~/.config/homelab/photoprism.env` o Secret `photoprism-secrets`).
2. Cambia la contraseña del admin.
3. Sube fotos por la interfaz web/WebDAV o cópialas a `/photoprism/originals`:

   ```bash
   POD=$(kubectl -n photoprism get pod -l app.kubernetes.io/name=photoprism \
     -o jsonpath='{.items[0].metadata.name}')
   kubectl -n photoprism cp ./fotos/. "$POD:/photoprism/originals/"
   ```
4. Lanza la indexación desde **Library → Index** o con
   `kubectl -n photoprism exec deploy/photoprism -- photoprism index`.
5. Ajusta `PHOTOPRISM_WORKERS` en `deployment.yaml` si quieres acelerar el
   indexado (más CPU/RAM) o reducirlo si el host va justo. El límite de memoria
   de 6Gi sigue el chart oficial; si PhotoPrism se queda sin memoria indexando
   RAW/panorámicas grandes, súbelo o retíralo (la documentación oficial
   desaconseja un límite duro demasiado bajo).

## 5. Backups

PhotoPrism guarda copias diarias del índice en `/photoprism/storage/backup/postgres`
(3 retenidas por defecto). Además, para un backup completo:

```bash
# Originales y storage (ZFS)
sudo zfs snapshot polonia/photoprism-originals@$(date +%F)
sudo zfs snapshot polonia/photoprism-storage@$(date +%F)

# Dump lógico de la base de datos (PostgreSQL central)
kubectl -n postgre-vyr exec deploy/postgres -- \
  pg_dump -U postgres -Fc -d photoprism > photoprism-$(date +%F).dump

# O usando el comando propio de PhotoPrism
kubectl -n photoprism exec deploy/photoprism -- \
  photoprism backup -i - > photoprism-index-$(date +%F).sql
```

Restauración de la base:

```bash
kubectl -n postgre-vyr exec -i deploy/postgres -- \
  pg_restore -U postgres -d photoprism --clean --if-exists < photoprism-2026-01-01.dump
```

Los originales son los datos irremplazables: mantén al menos una copia fuera
del pool ZFS. Las miniaturas se pueden regenerar borrando `/photoprism/storage/cache/thumbnails`.

## 6. Operación

- **Un solo réplica:** PVCs `ReadWriteOnce` y estrategia `Recreate`.
- **Secretos:** `photoprism-secrets` se crea manualmente y no está en git.
- **NTP/reloj:** PhotoPrism usa la hora del host para fechas y tareas; el host
  está sincronizado por NTP.
- **Actualizaciones:** cambia `image` en `deployment.yaml` y sincroniza con
  ArgoCD. Antes de actualizar, haz backup de la base y de `originals`/`storage`;
  el soporte PostgreSQL es experimental y las migraciones pueden requerir
  tiempo o espacio extra.
