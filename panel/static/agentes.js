/* Pantalla /agentes: Mapa de agentes (padrón de agentes de INPI guardado en el panel; rutas /api/agentes/...,
 * ver agentes_inpi_api.py).
 * Entradas por URL: ?q=, ?matricula=, ?provincia=, ?orden=, ?bajas=1, ?agente=N (abre la ficha).
 * Usa de comun.js: _escapeHtml, mostrarAviso. */

const esc = s => _escapeHtml(s == null ? "" : String(s));
const $ = id => document.getElementById(id);
const est = { offset: 0, limit: 100, filtros: {}, sondeo: null };

async function pedir(url, opciones = {}) {
  const r = await fetch(url, { credentials: "include", ...opciones });
  if (r.status === 401 && typeof irAlLogin === "function") irAlLogin();
  let datos = null;
  try { datos = await r.json(); } catch (_) { /* sin cuerpo */ }
  if (!r.ok) throw new Error((datos && datos.detail) || `Error ${r.status}`);
  return datos;
}

// Igual que el portal de INPI: cada palabra con mayúscula inicial.
function capitalizar(t) {
  return String(t || "").toLowerCase().replace(/(^|[\s(/-])(\p{L})/gu, (m, a, b) => a + b.toUpperCase());
}

function fechaHora(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  return d.toLocaleString("es-AR", { timeZone: "America/Argentina/Buenos_Aires", day: "2-digit", month: "2-digit",
    year: "numeric", hour: "2-digit", minute: "2-digit" });
}
function fecha(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  return m ? `${m[3]}/${m[2]}/${m[1]}` : "—";
}
const num = n => Number(n || 0).toLocaleString("es-AR");

function telHref(t) {
  const d = String(t || "").split(/[\/,;]| y | o /i)[0].replace(/[^\d+]/g, "");
  return d.length >= 6 ? `tel:${d}` : null;
}

// ── Filtros ↔ URL ───────────────────────────────────────────────────────
function leerForm() {
  return {
    q: $("f-q").value.trim(), matricula: $("f-matricula").value.trim(), provincia: $("f-provincia").value,
    orden: $("f-orden").value, bajas: $("f-bajas").checked ? "1" : "",
  };
}
// Las provincias del mapa del portal de INPI (id_provincia → nombre), igual que agentes_inpi.PROVINCIAS.
const PROVINCIAS = {
  1: "Ciudad Autónoma de Buenos Aires", 24: "Buenos Aires", 2: "Catamarca", 3: "Chaco", 4: "Chubut", 5: "Córdoba",
  6: "Corrientes", 7: "Entre Ríos", 8: "Formosa", 9: "Jujuy", 10: "La Pampa", 11: "La Rioja", 12: "Mendoza",
  13: "Misiones", 14: "Neuquén", 15: "Río Negro", 16: "Salta", 17: "San Juan", 18: "San Luis", 19: "Santa Cruz",
  20: "Santa Fe", 25: "Santiago del Estero", 26: "Tierra del Fuego", 23: "Tucumán", 99: "Islas Malvinas", 98: "Antártida",
};
function cargarProvincias() {
  const orden = Object.entries(PROVINCIAS).sort((a, b) => a[1].localeCompare(b[1], "es"));
  $("f-provincia").innerHTML = '<option value="">Todas</option>' +
    orden.map(([id, n]) => `<option value="${id}">${esc(n)}</option>`).join("");
}

function cargarDeUrl() {
  const p = new URLSearchParams(location.search);
  $("f-q").value = p.get("q") || "";
  $("f-matricula").value = p.get("matricula") || "";
  $("f-orden").value = p.get("orden") || "nombre";
  $("f-bajas").checked = p.get("bajas") === "1";
  $("f-provincia").value = PROVINCIAS[p.get("provincia")] ? p.get("provincia") : "";
  est.agenteUrl = p.get("agente") || "";
}
function guardarEnUrl(f) {
  const p = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => { if (v && !(k === "orden" && v === "nombre")) p.set(k, v); });
  history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p : ""));
}
function query(f, extra = {}) {
  const p = new URLSearchParams();
  Object.entries({ ...f, ...extra }).forEach(([k, v]) => { if (v !== "" && v != null) p.set(k, v); });
  return p.toString();
}

