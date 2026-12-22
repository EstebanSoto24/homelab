# presupuesto-api — Catálogo de precios, cálculo y Excel de presupuestos

Microservicio FastAPI **ligero y determinista** (sin modelos de IA) que convierte el JSON extraído por DeepSeek de la conversación en un **borrador de presupuesto en Excel**:

1. Recibe el JSON validado de la extracción (cliente, estancias, partidas, medidas, calidades, dudas, avisos).
2. Empareja cada partida con el **catálogo histórico de precios** de la empresa (PostgreSQL, base `presupuestos`).
3. Calcula en código (Decimal): `cantidad × precio unitario`, capítulos, gastos generales, beneficio, IVA y total. **La IA nunca calcula precios**. Solo en modo completar se acepta un `precio_unitario` si el usuario lo dicta explícitamente en el audio; se marca como precio manual provisional y requiere revisión.
4. Lo que no tiene precio en catálogo, cantidad o unidad compatible queda **pendiente de revisar** y fuera del total.
5. Genera el `.xlsx` con `openpyxl` (fórmulas incluidas) y lo guarda para que n8n lo descargue y lo envíe por Telegram.
6. Registra el presupuesto, su coste de IA y el feedback (`aprobado` / `editado` / `rechazado`).
7. **Completar presupuesto existente**: un audio nuevo respondiendo al mensaje del presupuesto actualiza las partidas de ese mismo ID (revisión +1), recalcula con el catálogo actual y regenera el Excel sin crear otro presupuesto.

```
apps/presupuestos/presupuesto-api/
├── Dockerfile
├── requirements.txt
├── app/
│   ├── main.py             # FastAPI (endpoints abajo)
│   ├── config.py           # variables de entorno
│   ├── schemas.py          # contrato Pydantic del JSON de la IA
│   ├── normalize.py        # texto, unidades y números en formato español
│   ├── catalog.py          # parser heurístico de Excel históricos
│   ├── matching.py         # emparejamiento difuso partida <-> catálogo
│   ├── calc.py             # cálculo determinista y estados
│   ├── excel_builder.py    # libro .xlsx (3 hojas, estilos y fórmulas)
│   └── db.py               # PostgreSQL (catálogo, importaciones, presupuestos)
├── ejemplos/
│   ├── payload_ejemplo.json   # JSON de ejemplo (como el que devuelve la IA)
│   └── catalogo_demo.xlsx     # catálogo de demo (precios orientativos, NO reales)
├── scripts/crear_catalogo_demo.py
├── tests/                  # tests unitarios (pytest, sin BD ni red)
├── k8s/                    # manifiestos Kustomize (ArgoCD apunta aquí)
└── README.md
```

## API

Autenticación: `Authorization: Bearer <API_KEY>` en todo salvo `/` y `/health`.

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Estado, versión, `db_ok`, nº de partidas del catálogo |
| POST | `/v1/catalogo/importar` | Multipart `files` (uno o varios `.xlsx`): extrae partidas con precio y las inserta/actualiza en el catálogo |
| GET | `/v1/catalogo/buscar?q=...&unidad=...&limit=10` | Búsqueda difusa (depuración/ajuste del matching) |
| GET | `/v1/catalogo?limit=200` | Listado del catálogo |
| POST | `/v1/presupuestos/generar` | JSON extraído → cálculo + Excel. Devuelve resultado + `archivo_url` |
| GET | `/v1/presupuestos/{id}` | Registro guardado (payload, resultado, estado, feedback, coste, revisión) |
| POST | `/v1/presupuestos/{id}/completar` | Actualiza partidas de un presupuesto existente, recalcula y regenera su Excel (mismo ID, revisión+1) |
| GET | `/v1/presupuestos/{id}/excel` | Descarga el `.xlsx` |
| POST | `/v1/presupuestos/{id}/feedback` | `{"estado":"aprobado|editado|rechazado","comentario":"..."}` |

### Generar un presupuesto

```bash
curl -sS -X POST "http://presupuesto-api.presupuestos.svc.cluster.local:8000/v1/presupuestos/generar" \
  -H "Authorization: Bearer $PRESUPUESTO_API_KEY" \
  -H "Content-Type: application/json" \
  --data @ejemplos/payload_ejemplo.json
```

Cuerpo (`GenerarPresupuestoRequest`):

