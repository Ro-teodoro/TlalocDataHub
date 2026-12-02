/* TLALOC · Análisis hidrológico */
const $ = (selector, root = document) => root.querySelector(selector);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[c]));
const fmt = (value, digits = 2) => value === null || value === undefined || Number.isNaN(value)
  ? "—" : Number(value).toLocaleString("es-MX", { maximumFractionDigits: digits });
const fmtP = value => value === null || value === undefined ? "—"
  : value < 0.001 ? "< 0.001" : Number(value).toFixed(3);

const state = { station: null, stations: [], tab: "clima", sub: {}, studies: [], roles: {}, studyId: null };

async function api(url, options = {}, busyText = "Calculando…") {
  $("#busy-text").textContent = busyText;
  $("#busy").classList.remove("hidden");
  try {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Error ${response.status}`);
    return data;
  } finally {
    $("#busy").classList.add("hidden");
  }
}
const postJson = (url, body, busyText) => api(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
}, busyText);

function plot(target, traces, layout = {}) {
  Plotly.newPlot(target, traces, {
    margin: { t: 30, r: 20, b: 50, l: 60 }, font: { family: "Inter, Segoe UI, sans-serif", size: 12 },
    legend: { orientation: "h", y: -0.2 }, ...layout,
  }, { responsive: true, displaylogo: false });
}

/* ---------- Estación ---------- */
async function loadStations() {
  state.stations = await (await fetch("/api/stations")).json();
  updateStationList("");
}

function updateStationList(text) {
  const q = text.trim().toLowerCase();
  const matches = state.stations
    .filter(s => !q || `${s.clave} ${s.nombre} ${s.estado}`.toLowerCase().includes(q))
    .slice(0, 60);
  $("#station-list").innerHTML = matches.map(s =>
    `<option value="${esc(s.clave)} · ${esc(s.nombre)} (${esc(s.estado)})"></option>`).join("");
}

function setStationFromInput(value) {
  const clave = (value.match(/^\s*(\d+)/) || [])[1];
  const station = state.stations.find(s => s.clave === clave);
  state.station = station || null;
  $("#station-info").textContent = station
    ? `${station.estado} · ${station.municipio} · ${fmt(station.altitud, 0)} msnm · lat ${fmt(station.lat, 3)}, lon ${fmt(station.lon, 3)} · ${station.situacion}`
    : "Seleccione una estación para los módulos que usan datos climáticos.";
}

$("#station-input").addEventListener("input", event => {
  updateStationList(event.target.value);
  setStationFromInput(event.target.value);
});

/* ---------- Diagnósticos estadísticos ---------- */
const VALIDITY = {
  valido: "Válido: no se detectaron violaciones a los supuestos",
  con_reservas: "Con reservas: revise las advertencias",
  solo_intervalos: "Solo intervalos de confianza (sin pruebas de hipótesis aplicables)",
  no_concluyente: "No concluyente: muestra insuficiente",
  sin_pruebas: "Sin pruebas de hipótesis (cálculo determinista): revise supuestos y advertencias",
};
const STATE_LABEL = { ok: "✔ OK", advertencia: "⚠ Advertencia", "n/a": "— N/A" };

function reportButtons(baseUrl) {
  const sep = baseUrl.includes("?") ? "&" : "?";
  return ["txt", "xlsx", "json"].map(f =>
    `<a class="btn secondary small" href="${baseUrl}${sep}formato=${f}">Descargar ${f.toUpperCase()}</a>`).join(" ");
}

function renderDiagnostics(diag, reportUrl) {
  if (!diag) return "";
  const tests = diag.pruebas.length ? `
    <h3>Pruebas estadísticas</h3>
    <div class="table-scroll"><table class="data-table">
      <thead><tr><th>Estado</th><th>Prueba</th><th>Categoría</th><th class="num">Estadístico</th>
      <th class="num">p-valor</th><th class="num">α</th><th>Conclusión</th></tr></thead>
      <tbody>${diag.pruebas.map(t => `
        <tr title="H0: ${esc(t.null_hypothesis)}${t.reference ? " · " + esc(t.reference) : ""}">
          <td class="state-${t.estado === "n/a" ? "na" : t.estado}">${STATE_LABEL[t.estado] || esc(t.estado)}</td>
          <td>${esc(t.name)}</td><td>${esc(t.category)}</td>
          <td class="num">${fmt(t.statistic, 4)}</td><td class="num">${fmtP(t.p_value)}</td>
          <td class="num">${fmt(t.alpha, 2)}</td><td>${esc(t.conclusion)}</td></tr>`).join("")}
      </tbody></table></div>
    <p class="lead">Pase el cursor sobre una fila para ver la hipótesis nula y la referencia.</p>` : "";
  const intervals = diag.intervalos.length ? `
    <h3>Intervalos de confianza</h3>
    <div class="table-scroll"><table class="data-table">
      <thead><tr><th>Magnitud</th><th class="num">Estimación</th><th class="num">Inferior</th>
      <th class="num">Superior</th><th class="num">Nivel</th><th>Método</th></tr></thead>
      <tbody>${diag.intervalos.map(i => `
        <tr><td>${esc(i.name)}</td><td class="num">${fmt(i.estimate)} ${esc(i.unit)}</td>
        <td class="num">${fmt(i.lower)}</td><td class="num">${fmt(i.upper)}</td>
        <td class="num">${fmt(i.level * 100, 0)} %</td><td>${esc(i.method)}</td></tr>`).join("")}
      </tbody></table></div>` : "";
  const metrics = Object.entries(diag.metricas || {}).filter(([, v]) => typeof v !== "object" || v === null);
  return `
    <div class="card validity ${esc(diag.validez)}">
      <h2>Validez estadística <span class="badge ${esc(diag.validez)}">${esc(VALIDITY[diag.validez] || diag.validez)}</span></h2>
      ${diag.advertencias.length ? `<ul class="warn-list">${diag.advertencias.map(w => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
      ${diag.supuestos.length ? `<details><summary>Supuestos del método (${diag.supuestos.length})</summary>
        <ul>${diag.supuestos.map(s => `<li>${esc(s)}</li>`).join("")}</ul></details>` : ""}
      ${metrics.length ? `<div class="metrics">${metrics.map(([k, v]) =>
        `<div class="meta-item"><span>${esc(k.replaceAll("_", " "))}</span><strong>${esc(typeof v === "number" ? fmt(v, 3) : v)}</strong></div>`).join("")}</div>` : ""}
      ${tests}${intervals}
      ${reportUrl ? `<div class="actions-row"><strong>Reporte de validez:</strong> ${reportButtons(reportUrl)}</div>` : ""}
    </div>`;
}

/* ---------- Formularios genéricos ---------- */
function fieldHtml(f, idPrefix) {
  const id = `${idPrefix}-${f.name}`;
  let control;
  if (f.type === "select") {
    control = `<select id="${id}" data-name="${f.name}">${f.options.map(([v, label]) =>
      `<option value="${esc(v)}"${String(v) === String(f.default ?? "") ? " selected" : ""}>${esc(label)}</option>`).join("")}</select>`;
  } else if (f.type === "checks") {
    control = `<div class="checks" id="${id}" data-name="${f.name}" data-kind="checks">${f.options.map(([v, label]) =>
      `<label><input type="checkbox" value="${esc(v)}" checked> ${esc(label)}</label>`).join("")}</div>`;
  } else {
    control = `<input id="${id}" data-name="${f.name}" type="${f.type === "text" ? "text" : "number"}"
      ${f.step ? `step="${f.step}"` : ""} ${f.min !== undefined ? `min="${f.min}"` : ""} ${f.max !== undefined ? `max="${f.max}"` : ""}
      value="${esc(f.default ?? "")}" ${f.placeholder ? `placeholder="${esc(f.placeholder)}"` : ""}>`;
  }
  return `<div class="field"><label for="${id}">${esc(f.label)}</label>${control}${f.help ? `<span class="help">${esc(f.help)}</span>` : ""}</div>`;
}

function collectParams(root) {
  const params = new URLSearchParams();
  root.querySelectorAll("[data-name]").forEach(el => {
    let value;
    if (el.dataset.kind === "checks") {
      const checked = [...el.querySelectorAll("input:checked")].map(i => i.value);
      if (checked.length && checked.length < el.querySelectorAll("input").length) value = checked.join(",");
    } else {
      value = el.value;
    }
    if (value !== undefined && value !== "") params.set(el.dataset.name, value);
  });
  return params;
}

const DIST_OPTIONS = [["gumbel", "Gumbel"], ["gev", "GEV"], ["lognormal", "Log-Normal"], ["lp3", "Log-Pearson III"], ["normal", "Normal"]];
const FREQ_FIELDS = [
  { name: "tr", label: "Periodos de retorno (años)", type: "text", default: "2,5,10,25,50,100,200,500", help: "Separados por coma; todos > 1." },
  { name: "confianza", label: "Nivel de confianza", type: "select", default: "0.95", options: [["0.90", "90 %"], ["0.95", "95 %"], ["0.99", "99 %"]] },
  { name: "alfa", label: "Significancia α de las pruebas", type: "select", default: "0.05", options: [["0.01", "0.01"], ["0.05", "0.05"], ["0.10", "0.10"]] },
  { name: "bootstrap", label: "Remuestras bootstrap", type: "number", default: 200, min: 50, max: 1000, step: 50, help: "Más remuestras = IC más estables, pero más lento." },
  { name: "factor24h", label: "Factor 24 h / día", type: "number", default: 1.13, min: 1, max: 1.5, step: 0.01, help: "Hershfield (1961): el máximo diario subestima el de 24 h." },
  { name: "distribuciones", label: "Distribuciones a ajustar", type: "checks", options: DIST_OPTIONS },
];

/* ---------- Gráficas por módulo ---------- */
const MONTHS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"];

function kpis(items) {
  return `<div class="kpi-row">${items.map(([label, value, note]) =>
    `<div class="kpi"><span>${esc(label)}</span><strong>${esc(value)}</strong>${note ? `<small>${esc(note)}</small>` : ""}</div>`).join("")}</div>`;
}

function table(headers, rows, numericFrom = 1) {
  return `<div class="table-scroll"><table class="data-table"><thead><tr>${headers.map((h, i) =>
    `<th class="${i >= numericFrom ? "num" : ""}">${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r =>
    `<tr>${r.map((c, i) => `<td class="${i >= numericFrom ? "num" : ""}">${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

const RENDERERS = {
  normales(result) {
    const n = result.normales;
    return {
      html: `<div class="card"><h3>Normales climatológicas mensuales</h3><div class="chart" id="ch1"></div>
        ${table(["Mes", "P media (mm)", "Desv. P", "Años", "Evap. (mm)", "Tmáx (°C)", "Tmín (°C)", "Tmedia (°C)"],
          n.map(m => [m.nombre, fmt(m.precip_mm, 1), fmt(m.precip_desv, 1), m.precip_anios, fmt(m.evap_mm, 1), fmt(m.tmax_c, 1), fmt(m.tmin_c, 1), fmt(m.tmedia_c, 1)]), 1)}
        <p class="lead">Precipitación anual normal: <strong>${fmt(n.reduce((s, m) => s + (m.precip_mm || 0), 0), 0)} mm</strong>.
        Se usan solo meses con ≥ 80 % de días válidos.</p></div>`,
      draw() {
        plot("ch1", [
          { x: MONTHS, y: n.map(m => m.precip_mm), type: "bar", name: "Precipitación (mm)", marker: { color: "#0878a8" } },
          { x: MONTHS, y: n.map(m => m.tmax_c), type: "scatter", name: "Tmáx (°C)", yaxis: "y2", line: { color: "#dc2626" } },
          { x: MONTHS, y: n.map(m => m.tmin_c), type: "scatter", name: "Tmín (°C)", yaxis: "y2", line: { color: "#2563eb" } },
        ], { yaxis: { title: "mm" }, yaxis2: { title: "°C", overlaying: "y", side: "right" } });
      },
    };
  },

  eto(result) {
    const v = result.validacion;
    return {
      html: `<div class="card"><h3>ETo mensual normal (Hargreaves-Samani)</h3>
        ${kpis([["ETo anual", `${fmt(result.normales.reduce((s, m) => s + (m.eto_mm || 0), 0), 0)} mm`],
          ["Validación vs. tanque × Kp", v.n >= 12 ? `R² = ${fmt(v.r2, 2)}` : "No disponible", v.n >= 12 ? `RMSE ${fmt(v.rmse, 1)} mm/mes · sesgo ${fmt(v.sesgo, 1)} mm/mes · n = ${v.n}` : ""],
          ["Kp usado", fmt(result.kp, 2)]])}
        <div class="chart" id="ch1"></div>
        ${table(["Mes", "ETo (mm)", "Desv. (mm)", "Años"], result.normales.map(m => [m.nombre, fmt(m.eto_mm, 1), fmt(m.eto_desv, 1), m.anios]))}</div>`,
      draw() {
        plot("ch1", [{ x: MONTHS, y: result.normales.map(m => m.eto_mm), type: "bar", name: "ETo (mm/mes)", marker: { color: "#12a8a1" },
          error_y: { type: "data", array: result.normales.map(m => m.eto_desv), visible: true } }], { yaxis: { title: "mm/mes" } });
      },
    };
  },

  aridez(result) {
    if (!result.disponible) return { html: `<div class="info-box">No hay suficientes años completos con precipitación y temperatura para calcular el índice de aridez.</div>` };
    return {
      html: `<div class="card"><h3>Índice de aridez</h3>
        ${kpis([["P anual media", `${fmt(result.precip_anual_mm, 0)} mm`], ["ETo anual", `${fmt(result.eto_anual_mm, 0)} mm`],
          ["P/ETo (UNEP)", fmt(result.indice_unep, 3), `IC ${fmt(result.ic.nivel * 100, 0)} %: ${fmt(result.ic.inferior, 3)} – ${fmt(result.ic.superior, 3)}`],
          ["Clase UNEP", result.clase_unep], ["De Martonne", fmt(result.de_martonne, 1), result.clase_de_martonne], ["Años", result.anios]])}
        <div class="chart" id="ch1"></div></div>`,
      draw() {
        const years = result.serie_anual;
        const lines = [0.05, 0.2, 0.5, 0.65].map(y => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { dash: "dot", color: "#94a3b8" } }));
        plot("ch1", [{ x: years.map(y => y.anio), y: years.map(y => y.indice), type: "scatter", mode: "lines+markers", name: "P/ETo anual", line: { color: "#0878a8" } }],
          { yaxis: { title: "Índice de aridez P/ETo" }, shapes: lines });
      },
    };
  },

  spi(result) {
    const scales = Object.keys(result.escalas);
    return {
      html: `<div class="card"><h3>Índice de precipitación estandarizado (SPI)</h3>
        <div class="submodules" id="spi-scales">${scales.map((s, i) => `<button class="chip${i === 0 ? " active" : ""}" data-scale="${s}">SPI-${s}</button>`).join("")}</div>
        <div class="chart tall" id="ch1"></div>
        <p class="lead">Clasificación (McKee et al., 1993): ≥ 2 extremadamente húmedo · 1.5–2 muy húmedo · 1–1.5 moderadamente húmedo · −1 a 1 normal · −1 a −1.5 moderadamente seco · −1.5 a −2 muy seco · ≤ −2 extremadamente seco.</p></div>`,
      draw() {
        const drawScale = scale => {
          const data = result.escalas[scale].filter(p => p.spi !== null);
          plot("ch1", [{ x: data.map(p => p.fecha), y: data.map(p => p.spi), type: "bar",
            marker: { color: data.map(p => p.spi >= 0 ? "#2563eb" : "#dc2626") }, name: `SPI-${scale}` }],
            { yaxis: { title: "SPI", range: [-3.5, 3.5] },
              shapes: [-2, -1.5, -1, 1, 1.5, 2].map(y => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { dash: "dot", color: "#94a3b8" } })) });
        };
        drawScale(scales[0]);
        document.querySelectorAll("#spi-scales .chip").forEach(btn => btn.addEventListener("click", () => {
          document.querySelectorAll("#spi-scales .chip").forEach(b => b.classList.remove("active"));
          btn.classList.add("active");
          drawScale(btn.dataset.scale);
        }));
      },
    };
  },

  balance(result) {
    if (!result.disponible) return { html: `<div class="info-box">No hay normales mensuales suficientes para el balance.</div>` };
    const m = result.mensual, a = result.anual;
    return {
      html: `<div class="card"><h3>Balance hídrico climático (Thornthwaite-Mather)</h3>
        ${kpis([["P", `${fmt(a.p, 0)} mm`], ["ETo", `${fmt(a.eto, 0)} mm`], ["ETR", `${fmt(a.etr, 0)} mm`],
          ["Excedente", `${fmt(a.excedente, 0)} mm`], ["Déficit", `${fmt(a.deficit, 0)} mm`], ["Capacidad del suelo", `${fmt(result.capacidad_suelo_mm, 0)} mm`]])}
        <div class="chart" id="ch1"></div>
        ${table(["Mes", "P", "ETo", "ETR", "Almacenamiento", "Excedente", "Déficit"], m.map(r => [r.nombre, fmt(r.p, 1), fmt(r.eto, 1), fmt(r.etr, 1), fmt(r.almacenamiento, 1), fmt(r.excedente, 1), fmt(r.deficit, 1)]))}</div>`,
      draw() {
        plot("ch1", [
          { x: MONTHS, y: m.map(r => r.p), type: "bar", name: "P", marker: { color: "#0878a8" } },
          { x: MONTHS, y: m.map(r => r.eto), type: "scatter", name: "ETo", line: { color: "#dc2626" } },
          { x: MONTHS, y: m.map(r => r.etr), type: "scatter", name: "ETR", line: { color: "#16a34a" } },
          { x: MONTHS, y: m.map(r => r.almacenamiento), type: "scatter", name: "Almacenamiento", line: { color: "#7c3aed", dash: "dot" } },
        ], { yaxis: { title: "mm" } });
      },
    };
  },

  extremos(result) {
    if (!result.disponible) return { html: `<div class="info-box">Años completos insuficientes (${result.anios ?? 0}) para un análisis de frecuencias.</div>` };
    const dists = Object.entries(result.distribuciones).filter(([, d]) => !d.error);
    const periods = result.distribuciones[result.elegida].cuantiles.map(q => q.tr);
    return {
      html: `<div class="card"><h3>Precipitación máxima anual en 24 h</h3>
        ${kpis([["Años analizados", result.anios], ["Distribución elegida", result.distribuciones[result.elegida].nombre]])}
        <p class="lead">${esc(result.motivo_seleccion)}</p>
        <div class="chart tall" id="ch1"></div>
        <h3>Cuantiles por periodo de retorno [IC]</h3>
        ${table(["Tr (años)", ...dists.map(([k, d]) => d.nombre + (k === result.elegida ? " ★" : ""))],
          periods.map((tr, i) => [fmt(tr, 0), ...dists.map(([, d]) => { const q = d.cuantiles[i];
            return `${fmt(q.valor, 1)} <small>[${fmt(q.inferior, 1)} – ${fmt(q.superior, 1)}]</small>`; })]))}
        <h3>Comparación de ajustes</h3>
        ${table(["Distribución", "AIC", "BIC", "EEA (mm)", "K-S p", "A-D p", "Estado"],
          dists.map(([k, d]) => [esc(d.nombre) + (k === result.elegida ? " ★" : ""), fmt(d.aic, 1), fmt(d.bic, 1), fmt(d.eea, 2), fmtP(d.ks.p_value), fmtP(d.ad.p_value),
            d.ks.rechaza || d.ad.rechaza ? '<span class="state-advertencia">Rechazada</span>' : '<span class="state-ok">No rechazada</span>']))}
        <h3>Máximos anuales</h3><div class="chart" id="ch2"></div></div>`,
      draw() {
        const traces = [{ x: result.empirica.map(p => p.tr), y: result.empirica.map(p => p.p_mm), mode: "markers", name: "Observado (Weibull)", marker: { color: "#111827", size: 7 } }];
        const chosen = result.distribuciones[result.elegida];
        traces.push({ x: periods, y: chosen.cuantiles.map(q => q.superior), mode: "lines", line: { width: 0 }, showlegend: false, hoverinfo: "skip" });
        traces.push({ x: periods, y: chosen.cuantiles.map(q => q.inferior), mode: "lines", line: { width: 0 }, fill: "tonexty", fillcolor: "rgba(18,168,161,.22)", name: "IC de la elegida", hoverinfo: "skip" });
        dists.forEach(([k, d]) => traces.push({ x: periods, y: d.cuantiles.map(q => q.valor), mode: "lines", name: d.nombre,
          line: { width: k === result.elegida ? 3 : 1.2, dash: k === result.elegida ? "solid" : "dot" } }));
        plot("ch1", traces, { xaxis: { type: "log", title: "Periodo de retorno (años)", range: [Math.log10(1.4), Math.log10(Math.max(...periods) * 1.1)] }, yaxis: { title: "P máx. 24 h (mm)" } });
        plot("ch2", [{ x: result.maximos_anuales.map(m => m.anio), y: result.maximos_anuales.map(m => m.p24_mm), type: "bar", marker: { color: "#0878a8" } }],
          { yaxis: { title: "mm" }, xaxis: { title: "Año" } });
      },
    };
  },

  idf(result) {
    if (!result.idf) return { html: `<div class="info-box">Datos insuficientes para construir curvas IDF.</div>` };
    const rows = result.idf.curvas;
    const periods = [...new Set(rows.map(r => r.tr))].sort((a, b) => a - b);
    const durations = [...new Set(rows.map(r => r.duracion_min))].sort((a, b) => a - b);
    const cell = (tr, d) => { const r = rows.find(x => x.tr === tr && x.duracion_min === d);
      return `${fmt(r.intensidad_mm_h, 1)} <small>[${fmt(r.intensidad_inf, 1)} – ${fmt(r.intensidad_sup, 1)}]</small>`; };
    return {
      html: `<div class="card"><h3>Curvas IDF · ${esc(result.idf.metodo)} · ${esc(result.extremos.elegida)}</h3>
        <p class="lead">${esc(result.idf.nota)}</p>
        <div class="chart tall" id="ch1"></div>
        <h3>Intensidad (mm/h) [IC de la lámina P24]</h3>
        ${table(["Duración (min)", ...periods.map(t => `Tr ${fmt(t, 0)}`)], durations.map(d => [fmt(d, 0), ...periods.map(t => cell(t, d))]))}</div>`,
      draw() {
        plot("ch1", periods.map(tr => ({ x: durations, y: durations.map(d => rows.find(r => r.tr === tr && r.duracion_min === d).intensidad_mm_h),
          mode: "lines+markers", name: `Tr ${fmt(tr, 0)} años` })),
          { xaxis: { type: "log", title: "Duración (min)" }, yaxis: { type: "log", title: "Intensidad (mm/h)" } });
      },
    };
  },

  diseno(result) {
    if (!result.hidrograma) return { html: `<div class="info-box">Datos insuficientes para el análisis de frecuencias que requiere el diseño.</div>` };
    const h = result.hidrograma, r = result.racional;
    return {
      html: `<div class="card"><h3>Gasto de diseño · Tr ${fmt(result.tr, 0)} años</h3>
        ${kpis([["Pico (hidrograma SCS)", `${fmt(h.pico_m3s, 2)} m³/s`, `Banda por P24: ${fmt(result.hidrograma_inferior.pico_m3s, 2)} – ${fmt(result.hidrograma_superior.pico_m3s, 2)}`],
          ...(r ? [["Pico (racional)", `${fmt(r.pico_m3s, 2)} m³/s`, `Banda: ${fmt(r.pico_inferior_m3s, 2)} – ${fmt(r.pico_superior_m3s, 2)}`]] : []),
          ["Tiempo al pico", `${fmt(h.tiempo_pico_min, 0)} min`], ["tc", `${fmt(result.tc_min, 0)} min`], ["CN usado", fmt(result.cn, 1), `AMC ${result.amc}`],
          ["Exceso total", `${fmt(h.exceso_total_mm, 1)} mm`], ["Volumen", `${fmt(h.volumen_m3, 0)} m³`, `Error de continuidad ${fmt(h.error_continuidad_pct, 2)} %`]])}
        <div class="grid-2"><div class="chart" id="ch1"></div><div class="chart" id="ch2"></div></div>
        <h3>Sensibilidad a la humedad antecedente</h3>
        ${table(["Caso", "CN", "Exceso (mm)", "Pico (m³/s)"], result.sensibilidad.map(s => [s.caso, fmt(s.cn, 1), fmt(s.exceso_mm, 1), fmt(s.pico_m3s, 2)]))}
        ${result.tc_metodos ? `<h3>Tiempo de concentración por método</h3>${table(["Método", "tc (min)", "Aplicabilidad"],
          result.tc_metodos.map(m => [esc(m.nombre), fmt(m.tc_min, 0), esc(m.aplicabilidad)]), 1)}` : ""}</div>`,
      draw() {
        const storm = result.tormenta;
        plot("ch1", [
          { x: storm.map(b => b.t_min), y: storm.map(b => b.lamina_mm), type: "bar", name: "Lluvia (mm)", marker: { color: "#0878a8" } },
          { x: storm.map(b => b.t_min), y: h.exceso, type: "bar", name: "Exceso (mm)", marker: { color: "#dc2626" } },
        ], { title: { text: "Hietograma de diseño", font: { size: 13 } }, barmode: "overlay", xaxis: { title: "min" }, yaxis: { title: "mm", autorange: "reversed" } });
        plot("ch2", [{ x: h.tiempos_min, y: h.caudal_m3s, mode: "lines", name: "Q (m³/s)", line: { color: "#12a8a1", width: 3 }, fill: "tozeroy" }],
          { title: { text: "Hidrograma de diseño", font: { size: 13 } }, xaxis: { title: "min" }, yaxis: { title: "m³/s" },
            shapes: [result.hidrograma_inferior.pico_m3s, result.hidrograma_superior.pico_m3s].map(y => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { dash: "dot", color: "#9a3412" } })) });
      },
    };
  },
};