// ── Listado ─────────────────────────────────────────────────────────────
async function buscar(offset = 0) {
  const f = leerForm();
  est.filtros = f; est.offset = offset;
  guardarEnUrl(f);
  $("ag-csv").href = "/api/agentes/csv?" + query(f);
  $("ag-filas").innerHTML = '<tr><td colspan="4" class="ag-sub">Buscando…</td></tr>';
  let d;
  try {
    d = await pedir("/api/agentes?" + query(f, { limit: est.limit, offset }));
  } catch (e) {
    $("ag-filas").innerHTML = `<tr><td colspan="4" class="ag-error">${esc(e.message)}</td></tr>`;
    return;
  }
  pintarEstado(d);
  pintarMapa(d.por_provincia, f.provincia);
  pintarFilas(d.filas);
  const desde = d.total ? offset + 1 : 0, hasta = Math.min(offset + est.limit, d.total);
  $("ag-resumen").textContent = d.total
    ? `${num(d.total)} agente${d.total === 1 ? "" : "s"}${d.total > est.limit ? ` · mostrando ${num(desde)}–${num(hasta)}` : ""}`
    : "";
  pintarPaginas(d.total, offset);
}

function pintarEstado(d) {
  const t = d.totales || {};
  let txt;
  if (d.en_curso) txt = "⏳ Actualizando desde INPI…";
  else if (!d.ultima_ok) txt = d.ultima && d.ultima.ok === false
    ? `⚠ No se pudo bajar el padrón de INPI: ${d.ultima.error || "error"}`
    : "Todavía no se bajó el padrón de INPI: se baja solo en unos minutos, o tocá «Actualizar desde INPI».";
  else {
    txt = `${num(t.vigentes)} agentes vigentes · actualizado el ${fechaHora(d.ultima_ok)}`;
    if (t.bajas) txt += ` · ${num(t.bajas)} ya no figuran`;
    if (d.ultima && d.ultima.ok === false) txt += ` · ⚠ la última actualización falló (${d.ultima.error || "error"})`;
  }
  $("ag-actualizado").textContent = txt;
  $("ag-actualizar").disabled = !!d.en_curso;
  if (d.en_curso && !est.sondeo) est.sondeo = setInterval(sondear, 5000);
  if (!d.en_curso && est.sondeo) { clearInterval(est.sondeo); est.sondeo = null; }
}

function pintarMapa(provs, actual) {
  const total = (provs || []).reduce((s, p) => s + p.cantidad, 0);
  $("ag-mapa").innerHTML =
    `<button type="button" class="ag-chip${!actual ? " activo" : ""}" data-prov="">Todas <b>${num(total)}</b></button>` +
    (provs || []).map(p => `<button type="button" class="ag-chip${String(p.provincia_id) === String(actual) ? " activo" : ""}" data-prov="${p.provincia_id}">${esc(p.provincia)} <b>${num(p.cantidad)}</b></button>`).join("");
}

