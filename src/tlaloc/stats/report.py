"""Reporte descargable de validez estadística (TXT, JSON, XLSX)."""
import io
import json
from datetime import datetime

VALIDITY_LABELS = {
    "valido": "VÁLIDO: no se detectaron violaciones a los supuestos",
    "con_reservas": "CON RESERVAS: revise las advertencias antes de usar los resultados",
    "solo_intervalos": "SOLO INTERVALOS: sin pruebas de hipótesis aplicables; revise los "
                       "intervalos de confianza",
    "no_concluyente": "NO CONCLUYENTE: muestra insuficiente para evaluar los supuestos",
    "sin_pruebas": "SIN PRUEBAS DE HIPÓTESIS: cálculo determinista; revise supuestos y advertencias",
}
STATUS_LABELS = {"ok": "OK", "advertencia": "ADVERTENCIA", "n/a": "N/A"}


def _fmt(value, digits=4):
    if value is None:
        return "N/D"
    if isinstance(value, bool):
        return "sí" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def build_report(title, module, context, diagnostics, results_summary=None):
    """Estructura serializable con todo lo necesario para auditar el análisis."""
    return {
        "titulo": title,
        "modulo": module,
        "generado": datetime.now().isoformat(timespec="seconds"),
        "contexto": context,
        "resumen_resultados": results_summary or {},
        "diagnostico": diagnostics if isinstance(diagnostics, dict) else diagnostics.to_dict(),
    }


