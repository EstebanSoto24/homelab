# Joplin Server (`joplin`)

Servidor de sincronización Joplin self-hosted sobre k3s:

- **URL pública:** https://joplin.estebansoto.space (Traefik + certificado wildcard `*.estebansoto.space`)
- **Namespace:** `joplin`
- **Imagen:** `docker.io/joplin/server:3.7.6` (ejecuta como UID/GID `1001:1001`)
- **Base de datos:** PostgreSQL central `postgres.postgre-vyr.svc.cluster.local:5432`, base y rol `joplin`
- **Contenido (adjuntos, notas, revisiones):** dataset ZFS `polonia/joplin-data` (20 GiB) montado en `/data` con `STORAGE_DRIVER=Type=Filesystem; Path=/data`
- **Almacenamiento Kubernetes:** `ZFSVolume` + `PersistentVolume` + `PersistentVolumeClaim` llamados `joplin-data` (20 GiB, `Retain`)
- **Ingress:** `IngressRoute` `joplin` con cabeceras de seguridad (`Middleware` `joplin-security-headers`); sin BasicAuth porque rompería los clientes de sincronización
- **Cuenta admin inicial:** `admin@localhost`; contraseña inicial generada y guardada como `DEFAULT_ADMIN_PASSWORD` en el Secret `joplin-secrets` (clave `admin-password`)
- **Registro de nuevos usuarios:** desactivado (`SIGNUP_ENABLED=false`)

