// Exportação CSV no padrão do Excel em português: ";" como separador, vírgula decimal, UTF-8 com BOM.
// Células que começam com = + - @ recebem um apóstrofo para não virarem fórmula (CSV injection).
const cell = (v) => {
  if (v == null) return "";
  let s = typeof v === "number" ? String(v).replace(".", ",") : String(v);
  if (typeof v !== "number" && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export function downloadCsv(filename, columns, rows) {
  const lines = [columns.map((c) => cell(c.label)).join(";"),
    ...rows.map((r) => columns.map((c) => cell(c.raw(r))).join(";"))];
  const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