```jsonc
{
  "presupuesto": {            // exactamente el JSON que produce la extracción IA
    "cliente": {"nombre": "...", "telefono": "...", "direccion_obra": "...", "poblacion": "..."},
    "tipo_obra": "reforma", "descripcion_obra": "...", "ubicacion": "...",
    "estancias": ["baño"],
    "partidas": [{
      "descripcion": "Solado de gres porcelánico 60x60 cm", "capitulo": "Solados y Alicatados",
      "unidad": "m2", "cantidad": 4.5, "medicion": "2,0 x 2,25",
      "calidad_material": "antideslizante", "notas": null,
      "quien_lo_pide": "cliente", "confianza": 0.85
    }],
    "condiciones": ["..."], "plazo_estimado": "3 semanas",
    "dudas": ["..."], "avisos": ["..."], "resumen": "..."
  },
  "opciones": {               // opcional: sobreescribe los valores del servidor
    "iva_pct": 21, "gastos_generales_pct": 13, "beneficio_pct": 6,
    "empresa": {"nombre": "...", "cif": "...", "direccion": "...", "telefono": "...", "email": "...", "web": "..."},
    "notas": "Precio sujeto a medición en obra."
  },
  "meta": {                   // opcional: trazabilidad (n8n envía modelo y coste OpenRouter)
    "transcripcion_job_id": "abc123", "modelo": "deepseek/deepseek-v4.1-flash-1214",
    "coste_openrouter_usd": 0.0123, "duracion_audio_s": 1860
  }
}
```

El parser es tolerante: `cantidad: "10,5"` o `confianza: 85` (se pasa a 0,85) se aceptan.

Respuesta (resumen): `presupuesto_id`, `fecha`, `cliente`, `capitulos`, `lineas` (con `estado`, `importe`, `coincidencia`, `motivos`, `requiere_revision`), `lineas_pendientes`, `resumen` (totales), `dudas`, `avisos`, `archivo_url`, `estado: "borrador"`.

### Completar un presupuesto existente

Endpoint para actualizar un presupuesto ya generado con datos nuevos (normalmente extraídos de un audio que responde al mensaje del Excel/resumen en Telegram):

```bash
curl -sS -X POST "http://presupuesto-api.presupuestos.svc.cluster.local:8000/v1/presupuestos/PRES-20261222-CBE192/completar" \
  -H "Authorization: Bearer $PRESUPUESTO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "actualizaciones": [
      {"numero": 3, "cantidad": 6.5, "medicion": "2,4 x 2,7 = 6,48 m2", "confianza": 0.9,
       "explicacion": "El empresario dicta la altura de alicatado."}
    ],
    "partidas_nuevas": [],
    "dudas_resueltas": [1, 2],
    "dudas_nuevas": [],
    "avisos_nuevos": [],
    "resumen_actualizacion": "Añadida la superficie de alicatado.",
    "meta": {"transcripcion_job_id": "abc123", "modelo": "deepseek/deepseek-v4.1-flash-1214",
             "coste_openrouter_usd": 0.0018, "chat_id": 1442499263}
  }'
```

- `actualizaciones[].numero` es el número de línea existente (`1..N`). Los campos en `null` u omitidos **no cambian**; los informados se aplican sobre la partida previa (`descripcion`, `capitulo`, `unidad`, `cantidad`, `precio_unitario`, `medicion`, `calidad_material`, `notas`, `quien_lo_pide`, `confianza`).
- `partidas_nuevas` añade trabajos que no estaban en la lista (se numeran a continuación de las existentes).
- `dudas_resueltas` son índices 1-based de la lista de dudas actual; se eliminan y se añaden `dudas_nuevas`. `avisos_nuevos` se añade sin duplicar.
- Si se informa `precio_unitario` (precio dictado explícitamente en el audio), la línea se calcula como **provisional** (`requiere_revision=true`, fila amarilla y entrada en *Pendiente de revisar*) usando ese precio manual en lugar del catálogo. Si no hay cantidad, queda `sin_cantidad`.
- Se recalcula todo con el catálogo actual, se regeneran las 3 hojas y se conserva el **mismo ID**; la columna `revision` sube y queda un historial en `meta.completaciones` (también visible en la hoja *Datos extraídos*). El coste OpenRouter se acumula.
- Respuesta: igual que `/generar` (`lineas`, `resumen`, `lineas_pendientes`, `archivo_url`, `estado`) más `revision` y `actualizacion` (nº de actualizaciones aplicadas, partidas nuevas, dudas resueltas y resumen).

### Estados de una línea

