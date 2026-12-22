# Workflows de n8n (copia versionada)

`presupuestos-telegram.json` es la copia versionada del workflow **«Presupuestos por voz (Telegram → STT → DeepSeek → Excel)»**. Incluye notas adhesivas (sticky notes) dentro del propio lienzo explicando cada bloque, la configuración y el mantenimiento.

El flujo soporta dos modos: **nuevo** (audio normal → presupuesto nuevo) y **completar** (audio respondiendo al Excel o al resumen de un presupuesto, extrayendo el ID `PRES-...` de `reply_to_message` → `GET /v1/presupuestos/{id}` → IA con las partidas actuales → `POST /v1/presupuestos/{id}/completar` → reenvía el mismo presupuesto actualizado).

- La guía completa de uso está en [`../../../presupuestos/README.md`](../../../presupuestos/README.md).
- El workflow se importa **inactivo**; se activa en la UI de n8n cuando las credenciales están configuradas.
- Credenciales que usa (se importan aparte; edita las que llevan «(EDITAR)»):
  - `Telegram - Presupuestos (EDITAR)` (`telegramApi`)
  - `OpenRouter - Presupuestos (EDITAR)` (`httpHeaderAuth`)
  - `STT API - Presupuestos` (`httpHeaderAuth`)
  - `Presupuesto API - Presupuestos` (`httpHeaderAuth`)

## Importar / exportar

```bash
# Importar (crea una copia; si ya existe, puede duplicar el workflow)
kubectl -n n8n exec -i deploy/n8n -c n8n -- sh -c 'cat > /tmp/wf.json' < presupuestos-telegram.json
kubectl -n n8n exec deploy/n8n -c n8n -- n8n import:workflow --input=/tmp/wf.json

# Exportar el workflow actualizado (para versionarlo tras editarlo en la UI)
kubectl -n n8n exec deploy/n8n -c n8n -- n8n export:workflow --id=<ID> --output=/tmp/wf_export.json
kubectl -n n8n exec deploy/n8n -c n8n -- cat /tmp/wf_export.json > presupuestos-telegram.json
```

> Las credenciales no se guardan en este JSON (solo su id/nombre). Los tokens viven en la base de datos de n8n y en los Secret de Kubernetes.
