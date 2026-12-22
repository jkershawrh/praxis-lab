{{- define "drift-lab.fullname" -}}
{{- .Release.Name -}}
{{- end }}
{{- define "drift-lab.labels" -}}
app.kubernetes.io/name: drift-lab
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