| Estado | Significado | ¿Entra en el total? |
|---|---|---|
| `calculada` | Coincidencia en catálogo + cantidad > 0 + unidad compatible, o precio manual explícito + cantidad | Sí (si además `requiere_revision=true` por confianza baja, rol dudoso o precio manual, entra de forma **provisional**, sombreada en amarillo) |
| `sin_precio` | No hay coincidencia suficiente en el catálogo | No → hoja *Pendiente de revisar* |
| `sin_cantidad` | Hay precio en catálogo pero falta cantidad/medición | No → hoja *Pendiente de revisar* |
| `revisar_unidad` | Unidad indicada por la IA distinta a la del catálogo (p. ej. `m2` vs `ud`) | No → hoja *Pendiente de revisar* |

Umbral de coincidencia: `MATCH_THRESHOLD` (0,50 por defecto). El score combina solapamiento de palabras (sin acentos ni plurales), cobertura, similitud de secuencia y unidad. Es una heurística; se puede mejorar con embeddings/pgvector más adelante sin cambiar la API. Se recomienda importar presupuestos reales y ajustar el umbral con `GET /v1/catalogo/buscar`.

### Totales

```
Subtotal          = Σ importes de líneas "calculada"
Gastos generales  = Subtotal × gg_pct / 100
Beneficio         = (Subtotal + GG) × beneficio_pct / 100
Base imponible    = Subtotal + GG + Beneficio
IVA               = Base imponible × iva_pct / 100
TOTAL             = Base imponible + IVA
```

Por defecto `IVA_PCT=21`, `GG_PCT=0`, `BENEFICIO_PCT=0` (configúralos en el Deployment o por petición en `opciones`).

## Excel generado

El libro usa como hoja principal la **plantilla real de la empresa** (`app/plantillas/PlantillaPresupuestoEGS.xlsx`, copiada en la imagen) y añade dos hojas internas de revisión:

- **Hoja «TOTAL CDS» (plantilla de la empresa)**: logo, cabecera de empresa/cliente, título de obra, capítulos (`E1`, `E2`...), partidas (código, `Partida`, unidad, resumen, cantidad, precio, importe con fórmula `=ROUND(E*F,2)`), subtotales por capítulo en `H` (`=ROUND(SUM(G...),2)`) y `TOTAL PRESUPUESTO` (`(+IVA)`), con los bloques legales de la plantilla. Solo incluye partidas calculadas; las provisionales (confianza baja o rol dudoso) van sombreadas en amarillo. Si hay partidas pendientes se añade un aviso antes de los textos legales.
- **Hoja «Pendiente de revisar»**: partidas fuera del total o provisionales con estado, motivos, coincidencia encontrada y su score; lista numerada de **dudas** para el cliente/empresario y **avisos** de la IA/transcripción.
- **Hoja «Datos extraídos»**: partidas tal como las extrajo la IA (medición, calidad, quién lo pide, confianza, notas) + metadatos (modelo, coste OpenRouter, job de transcripción).

El total de la hoja de la empresa es la suma de capítulos (**sin IVA**, como la plantilla original, que indica `(+IVA)`); el IVA y los porcentajes opcionales de gastos generales/beneficio se calculan en el resumen de la API y se muestran en el mensaje de Telegram. Si `GG_PCT` o `BENEFICIO_PCT` son mayores que 0, se añaden filas antes del total.

La plantilla se puede sobrescribir sin reconstruir la imagen dejando otra copia en `/data/plantilla/PlantillaPresupuestoEGS.xlsx` (PVC `presupuesto-data`); si no existe o falla, se usa el diseño interno de respaldo (3 hojas propias).

La cabecera de empresa se configura con variables de entorno en `k8s/deployment.yaml`: `EMPRESA_NOMBRE`, `EMPRESA_CIF`, `EMPRESA_DIRECCION`, `EMPRESA_POBLACION`, `EMPRESA_TELEFONO`, `EMPRESA_EMAIL`, `EMPRESA_WEB`. Edítalas con los datos reales y sincroniza en ArgoCD.

## Catálogo: importar presupuestos históricos

```bash
# Uno o varios Excel históricos (se guarda copia en /data/entrada)
curl -sS -X POST "http://presupuesto-api.presupuestos.svc.cluster.local:8000/v1/catalogo/importar" \
  -H "Authorization: Bearer $PRESUPUESTO_API_KEY" \
  -F "files=@presupuesto_2024_banos.xlsx" \
  -F "files=@presupuesto_2025_cocinas.xlsx"
```

Cómo interpreta el Excel (`app/catalog.py`):

