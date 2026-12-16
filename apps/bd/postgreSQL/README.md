# PostgreSQL central (`postgre-vyr`)

Instancia única de PostgreSQL 17.12 con `pgvector` para el homelab. Sirve tanto
para bases de datos relacionales como vectoriales: todas las bases son
relacionales y las que necesiten vectores activan la extensión `vector` en su
propia base de datos.

- **Namespace:** `postgre-vyr`
- **Release de Helm:** `postgres`
- **Chart:** `charts/mi-postgre` (plantillas genéricas)
- **Configuración del homelab:** `apps/bd/postgreSQL/values.yaml`
- **Imagen:** `pgvector/pgvector:1.0.0-pg17` (PostgreSQL 17.12 + pgvector 1.0.0, UID/GID 999)
- **Service:** `postgres.postgre-vyr.svc.cluster.local:5432` (ClusterIP, sin exposición externa)
- **Almacenamiento:** dataset ZFS `polonia/postgres` (30 GiB, `recordsize=16K`, `atime=off`, `mountpoint=legacy`)
  importado como `ZFSVolume` + `PersistentVolume` (`Retain`) + `PersistentVolumeClaim`

## Ficheros

```
apps/bd/postgreSQL/
├── namespace.yaml   # Namespace postgre-vyr
├── values.yaml      # Configuración del release (imagen, ZFS, recursos, parámetros)
└── README.md        # Este runbook

charts/mi-postgre/
├── Chart.yaml
├── values.yaml      # Defaults genéricos del chart
└── templates/
    ├── _helpers.tpl
    ├── deployment.yaml
    ├── service.yaml
    ├── zfs-storage.yaml
    ├── configmap-initdb.yaml
    ├── NOTES.txt
    └── tests/test-connection.yaml
```

## 1. Requisitos previos (solo la primera vez)

### Dataset ZFS

El dataset se crea en el host antes de instalar el chart (el chart no crea
datasets en ZFS, solo importa uno existente):

```bash
sudo zfs create -o mountpoint=legacy -o quota=30G -o recordsize=16K -o atime=off polonia/postgres
zfs list -o name,used,avail,quota,mountpoint,recordsize polonia/postgres
```

### Namespace

```bash
kubectl apply -f apps/bd/postgreSQL/namespace.yaml
```

### Secret del superusuario

El chart espera un Secret `postgres-auth` en el namespace `postgre-vyr` con la
clave `postgres-password`. Se crea a mano (nunca se versiona en git):

```bash
PG_PASS="$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)"
printf 'postgres (superusuario) -> %s\n' "$PG_PASS"   # guárdala en tu gestor de contraseñas
kubectl -n postgre-vyr create secret generic postgres-auth \
  --from-literal=postgres-password="$PG_PASS"
unset PG_PASS
```

`POSTGRES_PASSWORD` solo se aplica al inicializar el clúster (PGDATA vacío).
Cambiar el Secret después no cambia la contraseña real del superusuario.

## 2. Instalar o actualizar el release

```bash
helm lint charts/mi-postgre -f apps/bd/postgreSQL/values.yaml
helm template postgres charts/mi-postgre -n postgre-vyr -f apps/bd/postgreSQL/values.yaml

helm upgrade --install postgres charts/mi-postgre \
  -n postgre-vyr -f apps/bd/postgreSQL/values.yaml --wait --timeout 5m

helm test postgres -n postgre-vyr --logs
kubectl -n postgre-vyr delete pod postgres-test-connection --ignore-not-found
```

Verificación:

```bash
kubectl -n postgre-vyr get deploy,po,pvc,svc
kubectl -n openebs get zfsvolume postgres
kubectl -n postgre-vyr logs deploy/postgres --tail=40
kubectl -n postgre-vyr exec deploy/postgres -- psql -U postgres -c 'SELECT version();'
kubectl -n postgre-vyr exec deploy/postgres -- \
  psql -U postgres -c "SELECT name, default_version FROM pg_available_extensions WHERE name = 'vector';"
```