/* ---------- Definición de módulos ---------- */
const STUDY_FIELD = { name: "estudio", label: "Estudio (opcional)", type: "select", default: "", options: [["", "— ninguno —"]], dynamic: "studies",
  help: "Toma área, longitud, pendiente y CN del estudio." };

const MODULES = {
  normales: { title: "Normales", lead: "Promedios mensuales de precipitación, evaporación y temperaturas con meses de ≥ 80 % de datos.", fields: [] },
  eto: { title: "ETo", lead: "Evapotranspiración de referencia por Hargreaves-Samani (solo requiere temperatura y latitud), validada contra la evaporación de tanque.",
    fields: [{ name: "kp", label: "Coeficiente de tanque Kp", type: "number", default: 0.7, step: 0.05, min: 0.3, max: 1.2, help: "ETo ≈ Kp × evaporación de tanque clase A." }] },
  aridez: { title: "Aridez", lead: "Índice UNEP (P/ETo) con intervalo de confianza por bootstrap de años, e índice de De Martonne.", fields: [] },
  spi: { title: "SPI", lead: "Índice de precipitación estandarizado con ajuste gamma por mes calendario y prueba de bondad de ajuste.",
    fields: [{ name: "escalas", label: "Escalas (meses)", type: "text", default: "1,3,6,12", help: "1 a 48, separadas por coma." }] },
  balance: { title: "Balance hídrico", lead: "Balance mensual de un año promedio: P, ETo, ETR, almacenamiento, excedente y déficit.",
    fields: [{ name: "capacidad", label: "Capacidad de almacenamiento del suelo (mm)", type: "number", default: 100, min: 10, max: 1000, step: 10 }] },
  extremos: { title: "Periodos de retorno", lead: "Ajuste de distribuciones a los máximos anuales de precipitación en 24 h, con pruebas de estacionariedad, independencia, atípicos y bondad de ajuste; cuantiles con intervalos de confianza.", fields: FREQ_FIELDS },
  idf: { title: "Curvas IDF", lead: "Curvas intensidad-duración-frecuencia derivadas de P24 (la serie diaria de SMN no tiene datos subdiarios).",
    fields: [
      { name: "metodo", label: "Método", type: "select", default: "dick_peschke", options: [["dick_peschke", "Dick-Peschke"], ["temez", "Témez"], ["bell", "Bell (5–120 min)"]] },
      { name: "i1id", label: "Témez: I1/Id", type: "number", default: 11, step: 0.5, min: 2, max: 20, help: "Dato regional; 11 es un valor típico." },
      { name: "razon60", label: "Bell: P60/P24 (Tr 10)", type: "number", default: 0.4, step: 0.05, min: 0.2, max: 0.7 },
      ...FREQ_FIELDS] },
  diseno: { title: "Gasto de diseño", lead: "Tormenta de bloques alternos, número de curva, hidrograma unitario SCS y método racional. Propaga el intervalo de confianza de P24 al gasto pico.",
    fields: [
      STUDY_FIELD,
      { name: "tr_diseno", label: "Periodo de retorno de diseño", type: "number", default: 100, min: 2, step: 1 },
      { name: "area_km2", label: "Área (km²)", type: "number", step: "any", min: 0.001 },
      { name: "cn", label: "CN (AMC II)", type: "number", step: 0.5, min: 30, max: 100 },
      { name: "longitud_km", label: "Longitud del cauce (km)", type: "number", step: "any", help: "Para calcular tc si no se indica." },
      { name: "pendiente", label: "Pendiente del cauce (m/m)", type: "number", step: "any" },
      { name: "tc_min", label: "tc directo (min)", type: "number", step: "any", help: "Si se omite, se calcula por método." },
      { name: "tc_metodo", label: "Método de tc", type: "select", default: "temez", options: [["temez", "Témez"], ["kirpich", "Kirpich"], ["california", "California"], ["scs_lag", "SCS retardo"], ["giandotti", "Giandotti"]] },
      { name: "c", label: "Coef. de escurrimiento C", type: "number", step: 0.05, min: 0.01, max: 1, help: "Para el método racional (opcional)." },
      { name: "metodo", label: "Método IDF", type: "select", default: "dick_peschke", options: [["dick_peschke", "Dick-Peschke"], ["temez", "Témez"], ["bell", "Bell"]] },
      { name: "amc", label: "Humedad antecedente", type: "select", default: "II", options: [["I", "AMC I (seco)"], ["II", "AMC II (normal)"], ["III", "AMC III (húmedo)"]] },
      { name: "hu", label: "Hidrograma unitario", type: "select", default: "curvilineo", options: [["curvilineo", "Curvilíneo SCS"], ["triangular", "Triangular SCS"]] },
      { name: "pico", label: "Posición del pico (0-1)", type: "number", default: 0.5, step: 0.05, min: 0, max: 1 },
      { name: "duracion_min", label: "Duración de la tormenta (min)", type: "number", step: 10, help: "Por defecto ≈ 2·tc." },
      { name: "dt_min", label: "Intervalo Δt (min)", type: "number", step: 1 },
      { name: "bootstrap", label: "Remuestras bootstrap", type: "number", default: 200, min: 50, max: 1000, step: 50 },
      { name: "confianza", label: "Nivel de confianza", type: "select", default: "0.95", options: [["0.90", "90 %"], ["0.95", "95 %"], ["0.99", "99 %"]] },
    ] },
};