- **Formato Presto/CYPE de la empresa** (columnas `Código | nat | Ud. | Resumen | CanPres | PrPres | ImpPres | TotPres`): detecta las filas `Capítulo` y `Partida`, toma el nombre de la partida de `Resumen` (o de la primera frase de la descripción larga si `Resumen` está vacío), la unidad de `Ud.`, el precio de `PrPres` y deriva `precio = ImpPres / CanPres` si hiciera falta. Ignora las descripciones largas, los subtotales de capítulo (`E1`, `E2`... en `TotPres`), `TOTAL PRESUPUESTO`, `ESPECIFICACIONES` y `Excluido en el presupuesto`. Tolera que la cabecera `nat` venga escrita como `tan`.
- **Formato genérico**: busca en cada hoja (primeras 80 filas) una fila de cabecera con **Descripción/Concepto/Partida/Trabajo/Material/Unidad de obra** y además **Precio** (Precio unitario, P.U., Precio ud...) o bien **Importe + Cantidad** (en ese caso deriva `precio = importe / cantidad`).
- Columnas opcionales: **Unidad/Ud/Uds**, **Cantidad/Medición**, **Capítulo**.
- Las filas con texto sin ningún número se toman como **título de capítulo** y se asignan como `capitulo` a las partidas siguientes (si no hay columna Capítulo).
- Ignora filas resumen (`TOTAL`, `SUBTOTAL`, `IVA`, `BASE IMPONIBLE`...) y las partidas con precio 0 o vacío (se cuentan en `omitidas`).
- Normaliza unidades (`M²`, `Metros cuadrados` → `m2`; `uds` → `ud`; `ml`, `m3`, `kg`, `h`, `global`...) y números en formato español (`1.234,56 €`, `12,5 m2`) o inglés.
- Agrupa por `descripción normalizada + unidad`; el **último precio importado manda** y guarda `precio_min`, `precio_max` y `num_apariciones`. Las importaciones se registran en `importaciones_catalogo`.

Consejo: cuanto más homogéneos sean los Excel históricos (misma plantilla de la empresa), mejor será la extracción. Revisa los `avisos` y `encabezados` de la respuesta de importación para ver qué columnas detectó en cada hoja.

### Demo (para probar sin datos reales)

```bash
curl -sS -X POST "$PRESUPUESTO_URL/v1/catalogo/importar" -H "Authorization: Bearer $KEY" \
  -F "files=@ejemplos/catalogo_demo.xlsx"
curl -sS -X POST "$PRESUPUESTO_URL/v1/presupuestos/generar" -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" --data @ejemplos/payload_ejemplo.json
# Descargar el Excel:
curl -sS -H "Authorization: Bearer $KEY" -o presupuesto_demo.xlsx "$PRESUPUESTO_URL/v1/presupuestos/<id>/excel"
```

Los precios de `catalogo_demo.xlsx` son **orientativos e inventados**. Para borrar el catálogo demo antes de cargar los reales:

```bash
kubectl -n postgre-vyr exec deploy/postgres -- psql -U postgres -d presupuestos \
  -c "DELETE FROM catalogo_partidas WHERE origen = 'catalogo_demo.xlsx';"
```

## Variables de entorno

| Variable | Defecto | Descripción |
|---|---|---|
| `API_KEY` | — (obligatoria) | Token Bearer para n8n (Secret `presupuesto-secrets/api-key`) |
| `DATABASE_URL` | — (obligatoria) | `postgresql://presupuestos:<pass>@postgres.postgre-vyr.svc.cluster.local:5432/presupuestos` (Secret `presupuesto-secrets/database-url`) |
| `DATA_DIR` | `/data` | PVC (`entrada/`, `salidas/`, `plantilla/`) |
| `IVA_PCT` | `21` | IVA por defecto (%) |
| `GG_PCT` | `0` | Gastos generales (%) sobre subtotal |
| `BENEFICIO_PCT` | `0` | Beneficio industrial (%) sobre subtotal + GG |
| `MATCH_THRESHOLD` | `0.50` | Umbral 0..1 del emparejamiento con catálogo |
| `EMPRESA_NOMBRE`, `EMPRESA_CIF`, `EMPRESA_DIRECCION`, `EMPRESA_POBLACION`, `EMPRESA_TELEFONO`, `EMPRESA_EMAIL`, `EMPRESA_WEB` | `Empresa de Construcciones` / vacíos | Cabecera del Excel |
| `MAX_IMPORT_MB` | `20` | Tamaño máximo por Excel importado |

## Base de datos (PostgreSQL central `postgre-vyr`, base `presupuestos`)

El servicio crea las tablas solas al arrancar (`CREATE TABLE IF NOT EXISTS`):

