# Vaultwarden (`vaultwarden`)

Servidor compatible con Bitwarden self-hosted sobre k3s:

- **URL pública:** https://vaultwarden.estebansoto.space (Traefik + certificado wildcard `*.estebansoto.space`)
- **Namespace:** `vaultwarden`
- **Imagen:** `docker.io/vaultwarden/server:1.38.0`, ejecutada como UID/GID `1000:1000` en el puerto interno `8080`
- **Base de datos:** PostgreSQL central `postgres.postgre-vyr.svc.cluster.local:5432`, base y rol `vaultwarden`
- **Datos persistentes:** dataset ZFS `polonia/vaultwarden-data` (10 GiB) montado en `/data` (claves RSA, adjuntos, Sends, caché de iconos, `config.json` y temporales)
- **Kubernetes:** `ZFSVolume` + `PersistentVolume` + `PersistentVolumeClaim` `vaultwarden-data` (`Retain`, `Prune=false`)
- **Ingress:** `IngressRoute` `vaultwarden` con `Host(\`vaultwarden.estebansoto.space\`)` y cabeceras de seguridad; sin BasicAuth
- **Secret `vaultwarden-secrets`:**
  - `database-url` → URL completa de conexión a PostgreSQL con la contraseña del rol `vaultwarden`
  - `admin-token` → hash Argon2id (PHC) del token del panel `/admin`
- **Credenciales del servidor:** `/home/ess-debian/.config/homelab/vaultwarden.env` (modo 600, fuera de git), con la contraseña de la BD y el `ADMIN_TOKEN` en claro para entrar en `/admin`
- **Registro de nuevos usuarios:** desactivado (`SIGNUPS_ALLOWED=false`)

## Panel de administración y primera cuenta

El panel de administración está en https://vaultwarden.estebansoto.space/admin.
La contraseña del panel es el valor `ADMIN_TOKEN` del fichero
`~/.config/homelab/vaultwarden.env` (en Kubernetes solo se guarda su hash
Argon2id). El panel permite invitar usuarios aunque el registro esté cerrado.

Para crear tu primera cuenta de usuario:

1. Entra en `/admin` con el `ADMIN_TOKEN`.
2. En **Settings**, activa temporalmente **Allow new signups** y guarda.
3. Regístrate en https://vaultwarden.estebansoto.space con tu email y contraseña maestra.
4. Vuelve a `/admin` y desactiva **Allow new signups**.

> Si guardas ajustes desde el panel se crea `/data/config.json`, que a partir de
> ese momento tiene prioridad sobre las variables de entorno para esas claves.
> Por eso el registro se controla desde el panel una vez creado el primer usuario.
> No hay SMTP configurado: no se envían emails de verificación, invitación,
> recuperación ni códigos 2FA por correo. Para 2FA usa TOTP (app autenticadora)
> o llaves de seguridad.

## Ficheros

```
apps/security/vaultwarden/
├── namespace.yaml     # Namespace vaultwarden
├── storage.yaml       # ZFSVolume + PV + PVC (polonia/vaultwarden-data, 10 GiB)
├── deployment.yaml    # Deployment de Vaultwarden
├── service.yaml       # Service ClusterIP :8080
├── middleware.yaml    # Cabeceras de seguridad de Traefik
├── ingressroute.yaml  # vaultwarden.estebansoto.space
├── kustomization.yaml
└── README.md          # Este runbook

clusters/homelab/vaultwarden.yaml   # Application de ArgoCD (sync manual)
```

## 1. Requisitos previos (solo la primera vez)

### Dataset ZFS

```bash
sudo zfs create -o mountpoint=legacy -o quota=10G -o atime=off polonia/vaultwarden-data
zfs list -o name,used,avail,quota,mountpoint,recordsize,atime polonia/vaultwarden-data
```

10 GiB es de sobra para uso personal: la base de datos (elementos cifrados) está
en PostgreSQL y en `/data` solo van claves RSA, adjuntos, Sends, caché de iconos
y configuración. Se puede ampliar en caliente si algún día hace falta:

```bash
sudo zfs set quota=20G polonia/vaultwarden-data
```

La cuota ZFS manda; el tamaño del PVC/PV es informativo y `openebs-zfs` no
soporta expansión online del PVC. Si quieres reflejarlo en `storage.yaml`,
actualiza también la capacidad del `ZFSVolume` en bytes, el PV y el PVC.

### Base de datos y rol en PostgreSQL

```bash
APP_DB_PASS="$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)"

kubectl -n postgre-vyr exec -i deploy/postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE vaultwarden LOGIN PASSWORD :'pw';
CREATE DATABASE vaultwarden OWNER vaultwarden ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE vaultwarden FROM PUBLIC;
SQL
```