const TABS = [
  { id: "clima", title: "Climatología", subs: ["normales", "eto", "aridez", "spi", "balance"] },
  { id: "precip", title: "Precipitación extrema", subs: ["extremos", "idf"] },
  { id: "escurr", title: "Escurrimiento", subs: ["diseno", "tc"] },
  { id: "estudio", title: "Estudio y geografía" },
];

function renderTabs() {
  $("#tabs").innerHTML = TABS.map(t => `<button class="tab${t.id === state.tab ? " active" : ""}" data-tab="${t.id}">${esc(t.title)}</button>`).join("");
  document.querySelectorAll(".tab").forEach(btn => btn.addEventListener("click", () => { state.tab = btn.dataset.tab; renderTabs(); renderView(); }));
}

async function refreshStudies() {
  const data = await (await fetch("/api/studies")).json();
  state.studies = data.estudios;
  state.roles = data.roles;
}

function renderView() {
  const tab = TABS.find(t => t.id === state.tab);
  if (studyMap) { studyMap.remove(); studyMap = null; }
  if (tab.id === "estudio") return renderStudyTab();
  const sub = state.sub[tab.id] || tab.subs[0];
  $("#module-view").innerHTML = `<div class="submodules">${tab.subs.map(s =>
    `<button class="chip${s === sub ? " active" : ""}" data-sub="${s}">${esc(s === "tc" ? "Tiempo de concentración" : MODULES[s].title)}</button>`).join("")}</div><div id="module-body"></div>`;
  document.querySelectorAll("[data-sub]").forEach(btn => btn.addEventListener("click", () => { state.sub[tab.id] = btn.dataset.sub; renderView(); }));
  sub === "tc" ? renderTcModule($("#module-body")) : renderStationModule(sub, $("#module-body"));
}