- `catalogo_partidas`: `id`, `clave_norm` (única = descripción normalizada + unidad), `descripcion`, `descripcion_norm`, `unidad`, `capitulo`, `precio_unitario`, `precio_min`, `precio_max`, `num_apariciones`, `origen`, `created_at`, `updated_at`.
- `importaciones_catalogo`: histórico de importaciones con detalle JSON.
- `presupuestos_generados`: `id` (`PRES-AAAAMMDD-XXXXXX`), `created_at`, `updated_at`, `revision`, `cliente_nombre`, `tipo_obra`, `payload` JSONB, `resultado` JSONB, `archivo`, `estado`, `feedback`, `coste_openrouter_usd`. La migración de `updated_at`/`revision` es idempotente al arrancar (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`).

Creación del rol y la base (una vez, como en el runbook de Joplin):

```bash
APP_DB_PASS="$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)"
kubectl -n postgre-vyr exec -i deploy/postgres -- psql -U postgres -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASS" <<'SQL'
CREATE ROLE presupuestos LOGIN PASSWORD :'pw';
CREATE DATABASE presupuestos OWNER presupuestos ENCODING 'UTF8' TEMPLATE template0;
SQL
```

## Puesta en marcha (runbook)

La guía conjunta está en [`../README.md`](../README.md). Resumen:

1. **Dataset ZFS** (sudo en el host): `sudo zfs create -o mountpoint=legacy -o quota=5G -o atime=off polonia/presupuesto-data`.
2. **Namespace + secretos**:

```bash
kubectl create namespace presupuestos --dry-run=client -o yaml | kubectl apply -f -
PRESUPUESTO_API_KEY="$(openssl rand -hex 24)"
kubectl -n presupuestos create secret generic presupuesto-secrets \
  --from-literal=api-key="$PRESUPUESTO_API_KEY" \
  --from-literal=database-url="postgresql://presupuestos:${APP_DB_PASS}@postgres.postgre-vyr.svc.cluster.local:5432/presupuestos"
```

3. **Imagen local** (sin registro externo): se construye con Docker rootless y se carga en el containerd de k3s con el script común:

```bash
cd ~/homelab-gitops
bash apps/presupuestos/scripts/construir-y-cargar-imagenes.sh   # construye stt-api y presupuesto-api y las importa con sudo k3s ctr
```

El Deployment usa `image: docker.io/library/presupuesto-api:0.1.2` con `imagePullPolicy: Never` (imagen local, nunca se descarga de Internet). Para importar el catálogo de Excel desde el Debian: `bash apps/presupuestos/presupuesto-api/scripts/importar-catalogo.sh <carpeta_o_ficheros...>`.

4. **Commit/push + ArgoCD**: aplica `clusters/homelab/presupuesto-api.yaml` y sincroniza la Application. Edita antes `EMPRESA_*` en `k8s/deployment.yaml` con los datos reales.
5. **Comprobar**:

```bash
kubectl -n presupuestos get pods,pvc,svc
kubectl -n presupuestos logs deploy/presupuesto-api -f
kubectl -n presupuestos port-forward svc/presupuesto-api 8001:8000
curl -s http://127.0.0.1:8001/health
```

## Tests

```bash
cd apps/presupuestos/presupuesto-api
python -m pytest -q tests
# 27 tests: normalización, parser de catálogo, matching, cálculo/totales, Excel y completar presupuesto
```

## Solución de problemas

| Síntoma | Causa / solución |
|---|---|
| `503 Base de datos no disponible` | Revisa `DATABASE_URL` en el Secret y que el pod `postgres` de `postgre-vyr` esté Running. `/health` muestra `db.error`. |
| Todo sale `sin_precio` | Catálogo vacío o no importado. Importa Excel históricos y consulta `GET /v1/catalogo?limit=5`. |
| Coincidencias raras | Ajusta `MATCH_THRESHOLD` o mejora las descripciones del catálogo/partidas; usa `/v1/catalogo/buscar?q=...` para ver scores. |
| Una partida válida queda `revisar_unidad` | La IA puso una unidad distinta a la del catálogo; corrige la unidad en el catálogo/partida (o usa `unidad=null` si no aplica). |
| `El archivo Excel ya no está disponible` | Se borró `/data/salidas/...`; el registro sigue en BD. Vuelve a generar. |
| Error al importar un Excel | Mira `estadisticas.avisos` en la respuesta; el parser espera una fila de cabecera con Descripción + Precio (o Importe + Cantidad). |
| `400 Número de partida inexistente` al completar | La IA devolvió un `numero` que no está en `1..N`; revisa el prompt/ejecución de n8n o corrige el JSON. |
| Una partida sigue pendiente tras completar | No tiene coincidencia en catálogo ni precio manual dictado (o falta cantidad). Importa la partida en el catálogo o dicta un precio explícito por audio. |