### Secret de Kubernetes

```bash
ADMIN_TOKEN="$(openssl rand -base64 48 | tr -d '/+=' | cut -c1-48)"
ADMIN_TOKEN_HASH="$(printf '%s' "$ADMIN_TOKEN" | \
  argon2 "$(openssl rand -base64 32)" -e -id -k 65540 -t 3 -p 4)"
DATABASE_URL="postgresql://vaultwarden:${APP_DB_PASS}@postgres.postgre-vyr.svc.cluster.local:5432/vaultwarden"

kubectl apply -f apps/security/vaultwarden/namespace.yaml
kubectl -n vaultwarden create secret generic vaultwarden-secrets \
  --from-literal=database-url="$DATABASE_URL" \
  --from-literal=admin-token="$ADMIN_TOKEN_HASH"
```

Guarda `ADMIN_TOKEN` en tu gestor de contraseñas: es la contraseña del panel
`/admin`. En Kubernetes solo queda el hash Argon2id.

### DNS

El registro DNS `vaultwarden.estebansoto.space` debe existir en Cloudflare
(proxy activado, CNAME a `estebansoto.space`, igual que `joplin`/`n8n`/`photoprism`).
Traefik usa el certificado wildcard del entrypoint `websecure`.

## 2. Despliegue

Con ArgoCD (manual, sin auto-sync):

```bash
kubectl apply -f clusters/homelab/vaultwarden.yaml
kubectl -n argocd patch application vaultwarden --type merge -p '{"operation":{"sync":{}}}'
```

Equivalente directo con Kustomize para pruebas:

```bash
kubectl apply -k apps/security/vaultwarden
```

## 3. Verificación

```bash
kubectl -n argocd get application vaultwarden
kubectl -n vaultwarden get deploy,svc,pod,pvc
kubectl -n vaultwarden get ingressroute,middleware
kubectl -n openebs get zfsvolume vaultwarden-data
kubectl -n vaultwarden logs deploy/vaultwarden --tail=100

curl -fsS https://vaultwarden.estebansoto.space/alive
curl -fsS https://vaultwarden.estebansoto.space/api/config | head -c 300; echo

# Tablas creadas por las migraciones de Vaultwarden en PostgreSQL
kubectl -n postgre-vyr exec deploy/postgres -- \
  psql -U postgres -d vaultwarden -c '\dt'
```

## 4. Backups

Hay que proteger dos cosas: la base de datos PostgreSQL y el dataset `/data`
(especialmente `rsa_key.pem`, `rsa_key.pub.pem`, adjuntos y sidecars/config).

```bash
# Snapshot del volumen de datos (claves RSA, adjuntos, Sends, configuración)
sudo zfs snapshot polonia/vaultwarden-data@$(date +%F)

# Dump lógico de la base de datos
kubectl -n postgre-vyr exec deploy/postgres -- \
  pg_dump -U postgres -Fc -d vaultwarden > vaultwarden-$(date +%F).dump
```

Restauración de la base:

```bash
kubectl -n postgre-vyr exec -i deploy/postgres -- \
  pg_restore -U postgres -d vaultwarden --clean --if-exists < vaultwarden-2026-01-01.dump
```

Guarda los backups fuera del pool ZFS y nunca pierdas `rsa_key.pem` junto con la
base de datos: forma parte de la identidad del servidor.

## 5. Operación y seguridad

- **Un solo réplica:** PVC `ReadWriteOnce` y estrategia `Recreate`.
- **HTTPS obligatorio:** el tráfico público entra por Cloudflare y Traefik con
  certificado wildcard; `DOMAIN` apunta a la URL HTTPS.
- **Registro cerrado:** `SIGNUPS_ALLOWED=false`; gestiona altas desde `/admin`.
- **Sin SMTP:** no hay recuperación por email ni 2FA por correo. Activa TOTP o
  llaves de seguridad en tu cuenta tras crearla.
- **Token admin:** en Kubernetes solo se guarda el hash Argon2id; si cambias el
  `ADMIN_TOKEN` en claro, vuelve a generar el hash con `vaultwarden hash` o
  `argon2` y actualiza el Secret `vaultwarden-secrets`.
- **Puerto interno:** Vaultwarden escucha en `8080` (no en 80) para poder correr
  como usuario no root; el Service y el IngressRoute usan `8080`/`http`.
- **Secretos:** `vaultwarden-secrets` se crea manualmente y no está en git.
- **Actualizaciones:** cambia la etiqueta de imagen en `deployment.yaml` y
  sincroniza con ArgoCD; haz backup de la base y de `/data` antes de actualizar.
