{{/*
Nombre del chart.
*/}}
{{- define "mi-postgre.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Nombre completo de los recursos.
*/}}
{{- define "mi-postgre.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Chart name and version.
*/}}
{{- define "mi-postgre.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Etiquetas comunes.
*/}}
{{- define "mi-postgre.labels" -}}
helm.sh/chart: {{ include "mi-postgre.chart" . }}
{{ include "mi-postgre.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Etiquetas selectoras.
*/}}
{{- define "mi-postgre.selectorLabels" -}}
app.kubernetes.io/name: {{ include "mi-postgre.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Nombre del Secret con la contraseña del superusuario.
*/}}
{{- define "mi-postgre.secretName" -}}
{{- required "auth.existingSecret es obligatorio (nombre del Secret con la contraseña del superusuario)" .Values.auth.existingSecret -}}
{{- end }}

{{/*
Nombre del PVC de datos.
*/}}
{{- define "mi-postgre.pvcName" -}}
{{- if .Values.persistence.existingClaim -}}
{{- .Values.persistence.existingClaim -}}
{{- else if .Values.persistence.zfs.enabled -}}
{{- include "mi-postgre.fullname" . -}}
{{- else -}}
{{- fail "persistence: define persistence.existingClaim o activa persistence.zfs.enabled" -}}
{{- end -}}
{{- end }}

{{/*
Nombre del ZFSVolume y del PersistentVolume.
*/}}
{{- define "mi-postgre.zfsVolumeName" -}}
{{- default (include "mi-postgre.fullname" .) .Values.persistence.zfs.volumeName -}}
{{- end }}

{{/*
Capacidad del ZFSVolume en bytes: usa capacityBytes si está definido o la calcula desde size.
*/}}
{{- define "mi-postgre.zfsCapacityBytes" -}}
{{- if .Values.persistence.zfs.capacityBytes -}}
{{- .Values.persistence.zfs.capacityBytes | toString -}}
{{- else if hasSuffix "Gi" .Values.persistence.zfs.size -}}
{{- printf "%.0f" (mulf (trimSuffix "Gi" .Values.persistence.zfs.size | float64) 1073741824.0) -}}
{{- else if hasSuffix "Mi" .Values.persistence.zfs.size -}}
{{- printf "%.0f" (mulf (trimSuffix "Mi" .Values.persistence.zfs.size | float64) 1048576.0) -}}
{{- else -}}
{{- fail "persistence.zfs.size debe terminar en Gi o Mi (o define persistence.zfs.capacityBytes)" -}}
{{- end -}}
{{- end }}