async function renderStationModule(id, root) {
  const spec = MODULES[id];
  if (spec.fields.some(f => f.dynamic)) await refreshStudies();
  const fields = spec.fields.map(f => f.dynamic === "studies"
    ? { ...f, options: [["", "— ninguno —"], ...state.studies.filter(s => s.resultados.includes("cuenca")).map(s => [s.id, s.nombre])] } : f);
  root.innerHTML = `<div class="card"><h2>${esc(spec.title)}</h2><p class="lead">${esc(spec.lead)}</p>
    ${fields.length ? `<div class="form-grid" id="params">${fields.map(f => fieldHtml(f, "p")).join("")}</div>` : ""}
    <div class="actions-row"><button class="btn" id="run-btn">Calcular</button></div></div><div id="results"></div>`;
  $("#run-btn").addEventListener("click", async () => {
    if (!state.station) { $("#results").innerHTML = `<div class="error-box">Seleccione primero una estación.</div>`; return; }
    const params = collectParams(root);
    const query = params.toString();
    const clave = encodeURIComponent(state.station.clave);
    try {
      const data = await api(`/api/hydro/${id}/${clave}${query ? "?" + query : ""}`, {}, "Calculando… (el bootstrap puede tardar hasta un minuto)");
      const view = RENDERERS[id](data.resultado);
      $("#results").innerHTML = view.html + renderDiagnostics(data.diagnostico, `/api/hydro/${id}/${clave}/report${query ? "?" + query : ""}`);
      view.draw && view.draw();
    } catch (error) {
      $("#results").innerHTML = `<div class="error-box">${esc(error.message)}</div>`;
    }
  });
}