def to_json(report):
    return json.dumps(report, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def to_text(report):
    diagnostic = report["diagnostico"]
    lines = [
        "=" * 78,
        f"REPORTE DE VALIDEZ ESTADÍSTICA — {report['titulo']}",
        "=" * 78,
        f"Módulo: {report['modulo']}",
        f"Generado: {report['generado']}",
        "",
        "CONTEXTO",
        "-" * 78,
    ]
    for key, value in report["contexto"].items():
        lines.append(f"  {key}: {_fmt(value)}")

    lines += ["", "VEREDICTO GENERAL", "-" * 78,
              f"  {VALIDITY_LABELS.get(diagnostic['validez'], diagnostic['validez'])}"]

    if report["resumen_resultados"]:
        lines += ["", "RESULTADOS PRINCIPALES", "-" * 78]
        for key, value in report["resumen_resultados"].items():
            lines.append(f"  {key}: {_fmt(value)}")

    if diagnostic["advertencias"]:
        lines += ["", "ADVERTENCIAS", "-" * 78]
        lines += [f"  ! {w}" for w in diagnostic["advertencias"]]

    if diagnostic["supuestos"]:
        lines += ["", "SUPUESTOS DEL MÉTODO", "-" * 78]
        lines += [f"  - {a}" for a in diagnostic["supuestos"]]

    if diagnostic["metricas"]:
        lines += ["", "CALIDAD Y SUFICIENCIA DE DATOS", "-" * 78]
        for key, value in diagnostic["metricas"].items():
            lines.append(f"  {key}: {_fmt(value)}")

    if diagnostic["pruebas"]:
        lines += ["", "PRUEBAS ESTADÍSTICAS", "-" * 78]
        for test in diagnostic["pruebas"]:
            lines += [
                f"  [{STATUS_LABELS.get(test['estado'], test['estado'])}] {test['name']} "
                f"({test['category']})",
                f"      H0: {test['null_hypothesis']}",
                f"      Estadístico: {_fmt(test['statistic'])} | p-valor: {_fmt(test['p_value'])} "
                f"| α: {_fmt(test['alpha'])}",
                f"      Conclusión: {test['conclusion']}",
            ]
            if test["detail"]:
                detail = ", ".join(f"{k}={_fmt(v)}" for k, v in test["detail"].items()
                                   if not isinstance(v, (list, dict)))
                if detail:
                    lines.append(f"      Detalle: {detail}")
            if test["reference"]:
                lines.append(f"      Referencia: {test['reference']}")
            lines.append("")

    if diagnostic["intervalos"]:
        lines += ["INTERVALOS DE CONFIANZA", "-" * 78]
        for interval in diagnostic["intervalos"]:
            lines.append(
                f"  {interval['name']}: {_fmt(interval['estimate'])} {interval['unit']} "
                f"[{_fmt(interval['lower'])} ; {_fmt(interval['upper'])}] "
                f"al {interval['level']:.0%} ({interval['method']})"
            )

    lines += [
        "", "NOTA", "-" * 78,
        "  Un p-valor < α rechaza la hipótesis nula. En pruebas de supuestos (tendencia,",
        "  independencia, homogeneidad, bondad de ajuste), rechazar H0 indica que el método",
        "  podría no ser válido. Los intervalos reflejan solo incertidumbre muestral; no",
        "  incluyen errores de medición ni cambios futuros del clima.",
        "",
    ]
    return "\n".join(lines).encode("utf-8-sig")


def to_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    diagnostic = report["diagnostico"]
    workbook = Workbook()
    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="D9ECEA")
    warn_fill = PatternFill("solid", fgColor="FDE8D7")

    def write_table(sheet, headers, rows):
        sheet.append(headers)
        for cell in sheet[sheet.max_row]:
            cell.font = bold
            cell.fill = header_fill
        for row in rows:
            sheet.append(row)
        for column in sheet.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in column)
            sheet.column_dimensions[column[0].column_letter].width = min(max(12, width + 2), 70)

    summary = workbook.active
    summary.title = "Resumen"
    summary.append([report["titulo"]])
    summary["A1"].font = Font(bold=True, size=14)
    summary.append(["Módulo", report["modulo"]])
    summary.append(["Generado", report["generado"]])
    summary.append(["Veredicto", VALIDITY_LABELS.get(diagnostic["validez"], diagnostic["validez"])])
    summary.append([])
    for key, value in {**report["contexto"], **report["resumen_resultados"]}.items():
        summary.append([key, value if isinstance(value, (int, float, str)) or value is None
                        else json.dumps(value, ensure_ascii=False, default=str)])
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 80

    tests = workbook.create_sheet("Pruebas")
    write_table(tests,
                ["Prueba", "Categoría", "H0", "Estadístico", "p-valor", "alfa", "Estado",
                 "Conclusión", "Referencia"],
                [[t["name"], t["category"], t["null_hypothesis"], t["statistic"], t["p_value"],
                  t["alpha"], STATUS_LABELS.get(t["estado"], t["estado"]), t["conclusion"],
                  t["reference"]] for t in diagnostic["pruebas"]])
    for row in tests.iter_rows(min_row=2):
        if row[6].value == "ADVERTENCIA":
            for cell in row:
                cell.fill = warn_fill

    intervals = workbook.create_sheet("Intervalos de confianza")
    write_table(intervals,
                ["Magnitud", "Nivel", "Estimación", "Inferior", "Superior", "Unidad", "Método"],
                [[i["name"], i["level"], i["estimate"], i["lower"], i["upper"], i["unit"],
                  i["method"]] for i in diagnostic["intervalos"]])

    notes = workbook.create_sheet("Advertencias y supuestos")
    write_table(notes, ["Tipo", "Texto"],
                [["Advertencia", w] for w in diagnostic["advertencias"]]
                + [["Supuesto", a] for a in diagnostic["supuestos"]])

    metrics = workbook.create_sheet("Calidad de datos")
    write_table(metrics, ["Métrica", "Valor"],
                [[k, v if isinstance(v, (int, float, str)) or v is None else str(v)]
                 for k, v in diagnostic["metricas"].items()])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


REPORT_FORMATS = {
    "txt": (to_text, "text/plain; charset=utf-8"),
    "json": (to_json, "application/json"),
    "xlsx": (to_xlsx,
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}