function pintarFilas(filas) {
  if (!filas.length) {
    $("ag-filas").innerHTML = '<tr><td colspan="4" class="ag-sub">No se encontraron agentes con esos filtros.</td></tr>';
    return;
  }
  $("ag-filas").innerHTML = filas.map(a => {
    const tel = telHref(a.telefono);
    const prov = a.provincia_id === 1 ? "CABA" : a.provincia;
    const lugar = [capitalizar(a.localidad), prov].filter(Boolean).join(" · ");
    return `<tr data-agente="${a.numero_agente}" class="${a.vigente ? "" : "ag-baja"}" tabindex="0">
      <td data-label="Agente" class="ag-c-num"><strong>${esc(a.numero_agente)}</strong>${String(a.matricula) !== String(a.numero_agente) ? `<div class="ag-sub">Mat. ${esc(a.matricula)}</div>` : ""}</td>
      <td data-label="Nombre" class="ag-nombre">${esc(capitalizar(a.nombre))}${a.vigente ? "" : ' <span class="ag-tag">Ya no figura</span>'}</td>
      <td data-label="Contacto">${a.correo ? `<div><a href="mailto:${esc(a.correo)}">${esc(a.correo)}</a></div>` : ""}${a.telefono ? `<div>${tel ? `<a href="${esc(tel)}">${esc(a.telefono)}</a>` : esc(a.telefono)}</div>` : ""}${!a.correo && !a.telefono ? "—" : ""}</td>
      <td data-label="Domicilio">${esc(capitalizar(a.domicilio)) || "—"}${lugar ? `<div class="ag-sub">${esc(lugar)}</div>` : ""}</td>
    </tr>`;
  }).join("");
}

function pintarPaginas(total, offset) {
  const paginas = Math.ceil(total / est.limit);
  if (paginas <= 1) { $("ag-pagina").innerHTML = ""; return; }
  const actual = Math.floor(offset / est.limit);
  $("ag-pagina").innerHTML =
    `<button type="button" class="btn-sec" data-pag="${actual - 1}" ${actual === 0 ? "disabled" : ""}>← Anterior</button>
     <span class="ag-sub">Página ${actual + 1} de ${paginas}</span>
     <button type="button" class="btn-sec" data-pag="${actual + 1}" ${actual >= paginas - 1 ? "disabled" : ""}>Siguiente →</button>`;
}

async function sondear() {
  try {
    const d = await pedir("/api/agentes?" + query(est.filtros, { limit: 1 }));
    if (!d.en_curso) { await buscar(est.offset); if (d.ultima && d.ultima.ok) mostrarAviso("Padrón de agentes actualizado desde INPI."); }
  } catch (_) { /* se reintenta */ }
}

// ── Ficha ───────────────────────────────────────────────────────────────
async function abrirFicha(numero) {
  const modal = $("ag-modal"), cont = $("ag-modal-contenido");
  cont.innerHTML = '<p class="ag-sub">Cargando…</p>';
  modal.hidden = false;
  const p = new URLSearchParams(location.search); p.set("agente", numero);
  history.replaceState(null, "", location.pathname + "?" + p);
  let a;
  try { a = await pedir(`/api/agentes/${encodeURIComponent(numero)}`); }
  catch (e) { cont.innerHTML = `<p class="ag-error">${esc(e.message)}</p>`; return; }
  const tel = telHref(a.telefono);
  const fila = (k, v) => `<div class="ag-dato"><span>${k}</span><div>${v || "—"}</div></div>`;
  const copiar = (t) => t ? ` <button type="button" class="ag-copiar" data-copiar="${esc(t)}" title="Copiar">⧉</button>` : "";
  cont.innerHTML = `
    <h2 id="ag-modal-titulo">${esc(capitalizar(a.nombre))}</h2>
    <p class="ag-sub">Agente N° ${esc(a.numero_agente)} · Matrícula ${esc(a.matricula)}${a.vigente ? "" : ` · <span class="ag-tag">Ya no figura en INPI desde el ${fecha(a.baja_en)}</span>`}</p>
    <div class="ag-datos">
      ${fila("Número de agente", esc(a.numero_agente))}
      ${fila("Matrícula", esc(a.matricula))}
      ${fila("Nombre", esc(capitalizar(a.nombre)) + copiar(capitalizar(a.nombre)))}
      ${fila("Correo electrónico", a.correo ? `<a href="mailto:${esc(a.correo)}">${esc(a.correo)}</a>${copiar(a.correo)}` : "")}
      ${fila("Teléfono", a.telefono ? (tel ? `<a href="${esc(tel)}">${esc(a.telefono)}</a>` : esc(a.telefono)) + copiar(a.telefono) : "")}
      ${fila("Domicilio", esc(capitalizar(a.domicilio)))}
      ${fila("Localidad", esc(capitalizar(a.localidad)))}
      ${fila("Provincia", esc(a.provincia))}
    </div>
    <h3>En el panel</h3>
    <div class="ag-datos">
      ${fila("Solicitudes presentadas", a.solicitudes_panel == null ? "—" : `${num(a.solicitudes_panel)}${a.ultima_solicitud ? ` <span class="ag-sub">(la última del ${fecha(a.ultima_solicitud)})</span>` : ""}`)}
      ${fila("Marcas de clientes con este agente", a.marcas_clientes == null ? "—" : num(a.marcas_clientes))}
    </div>
    <p class="ag-sub ag-pie">Cuentan las solicitudes de los boletines y del escaneo de actas que el panel guardó con esta matrícula de agente.
      Datos del agente según INPI · en el panel desde el ${fecha(a.alta_en)}${a.cambiado_en ? ` · último cambio de datos en INPI: ${fecha(a.cambiado_en)}` : ""}.</p>`;
}
function cerrarFicha() {
  $("ag-modal").hidden = true;
  const p = new URLSearchParams(location.search); p.delete("agente");
  history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p : ""));
}