function renderTcModule(root) {
  root.innerHTML = `<div class="card"><h2>Tiempo de concentración</h2>
    <p class="lead">Compara cinco fórmulas empíricas. Si difieren mucho entre sí, el tc es incierto: use el rango como análisis de sensibilidad.</p>
    <div class="form-grid" id="params">${[
      { name: "area_km2", label: "Área (km²)", type: "number", step: "any" },
      { name: "longitud_km", label: "Longitud del cauce (km)", type: "number", step: "any" },
      { name: "pendiente", label: "Pendiente del cauce (m/m)", type: "number", step: "any" },
      { name: "cn", label: "CN", type: "number", default: 75, step: 0.5 },
      { name: "desnivel_m", label: "Desnivel (m)", type: "number", step: "any", help: "Opcional." },
      { name: "altura_media_m", label: "Altura media sobre la salida (m)", type: "number", step: "any", help: "Opcional (Giandotti)." },
    ].map(f => fieldHtml(f, "p")).join("")}</div>
    <div class="actions-row"><button class="btn" id="run-btn">Calcular</button></div></div><div id="results"></div>`;
  $("#run-btn").addEventListener("click", async () => {
    try {
      const data = await api(`/api/hydro/tc?${collectParams(root)}`);
      const values = data.metodos.map(m => m.tc_min);
      $("#results").innerHTML = `<div class="card"><h3>Resultados</h3>
        ${kpis([["Mínimo", `${fmt(Math.min(...values), 0)} min`], ["Máximo", `${fmt(Math.max(...values), 0)} min`], ["Razón máx/mín", fmt(Math.max(...values) / Math.min(...values), 1)]])}
        ${table(["Método", "tc (min)", "tc (h)", "Aplicabilidad"], data.metodos.map(m => [esc(m.nombre), fmt(m.tc_min, 0), fmt(m.tc_min / 60, 2), esc(m.aplicabilidad)]), 1)}
        ${Math.max(...values) / Math.min(...values) > 3 ? '<div class="info-box">Las fórmulas difieren más de 3×: la incertidumbre en tc es grande. Elija según la aplicabilidad y documente la sensibilidad.</div>' : ""}</div>`;
    } catch (error) { $("#results").innerHTML = `<div class="error-box">${esc(error.message)}</div>`; }
  });
}