Los PVC, PV y `ZFSVolume` llevan la anotación `helm.sh/resource-policy: keep`:
un `helm uninstall` no borra el almacenamiento. El dataset ZFS tampoco se
destruye al borrar el `ZFSVolume` (no tiene finalizer).

## 3. Conexión

Dentro del clúster, las aplicaciones se conectan a:

```
Host: postgres.postgre-vyr.svc.cluster.local
Puerto: 5432
```

Entrar con `psql` desde el propio pod (conexión local, sin contraseña):

```bash
kubectl -n postgre-vyr exec -it deploy/postgres -- psql -U postgres
```

Para una herramienta de administración desde tu máquina, abre un túnel temporal:

```bash
kubectl -n postgre-vyr port-forward svc/postgres 15432:5432
# y conecta a localhost:15432 con el usuario postgres y la contraseña del Secret
```

## 4. Crear una base de datos y un rol para una aplicación

Una base de datos y un rol por aplicación. Nunca uses el superusuario
`postgres` en una aplicación.

### Base de datos relacional

```bash
APP_DB_PASS="$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)"
printf 'rol de la app -> %s\n' "$APP_DB_PASS"   # guárdala también en el Secret de la app

kubectl -n postgre-vyr exec -i deploy/postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE mi_app LOGIN PASSWORD :'pw';
CREATE DATABASE mi_app OWNER mi_app;
REVOKE ALL ON DATABASE mi_app FROM PUBLIC;
SQL
```

Sustituye `mi_app` por el nombre de la aplicación (por ejemplo `joplin`).

### Base de datos con vectores (`pgvector`)

La extensión `vector` se activa por base de datos. Se crea como superusuario:

```bash
kubectl -n postgre-vyr exec -i deploy/postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE rag LOGIN PASSWORD :'pw';
CREATE DATABASE rag OWNER rag;
REVOKE ALL ON DATABASE rag FROM PUBLIC;
\connect rag
CREATE EXTENSION IF NOT EXISTS vector;
SQL
```

Comprobación:

```sql
\c rag
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
```

## 5. Backups y restauración

```bash
# Snapshot ZFS (rápido, a nivel de bloque; no sustituye a un dump lógico)
sudo zfs snapshot polonia/postgres@$(date +%F)

# Dump lógico de todo el clúster (roles + todas las bases)
kubectl -n postgre-vyr exec deploy/postgres -- \
  pg_dumpall -U postgres --clean --if-exists > postgres-all-$(date +%F).sql

# Dump lógico de una base concreta en formato custom
kubectl -n postgre-vyr exec deploy/postgres -- \
  pg_dump -U postgres -Fc -d mi_app > mi_app-$(date +%F).dump
```

Restauración de una base concreta:

```bash
kubectl -n postgre-vyr exec -i deploy/postgres -- \
  pg_restore -U postgres -d mi_app --clean --if-exists < mi_app-2026-01-01.dump
```

Para actualizaciones de imagen (cambiar `image.tag` en `values.yaml` y
`helm upgrade`), haz siempre un dump lógico antes. No se debe saltar de versión
mayor de PostgreSQL cambiando solo la etiqueta de imagen.

## 6. Operación

- **Ampliar espacio:** `sudo zfs set quota=50G polonia/postgres`. La cuota real
  la marca el dataset ZFS (el pod ve el nuevo espacio disponible). El tamaño del
  PVC/PV es informativo y esta StorageClass no soporta expansión online; si
  quieres reflejarlo también en Kubernetes, actualiza `ZFSVolume`/PV/PVC o
  recrea los objetos de almacenamiento sin borrar el dataset.
- **Añadir extensiones o scripts de inicialización:** `initdb.scripts` en
  `values.yaml` solo se ejecuta al crear un PGDATA vacío. Para bases ya
  existentes, ejecuta SQL como superusuario con `psql`.
- **Seguridad:** Postgres solo tiene un Service `ClusterIP`; no hay Ingress ni
  puerto expuesto a internet. Cada app usa su propio rol y base de datos.
- **Chart:** `charts/mi-postgre` es genérico; no contiene secretos ni valores
  del homelab.