// ── Eventos ─────────────────────────────────────────────────────────────
$("ag-form").addEventListener("submit", e => { e.preventDefault(); buscar(0); });
$("f-provincia").addEventListener("change", () => buscar(0));
$("f-orden").addEventListener("change", () => buscar(0));
$("f-bajas").addEventListener("change", () => buscar(0));
let espera;
[$("f-q"), $("f-matricula")].forEach(i => i.addEventListener("input", () => { clearTimeout(espera); espera = setTimeout(() => buscar(0), 350); }));
$("ag-limpiar").addEventListener("click", () => {
  $("f-q").value = ""; $("f-matricula").value = ""; $("f-provincia").value = ""; $("f-orden").value = "nombre"; $("f-bajas").checked = false;
  buscar(0);
});
$("ag-mapa").addEventListener("click", e => {
  const b = e.target.closest(".ag-chip"); if (!b) return;
  $("f-provincia").value = b.dataset.prov; buscar(0);
});
$("ag-pagina").addEventListener("click", e => {
  const b = e.target.closest("[data-pag]"); if (!b || b.disabled) return;
  buscar(Number(b.dataset.pag) * est.limit); window.scrollTo({ top: 0, behavior: "smooth" });
});
$("ag-filas").addEventListener("click", e => {
  if (e.target.closest("a")) return;
  const tr = e.target.closest("tr[data-agente]"); if (tr) abrirFicha(tr.dataset.agente);
});
$("ag-filas").addEventListener("keydown", e => {
  const tr = e.target.closest("tr[data-agente]"); if (tr && e.key === "Enter") abrirFicha(tr.dataset.agente);
});
$("ag-modal").addEventListener("click", async e => {
  if (e.target.closest("[data-cerrar]")) { cerrarFicha(); return; }
  const c = e.target.closest("[data-copiar]");
  if (c) { try { await navigator.clipboard.writeText(c.dataset.copiar); mostrarAviso("Copiado."); } catch (_) { /* sin permiso */ } }
});
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("ag-modal").hidden) cerrarFicha(); });
$("ag-actualizar").addEventListener("click", async () => {
  $("ag-actualizar").disabled = true;
  try {
    await pedir("/api/agentes/actualizar", { method: "POST" });
    $("ag-actualizado").textContent = "⏳ Actualizando desde INPI… (tarda alrededor de medio minuto)";
    if (!est.sondeo) est.sondeo = setInterval(sondear, 5000);
  } catch (e) { mostrarAviso(e.message, "error"); $("ag-actualizar").disabled = false; }
});

cargarProvincias();
cargarDeUrl();
buscar(0).then(() => { if (est.agenteUrl) abrirFicha(est.agenteUrl); });