/* ---------- Estudio y geografía ---------- */
let studyMap = null;
let studyLayers = { group: null };
let outletMarker = null;

async function renderStudyTab() {
  await refreshStudies();
  const root = $("#module-view");
  root.innerHTML = `
    <div class="card"><h2>Estudio</h2>
      <p class="lead">Un estudio agrupa sus capas (DEM, uso de suelo, edafología) y resultados (cuenca, CN, precipitación areal). Las capas se guardan sin modificar el original.</p>
      <div class="form-grid">
        <div class="field"><label>Estudios existentes</label><select id="study-select"><option value="">— seleccione —</option>
          ${state.studies.map(s => `<option value="${s.id}"${s.id === state.studyId ? " selected" : ""}>${esc(s.nombre)}</option>`).join("")}</select></div>
        <div class="field"><label>Nuevo estudio</label><input id="new-study-name" placeholder="Nombre del estudio"></div>
        <div class="field"><label>&nbsp;</label><button class="btn" id="create-study">Crear estudio</button></div>
        <div class="field"><label>&nbsp;</label><button class="btn secondary" id="delete-study">Eliminar estudio</button></div>
      </div></div>
    <div id="study-body"></div>`;
  $("#study-select").addEventListener("change", event => { state.studyId = event.target.value || null; renderStudyBody(); });
  $("#create-study").addEventListener("click", async () => {
    const name = $("#new-study-name").value.trim();
    if (!name) return;
    try { const study = await postJson("/api/studies", { nombre: name, estacion: state.station?.clave }); state.studyId = study.id; renderStudyTab(); }
    catch (error) { alert(error.message); }
  });
  $("#delete-study").addEventListener("click", async () => {
    if (!state.studyId || !confirm("¿Eliminar el estudio y todas sus capas y resultados?")) return;
    await api(`/api/studies/${state.studyId}`, { method: "DELETE" });
    state.studyId = null; renderStudyTab();
  });
  renderStudyBody();
}