> **Nota (COOKIES_SECURE):** el Deployment usa `COOKIES_SECURE=false` por un bug
> de Joplin Server 3.7.6: Koa no confía en `X-Forwarded-Proto` detrás de un proxy
> TLS y, con `COOKIES_SECURE=true`, el login web falla con
> `Cannot send secure cookie over unencrypted connection`
> (https://github.com/laurent22/joplin/issues/12284). El acceso público sigue
> siendo HTTPS obligatorio vía Cloudflare/Traefik; volver a `true` cuando
> Joplin permita configurar que confíe en el proxy inverso.

La base de datos guarda metadatos, usuarios, índices y estado de sincronización; el
contenido de los ítems se guarda en el sistema de ficheros del PVC. El
almacenamiento de Joplin está separado del dataset `polonia/postgres` (30 GiB).

## Ficheros

```
apps/media/joplin/
├── namespace.yaml     # Namespace joplin
├── storage.yaml       # ZFSVolume + PV + PVC (polonia/joplin-data, 20 GiB)
├── deployment.yaml    # Deployment de Joplin Server
├── service.yaml       # Service ClusterIP :22300
├── middleware.yaml    # Cabeceras de seguridad de Traefik
├── ingressroute.yaml  # joplin.estebansoto.space
├── kustomization.yaml
└── README.md          # Este runbook

clusters/homelab/joplin.yaml   # Application de ArgoCD (sync manual)
```

## 1. Requisitos previos (solo la primera vez)

### Dataset ZFS

Se crea en el host antes de aplicar los manifiestos; el `ZFSVolume` de OpenEBS
importa un dataset existente y no lo crea:

```bash
sudo zfs create \
  -o mountpoint=legacy -o quota=20G -o atime=off \
  polonia/joplin-data
zfs list -o name,used,avail,quota,mountpoint,recordsize,atime polonia/joplin-data
```

### Base de datos y rol en PostgreSQL

Se crea un rol y una base dedicados (nunca usar el superusuario `postgres`):

```bash
APP_DB_PASS="$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)"
printf 'joplin db -> %s\n' "$APP_DB_PASS"

kubectl -n postgre-vyr exec -i deploy/postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE joplin LOGIN PASSWORD :'pw';
CREATE DATABASE joplin OWNER joplin ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE joplin FROM PUBLIC;
SQL
```

Las credenciales reales del homelab están en el servidor en
`~/.config/homelab/joplin.env` (modo 600, nunca en git) y en el Secret
`joplin-secrets` del namespace `joplin`.

### Secret de Kubernetes

El Secret se crea a mano y no se versiona:

```bash
kubectl apply -f apps/media/joplin/namespace.yaml

kubectl -n joplin create secret generic joplin-secrets \
  --from-literal=db-password="$APP_DB_PASS" \
  --from-literal=admin-password="$ADMIN_PASS"
```

Claves:

- `db-password` → contraseña del rol `joplin` en PostgreSQL.
- `admin-password` → contraseña inicial de `admin@localhost` (`DEFAULT_ADMIN_PASSWORD`).

> `DEFAULT_ADMIN_PASSWORD` solo se usa al inicializar la base de datos. Cambiar el
> Secret después no cambia la contraseña real; cámbiala desde la UI de Joplin.

## 2. Despliegue

Con ArgoCD (manual, sin auto-sync):

```bash
kubectl apply -f clusters/homelab/joplin.yaml
kubectl -n argocd patch application joplin --type merge -p '{"operation":{"sync":{}}}'
```

Equivalente directo con Kustomize para pruebas:

```bash
kubectl apply -k apps/media/joplin
```

El DNS `joplin.estebansoto.space` apunta a Cloudflare y Traefik usa el
certificado wildcard del entrypoint `websecure`; no hay que crear certificado ni
Ingress adicional.

## 3. Verificación

```bash
kubectl -n argocd get application joplin
kubectl -n joplin get deploy,svc,pod,pvc
kubectl -n joplin get ingressroute,middleware
kubectl -n openebs get zfsvolume joplin-data
kubectl -n joplin logs deploy/joplin --tail=80

# Salud pública (los probes internos envían Host: joplin.estebansoto.space)
curl -fsS https://joplin.estebansoto.space/api/ping
kubectl -n joplin get pod -l app.kubernetes.io/name=joplin

# Nota: Joplin valida que el Host coincida con APP_BASE_URL. Una petición
# directa a la IP del pod sin esa cabecera devuelve 404 "Invalid origin".

# Tablas creadas por las migraciones de Joplin
kubectl -n postgre-vyr exec deploy/postgres -- \
  psql -U postgres -d joplin -c '\dt'
kubectl -n postgre-vyr exec deploy/postgres -- \
  psql -U postgres -d joplin -c 'SELECT email, is_admin FROM users;'
```

## 4. Primer acceso

1. Abre https://joplin.estebansoto.space y entra con `admin@localhost` y la
   contraseña inicial de `joplin-secrets` (`admin-password`), o consulta
   `~/.config/homelab/joplin.env` en el servidor.
2. Cambia la contraseña del admin en **Profile**.
3. En **Users**, crea un usuario no administrador para sincronizar tus clientes
   Joplin y configura el cliente con:
   - URL de sincronización: `https://joplin.estebansoto.space`
   - Email y contraseña de ese usuario.

## 5. Operación y backups

- **Un solo réplica:** el PVC es `ReadWriteOnce` y la estrategia es `Recreate`.
- **Ampliar cuota ZFS:** `sudo zfs set quota=30G polonia/joplin-data`. El tamaño
  del PVC/PV es informativo y `openebs-zfs` no soporta expansión online; si se
  quiere reflejar en Kubernetes, actualizar `storage.yaml` (ZFSVolume capacity,
  PV y PVC) y los objetos de almacenamiento sin borrar el dataset.
- **Backup del contenido:**
  ```bash
  sudo zfs snapshot polonia/joplin-data@$(date +%F)
  ```
- **Backup lógico de la base:**
  ```bash
  kubectl -n postgre-vyr exec deploy/postgres -- \
    pg_dump -U postgres -Fc -d joplin > joplin-$(date +%F).dump
  ```
- **Restaurar base:**
  ```bash
  kubectl -n postgre-vyr exec -i deploy/postgres -- \
    pg_restore -U postgres -d joplin --clean --if-exists < joplin-2026-01-01.dump
  ```
- **Secretos:** `joplin-secrets` se crea manualmente; no está en git. Si se
  recrea el namespace o el clúster, hay que volver a crearlo antes de levantar
  el Deployment.
- **NTP:** Joplin comprueba la deriva del reloj del servidor (2 s por defecto).
  Si el host no puede consultar NTP y aparecen avisos, añadir
  `MAX_TIME_DRIFT: "0"` al Deployment.