async function renderStudyBody() {
  const body = $("#study-body");
  if (studyMap) { studyMap.remove(); studyMap = null; }
  if (!state.studyId) { body.innerHTML = `<div class="info-box">Cree o seleccione un estudio para cargar capas y delimitar cuencas.</div>`; return; }
  let study;
  try { study = await (await fetch(`/api/studies/${state.studyId}`)).json(); if (study.error) throw new Error(study.error); }
  catch (error) { body.innerHTML = `<div class="error-box">${esc(error.message)}</div>`; return; }
  const layers = study.capas, results = study.resultados;
  const vectorFields = role => (layers[role]?.campos || []);
  body.innerHTML = `
    <div class="card"><h2>Capas</h2>
      <p class="lead">DEM en GeoTIFF (UTM recomendado; si es geográfico se reproyecta). Vectoriales: Shapefile en .zip (con .shp, .dbf, .shx y .prj), GeoJSON, GPKG o KML. Todas deben tener CRS definido.</p>
      <div class="form-grid">
        <div class="field"><label>Rol</label><select id="layer-role">${Object.entries(state.roles).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></div>
        <div class="field"><label>Archivo</label><input type="file" id="layer-file"></div>
        <div class="field"><label>&nbsp;</label><button class="btn" id="upload-layer">Cargar capa</button></div>
      </div>
      <div id="layer-list">${Object.entries(layers).map(([role, l]) => `
        <div class="layer-row"><div><strong>${esc(state.roles[role] || role)}</strong> · ${esc(l.original)}
          <small>${l.tipo === "raster" ? `${l.ancho}×${l.alto} px · resolución ${fmt(l.resolucion[0], 1)} · ${esc(l.crs)}` :
            `${l.elementos} elementos · ${esc(l.geometria.join(", "))} · campos: ${esc(l.campos.slice(0, 8).join(", "))} · ${esc(l.crs)}${l.geometrias_invalidas ? ` · ⚠ ${l.geometrias_invalidas} geometrías inválidas` : ""}`}</small></div>
          <div>${l.tipo === "vector" ? `<button class="btn secondary small" data-show="${role}">Ver en mapa</button> ` : ""}<button class="btn danger small" data-del="${role}">Quitar</button></div></div>`).join("") || '<p class="lead">Aún no hay capas.</p>'}</div></div>

    <div class="card"><h2>Cuenca</h2>
      <p class="lead">Haga clic en el mapa para fijar el punto de salida (se ajusta al cauce más cercano) y delimite con el DEM, o use su propia capa de límite.</p>
      <div class="hydro-map" id="study-map"></div>
      <div class="form-grid" style="margin-top:12px">
        <div class="field"><label>Longitud salida</label><input id="outlet-lon" type="number" step="any"></div>
        <div class="field"><label>Latitud salida</label><input id="outlet-lat" type="number" step="any"></div>
        <div class="field"><label>Umbral de red (km²)</label><input id="stream-threshold" type="number" value="0.5" step="any" min="0.001">
          <span class="help">Área mínima drenada para considerar cauce.</span></div>
        <div class="field"><label>&nbsp;</label><button class="btn" id="run-basin" ${layers.dem ? "" : "disabled"}>Delimitar con DEM</button></div>
        <div class="field"><label>&nbsp;</label><button class="btn secondary" id="use-limit" ${layers.limite ? "" : "disabled"}>Usar capa de límite</button></div>
      </div>
      <div id="basin-results">${results.cuenca ? basinResultHtml(study.id, results.cuenca) : ""}</div></div>

    <div class="card"><h2>Número de curva (CN) ponderado</h2>
      <p class="lead">Intersecta uso de suelo × grupo hidrológico (A–D) dentro de la cuenca. Los valores por defecto son de referencia TR-55 (condición regular); revise que los nombres de uso coincidan.</p>
      <div class="form-grid">
        <div class="field"><label>Campo de uso de suelo</label><input id="cn-landuse" list="dl-lu" value="${esc(vectorFields("uso_suelo")[0] || "")}"><datalist id="dl-lu">${vectorFields("uso_suelo").map(c => `<option value="${esc(c)}">`).join("")}</datalist></div>
        <div class="field"><label>Campo de grupo hidrológico</label><input id="cn-soil" list="dl-soil" value="${esc(vectorFields("suelo")[0] || "")}"><datalist id="dl-soil">${vectorFields("suelo").map(c => `<option value="${esc(c)}">`).join("")}</datalist></div>
        <div class="field"><label>&nbsp;</label><button class="btn" id="run-cn" ${results.cuenca && layers.uso_suelo && layers.suelo ? "" : "disabled"}>Calcular CN</button></div>
      </div>
      <div id="cn-results">${results.cn ? cnResultHtml(study.id, results.cn) : ""}</div></div>

    <div class="card"><h2>Precipitación areal</h2>
      <p class="lead">Interpola el valor de estaciones SMN cercanas sobre la cuenca (Thiessen, IDW, Kriging) y recomienda el método con menor error de validación cruzada. Las series se descargan bajo demanda.</p>
      <div class="form-grid">
        <div class="field"><label>Variable</label><select id="areal-variable"><option value="precip_anual">Precipitación anual media</option><option value="max24h">Máximo anual 24 h (media)</option></select></div>
        <div class="field"><label>Radio de búsqueda (km)</label><input id="areal-radius" type="number" value="60" min="1" max="300"></div>
        <div class="field"><label>Máx. estaciones</label><input id="areal-max" type="number" value="12" min="3" max="40"></div>
        <div class="field"><label>&nbsp;</label><button class="btn" id="run-areal" ${results.cuenca ? "" : "disabled"}>Calcular</button></div>
      </div>
      <div id="areal-results">${results.areal ? arealResultHtml(study.id, results.areal) : ""}</div></div>`;

  initStudyMap(study);
  bindStudyEvents(study);
  if (results.cuenca) drawHypsometric(results.cuenca);
}

function basinResultHtml(id, basin) {
  const m = basin.morfometria;
  const rows = [["Área", `${fmt(m.area_km2, 3)} km²`], ["Perímetro", `${fmt(m.perimetro_km, 2)} km`],
    ["Longitud del cauce principal", m.longitud_cauce_principal_km != null ? `${fmt(m.longitud_cauce_principal_km, 2)} km` : "—"],
    ["Desnivel del cauce", m.desnivel_cauce_m != null ? `${fmt(m.desnivel_cauce_m, 0)} m` : "—"],
    ["Pendiente del cauce (simple)", m.pendiente_cauce_simple != null ? fmt(m.pendiente_cauce_simple, 4) : "—"],
    ["Pendiente del cauce (Taylor-Schwarz)", m.pendiente_cauce_taylor_schwarz != null ? fmt(m.pendiente_cauce_taylor_schwarz, 4) : "—"],
    ["Pendiente media de la cuenca", m.pendiente_media_cuenca_pct != null ? `${fmt(m.pendiente_media_cuenca_pct, 1)} %` : "—"],
    ["Elevación mín / media / máx", m.elevacion_min_m != null ? `${fmt(m.elevacion_min_m, 0)} / ${fmt(m.elevacion_media_m, 0)} / ${fmt(m.elevacion_max_m, 0)} m` : "—"],
    ["Índice de compacidad (Gravelius)", fmt(m.indice_compacidad_gravelius, 2)],
    ["Factor de forma (Horton)", m.factor_forma_horton != null ? fmt(m.factor_forma_horton, 3) : "—"],
    ["Relación de circularidad", fmt(m.relacion_circularidad, 3)],
    ["Densidad de drenaje", m.densidad_drenaje_km_km2 != null ? `${fmt(m.densidad_drenaje_km_km2, 2)} km/km²` : "—"],
    ["Integral hipsométrica", m.integral_hipsometrica != null ? fmt(m.integral_hipsometrica, 3) : "—"]];
  return `<h3>Morfometría</h3><div class="grid-2"><div>${table(["Parámetro", "Valor"], rows.map(r => [esc(r[0]), esc(r[1])]), 1)}</div>
    <div><div class="chart" id="hypso"></div></div></div>
    <div class="info-box">Estos valores alimentan el gasto de diseño: en <em>Escurrimiento → Gasto de diseño</em> seleccione este estudio.</div>
    ${renderDiagnostics(basin.diagnostico, `/api/studies/${id}/cuenca/report`)}`;
}

function drawHypsometric(basin) {
  if (!basin.hipsometrica || !$("#hypso")) return;
  plot("hypso", [{ x: basin.hipsometrica.map(p => p.area_pct), y: basin.hipsometrica.map(p => p.elevacion_m), mode: "lines", fill: "tozeroy", line: { color: "#0878a8" } }],
    { title: { text: "Curva hipsométrica", font: { size: 13 } }, xaxis: { title: "% del área sobre la elevación" }, yaxis: { title: "Elevación (m)" } });
}

function cnResultHtml(id, cn) {
  return `${kpis([["CN ponderado (AMC II)", fmt(cn.cn_ponderado, 1)], ["Área analizada", `${fmt(cn.area_total_km2, 2)} km²`]])}
    ${table(["Uso de suelo", "Grupo", "Área (km²)", "%", "CN"], cn.detalle.map(r => [esc(r.uso), esc(r.grupo), fmt(r.area_km2, 3), fmt(r.porcentaje, 1), r.cn ?? "<em>sin CN</em>"]), 2)}
    ${renderDiagnostics(cn.diagnostico, `/api/studies/${id}/cn/report`)}`;
}

function arealResultHtml(id, areal) {
  const methods = Object.entries(areal.metodos);
  return `<p class="lead">${esc(areal.variable)} · promedio aritmético de las estaciones: <strong>${fmt(areal.promedio_aritmetico, 1)} mm</strong></p>
    ${kpis(methods.map(([k, m]) => [m.nombre, `${fmt(m.valor, 1)} mm`, k === areal.metodo_recomendado ? "★ recomendado (menor RMSE en validación cruzada)" : ""]))}
    <h3>Validación cruzada (leave-one-out)</h3>
    ${table(["Método", "n", "RMSE", "MAE", "Sesgo", "R²", "NSE"], Object.entries(areal.validacion_cruzada).map(([k, v]) => [esc(areal.metodos[k]?.nombre || k), v.n, fmt(v.rmse, 2), fmt(v.mae, 2), fmt(v.sesgo, 2), fmt(v.r2, 3), fmt(v.nse, 3)]))}
    <h3>Estaciones</h3>
    ${table(["Clave", "Nombre", "Valor (mm)", "Dentro de la cuenca"], areal.estaciones.map(s => [esc(s.clave), esc(s.nombre), fmt(s.valor, 1), s.dentro ? "Sí" : "No"]), 2)}
    ${renderDiagnostics(areal.diagnostico, `/api/studies/${id}/areal/report`)}`;
}

function initStudyMap(study) {
  studyMap = L.map("study-map");
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "&copy; OpenStreetMap", maxZoom: 19 }).addTo(studyMap);
  studyLayers = { group: L.featureGroup().addTo(studyMap), overlays: L.featureGroup().addTo(studyMap) };
  const dem = study.capas.dem;
  if (dem) {
    const [w, s, e, n] = dem.extension_wgs84;
    L.rectangle([[s, w], [n, e]], { color: "#7c3aed", weight: 1, fillOpacity: 0.04, dashArray: "4" }).addTo(studyMap).bindTooltip("Extensión del DEM");
    studyMap.fitBounds([[s, w], [n, e]]);
  } else {
    studyMap.setView(state.station ? [state.station.lat, state.station.lon] : [23.5, -102], state.station ? 9 : 5);
  }
  const basin = study.resultados.cuenca;
  if (basin) drawBasin(basin, true);
  if (study.resultados.areal) study.resultados.areal.estaciones.forEach(s =>
    L.circleMarker([s.lat, s.lon], { radius: 6, color: s.dentro ? "#16a34a" : "#475569", fillOpacity: 0.8 }).addTo(studyMap).bindTooltip(`${s.clave} · ${s.nombre}: ${fmt(s.valor, 1)} mm`));
  studyMap.on("click", event => {
    $("#outlet-lon").value = event.latlng.lng.toFixed(6);
    $("#outlet-lat").value = event.latlng.lat.toFixed(6);
    if (outletMarker) outletMarker.remove();
    outletMarker = L.marker(event.latlng).addTo(studyMap).bindTooltip("Punto de salida solicitado");
  });
}

function drawBasin(basin, fit) {
  studyLayers.group.clearLayers();
  L.geoJSON(basin.cuenca, { style: { color: "#0878a8", weight: 3, fillOpacity: 0.12 } }).addTo(studyLayers.group);
  if (basin.red_drenaje) L.geoJSON(basin.red_drenaje, { style: { color: "#2563eb", weight: 1.2 } }).addTo(studyLayers.group);
  if (basin.cauce_principal) L.geoJSON(basin.cauce_principal, { style: { color: "#dc2626", weight: 3 } }).addTo(studyLayers.group).bindTooltip("Cauce principal");
  if (basin.salida) L.circleMarker([basin.salida.lat, basin.salida.lon], { radius: 7, color: "#111827", fillColor: "#facc15", fillOpacity: 1 }).addTo(studyLayers.group).bindTooltip("Salida");
  if (fit) studyMap.fitBounds(studyLayers.group.getBounds().pad(0.1));
}

function bindStudyEvents(study) {
  const id = study.id;
  const reload = () => renderStudyBody();
  const guard = async fn => { try { await fn(); } catch (error) { alert(error.message); } };
  $("#upload-layer").addEventListener("click", () => guard(async () => {
    const file = $("#layer-file").files[0];
    if (!file) throw new Error("Seleccione un archivo");
    const form = new FormData();
    form.append("rol", $("#layer-role").value);
    form.append("archivo", file);
    await api(`/api/studies/${id}/layers`, { method: "POST", body: form }, "Cargando y validando capa…");
    reload();
  }));
  document.querySelectorAll("[data-del]").forEach(btn => btn.addEventListener("click", () => guard(async () => {
    await api(`/api/studies/${id}/layers/${btn.dataset.del}`, { method: "DELETE" }); reload();
  })));
  document.querySelectorAll("[data-show]").forEach(btn => btn.addEventListener("click", () => guard(async () => {
    const data = await api(`/api/studies/${id}/layers/${btn.dataset.show}/geojson`, {}, "Cargando capa…");
    studyLayers.overlays.clearLayers();
    const layer = L.geoJSON(data, { style: { color: "#f59e0b", weight: 1, fillOpacity: 0.15 } }).addTo(studyLayers.overlays);
    studyMap.fitBounds(layer.getBounds());
  })));
  $("#run-basin").addEventListener("click", () => guard(async () => {
    const lon = parseFloat($("#outlet-lon").value), lat = parseFloat($("#outlet-lat").value);
    if (Number.isNaN(lon) || Number.isNaN(lat)) throw new Error("Haga clic en el mapa para fijar el punto de salida");
    await postJson(`/api/studies/${id}/basin`, { lon, lat, umbral_km2: parseFloat($("#stream-threshold").value) }, "Delimitando cuenca (puede tardar con DEMs grandes)…");
    reload();
  }));
  $("#use-limit").addEventListener("click", () => guard(async () => { await postJson(`/api/studies/${id}/basin-from-layer`, {}); reload(); }));
  $("#run-cn").addEventListener("click", () => guard(async () => {
    await postJson(`/api/studies/${id}/cn`, { campo_uso: $("#cn-landuse").value, campo_suelo: $("#cn-soil").value }, "Superponiendo capas…");
    reload();
  }));
  $("#run-areal").addEventListener("click", () => guard(async () => {
    await postJson(`/api/studies/${id}/areal`, { variable: $("#areal-variable").value, radio_km: +$("#areal-radius").value, max_estaciones: +$("#areal-max").value },
      "Descargando series de estaciones e interpolando…");
    reload();
  }));
}

/* ---------- Inicio ---------- */
(async function init() {
  renderTabs();
  await loadStations();
  renderView();
})();
