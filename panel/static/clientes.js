/* Clientes y vigilancia marcaria (/clientes).
 * Depende de comun.js (api, apiJson, abrirActa, fmtFechaHora, tipoLegible) y
 * de crm.js (crmEsc, crmFecha, crmUrgencia). Todo texto que viene de la base
 * pasa por esc() antes de ir al HTML; los datos viajan en atributos data-*. */

const esc = crmEsc;
const VISTAS = ["marcas", "clientes", "formularios", "vigilancia", "vencimientos", "matricula", "ajustes"];
const est = {
  vista: "marcas",
  clientes: [], origenes: {},
  alertas: { estado: "abiertas", nivel: "", tipo: "", cliente_id: "", sin_contratar: false },
  estadosAlerta: {},
  clienteAbierto: null,
  clienteTab: "datos", clienteTabId: null,
  tiposPersona: { fisica: "Persona física", juridica: "Persona jurídica" },
};

const $ = id => document.getElementById(id);
const vista = id => $(`vista-${id}`);

function fmtNum(n) { return (n ?? 0).toLocaleString("es-AR"); }

function tagNivel(n) {
  const clase = n === "alta" ? "mal" : n === "media" ? "aviso" : "";
  return `<span class="cl-tag ${clase}">${esc((n || "").toUpperCase())}</span>`;
}

function llenarSelectReferidos(sel, lista, actual) {
  sel.innerHTML = '<option value="">Todos</option><option value="__sin__">Sin referido</option>' +
    lista.map(r => `<option value="${esc(r)}">${esc(r)}</option>`).join("");
  sel.value = [...sel.options].some(o => o.value === actual) ? actual : "";
}

function tagReferido(r) {
  return r ? `<span class="cl-tag ref" title="Referido por ${esc(r)}">🤝 ${esc(r)}</span>` : "";
}

// Logo de la marca (el que figura en el expediente de INPI y se guarda al cargar la marca).
// Se ve en miniatura; un click lo abre grande en una pestaña nueva. Las marcas sin logo
// (denominativas) no muestran nada.
function logoMarca(m) {
  if (!m.tiene_logo) return "";
  const url = `/api/analisis-marca/${encodeURIComponent(m.acta)}/logo`;
  return `<a href="${url}" target="_blank" rel="noopener" class="cl-logo-link" title="Ver el logo de la marca" onclick="event.stopPropagation()">` +
    `<img class="cl-logo" loading="lazy" alt="Logo de ${esc(m.denominacion || "la marca")}" src="${url}"></a>`;
}

// Estado de una marca, con una sola regla para la etiqueta y para el filtro «Estado»:
// concedida / denegada (resolución firme) → pendiente de consultar (todavía no se leyó en INPI)
// → publicada (ya salió en el boletín, sin resolución) → en trámite.
function estadoMarca(m) {
  if (m.estado_tramite === "Concedida") return { clave: "concedida", texto: "Concedida", clase: "ok" };
  if (m.estado_tramite === "Denegada") return { clave: "denegada", texto: "Denegada", clase: "mal" };
  if (!m.consultado_en) return { clave: "pendiente", texto: "Pendiente de consultar", clase: "aviso", ayuda: "Todavía no se consultó en INPI: se completa sola en la próxima revisión" };
  if (m.fecha_publicacion) return { clave: "publicada", texto: "Publicada" + (m.boletin_publicacion ? " · Bol. " + esc(m.boletin_publicacion) : ""), clase: "azul", ayuda: "Publicada en el boletín" + (m.boletin_publicacion ? " N° " + m.boletin_publicacion : "") + " el " + crmFecha(m.fecha_publicacion) };
  return { clave: "en_tramite", texto: "En trámite", clase: "" };
}

/* «Último movimiento INPI» (12/11/2026, pedido con Pame): lo que dice UBICACIÓN ACTUAL del expediente
 * (sector del INPI y desde qué fecha). Si la marca ya se concedió, CONCEDIDA en verde; si se denegó, DENEGADA
 * en rojo. Mientras la revisión diaria no lea la ubicación, queda el último movimiento de la Grilla. */
function ubicacionInpiHtml(m) {
  if (m.estado_tramite === "Concedida") return `<span class="cl-tag ok mk-sit">CONCEDIDA</span>${m.fecha_concesion ? `<br><small class="crm-gris">el ${crmFecha(m.fecha_concesion)}</small>` : ""}`;
  if (m.estado_tramite === "Denegada") return `<span class="cl-tag mal mk-sit">DENEGADA</span>${m.fecha_concesion ? `<br><small class="crm-gris">el ${crmFecha(m.fecha_concesion)}</small>` : ""}`;
  if (m.ubicacion_actual) return `${m.ubicacion_fecha ? crmFecha(m.ubicacion_fecha) : ""}<br><small class="mk-ubic" title="UBICACIÓN ACTUAL del expediente en INPI">${esc(m.ubicacion_actual)}</small>`;
  if (m.ultimo_movimiento_fecha) return `${crmFecha(m.ultimo_movimiento_fecha)}<br><small class="crm-gris" title="Todavía sin la ubicación del expediente: se completa en la próxima revisión de la cartera">${esc(m.ultimo_movimiento || "")}</small>`;
  return '<span class="crm-gris">—</span>';
}

/* Lo mismo para una marca agrupada (varias actas): la ubicación más reciente de las que siguen en trámite y,
 * si hay, cuántas ya están concedidas o denegadas. */
function ubicacionGrupoHtml(ms) {
  if (ms.length === 1) return ubicacionInpiHtml(ms[0]);
  const conc = ms.filter(m => m.estado_tramite === "Concedida").length;
  const den = ms.filter(m => m.estado_tramite === "Denegada").length;
  const fecha = m => String(m.ubicacion_fecha || m.ultimo_movimiento_fecha || "");
  const tramite = ms.filter(m => !["Concedida", "Denegada"].includes(m.estado_tramite)).sort((a, b) => fecha(b).localeCompare(fecha(a)));
  const tags = [conc && `<span class="cl-tag ok mk-sit">CONCEDIDA${conc < ms.length ? " ×" + conc : ""}</span>`,
    den && `<span class="cl-tag mal mk-sit">DENEGADA${den < ms.length ? " ×" + den : ""}</span>`].filter(Boolean).join(" ");
  if (!tramite.length) return tags;
  const u = ubicacionInpiHtml(tramite[0]);
  return tags ? `${u}<br>${tags}` : u;
}

function tagEstadoMarca(m) {
  const e = estadoMarca(m);
  return `<span class="cl-tag${e.clase ? " " + e.clase : ""}"${e.ayuda ? ` title="${esc(e.ayuda)}"` : ""}>${e.texto}</span>`;
}

function pedir(fn) {
  return fn().catch(e => { alert(e.message || e); throw e; });
}

/* ── Navegación ─────────────────────────────────────────────────── */
function cambiarVista(v, { sinURL = false } = {}) {
  est.vista = v;
  document.querySelectorAll("#pestanas button").forEach(b => b.classList.toggle("activa", b.dataset.vista === v));
  VISTAS.forEach(x => { vista(x).hidden = x !== v; });
  if (!sinURL) history.replaceState(null, "", v === "marcas" ? "/clientes" : `/clientes?vista=${v}`);
  cargarVista();
}

function cargarVista() {
  ({ clientes: pintarClientes, marcas: pintarMarcas, formularios: pintarFormularios, vigilancia: pintarVigilancia, vencimientos: pintarVencimientos,
     matricula: pintarMatricula, ajustes: pintarAjustes })[est.vista]();
}

async function cargarResumen() {
  try {
    const r = await api("/api/cartera/resumen");
    est.resumen = r;
    const chips = [
      `<span class="crm-chip"><strong>${fmtNum(r.clientes)}</strong> clientes</span>`,
      `<span class="crm-chip"><strong>${fmtNum(r.marcas)}</strong> marcas en cartera</span>`,
      `<span class="crm-chip crm-chip-plata"><strong>${fmtNum(r.con_vigilancia)}</strong> con vigilancia contratada</span>`,
      `<span class="crm-chip"><strong>${fmtNum(r.alertas_abiertas)}</strong> alertas abiertas</span>`,
    ];
    if (r.alertas_sin_contratar) chips.push(`<span class="crm-chip" title="Alertas de clientes que no pagan la vigilancia: oportunidad para ofrecerla">💡 <strong>${fmtNum(r.alertas_sin_contratar)}</strong> alertas de clientes sin vigilancia contratada</span>`);
    if (r.sin_consultar) chips.push(`<span class="crm-chip">⏳ <strong>${fmtNum(r.sin_consultar)}</strong> marcas pendientes de consultar en INPI</span>`);
    chips.push(`<span class="crm-chip crm-gris">Última vigilancia: ${r.ultima_vigilancia ? fmtFechaHora(r.ultima_vigilancia) : "todavía no corrió"}</span>`);
    $("resumen").innerHTML = chips.join("");
    $("badge-vigilancia").textContent = r.alertas_altas_nuevas ? String(r.alertas_altas_nuevas) : "";
    if ($("mk-kpis")) pintarKpisMarcas();
  } catch (e) {
    $("resumen").innerHTML = `<span class="crm-error">No se pudo cargar el resumen (${esc(e.message)}).</span>`;
  }
}

/* ── Clientes ───────────────────────────────────────────────────── */
async function pintarClientes() {
  const cont = vista("clientes");
  if (!cont.dataset.armado) {
    cont.dataset.armado = "1";
    cont.innerHTML = `
      <div class="cl-vista">
        <div class="cl-barra">
          <label>Buscar<input type="search" id="cl-q" placeholder="cliente, CUIT, email, marca o acta…" style="min-width:280px"></label>
          <label>Referido<select id="cl-referido"><option value="">Todos</option></select></label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px" title="Solo los que tienen algún trabajo abierto en Seguimientos"><input type="checkbox" id="cl-con-trabajo"> Con trabajo en curso</label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="cl-inactivos"> Incluir inactivos</label>
          <button type="button" class="cl-btn" id="cl-nuevo">+ Nuevo cliente</button>
        </div>
        <div id="cl-tabla"></div>
      </div>`;
    let t;
    $("cl-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(pintarClientes, 250); });
    $("cl-inactivos").addEventListener("change", pintarClientes);
    $("cl-con-trabajo").addEventListener("change", pintarClientes);
    $("cl-referido").addEventListener("change", pintarClientes);
    $("cl-nuevo").addEventListener("click", () => abrirModalNuevoCliente());
  }
  const q = $("cl-q").value.trim();
  const tabla = $("cl-tabla");
  try {
    const ref = $("cl-referido").value;
    const r = await api(`/api/clientes?q=${encodeURIComponent(q)}&activos=${$("cl-inactivos").checked ? "false" : "true"}&referido=${encodeURIComponent(ref)}${$("cl-con-trabajo").checked ? "&con_trabajo=true" : ""}`);
    est.serviciosTrabajo = r.servicios || est.serviciosTrabajo || {};
    est.clientes = r.clientes; est.origenes = r.origenes; est.referidos = r.referidos || [];
    llenarSelectReferidos($("cl-referido"), est.referidos, ref);
    if (!r.clientes.length) {
      tabla.innerHTML = `<p class="vacio">${q ? "Ningún cliente coincide con la búsqueda." : "Todavía no cargaste clientes. Usá «+ Nuevo cliente», o convertí un lead desde su ficha del CRM."}</p>`;
      return;
    }
    // Posibles duplicados (03/12/2026): mismo mail, mismo CUIT o mismo nombre que otro de la lista.
    const claveDup = { mail: c => (c.email || "").trim().toLowerCase(), cuit: c => String(c.cuit || "").replace(/\D/g, ""), nom: c => String(c.nombre || "").trim().toUpperCase() };
    const cuentaDup = {};
    r.clientes.forEach(c => Object.entries(claveDup).forEach(([k, f]) => { const v = f(c); if (v) cuentaDup[k + v] = (cuentaDup[k + v] || 0) + 1; }));
    const esDup = c => Object.entries(claveDup).some(([k, f]) => { const v = f(c); return v && cuentaDup[k + v] > 1; });
    tabla.innerHTML = `<table class="cl-tabla"><thead><tr>
        <th>Cliente</th><th>CUIT</th><th>Trabajos en curso</th><th>Marcas</th><th>Vigilancia</th><th>Alertas</th><th>Próx. vencimiento</th><th>Origen</th><th></th></tr></thead><tbody>
      ${r.clientes.map(c => `<tr class="cl-click ${c.activo ? "" : "cl-inactivo"}" data-id="${c.id}">
        <td><strong>${esc(c.nombre)}</strong>${esDup(c) ? ' <span class="cl-tag cl-tag-dup" title="Hay otro cliente con el mismo mail, CUIT o nombre: abrilo y usá «Unir a este»">¿duplicado?</span>' : ""}${c.activo ? "" : ' <span class="cl-tag">inactivo</span>'}${c.referido ? " " + tagReferido(c.referido) : ""}<br><small class="crm-gris">${esc(c.email || "")}</small></td>
        <td>${esc(c.cuit || "—")}</td>
        <td>${chipsTrabajos(c.trabajos_activos)}</td>
        <td>${c.marcas}${c.con_oposicion ? ` <span class="cl-tag aviso" title="Marcas con oposición o vista">⚖ ${c.con_oposicion}</span>` : ""}${c.sin_consultar ? ` <span class="cl-tag" title="Pendientes de consultar en INPI">⏳ ${c.sin_consultar}</span>` : ""}</td>
        <td>${c.marcas_pagas ? `<span class="cl-tag ok" title="Marcas con la vigilancia paga (se le cobra y se le manda el informe)">Paga ${c.marcas_pagas} de ${c.marcas}</span>` : '<span class="cl-tag" title="No paga la vigilancia de ninguna marca">No paga</span>'}<br><small class="crm-gris">vigilamos ${c.marcas_vigiladas || 0}</small></td>
        <td>${c.alertas_abiertas ? `<span class="cl-tag mal">${c.alertas_abiertas}</span>` : "—"}</td>
        <td>${c.proximo_vencimiento ? crmFecha(c.proximo_vencimiento) : "—"}</td>
        <td>${esc(est.origenes[c.origen] || c.origen)}</td>
        <td><button type="button" class="cl-btn peligro mini" data-eliminar-cliente="${c.id}" title="Borrar el cliente y sus marcas de la cartera" aria-label="Eliminar cliente">🗑</button></td></tr>`).join("")}
      </tbody></table><p class="cl-pie">${r.clientes.length} cliente(s). La vigilancia interna corre igual para todos: «Contratada» solo marca a quién se le cobra y se le manda el informe.</p>`;
    tabla.querySelectorAll("tr[data-id]").forEach(tr => tr.addEventListener("click", () => abrirCliente(+tr.dataset.id)));
    // Eliminar desde la lista (12/11/2026): mismo borrado que «Borrar cliente» de la ficha.
    tabla.querySelectorAll("[data-eliminar-cliente]").forEach(b => b.addEventListener("click", async ev => {
      ev.stopPropagation();
      const c = r.clientes.find(x => x.id === +b.dataset.eliminarCliente);
      if (!c || !confirm(`¿Borrar a ${c.nombre} y sus ${c.marcas} marca(s) de la cartera? No se puede deshacer (para dejar de vigilarlo sin borrar nada, desmarcá «Cliente activo» en su ficha).`)) return;
      try { await apiJson(`/api/clientes/${c.id}`, "DELETE"); est.resumen = null; cargarResumen(); pintarClientes(); }
      catch (e) { alert(e.message || e); }
    }));
  } catch (e) {
    tabla.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`;
  }
}

// ── Trabajos de Seguimientos en Clientes (27/11/2026) ───────────────────────────────────────────────────
function chipsTrabajos(lista) {
  if (!lista || !lista.length) return '<span class="crm-gris">—</span>';
  const sv = est.serviciosTrabajo || {};
  return lista.map(x => { const s = sv[x.s] || { corto: x.s, color: "#64748b" };
    return `<span class="cl-chip-trabajo" style="--c:${s.color}">${esc(s.corto)}${x.n > 1 ? ` · ${x.n}` : ""}</span>`; }).join(" ");
}
// Si la ficha está abierta como panel dentro de Seguimientos, se le pide a Seguimientos que abra el trabajo (o el
// alta) sin recargar la página; si no, se navega.
function enSeguimientos() { try { return window.top !== window && window.top.location.pathname === "/seguimientos"; } catch (_) { return false; } }
function irATrabajo(id) {
  if (enSeguimientos()) return window.top.postMessage({ tipo: "panel-abrir-trabajo", id: +id }, location.origin);
  (window.top || window).location.href = `/seguimientos?trabajo=${id}`;
}
function nuevoTrabajoPara(c) {
  if (enSeguimientos()) return window.top.postMessage({ tipo: "panel-nuevo-trabajo", cliente_id: c.id, nombre: c.nombre }, location.origin);
  (window.top || window).location.href = `/seguimientos?nuevo=1&cliente=${c.id}&cliente_nombre=${encodeURIComponent(c.nombre)}`;
}
const NIVEL_TAG = { rojo: "mal", vencido: "mal", amarillo: "aviso", falta: "aviso", cumplido: "ok" };
// Tarjetas de trabajos (ficha del cliente y ficha de la marca). Un clic abre la ficha del trabajo en Seguimientos.
function htmlTrabajos(trabajos, servicios, { conMarca = true } = {}) {
  if (!trabajos || !trabajos.length) return "";
  return `<div class="cl-trabajos">${trabajos.map(t => {
    const s = (servicios || {})[t.servicio] || { nombre: t.servicio_nombre || t.servicio, color: "#64748b" };
    const a = t.alerta || {};
    const total = t.etapas_total || 0;
    return `<button type="button" class="cl-trabajo ${t.estado === "cerrado" ? "cerrado" : ""}" data-ir-trabajo="${t.id}" style="--c:${s.color}" title="Abrir en Seguimientos">
      <span class="cab"><span class="serv">${esc(s.nombre)}</span>${t.estado === "cerrado" ? ' <span class="cl-tag">cerrado</span>' : ""}${t.sin_cargo ? ' <span class="cl-tag">sin cargo</span>' : ""}</span>
      ${conMarca ? `<strong>${esc(t.marca)}</strong>` : ""}
      <span class="barra">${Array.from({ length: total }, (_, i) => `<i class="${i < t.etapa ? "hecha" : ""}"></i>`).join("")}</span>
      <span class="det">${esc(t.etapa_nombre || "")}${total ? ` · ${t.etapa}/${total}` : ""}${t.acta ? ` · acta ${esc(t.acta)}${(t.actas_extra || []).length ? ` +${t.actas_extra.length}` : ""}` : ""}</span>
      ${a.texto && a.nivel !== "ninguno" && a.nivel !== "cerrado" ? `<span class="cl-tag ${NIVEL_TAG[a.nivel] || ""}">${esc(a.texto)}</span>` : ""}
    </button>`; }).join("")}</div>`;
}

/* ── Marcas (vista plana de toda la cartera) ────────────────────── */
async function pintarMarcas() {
  const cont = vista("marcas");
  if (!cont.dataset.armado) {
    cont.dataset.armado = "1";
    if (!est.clientes.length) { const r = await api("/api/clientes?activos=true"); est.clientes = r.clientes; est.origenes = r.origenes; }
    cont.innerHTML = `
      <div class="cl-vista">
        <div class="kpis" id="mk-kpis"></div>
        <div class="cl-barra">
          <label>Buscar<input type="search" id="mk-q" placeholder="marca, acta, titular o cliente…" style="min-width:240px"></label>
          <label>Cliente<select id="mk-cliente"><option value="">Todos</option>${est.clientes.map(c => `<option value="${c.id}">${esc(c.nombre)}</option>`).join("")}</select></label>
          <label>Referido<select id="mk-referido"><option value="">Todos</option></select></label>
          <label>Estado<select id="mk-estado"><option value="">Todos</option><option value="en_tramite">En trámite</option><option value="publicada">Publicada</option><option value="concedida">Concedida</option><option value="denegada">Denegada</option><option value="pendiente">Pendiente de consultar</option></select></label>
          <label>Clase<input type="number" id="mk-clase" min="1" max="45" style="width:80px"></label>
          <label>Vence en<select id="mk-vence"><option value="">—</option><option value="90">90 días</option><option value="180">6 meses</option><option value="365">1 año</option></select></label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mk-opo"> Con oposición</label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mk-alertas"> Con alertas</label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mk-sinvig"> Sin vigilar</label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mk-vigiladas"> Solo vigiladas</label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mk-agrupar" checked> Agrupar por marca</label>
        </div>
        <div id="mk-tabla"></div>
      </div>`;
    let t;
    $("mk-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(pintarMarcas, 250); });
    ["mk-cliente", "mk-referido", "mk-estado", "mk-clase", "mk-vence", "mk-opo", "mk-alertas", "mk-sinvig", "mk-vigiladas", "mk-agrupar"].forEach(id => $(id).addEventListener("change", pintarMarcas));
  }
  const p = new URLSearchParams();
  if ($("mk-q").value.trim()) p.set("q", $("mk-q").value.trim());
  if ($("mk-cliente").value) p.set("cliente_id", $("mk-cliente").value);
  if ($("mk-referido").value) p.set("referido", $("mk-referido").value);
  if ($("mk-estado").value) p.set("estado", $("mk-estado").value);
  if ($("mk-clase").value) p.set("clase", $("mk-clase").value);
  if ($("mk-vence").value) p.set("vence_dias", $("mk-vence").value);
  if ($("mk-opo").checked) p.set("con_oposicion", "true");
  if ($("mk-alertas").checked) p.set("alertas", "true");
  if ($("mk-sinvig").checked) p.set("sin_vigilar", "true");
  if ($("mk-vigiladas").checked) p.set("vigiladas", "true");
  const tabla = $("mk-tabla");
  try {
    if (!est.resumen) est.resumen = await api("/api/cartera/resumen");
    pintarKpisMarcas();
    const r = await api(`/api/cartera/marcas?${p}`);
    llenarSelectReferidos($("mk-referido"), r.referidos || [], $("mk-referido").value);
    if (!r.marcas.length) { tabla.innerHTML = '<p class="vacio">No hay marcas con estos filtros.</p>'; return; }
    if ($("mk-agrupar").checked) {
      tabla.innerHTML = marcasAgrupadasHtml(r.marcas);
      enlazarMarcasAgrupadas(tabla);
    } else {
      tabla.innerHTML = marcasPlanasHtml(r.marcas);
    }
    tabla.querySelectorAll("[data-abrir]").forEach(a => a.addEventListener("click", ev => { ev.stopPropagation(); abrirActa(a.dataset.abrir); }));
    tabla.querySelectorAll("[data-agrupar]").forEach(a => a.addEventListener("click", async ev => {
      ev.stopPropagation();
      const n = prompt(`Nombre del grupo para el acta ${a.dataset.agrupar}.\nLas actas con el mismo nombre de grupo (del mismo cliente) se muestran juntas. Dejalo vacío para sacarla del grupo manual.`, a.dataset.nombre || "");
      if (n === null) return;
      try { await apiJson(`/api/cartera/marcas/${encodeURIComponent(a.dataset.agrupar)}`, "PUT", { grupo_marca: n.trim() }); pintarMarcas(); }
      catch (e) { alert(e.message || e); }
    }));
    // Eliminar desde la lista (12/11/2026): saca el acta (o todas las de la marca agrupada) de la cartera; el cliente queda.
    const eliminarActas = async (actas, nombre, cliente) => {
      const n = actas.length;
      if (!confirm(`¿Sacar ${n === 1 ? `el acta ${actas[0]}` : `las ${n} actas`} de «${nombre}»${cliente ? ` (cliente ${cliente})` : ""} de la cartera?\nSe deja de seguir en INPI y de vigilar. El cliente no se borra. No se puede deshacer.`)) return;
      try {
        for (const a of actas) await apiJson(`/api/cartera/marcas/${encodeURIComponent(a)}`, "DELETE");
      } catch (e) { alert(e.message || e); }
      est.resumen = null; cargarResumen(); pintarMarcas();
    };
    tabla.querySelectorAll("[data-eliminar-acta]").forEach(b => b.addEventListener("click", ev => {
      ev.stopPropagation(); eliminarActas([b.dataset.eliminarActa], b.dataset.nombre || b.dataset.eliminarActa, "");
    }));
    tabla.querySelectorAll("[data-eliminar-grupo]").forEach(b => b.addEventListener("click", ev => {
      ev.stopPropagation();
      const f = est.fichasGrupos[+b.dataset.eliminarGrupo];
      eliminarActas(f.actas, f.nombre, f.cliente);
    }));
    tabla.querySelectorAll("tr[data-cliente], [data-ver-cliente]").forEach(el => el.addEventListener("click", ev => {
      ev.stopPropagation(); abrirCliente(+(el.dataset.cliente || el.dataset.verCliente));
    }));
  } catch (e) { tabla.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; }
}

/* Tarjetas de arriba de la lista de marcas: cada una es un atajo que aplica su filtro (la primera los limpia). */
function pintarKpisMarcas() {
  const r = est.resumen || {};
  const v = id => $(id) && ($(id).type === "checkbox" ? $(id).checked : $(id).value);
  const activa = v("mk-estado") === "concedida" ? "concedida" : v("mk-vence") === "180" ? "vencen" : v("mk-vigiladas") ? "vigiladas"
    : (!v("mk-q") && !v("mk-cliente") && !v("mk-estado") && !v("mk-clase") && !v("mk-vence") && !v("mk-opo") && !v("mk-alertas") && !v("mk-sinvig") ? "total" : "");
  const kpis = [
    ["total", "🛡", r.marcas, "Expedientes en cartera", "Todos los expedientes de clientes activos (sin filtros)"],
    ["concedida", "✅", r.marcas_concedidas, "Concedidas", "Expedientes con el registro concedido: ver solo esos"],
    ["vencen", "⏰", r.marcas_vencen, "Vencen en 6 meses", "Registros que vencen en los próximos 6 meses: ver solo esos"],
    ["vigiladas", "👁", r.marcas_vigiladas, "Vigiladas", "Expedientes que se comparan contra las solicitudes nuevas de INPI: ver solo esos"],
  ];
  $("mk-kpis").innerHTML = kpis.map(([k, ico, n, t, ayuda]) => `<button type="button" class="kpi kpi-${k}${activa === k ? " activa" : ""}" data-kpi="${k}" title="${esc(ayuda)}">
    <span class="kpi-ico" aria-hidden="true">${ico}</span><span class="kpi-n">${n == null ? "…" : fmtNum(n)}</span><span class="kpi-t">${t}</span></button>`).join("");
  $("mk-kpis").querySelectorAll("[data-kpi]").forEach(b => b.addEventListener("click", () => {
    ["mk-q", "mk-cliente", "mk-estado", "mk-clase", "mk-vence"].forEach(id => { $(id).value = ""; });
    ["mk-opo", "mk-alertas", "mk-sinvig", "mk-vigiladas"].forEach(id => { $(id).checked = false; });
    if (b.dataset.kpi === "concedida") $("mk-estado").value = "concedida";
    if (b.dataset.kpi === "vencen") $("mk-vence").value = "180";
    if (b.dataset.kpi === "vigiladas") $("mk-vigiladas").checked = true;
    pintarMarcas();
  }));
}

/* Marcas en lista plana (una fila por acta), para quien prefiera no agrupar. */
function marcasPlanasHtml(marcas) {
  const r = { marcas };
  return `<div style="overflow-x:auto"><table class="cl-tabla"><thead><tr>
        <th>Marca</th><th>Clase</th><th>Acta</th><th>Cliente</th><th>Estado</th><th>Último movimiento INPI</th><th>Vence</th><th>Agente</th><th>Vigilancia</th><th></th></tr></thead><tbody>
      ${r.marcas.map(m => `<tr class="cl-click" data-cliente="${m.cliente_id}">
        <td><strong>${esc(m.denominacion || (m.tipo === "F" ? "(figurativa, sin texto)" : "(pendiente)"))}</strong>
          <br><small class="crm-gris">${esc(tipoLegible(m.tipo))}${m.fecha_presentacion ? " · presentada " + crmFecha(m.fecha_presentacion) : ""}</small>
          ${m.tuvo_oposicion && !["Concedida", "Denegada"].includes(m.estado_tramite) ? '<br><span class="cl-tag aviso">⚖ oposición / vista</span>' : ""}</td>
        <td>${esc(m.clase ?? "")}</td>
        <td><a class="link-acta" href="javascript:void(0)" data-abrir="${esc(m.acta)}">${esc(m.acta)} ↗</a></td>
        <td>${esc(m.cliente_nombre)}${m.cliente_referido ? "<br>" + tagReferido(m.cliente_referido) : ""}</td>
        <td>${tagEstadoMarca(m)}</td>
        <td>${ubicacionInpiHtml(m)}</td>
        <td>${m.fecha_vencimiento_marca ? crmFecha(m.fecha_vencimiento_marca) : "—"}</td>
        <td><small>${esc(m.agente || (m.matricula_agente ? "matrícula " + m.matricula_agente : "—"))}</small></td>
        <td>${m.vigilar ? '<span class="cl-tag ok">Vigilada</span>' : '<span class="cl-tag">No</span>'}${m.vigilar_todas_clases ? ' <span class="cl-tag azul">todas las clases</span>' : ""}${m.alertas_abiertas ? ` <span class="cl-tag mal">${m.alertas_abiertas} alerta(s)</span>` : ""}</td>
        <td><button type="button" class="cl-btn peligro mini" data-eliminar-acta="${esc(m.acta)}" data-nombre="${esc(m.denominacion || "")}" title="Sacar esta acta de la cartera (el cliente queda)" aria-label="Eliminar">🗑</button></td></tr>`).join("")}
      </tbody></table></div><p class="cl-pie">${marcas.length} marca(s). Un click en la fila abre la ficha del cliente.</p>`;
}

/* Marcas agrupadas (una fila por marca y cliente, que se expande y muestra sus actas).
   Se juntan solas las que tienen el mismo nombre (sin importar mayúsculas, acentos, comas o
   espacios), las que repiten el nombre ("LBV BONVIELA LBV BONVIELA…") y las que contienen
   entero el nombre de otra de dos o más palabras ("BS AS TECHNOLOGY" y "BA BS AS TECHNOLOGY").
   Lo que no se junta solo se puede agrupar a mano con «Agrupar…» (queda en el campo grupo_marca).
   Las marcas sin texto (figurativas) no se agrupan: cada acta es su propia fila. */
function palabrasMarca(s) {
  let t = String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().replace(/[^A-Z0-9]+/g, " ").trim();
  t = t ? t.split(" ") : [];
  for (let p = 1; p <= t.length / 2; p++) {           // "A B A B A B" → "A B"
    if (t.length % p) continue;
    if (t.every((w, i) => w === t[i % p])) return t.slice(0, p);
  }
  return t;
}

function contieneSecuencia(grande, chica) {
  for (let i = 0; i + chica.length <= grande.length; i++) {
    if (chica.every((w, j) => grande[i + j] === w)) return true;
  }
  return false;
}

function gruposDeMarcas(marcas) {
  const porCliente = new Map();
  marcas.forEach(m => { if (!porCliente.has(m.cliente_id)) porCliente.set(m.cliente_id, []); porCliente.get(m.cliente_id).push(m); });
  const claveDe = new Map(), nombreDe = new Map();
  porCliente.forEach((ms, cid) => {
    const reps = [];
    const buscar = pal => reps.find(r => r.pal.join(" ") === pal.join(" ") || (r.pal.length >= 2 && contieneSecuencia(pal, r.pal)));
    // 1) los grupos puestos a mano
    ms.filter(m => (m.grupo_marca || "").trim()).forEach(m => {
      const pal = palabrasMarca(m.grupo_marca);
      let r = reps.find(x => x.pal.join(" ") === pal.join(" "));
      if (!r) { r = { pal, nombre: m.grupo_marca.trim(), clave: `${cid}|${pal.join(" ")}` }; reps.push(r); }
      claveDe.set(m.acta, r.clave); nombreDe.set(r.clave, r.nombre);
    });
    // 2) el resto, de la denominación más corta a la más larga
    ms.filter(m => !(m.grupo_marca || "").trim()).map(m => ({ m, pal: palabrasMarca(m.denominacion) }))
      .sort((a, b) => a.pal.length - b.pal.length)
      .forEach(({ m, pal }) => {
        if (!pal.length) { const k = `${cid}|acta:${m.acta}`; claveDe.set(m.acta, k); nombreDe.set(k, m.denominacion || (m.tipo === "F" ? "(figurativa, sin texto)" : "(pendiente)")); return; }
        let r = buscar(pal);
        if (!r) { r = { pal, nombre: pal.length < palabrasMarca(m.denominacion).length ? pal.join(" ") : m.denominacion.trim(), clave: `${cid}|${pal.join(" ")}` }; reps.push(r); }
        claveDe.set(m.acta, r.clave); if (!nombreDe.has(r.clave)) nombreDe.set(r.clave, r.nombre);
      });
  });
  const grupos = new Map();
  marcas.forEach(m => { const k = claveDe.get(m.acta); if (!grupos.has(k)) grupos.set(k, []); grupos.get(k).push(m); });
  return { grupos, nombreDe };
}

function marcasAgrupadasHtml(marcas) {
  if (!est.gruposAbiertos) est.gruposAbiertos = new Set();
  const { grupos, nombreDe } = gruposDeMarcas(marcas);
  est.clavesGrupos = [...grupos.keys()];
  est.fichasGrupos = [...grupos].map(([k, ms]) => ({ nombre: nombreDe.get(k), actas: ms.map(m => m.acta), cliente: ms[0].cliente_nombre }));
  const filas = [...grupos].map(([k, ms], i) => {
    const abierto = est.gruposAbiertos.has(k);
    const nombre = nombreDe.get(k);
    const clases = [...new Set(ms.map(m => m.clase).filter(c => c != null))].sort((a, b) => a - b).join(", ");
    const conOpo = ms.filter(m => m.tuvo_oposicion && !["Concedida", "Denegada"].includes(m.estado_tramite)).length;
    const alertas = ms.reduce((t, m) => t + (Number(m.alertas_abiertas) || 0), 0);
    const cab = `<tr class="mk-grupo${abierto ? " abierto" : ""}" data-grupo="${i}">
      <td class="mk-chev-td"><span class="mk-chev" aria-hidden="true">›</span></td>
      <td><span class="mk-nombre">${esc(nombre)}</span>
        ${conOpo ? ` <span class="cl-tag aviso" title="Tiene oposición o vista sin resolver">⚖ ${conOpo}</span>` : ""}${alertas ? ` <span class="cl-tag mal" title="Alertas de vigilancia abiertas">${alertas} alerta(s)</span>` : ""}
        <button type="button" class="cl-btn sec mini" data-ficha="${i}" title="Abrir la ficha de la marca: expedientes, clases, plazos, vigilancia e historial">Abrir ficha</button>
        <button type="button" class="cl-btn peligro mini mk-eliminar" data-eliminar-grupo="${i}" title="Sacar de la cartera ${ms.length === 1 ? "esta acta" : "las " + ms.length + " actas de esta marca"} (el cliente queda)" aria-label="Eliminar marca">🗑</button></td>
      <td class="mk-exp">📄 <strong>${ms.length}</strong> expediente${ms.length === 1 ? "" : "s"}</td>
      <td>${esc(clases || "—")}</td>
      <td>${esc(ms[0].cliente_nombre)}${ms[0].cliente_referido ? "<br>" + tagReferido(ms[0].cliente_referido) : ""}</td>
      <td>${ubicacionGrupoHtml(ms)}</td></tr>`;
    const filasActas = ms.map(m => `<tr>
        <td><a class="link-acta mk-acta" href="javascript:void(0)" data-abrir="${esc(m.acta)}" title="Abrir el expediente completo en INPI">${esc(m.acta)} ↗</a></td>
        <td class="mk-den">${logoMarca(m)}${esc(m.denominacion || (m.tipo === "F" ? "(figurativa, sin texto)" : "(pendiente)"))}</td>
        <td><strong>${esc(m.clase ?? "")}</strong></td>
        <td>${esc(tipoLegible(m.tipo))}</td>
        <td>${tagEstadoMarca(m)}${m.tuvo_oposicion && !["Concedida", "Denegada"].includes(m.estado_tramite) ? ' <span class="cl-tag aviso">⚖ oposición / vista</span>' : ""}${m.ubicacion_actual && !["Concedida", "Denegada"].includes(m.estado_tramite) ? `<br><small class="mk-ubic" title="UBICACIÓN ACTUAL del expediente en INPI${m.ubicacion_fecha ? " desde el " + crmFecha(m.ubicacion_fecha) : ""}">📍 ${esc(m.ubicacion_actual)}</small>` : ""}</td>
        <td>${m.fecha_presentacion ? crmFecha(m.fecha_presentacion) : "—"}</td>
        <td>${m.fecha_vencimiento_marca ? crmFecha(m.fecha_vencimiento_marca) : "—"}</td>
        <td><small>${esc(m.agente || (m.matricula_agente ? "matrícula " + m.matricula_agente : "—"))}</small></td>
        <td>${m.vigilar ? '<span class="cl-tag ok">Vigilada</span>' : '<span class="cl-tag">No</span>'}</td>
        <td><a class="link-acta" href="javascript:void(0)" data-ver-cliente="${m.cliente_id}">Ver cliente →</a><br><a class="link-acta" href="javascript:void(0)" data-agrupar="${esc(m.acta)}" data-nombre="${esc(m.grupo_marca || nombre)}" title="Elegir a qué grupo de marcas pertenece esta acta">Agrupar…</a><br><a class="link-acta mk-eliminar-acta" href="javascript:void(0)" data-eliminar-acta="${esc(m.acta)}" data-nombre="${esc(m.denominacion || nombre)}" title="Sacar esta acta de la cartera (el cliente queda)">Eliminar</a></td></tr>`).join("");
    const det = `<tr class="mk-detalle" ${abierto ? "" : "hidden"}><td colspan="6">
      <div class="mk-sub-wrap"><table class="mk-sub"><colgroup><col style="width:104px"><col><col style="width:50px"><col style="width:104px"><col style="width:150px"><col style="width:96px"><col style="width:96px"><col style="width:120px"><col style="width:84px"><col style="width:96px"></colgroup><thead><tr><th>Acta</th><th>Denominación</th><th>Clase</th><th>Tipo</th><th>Estado</th><th>Presentación</th><th>Vencimiento</th><th>Agente</th><th>Vigilancia</th><th></th></tr></thead>
      <tbody>${filasActas}</tbody></table></div></td></tr>`;
    return cab + det;
  }).join("");
  return `<div class="mk-barra"><span class="cl-pie" style="margin:0">${grupos.size} marca(s) · ${marcas.length} expediente(s)</span>
      <span><button type="button" class="cl-btn sec mini" id="mk-expandir">Expandir todo</button> <button type="button" class="cl-btn sec mini" id="mk-contraer">Contraer todo</button></span></div>
    <div class="mk-tabla-wrap"><table class="mk-tabla"><colgroup><col style="width:28px"><col><col style="width:112px"><col style="width:92px"><col style="width:17%"><col style="width:17%"></colgroup><thead><tr><th></th><th>Marca</th><th>Expedientes</th><th>Clases</th><th>Cliente</th><th>Último movimiento INPI</th></tr></thead>
    <tbody>${filas}</tbody></table></div>
    <p class="cl-pie">Un click en una marca muestra sus actas. El número de acta abre el expediente en INPI y «Ver cliente» abre la ficha del cliente.</p>`;
}

function enlazarMarcasAgrupadas(tabla) {
  const fijar = (tr, abrir) => {
    tr.classList.toggle("abierto", abrir);
    tr.nextElementSibling.hidden = !abrir;
    const k = est.clavesGrupos[+tr.dataset.grupo];
    if (abrir) est.gruposAbiertos.add(k); else est.gruposAbiertos.delete(k);
  };
  tabla.querySelectorAll("tr.mk-grupo").forEach(tr => tr.addEventListener("click", () => fijar(tr, !tr.classList.contains("abierto"))));
  tabla.querySelectorAll("[data-ficha]").forEach(b => b.addEventListener("click", ev => {
    ev.stopPropagation();
    const f = est.fichasGrupos[+b.dataset.ficha];
    abrirFichaMarca(f.nombre, f.actas);
  }));
  $("mk-expandir").addEventListener("click", () => tabla.querySelectorAll("tr.mk-grupo").forEach(tr => fijar(tr, true)));
  $("mk-contraer").addEventListener("click", () => tabla.querySelectorAll("tr.mk-grupo").forEach(tr => fijar(tr, false)));
}

/* ── Modal ──────────────────────────────────────────────────────── */
// URL interna de la ficha: /clientes?cliente=ID (con la vista actual si no es "marcas")
function urlCliente(id) {
  const p = new URLSearchParams();
  if (est.vista && est.vista !== "marcas") p.set("vista", est.vista);
  if (id) p.set("cliente", id);
  const q = p.toString();
  return q ? `/clientes?${q}` : "/clientes";
}
const EMBEBIDO = document.documentElement.classList.contains("embebido");
function cerrarModal() {
  if (EMBEBIDO) { window.parent.postMessage({ tipo: "panel-cerrar-cliente" }, location.origin); return; }
  $("modal-cliente").classList.remove("abierto"); est.clienteAbierto = null;
  history.replaceState(null, "", urlCliente(null));
}
$("modal-cliente").addEventListener("click", cerrarModal);
document.querySelector("#modal-cliente .modal-cerrar").addEventListener("click", cerrarModal);
document.addEventListener("keydown", ev => { if (ev.key === "Escape") cerrarModal(); });

function camposClienteHtml(c = {}, { sinNotas = false } = {}) {
  const origenes = Object.entries(est.origenes).map(([k, v]) => `<option value="${k}" ${k === (c.origen || "cartera") ? "selected" : ""}>${esc(v)}</option>`).join("");
  return `
    <label>Nombre o razón social<input name="nombre" value="${esc(c.nombre || "")}" required></label>
    <label>CUIT<input name="cuit" value="${esc(c.cuit || "")}" placeholder="11 dígitos"></label>
    <label>Email<input name="email" type="email" value="${esc(c.email || "")}"></label>
    <label>Teléfono<input name="telefono" value="${esc(c.telefono || "")}"></label>
    <label>Persona de contacto<input name="contacto" value="${esc(c.contacto || "")}"></label>
    <label>Origen<select name="origen">${origenes}</select></label>
    <label class="cl-referido">¿Quién es el referido? (se muestra como tag)<input name="referido" list="lista-referidos" value="${esc(c.referido || "")}" placeholder="ej.: KOM, agencia de marketing, diseñador…" maxlength="120" autocomplete="off"></label>
    <datalist id="lista-referidos">${(est.referidos || []).map(r => `<option value="${esc(r)}">`).join("")}</datalist>
    <label>Tipo de persona<select name="tipo_persona"><option value="">—</option>${Object.entries(est.tiposPersona).map(([k, v]) => `<option value="${k}" ${k === c.tipo_persona ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
    <details class="cl-mas ancho" ${CAMPOS_EXTRA.some(([k]) => c[k]) ? "open" : ""}><summary>Datos para el trámite (DNI, domicilio, estado civil…)</summary>
      <div class="cl-form">${CAMPOS_EXTRA.map(([k, t]) => `<label>${t}<input name="${k}" value="${esc(c[k] || "")}"></label>`).join("")}</div></details>
    ${sinNotas ? "" : `<label class="ancho">Notas internas<textarea name="notas" rows="2">${esc(c.notas || "")}</textarea></label>`}`;
}

// Datos que completa el cliente en el formulario web (también editables a mano).
const CAMPOS_EXTRA = [
  ["condicion_fiscal", "Condición fiscal ante ARCA"], ["dni", "DNI"], ["sexo", "Sexo (Masculino / Femenino / Otro)"], ["nacionalidad", "Nacionalidad"], ["domicilio", "Domicilio"], ["localidad", "Localidad"],
  ["provincia", "Provincia"], ["codigo_postal", "Código postal"], ["domicilio_comercial", "Domicilio comercial"],
  ["estado_civil", "Estado civil"], ["conyuge_nombre", "Cónyuge (nombre y apellido)"], ["conyuge_dni", "DNI del cónyuge"],
  ["firmante_nombre", "Firmante (persona jurídica)"], ["firmante_cargo", "Cargo del firmante"],
  ["porcentaje_titularidad", "% de titularidad del titular 1 (si hay varios)"],
];

// Al elegir Origen «Referido» se pide quién es: lleva el cursor al campo del nombre.
document.addEventListener("change", ev => {
  const sel = ev.target;
  if (!sel || sel.name !== "origen" || !sel.form) return;
  const campo = sel.form.elements.referido;
  if (!campo) return;
  campo.closest("label").classList.toggle("destacado", sel.value === "referido" && !campo.value.trim());
  if (sel.value === "referido" && !campo.value.trim()) campo.focus();
});

function leerCampos(form, conActivo = false) {
  const f = form.elements;
  const v = {
    nombre: f.nombre.value.trim(), cuit: f.cuit.value.trim() || null, email: f.email.value.trim() || null,
    telefono: f.telefono.value.trim() || null, contacto: f.contacto.value.trim() || null,
    origen: f.origen.value,
    referido: f.referido.value.trim() || null,
    tipo_persona: f.tipo_persona.value || null,
  };
  CAMPOS_EXTRA.forEach(([k]) => { v[k] = f[k].value.trim() || null; });
  if (f.notas) v.notas = f.notas.value.trim() || null;   // en la ficha las notas van al Historial (27/11/2026)
  if (conActivo && f.activo) v.activo = f.activo.checked;
  return v;
}

async function asegurarOrigenes() {
  if (!Object.keys(est.origenes).length || !est.referidos) {
    const r = await api("/api/clientes?activos=true");
    est.origenes = r.origenes; est.referidos = r.referidos || [];
  }
}

async function abrirModalNuevoCliente(precarga = {}, alCrear = null) {
  await asegurarOrigenes();
  $("modal-cliente").classList.add("abierto");
  $("modal-cliente-contenido").innerHTML = `
    <div class="cl-ficha"><h3>Nuevo cliente</h3>
      <form class="cl-form" id="form-nuevo">${camposClienteHtml(precarga)}</form>
      <div class="cl-acciones"><button type="button" class="cl-btn" id="nuevo-guardar">Crear cliente</button>
        <span class="cl-estado" id="nuevo-estado"></span></div>
      <p class="crm-nota">Después de crearlo vas a poder sumarle marcas por número de acta o buscándolas por CUIT.</p></div>`;
  $("nuevo-guardar").addEventListener("click", async () => {
    $("nuevo-estado").textContent = "Guardando…";
    try {
      const r = await apiJson("/api/clientes", "POST", leerCampos($("form-nuevo")));
      cargarResumen();
      if (alCrear) return alCrear(r.cliente);
      pintarClientes();
      abrirCliente(r.cliente.id);
    } catch (e) { $("nuevo-estado").textContent = e.message; $("nuevo-estado").className = "cl-estado mal"; }
  });
}

async function abrirCliente(id) {
  est.clienteAbierto = id;
  history.replaceState(null, "", urlCliente(id));
  $("modal-cliente").classList.add("abierto");
  const cont = $("modal-cliente-contenido");
  if (!cont.querySelector(".cl-ficha") || cont.dataset.id !== String(id)) cont.innerHTML = '<p class="crm-cargando">Cargando…</p>';
  cont.dataset.id = id;
  let d;
  try {
    d = await api(`/api/clientes/${id}`);
  } catch (e) { cont.innerHTML = `<p class="crm-error">No se pudo cargar el cliente (${esc(e.message)}).</p>`; return; }
  // 11/12/2026: un cliente sin marcas pero con CUIT (propio o de su formulario): se suman solas las de INPI.
  est.cuitBuscado = est.cuitBuscado || new Set();
  if (!d.marcas.length && !est.cuitBuscado.has(id) && cuitParaBuscar(d.cliente, d)) {
    est.cuitBuscado.add(id);
    cont.innerHTML = '<p class="crm-cargando">Buscando sus marcas en INPI con su CUIT…</p>';
    try {
      const r = await api(`/api/clientes/${id}/sumar-por-cuit`, { method: "POST" });
      if (r.sumadas?.length) { d = await api(`/api/clientes/${id}`); mostrarAviso?.(`Se sumaron ${r.sumadas.length} marca(s) de INPI con su CUIT.`); }
    } catch (_) { /* sigue igual */ }
  }
  est.origenes = d.origenes; est.estadosAlerta = d.estados_alerta; est.referidos = d.referidos || [];
  if (d.tipos_persona) est.tiposPersona = d.tipos_persona;
  const c = d.cliente;
  const scroll = cont.parentElement.scrollTop;
  if (est.clienteTabId !== id) { est.clienteTab = "resumen"; est.clienteTabId = id; }
  if (est.clienteTab === "alertas") est.clienteTab = "vigilancia";
  if (est.clienteTab === "novedades") est.clienteTab = "historial";
  if (["poderes", "informes", "formularios"].includes(est.clienteTab)) est.clienteTab = "documentos";   // Novedades quedó dentro de Historial   // la solapa Alertas quedó dentro de Vigilancia

  const marcasHtml = d.marcas.length ? `
    <div style="overflow-x:auto"><table class="cl-tabla cl-marcas"><thead><tr><th>Acta</th><th>Marca</th><th>Clase</th><th>Estado</th><th>Agente</th><th>Vigilancia</th><th></th></tr></thead><tbody>
    ${d.marcas.map(m => `<tr data-acta="${esc(m.acta)}">
      <td><a class="link-acta" href="javascript:void(0)" data-abrir="${esc(m.acta)}">${esc(m.acta)} ↗</a></td>
      <td>${logoMarca(m)}<strong>${esc(m.denominacion || (m.tipo === "F" ? "(figurativa, sin texto)" : "(pendiente)"))}</strong><br><small class="crm-gris">${esc(tipoLegible(m.tipo))}${m.fecha_presentacion ? " · presentada " + crmFecha(m.fecha_presentacion) : ""}${m.fecha_vencimiento_marca ? " · vence " + crmFecha(m.fecha_vencimiento_marca) : ""}</small>
        ${c.referido ? "<br>" + tagReferido(c.referido) : ""}${m.tuvo_oposicion ? '<br><span class="cl-tag aviso">⚖ oposición / vista</span>' : ""}${m.ubicacion_actual && !["Concedida", "Denegada"].includes(m.estado_tramite) ? `<br><small class="mk-ubic" title="UBICACIÓN ACTUAL del expediente en INPI">📍 ${esc(m.ubicacion_actual)}${m.ubicacion_fecha ? " (desde el " + crmFecha(m.ubicacion_fecha) + ")" : ""}</small>` : m.ultimo_movimiento ? `<br><small class="crm-gris">Últ. mov.: ${esc(m.ultimo_movimiento)}${m.ultimo_movimiento_fecha ? " (" + crmFecha(m.ultimo_movimiento_fecha) + ")" : ""}</small>` : ""}
        ${m.error_consulta ? `<br><small class="crm-error" style="padding:0">${esc(m.error_consulta)}</small>` : ""}</td>
      <td>${esc(m.clase ?? "")}</td>
      <td>${tagEstadoMarca(m)}</td>
      <td><small>${esc(m.agente || (m.matricula_agente ? "matrícula " + m.matricula_agente : m.caracter || "—"))}</small></td>
      <td><button type="button" class="cl-vig-estado" data-ir-vigilancia title="Se cambia en la solapa Vigilancia">${m.vigilar ? '<span class="cl-tag">👁 Vigilamos</span>' : '<span class="cl-tag apagado">No vigilamos</span>'}${m.vigilancia_paga ? ' <span class="cl-tag ok">Paga</span>' : ""}${m.alertas_abiertas ? ` <span class="cl-tag mal">${m.alertas_abiertas}</span>` : ""}</button></td>
      <td style="white-space:nowrap"><button type="button" class="cl-btn sec mini" data-accion="ficha" title="Abrir la ficha de la marca (con todos sus expedientes)">Ficha</button>
        <button type="button" class="cl-btn sec mini" data-accion="actualizar" title="Volver a consultar el expediente en INPI">↻</button>
        <button type="button" class="cl-btn sec mini" data-accion="mover">Mover</button>
        <button type="button" class="cl-btn peligro mini" data-accion="sacar">Sacar</button></td>
    </tr>`).join("")}</tbody></table></div>` : '<p class="crm-gris">Todavía no hay marcas cargadas.</p>';

  const plazoLi = p => `
      <li class="crm-plazo crm-urg-${p.urgencia} ${p.trabajo_id ? "cl-plazo-trabajo" : ""}" ${p.trabajo_id ? `data-ir-trabajo="${p.trabajo_id}" title="Abrir el trabajo en Seguimientos"` : ""}><span class="crm-plazo-fecha">${crmFecha(p.fecha)}<small>${crmUrgencia(p)}</small></span>
        <span class="crm-plazo-texto"><strong>${esc(p.titulo)}</strong>${p.acta || p.trabajo_id ? ` · ${esc(p.marca)}${p.acta ? ` (acta ${esc(p.acta)}${p.clase ? `, clase ${esc(p.clase)}` : ""})` : ""}` : ""}
        ${p.detalle ? `<br><small class="crm-gris">${esc(p.detalle)}</small>` : ""}</span></li>`;
  const plazosHtml = d.plazos.length ? `<ul class="crm-plazos">${d.plazos.map(plazoLi).join("")}</ul>
      <p class="crm-nota">Fechas orientativas calculadas por el sistema: confirmar siempre en el expediente.</p>` : '<p class="crm-gris">Sin plazos a la vista.</p>';

  const novedadesHtml = d.novedades.length ? `<ul class="cl-lista-simple">${d.novedades.map(n => `
      <li><span class="crm-gris">${fmtFechaHora(n.detectado_en)}</span> · acta ${esc(n.acta)} · ${esc(n.texto)}</li>`).join("")}</ul>` : '<p class="crm-gris">Sin novedades detectadas todavía.</p>';

  const alertasAbiertas = d.alertas.filter(a => ["nueva", "monitorear", "oponer"].includes(a.estado)).length;
  const trabActivos = (d.trabajos || []).filter(t => t.estado === "activo").length;
  const tabsCli = [["resumen", "Resumen"], ["trabajos", "Trabajos", trabActivos], ["documentos", "Documentos", (d.poderes || []).length + (d.informes || []).length + (d.formularios || []).length],
    ["marcas", "Marcas", d.marcas.length], ["vigilancia", "Vigilancia", alertasAbiertas], ["plazos", "Plazos", d.plazos.length],
    ["historial", "Historial", (d.historial || []).filter(h => h.tipo === "nota").length], ["datos", "Datos"]];

  cont.innerHTML = `
    <div class="cl-ficha">
      <h3>${esc(c.nombre)} ${c.vigilancia_contratada ? '<span class="cl-tag ok">Vigilancia contratada</span>' : '<span class="cl-tag">Vigilancia interna</span>'}${c.activo ? "" : ' <span class="cl-tag">inactivo</span>'}${c.referido ? " " + tagReferido(c.referido) : ""}</h3>
      <div class="crm-gris">Cargado el ${crmFecha(c.alta_en)}${c.alta_por ? " por " + esc(c.alta_por) : ""}${c.clave_crm ? ` · <a href="/titular/${encodeURIComponent(c.clave_crm)}" target="_blank">ver como lead ↗</a>` : ""}</div>
      ${(d.duplicados || []).map(o => `<div class="cl-dup">⚠ Parece el mismo cliente que <b>${esc(o.nombre)}</b> (${esc(o.motivos.join(" y "))}${o.cuit ? ` · CUIT ${esc(o.cuit)}` : ""} · ${o.marcas} marca${o.marcas === 1 ? "" : "s"}).
        <span class="cl-dup-acc"><a href="/clientes?vista=clientes&cliente=${o.id}" class="cl-link">ver</a>
        <button type="button" class="cl-btn" data-unir-dup="${o.id}" data-unir-nombre="${esc(o.nombre)}" data-unir-marcas="${o.marcas}" title="Pasa las marcas, los trabajos, las notas, los formularios y todo lo demás de «${esc(o.nombre)}» a este cliente, y lo borra">🔗 Unir a este</button></span></div>`).join("")}

      <div class="fm-tabs" role="tablist">${tabsCli.map(([k, t, n]) => `<button type="button" role="tab" data-ctab="${k}" class="${est.clienteTab === k ? "activa" : ""}">${t}${n ? ` <span class="fm-n">${n}</span>` : ""}</button>`).join("")}</div>

      <div data-cpanel="datos" ${est.clienteTab === "datos" ? "" : "hidden"}>
      <form class="cl-form" id="form-cliente">${camposClienteHtml(c, { sinNotas: true })}
        <label class="check"><input type="checkbox" name="activo" ${c.activo ? "checked" : ""}> Cliente activo (los inactivos no se vigilan)</label></form>
      <div class="cl-acciones">
        <button type="button" class="cl-btn" id="cli-guardar">Guardar datos</button>
        <button type="button" class="cl-btn sec" id="cli-poder-btn">📄 Generar poder para firmar</button>
        <button type="button" class="cl-btn sec" id="cli-unir" title="Pasa las marcas y todo lo demás de otro cliente duplicado a este, y borra el duplicado">🔗 Unir otro cliente a este</button>
        <button type="button" class="cl-btn peligro" id="cli-borrar">Borrar cliente</button>
        <span class="cl-estado" id="cli-estado"></span></div>
      </div>

      <div data-cpanel="resumen" ${est.clienteTab === "resumen" ? "" : "hidden"}>${htmlResumenCliente(d, plazoLi)}</div>

      <div data-cpanel="trabajos" ${est.clienteTab === "trabajos" ? "" : "hidden"}>
        <div class="cl-acciones" style="margin-top:12px"><button type="button" class="cl-btn" id="cli-nuevo-trabajo">＋ Nuevo trabajo</button>
          <span class="crm-gris">Los trabajos se siguen en <a href="/seguimientos" target="_top">Seguimientos</a>; un clic en uno abre su ficha.</span></div>
        ${htmlTrabajos(d.trabajos, d.servicios_trabajo) || '<p class="crm-gris">Este cliente no tiene trabajos en Seguimientos.</p>'}
      </div>

      <div data-cpanel="documentos" ${est.clienteTab === "documentos" ? "" : "hidden"}>
      <nav class="cl-doc-indice">Ir a: <a href="#cli-sec-poderes">Poderes y escritos</a> · <a href="#cli-sec-informes">Informes</a> · <a href="#cli-sec-formularios">Formularios</a></nav>
      <h4 class="cl-doc-sec" id="cli-sec-poderes">Poderes y escritos</h4>
        <div class="cl-acciones" style="margin-top:12px"><button type="button" class="cl-btn" id="cli-poder-btn2">📄 Generar poder para firmar</button>
          <button type="button" class="cl-btn" id="cli-poder-simple-btn" title="Poder acotado a marcas (INPI y negociaciones), para persona humana">📄 Poder simple marcas</button>
          <button type="button" class="cl-btn" id="cli-toma-btn">📑 Generar toma de intervención</button>
          <button type="button" class="cl-btn" id="cli-desiste-btn" title="Escrito para desistir de la solicitud de registro de una marca ante el INPI">🚫 Desiste</button></div>
        <div class="cl-caja" id="cli-poder" hidden style="margin-top:10px"></div>
        <div class="cl-caja" id="cli-poder-simple" hidden style="margin-top:10px"></div>
        <div class="cl-caja" id="cli-toma" hidden style="margin-top:10px"></div>
        <div class="cl-caja" id="cli-desiste" hidden style="margin-top:10px"></div>
        <div id="cli-poderes-lista">${d.poderes && d.poderes.length ? "<h4>Poderes generados</h4>" + htmlPoderes(d.poderes) : '<p class="crm-gris">Todavía no se generó ningún poder.</p>'}</div>

      <h4 class="cl-doc-sec" id="cli-sec-informes">Informes</h4>
        <div class="cl-acciones" style="margin-top:12px"><button type="button" class="cl-btn" id="cli-inf-btn">📄 Generar informe de viabilidad marcaria</button>
          <button type="button" class="cl-btn sec" id="cli-iai-btn">🧠 Adjuntar informe IA interno</button>
          <button type="button" class="cl-btn sec" id="cli-iop-btn" title="El JSON que entrega la skill revisador-de-oposiciones">⚖️ Cargar informe de oposición IA</button>
          <button type="button" class="cl-btn sec" id="cli-ivi-btn" title="El JSON que entrega la skill respondervistas (vista de fondo del INPI)">👁 Cargar informe de vista IA</button></div>
        <div class="cl-caja" id="cli-inf" hidden style="margin-top:10px"></div>
        <div class="cl-caja" id="cli-iai" hidden style="margin-top:10px"></div>
        <div id="cli-informes-lista">${htmlInformes(d.informes)}</div>

      <h4 class="cl-doc-sec" id="cli-sec-formularios">Formularios</h4>
        ${d.formularios && d.formularios.length ? d.formularios.map(f => htmlRespuesta(f, { enFicha: true })).join("") : '<p class="crm-gris">Este cliente no completó ningún formulario.</p>'}
      </div>

      <div data-cpanel="marcas" ${est.clienteTab === "marcas" ? "" : "hidden"}>
      <h4>Sumar marcas</h4>
      <div class="cl-caja">
        <label class="crm-gris" style="display:block;margin-bottom:4px">Números de acta (uno por línea o separados por coma). Se consulta cada uno en INPI y se cargan todos los datos.</label>
        <textarea id="cli-actas" rows="2" placeholder="ej. 3456789, 3456790"></textarea>
        <div class="cl-acciones"><button type="button" class="cl-btn" id="cli-sumar">Sumar actas</button>
          <button type="button" class="cl-btn sec" id="cli-buscar-toggle" data-cuit="${esc(cuitParaBuscar(c, d))}">${cuitParaBuscar(c, d) ? `Sumar marcas con el mismo CUIT (${esc(cuitParaBuscar(c, d))})` : "Buscar por CUIT o titular en INPI"}</button>
          <span class="cl-estado" id="cli-sumar-estado"></span></div>
        <div id="cli-buscar" hidden style="margin-top:10px">
          <div class="cl-barra" style="padding:0"><label>CUIT<input id="bt-cuit" value="${esc(cuitParaBuscar(c, d))}"></label>
            <label>o nombre del titular<input id="bt-titular" placeholder="ej. komunikacion"></label>
            <button type="button" class="cl-btn" id="bt-ir">Buscar</button></div>
          <div id="bt-res" class="cl-res-ws"></div></div>
      </div>

      <h4>Marcas en cartera (${d.marcas.length})</h4>
      ${marcasHtml}
      </div>

      <div data-cpanel="plazos" ${est.clienteTab === "plazos" ? "" : "hidden"}><div style="margin-top:12px">${plazosHtml}</div></div>

      <div data-cpanel="vigilancia" ${est.clienteTab === "vigilancia" ? "" : "hidden"}>${htmlVigilanciaCliente(d)}
        <h4>Alertas${alertasAbiertas ? ` (${alertasAbiertas} abiertas)` : ""}</h4>
        ${d.alertas.length ? d.alertas.slice(0, 30).map(a => htmlAlerta(a, { sinCliente: true })).join("") : '<p class="crm-gris">Sin alertas.</p>'}</div>

      <div data-cpanel="historial" ${est.clienteTab === "historial" ? "" : "hidden"}>${htmlHistorialCliente(d)}</div>
    </div>`;
  cont.parentElement.scrollTop = scroll;
  conectarRespuestas(cont, () => abrirCliente(id));
  const irTab = k => {
    if (["poderes", "informes", "formularios"].includes(k)) {   // quedaron dentro de Documentos (27/11/2026)
      const sec = k === "poderes" ? "cli-sec-poderes" : k === "informes" ? "cli-sec-informes" : "cli-sec-formularios";
      k = "documentos"; setTimeout(() => { const el = document.getElementById(sec); if (el) el.scrollIntoView({ block: "start" }); }, 0);
    }
    est.clienteTab = k;
    cont.querySelectorAll("[data-ctab]").forEach(b => b.classList.toggle("activa", b.dataset.ctab === k));
    cont.querySelectorAll("[data-cpanel]").forEach(p => { p.hidden = p.dataset.cpanel !== k; });
  };
  cont.querySelectorAll("[data-ctab]").forEach(b => b.addEventListener("click", () => irTab(b.dataset.ctab)));
  const abrirPoder = () => { irTab("poderes"); if ($("cli-poder").hidden) abrirGeneradorPoder(id); };
  $("cli-poder-btn").addEventListener("click", abrirPoder);
  $("cli-poder-btn2").addEventListener("click", abrirPoder);
  $("cli-poder-simple-btn").addEventListener("click", () => abrirGeneradorPoderSimple(id));
  $("cli-toma-btn").addEventListener("click", () => abrirGeneradorToma(id));
  $("cli-desiste-btn").addEventListener("click", () => abrirGeneradorDesiste(id));
  $("cli-inf-btn").addEventListener("click", () => abrirCajaInforme(id, "cliente"));
  $("cli-iai-btn").addEventListener("click", () => abrirCajaInforme(id, "interno"));
  // Informe Oposición IA: diálogo compartido con Más → Informes (informes_comun.js), con el cliente ya elegido.
  $("cli-iop-btn").addEventListener("click", () => ixNuevoInforme({
    destino: { tipo: "cliente", cliente_id: id, nombre: c.nombre }, fijo: true, solo: "oposicion",
    alTerminar: () => recargarInformes(id),
  }));
  // Informe Vista IA (vista de fondo del INPI): mismo diálogo, con el cliente ya elegido.
  $("cli-ivi-btn").addEventListener("click", () => ixNuevoInforme({
    destino: { tipo: "cliente", cliente_id: id, nombre: c.nombre }, fijo: true, solo: "vista",
    alTerminar: () => recargarInformes(id),
  }));
  conectarPoderes(id);
  conectarInformes(id);
  conectarFichaCliente(cont, d);
  conectarVigilanciaCliente(cont, d, irTab);
  conectarHistorialCliente(cont, d);
  cont.querySelectorAll("[data-ir-trabajo]").forEach(b => b.addEventListener("click", () => irATrabajo(b.dataset.irTrabajo)));
  $("cli-nuevo-trabajo").addEventListener("click", () => nuevoTrabajoPara(c));
  // Resumen: accesos a las otras solapas y acciones rápidas
  cont.querySelectorAll("[data-ir-tab]").forEach(b => b.addEventListener("click", () => irTab(b.dataset.irTab)));
  if (window.fuBoton && $("cli-followup")) fuBoton($("cli-followup"), { cliente_id: c.id || id });
  cont.querySelectorAll("[data-res-accion]").forEach(b => b.addEventListener("click", () => {
    const a = b.dataset.resAccion;
    if (a === "trabajo") return nuevoTrabajoPara(c);
    if (a === "followup" && window.fuDialogo) {   // 30/11/2026: follow-up de una llamada espontánea
      return fuDialogo({ cliente_id: c.id || id, quien: c.nombre, marcas: [...new Set(d.marcas.map(m => m.denominacion).filter(Boolean))],
        alListo: () => { fuBoton($("cli-followup"), { cliente_id: c.id || id }); if (enSeguimientos()) window.top.postMessage({ tipo: "panel-followup" }, location.origin); } });
    }
    if (a === "mail" && window.Plantillas) {
      const activos = (d.trabajos || []).filter(t => t.estado === "activo");
      const t = activos.length === 1 ? activos[0] : null;   // con un solo trabajo abierto, la plantilla sale de ese servicio
      const nombres = [...new Set(d.marcas.map(m => m.denominacion).filter(Boolean))];
      return Plantillas.abrir({ titulo: c.nombre, servicio: t ? t.servicio : "", etapa: t ? t.etapa : undefined,
        nombre: c.contacto || c.nombre, email: c.email, telefono: c.telefono, marca: t ? t.marca : (nombres.length === 1 ? nombres[0] : ""),
        acta: t ? t.acta : "", clases: [...new Set(d.marcas.map(m => m.clase).filter(x => x != null))].join(", ") });
    }
    if (a === "poder") { irTab("poderes"); if ($("cli-poder").hidden) abrirGeneradorPoder(id); }
    if (a === "toma") { irTab("poderes"); if ($("cli-toma").hidden) abrirGeneradorToma(id); }
    if (a === "desiste") { irTab("poderes"); if ($("cli-desiste").hidden) abrirGeneradorDesiste(id); }
    if (a === "informe") irTab("informes");
  }));
  cont.querySelectorAll("[data-copiar-dato]").forEach(b => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.copiarDato); const t = b.textContent; b.textContent = "✓"; setTimeout(() => { b.textContent = t; }, 1000); } catch (_) {}
  }));
}

// ── Solapa Resumen (27/11/2026): la entrada de la ficha. Cómo está el cliente de un vistazo: contacto, trabajos en
// curso, próximos vencimientos (de los trabajos y de la cartera, juntos), últimos movimientos del INPI y vigilancia.
function htmlResumenCliente(d, plazoLi) {
  const c = d.cliente;
  const dato = (etq, v) => v ? `<span class="cl-res-dato"><small>${etq}</small>${esc(v)} <button type="button" class="cl-copiar" data-copiar-dato="${esc(v)}" title="Copiar">⧉</button></span>` : "";
  const activos = (d.trabajos || []).filter(t => t.estado === "activo");
  const proximos = d.plazos.filter(p => p.dias >= -30).slice(0, 6);
  const nV = d.marcas.filter(m => m.vigilar).length, nP = d.marcas.filter(m => m.vigilancia_paga).length;
  const abiertas = d.alertas.filter(a => ["nueva", "monitorear", "oponer"].includes(a.estado)).length;
  const notas = (d.historial || []).filter(h => h.tipo === "nota");
  return `
    <div class="cl-res-contacto">${dato("CUIT", c.cuit)}${dato("Email", c.email)}${dato("Teléfono", c.telefono)}${dato("Contacto", c.contacto)}
      ${!c.cuit && !c.email && !c.telefono ? '<span class="crm-gris">Sin datos de contacto: cargalos en <button type="button" class="cl-link" data-ir-tab="datos">Datos</button>.</span>' : ""}</div>
    <div class="cl-res-acciones">
      <button type="button" class="cl-btn" data-res-accion="trabajo">＋ Nuevo trabajo</button>
      <button type="button" class="cl-btn sec" data-res-accion="mail" title="Armar un mail o WhatsApp con una plantilla y los datos del cliente">✉️ Mail</button>
      <button type="button" class="cl-btn sec" data-res-accion="followup" id="cli-followup" title="Después de una llamada que no está en el Calendario: crea la tarjeta en Seguimientos → Follow ups">📞 Crear follow-up</button>
      <button type="button" class="cl-btn sec" data-res-accion="poder">📄 Poder</button>
      <button type="button" class="cl-btn sec" data-res-accion="toma">📑 Toma de intervención</button>
      <button type="button" class="cl-btn sec" data-res-accion="desiste">🚫 Desiste</button>
      <button type="button" class="cl-btn sec" data-res-accion="informe">📄 Informes</button>
    </div>
    ${(d.formularios || []).length ? `<div class="cl-res-forms">📝 ${d.formularios.slice(0, 3).map(f => `Formulario ${f.tipo_persona === "juridica" ? "de persona jurídica" : f.tipo_persona === "fisica" ? "de persona física" : ""} recibido el ${fmtFechaHora(f.recibido_en)}${f.archivos.length ? ` · 📎 ${f.archivos.length}` : ""}${f.estado === "nueva" ? " · <b>sin revisar</b>" : ""}${f.otro_cliente_id ? ` · <span class="cl-res-forms-otro">⚠ quedó en otro cliente (${esc(f.otro_cliente_nombre || "#" + f.otro_cliente_id)})</span>` : ""}`).join("<br>")}
      <button type="button" class="cl-link" data-ir-tab="formularios">ver →</button></div>` : ""}
    <div class="cl-res-grid">
      <section class="cl-res-caja ancho"><h4>Trabajos en curso <button type="button" class="cl-link" data-ir-tab="trabajos">ver todos →</button></h4>
        ${htmlTrabajos(activos, d.servicios_trabajo) || '<p class="crm-gris">Ningún trabajo abierto en Seguimientos.</p>'}</section>
      <section class="cl-res-caja"><h4>Próximos vencimientos <button type="button" class="cl-link" data-ir-tab="plazos">ver todos →</button></h4>
        ${proximos.length ? `<ul class="crm-plazos">${proximos.map(plazoLi).join("")}</ul>` : '<p class="crm-gris">Nada a la vista.</p>'}</section>
      <section class="cl-res-caja"><h4>Últimos movimientos del INPI <button type="button" class="cl-link" data-ir-tab="historial">ver todos →</button></h4>
        ${d.novedades.length ? `<ul class="cl-lista-simple">${d.novedades.slice(0, 5).map(n => `<li><span class="crm-gris">${fmtFechaHora(n.detectado_en)}</span> · acta ${esc(n.acta)} · ${esc(n.texto)}</li>`).join("")}</ul>` : '<p class="crm-gris">Sin novedades todavía.</p>'}</section>
      <section class="cl-res-caja"><h4>Vigilancia <button type="button" class="cl-link" data-ir-tab="vigilancia">abrir →</button></h4>
        <p style="margin:0">${d.marcas.length} marca${d.marcas.length === 1 ? "" : "s"} · vigilamos ${nV} · paga ${nP} en ${new Date().getFullYear()}${abiertas ? ` · <span class="cl-tag mal">${abiertas} alerta${abiertas === 1 ? "" : "s"} abierta${abiertas === 1 ? "" : "s"}</span>` : ""}</p></section>
      ${notas.length ? `<section class="cl-res-caja ancho"><h4>Últimas notas <button type="button" class="cl-link" data-ir-tab="historial">ver todas →</button></h4>
        <ul class="cl-hist">${notas.slice(0, 3).map(itemHistorial).join("")}</ul></section>` : ""}
    </div>`;
}

// ── Solapa Historial (27/11/2026): una sola línea de tiempo con las notas del cliente (con @menciones a la
// campanita), las notas de sus trabajos de Seguimientos y los movimientos del INPI de sus marcas. ─────────────
const HIST_TIPOS = { nota: ["📝", "Nota del cliente"], trabajo: ["💼", "Nota de un trabajo"], inpi: ["🏛", "Movimiento del INPI"] };
function textoConMenciones(t, usuarios) {
  let h = esc(t || "").replace(/\*([^*\n]+?)\*/g, "<b>$1</b>");
  const us = (usuarios || []).filter(Boolean).sort((a, b) => b.length - a.length).map(u => u.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (us.length) h = h.replace(new RegExp(`(^|[^\\w@.])@(${us.join("|")})(?![\\w@])`, "gi"), '$1<span class="cl-mencion">@$2</span>');
  return h;
}
function itemHistorial(h) {
  const [ico, nombre] = HIST_TIPOS[h.tipo] || ["•", ""];
  const cuando = h.fecha ? fmtFechaHora(h.fecha) : "";
  const donde = h.tipo === "trabajo" ? ` · <a href="javascript:void(0)" data-ir-trabajo="${h.trabajo_id}">${esc(h.marca || "trabajo")}</a> <span class="crm-gris">(${esc(h.servicio || "")})</span>`
    : h.tipo === "inpi" ? ` · acta ${esc(h.acta)}` : "";
  return `<li class="cl-hist-item t-${h.tipo}" data-tipo="${h.tipo}">
    <span class="ico" title="${nombre}">${ico}</span>
    <div><div class="cab"><span class="crm-gris">${cuando}${h.usuario ? " · " + esc(h.usuario) : ""}</span>${donde}
      ${h.tipo === "nota" ? `<button type="button" class="cl-link cl-hist-borrar" data-borrar-nota-cli="${h.id}" title="Borrar esta nota">borrar</button>` : ""}</div>
      <div class="txt">${textoConMenciones(h.texto, est.usuariosPanel)}</div></div></li>`;
}
function htmlHistorialCliente(d) {
  est.usuariosPanel = d.usuarios || [];
  const h = d.historial || [];
  const n = t => h.filter(x => x.tipo === t).length;
  return `
    <form class="cl-nota-nueva" id="cli-nota-form">
      <textarea id="cli-nota-texto" rows="2" placeholder="Agregar una nota del cliente… (@ para avisarle a alguien en su campanita)"></textarea>
      <div class="cl-menciones" id="cli-menciones" hidden></div>
      <div class="cl-acciones" style="margin-top:6px"><button type="submit" class="cl-btn">Agregar nota</button>
        <span class="crm-gris" style="font-size:12px">Cmd/Ctrl + Enter guarda · *texto* en negrita</span><span class="cl-estado" id="cli-nota-estado"></span></div>
    </form>
    <div class="cl-hist-filtros" id="cli-hist-filtros">
      <button type="button" class="activa" data-hist="">Todo (${h.length})</button>
      <button type="button" data-hist="nota">📝 Notas (${n("nota")})</button>
      <button type="button" data-hist="trabajo">💼 Trabajos (${n("trabajo")})</button>
      <button type="button" data-hist="inpi">🏛 INPI (${n("inpi")})</button>
    </div>
    ${h.length ? `<ul class="cl-hist" id="cli-hist">${h.map(itemHistorial).join("")}</ul>` : '<p class="crm-gris">Todavía no hay nada en el historial.</p>'}`;
}
function conectarHistorialCliente(cont, d) {
  const id = d.cliente.id, ta = $("cli-nota-texto"), sug = $("cli-menciones");
  const guardar = async ev => {
    ev && ev.preventDefault();
    const texto = ta.value.trim();
    if (!texto) return;
    const e = $("cli-nota-estado"); e.textContent = "Guardando…"; e.className = "cl-estado";
    try {
      const r = await apiJson(`/api/clientes/${id}/notas`, "POST", { texto });
      await abrirCliente(id);
      if (r.mencionados && r.mencionados.length) mostrarAviso(`Nota guardada. Se le avisó a ${r.mencionados.map(u => "@" + u).join(", ")} en su campanita.`);
    } catch (err) { e.textContent = err.message; e.className = "cl-estado mal"; }
  };
  $("cli-nota-form").addEventListener("submit", guardar);
  ta.addEventListener("keydown", ev => { if (ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) guardar(ev); });
  // @ autocompleta con los usuarios del panel: aparecen como botones abajo apenas se escribe «@» o «@pa».
  ta.addEventListener("input", () => {
    const antes = ta.value.slice(0, ta.selectionStart), m = antes.match(/(?:^|[^\w@.])@([\w.\-]*)$/);
    if (!m) { sug.hidden = true; return; }
    const q = m[1].toLowerCase(), lista = est.usuariosPanel;
    const opc = [...lista.filter(u => u.toLowerCase().startsWith(q)), ...lista.filter(u => !u.toLowerCase().startsWith(q) && u.toLowerCase().includes(q))];
    if (!opc.length) { sug.hidden = true; return; }
    sug.innerHTML = opc.map(u => `<button type="button" data-mencionar="${esc(u)}">@${esc(u)}</button>`).join("");
    sug.hidden = false;
    sug.querySelectorAll("[data-mencionar]").forEach(b => b.addEventListener("mousedown", ev => {
      ev.preventDefault();
      const ini = antes.length - m[1].length, resto = ta.value.slice(ta.selectionStart);
      ta.value = ta.value.slice(0, ini) + b.dataset.mencionar + " " + resto;
      const pos = ini + b.dataset.mencionar.length + 1; ta.setSelectionRange(pos, pos); ta.focus(); sug.hidden = true;
    }));
  });
  cont.querySelectorAll("[data-hist]").forEach(b => b.addEventListener("click", () => {
    cont.querySelectorAll("[data-hist]").forEach(x => x.classList.toggle("activa", x === b));
    cont.querySelectorAll("#cli-hist [data-tipo]").forEach(li => { li.hidden = !!b.dataset.hist && li.dataset.tipo !== b.dataset.hist; });
  }));
  cont.querySelectorAll("[data-borrar-nota-cli]").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("¿Borrar esta nota?")) return;
    try { await apiJson(`/api/clientes/${id}/notas/${b.dataset.borrarNotaCli}`, "DELETE"); await abrirCliente(id); } catch (e) { alert(e.message); }
  }));
}

// ── Solapa Vigilancia (27/11/2026): qué marcas vigilamos y cuáles nos paga el cliente, por separado ──────────
// «Vigilamos» = el panel compara todos los días las marcas nuevas contra esta (genera alertas). «Paga» = el cliente
// nos paga la vigilancia de esta marca (se le cobra y se le manda el informe), la vigilemos o no. El cliente figura
// con «Vigilancia contratada» si paga al menos una.
function htmlVigilanciaCliente(d) {
  const ms = d.marcas;
  if (!ms.length) return '<p class="crm-gris" style="margin-top:12px">Este cliente todavía no tiene marcas cargadas (se suman en la solapa Marcas).</p>';
  const nV = ms.filter(m => m.vigilar).length, nP = ms.filter(m => m.vigilancia_paga).length;
  const sw = (m, campo, on, titulo) => `<label class="cl-switch" title="${titulo}"><input type="checkbox" data-vig="${campo}" data-acta="${esc(m.acta)}" ${on ? "checked" : ""}><span></span></label>`;
  return `
    <p class="crm-gris" style="margin:12px 0 8px"><strong>Vigilamos</strong>: el panel compara todos los días las marcas nuevas contra esta y avisa si aparece una parecida. <strong>Paga</strong>: el cliente nos pagó la vigilancia de esta marca este año (se le cobra y se le manda el informe). Son independientes. Los otros años están en Clientes → Vigilancia → <em>Vigilancia paga por año</em>.</p>
    <div style="overflow-x:auto"><table class="cl-tabla cl-vig-tabla"><thead><tr><th>Marca</th>
      <th>Vigilamos <small class="crm-gris">${nV}/${ms.length}</small><br><span class="cl-vig-todas"><button type="button" data-vig-todas="vigilar" data-valor="1">Todas</button> · <button type="button" data-vig-todas="vigilar" data-valor="0">Ninguna</button></span></th>
      <th title="Pagó la vigilancia este año (el historial por año está en Clientes → Vigilancia)">Paga ${new Date().getFullYear()} <small class="crm-gris">${nP}/${ms.length}</small><br><span class="cl-vig-todas"><button type="button" data-vig-todas="vigilancia_paga" data-valor="1">Todas</button> · <button type="button" data-vig-todas="vigilancia_paga" data-valor="0">Ninguna</button></span></th>
      <th>Más opciones</th></tr></thead><tbody>
    ${ms.map(m => `<tr data-acta="${esc(m.acta)}">
      <td>${logoMarca(m)}<strong>${esc(m.denominacion || (m.tipo === "F" ? "(figurativa)" : "(pendiente)"))}</strong><br><small class="crm-gris">acta ${esc(m.acta)}${m.clase ? ` · clase ${esc(m.clase)}` : ""}${m.alertas_abiertas ? ` · <span class="cl-tag mal">${m.alertas_abiertas} alerta${m.alertas_abiertas === 1 ? "" : "s"}</span>` : ""}</small></td>
      <td>${sw(m, "vigilar", m.vigilar, "Vigilar esta marca")}</td>
      <td>${sw(m, "vigilancia_paga", m.vigilancia_paga, "El cliente paga la vigilancia de esta marca")}</td>
      <td><details class="cl-vig-mas"><summary>Opciones</summary>
        <label><input type="checkbox" data-vig="vigilar_todas_clases" data-acta="${esc(m.acta)}" ${m.vigilar_todas_clases ? "checked" : ""}> Comparar en todas las clases</label>
        <input type="text" data-vig="terminos_vigilancia" data-acta="${esc(m.acta)}" value="${esc(m.terminos_vigilancia || "")}" placeholder="otros nombres a vigilar (coma)" title="Nombres extra para vigilar: variantes, abreviaturas, el nombre comercial…">
      </details></td></tr>`).join("")}</tbody></table></div>`;
}

function conectarVigilanciaCliente(cont, d, irTab) {
  const id = d.cliente.id;
  cont.querySelectorAll("[data-ir-vigilancia]").forEach(b => b.addEventListener("click", () => irTab("vigilancia")));
  cont.querySelectorAll("[data-vig]").forEach(inp => inp.addEventListener("change", async () => {
    const campo = inp.dataset.vig, valor = inp.type === "checkbox" ? inp.checked : inp.value.trim();
    try {
      await apiJson(`/api/cartera/marcas/${encodeURIComponent(inp.dataset.acta)}`, "PUT", { [campo]: valor });
      if (campo === "vigilar" || campo === "vigilancia_paga") { cargarResumen(); pintarClientes(); await abrirCliente(id); }
      else { inp.style.outline = "2px solid var(--verde)"; setTimeout(() => { inp.style.outline = ""; }, 900); }
    } catch (e) { alert(e.message); inp.checked = !inp.checked; }
  }));
  cont.querySelectorAll("[data-vig-todas]").forEach(b => b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      await apiJson(`/api/clientes/${id}/vigilancia`, "PUT", { campo: b.dataset.vigTodas, valor: b.dataset.valor === "1" });
      cargarResumen(); pintarClientes(); await abrirCliente(id);
    } catch (e) { alert(e.message); b.disabled = false; }
  }));
}

// Une un cliente duplicado a este: sus marcas, poderes, formularios y alertas pasan acá y el duplicado se borra.
// CUIT para buscar marcas en INPI: el del cliente o, si no lo tiene cargado, el de su formulario.
function cuitParaBuscar(c, d) {
  const dig = v => String(v || "").replace(/\D/g, "");
  if (dig(c.cuit).length >= 10) return dig(c.cuit);
  const f = (d.formularios || []).find(x => !x.otro_cliente_id && dig(x.datos?.cuit).length >= 10);
  return f ? dig(f.datos.cuit) : "";
}

async function unirOtroCliente(c, d, elegido = null) {
  const norm = t => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().replace(/[^A-Z0-9]+/g, " ").trim();
  if (elegido) return unirConfirmado(c, elegido);
  const todos = (await api("/api/clientes?activos=false")).clientes;
  const q = prompt(`¿Qué cliente querés unir a «${c.nombre}»? Escribí una parte de su nombre (ese cliente se borra y sus marcas pasan a este).`);
  if (!q || !norm(q)) return;
  const hallados = todos.filter(x => x.id !== c.id && norm(x.nombre).includes(norm(q)));
  if (!hallados.length) { alert("No encontré ningún otro cliente con ese nombre."); return; }
  let otro = hallados[0];
  if (hallados.length > 1) {
    const n = prompt("Hay varios, elegí el número:\n" + hallados.map((x, i) => `${i + 1}) ${x.nombre} — ${x.marcas} marca(s)`).join("\n"), "1");
    otro = hallados[(parseInt(n, 10) || 0) - 1];
    if (!otro) return;
  }
  return unirConfirmado(c, otro);
}
async function unirConfirmado(c, otro) {
  if (!confirm(`Vas a pasar las ${otro.marcas} marca(s), los trabajos, las notas y los demás datos de «${otro.nombre}» a «${c.nombre}», y «${otro.nombre}» se borra. No se puede deshacer. ¿Seguimos?`)) return;
  const estado = $("cli-estado");
  estado.textContent = "Uniendo…"; estado.className = "cl-estado";
  try {
    let r;
    try { r = await apiJson(`/api/clientes/${c.id}/unir`, "POST", { origen_id: otro.id, forzar: false }); }
    catch (e) {
      if (!String(e.message).includes("CUIT distinto")) throw e;
      if (!confirm(`Los dos clientes tienen CUIT distinto. ¿Seguro que son la misma persona o empresa? Si seguís, se unen igual.`)) { estado.textContent = ""; return; }
      r = await apiJson(`/api/clientes/${c.id}/unir`, "POST", { origen_id: otro.id, forzar: true });
    }
    est.clientes = [];
    const mk = vista("marcas"); if (mk) delete mk.dataset.armado;   // que la lista de marcas se arme de nuevo sin el cliente borrado
    cargarResumen(); pintarClientes();
    await abrirCliente(c.id);
    $("cli-estado").textContent = `Listo: se unieron ${r.marcas} marca(s) ✓`;
  } catch (e) { estado.textContent = e.message; estado.className = "cl-estado mal"; }
}

function conectarFichaCliente(cont, d) {
  const c = d.cliente;
  const estado = $("cli-estado");
  $("cli-guardar").addEventListener("click", async ev => {
    ev.currentTarget.disabled = true; estado.textContent = "Guardando…"; estado.className = "cl-estado";
    try {
      await apiJson(`/api/clientes/${c.id}`, "PUT", leerCampos($("form-cliente"), true));
      cargarResumen(); pintarClientes(); await abrirCliente(c.id);
      $("cli-estado").textContent = "Guardado ✓";
    } catch (e) { ev.currentTarget.disabled = false; estado.textContent = e.message; estado.className = "cl-estado mal"; }
  });
  $("cli-unir").addEventListener("click", () => unirOtroCliente(c, d));
  cont.querySelectorAll("[data-unir-dup]").forEach(b => b.addEventListener("click", () =>
    unirOtroCliente(c, d, { id: Number(b.dataset.unirDup), nombre: b.dataset.unirNombre, marcas: Number(b.dataset.unirMarcas) })));
  $("cli-borrar").addEventListener("click", async () => {
    if (!confirm(`¿Borrar a ${c.nombre} y sus ${d.marcas.length} marca(s) de la cartera? No se puede deshacer (para dejar de vigilarlo sin borrar nada, desmarcá «Cliente activo»).`)) return;
    try { await apiJson(`/api/clientes/${c.id}`, "DELETE"); cerrarModal(); cargarResumen(); pintarClientes(); }
    catch (e) { alert(e.message); }
  });

  $("cli-sumar").addEventListener("click", async ev => {
    const actas = [...new Set($("cli-actas").value.split(/[\s,;]+/).map(a => a.replace(/\D/g, "")).filter(Boolean))];
    if (!actas.length) return;
    const boton = ev.currentTarget; boton.disabled = true;
    const log = []; let ok = 0;
    for (let i = 0; i < actas.length; i++) {
      $("cli-sumar-estado").textContent = `Consultando INPI… ${i + 1}/${actas.length}`;
      try {
        const r = await apiJson(`/api/clientes/${c.id}/marcas`, "POST", { acta: actas[i] });
        ok++; if (r.aviso) log.push(`${actas[i]}: ${r.aviso}`);
      } catch (e) { log.push(`${actas[i]}: ${e.message}`); }
    }
    cargarResumen(); pintarClientes();
    await abrirCliente(c.id);
    $("cli-sumar-estado").innerHTML = `${ok} de ${actas.length} sumada(s).${log.length ? "<br>" + log.map(esc).join("<br>") : ""}`;
    if (log.length) $("cli-sumar-estado").className = "cl-estado mal";
  });

  // 03/12/2026: con el CUIT conocido (del cliente o de su formulario), el botón ya busca y muestra el listado.
  $("cli-buscar-toggle").addEventListener("click", ev => {
    const caja = $("cli-buscar"), abrir = caja.hidden;
    caja.hidden = !abrir;
    if (abrir && ev.currentTarget.dataset.cuit && !$("bt-res").innerHTML.trim()) $("bt-ir").click();
  });
  $("bt-ir").addEventListener("click", async ev => {
    const res = $("bt-res"); ev.currentTarget.disabled = true; res.innerHTML = '<p class="crm-cargando">Consultando INPI…</p>';
    try {
      const r = await apiJson(`/api/clientes/${c.id}/buscar-titular`, "POST", { cuit: $("bt-cuit").value, titular: $("bt-titular").value });
      if (!r.resultados.length) res.innerHTML = '<p class="crm-gris">INPI no devolvió marcas para esa búsqueda.</p>';
      else {
        res.innerHTML = `<table class="cl-tabla"><thead><tr><th></th><th>Acta</th><th>Marca</th><th>Clase</th><th>Titular</th><th></th></tr></thead><tbody>
          ${r.resultados.map(x => `<tr><td>${x.en_cartera ? "" : `<input type="checkbox" data-sumar="${esc(x.acta)}" checked>`}</td>
            <td>${esc(x.acta)}</td><td>${esc(x.denominacion || "")}</td><td>${esc(x.clase ?? "")}</td><td>${esc(x.titulares || "")}</td>
            <td>${x.en_cartera ? `<span class="cl-tag">ya está en ${esc(x.cliente)}</span>` : ""}</td></tr>`).join("")}</tbody></table>
          <div class="cl-acciones"><button type="button" class="cl-btn" id="bt-sumar">Sumar las marcadas</button></div>`;
        $("bt-sumar").addEventListener("click", () => {
          $("cli-actas").value = [...res.querySelectorAll("[data-sumar]:checked")].map(i => i.dataset.sumar).join(", ");
          $("cli-sumar").click();
        });
      }
    } catch (e) { res.innerHTML = `<p class="crm-error">${esc(e.message)}</p>`; }
    ev.currentTarget.disabled = false;
  });

  cont.querySelectorAll("[data-abrir]").forEach(a => a.addEventListener("click", () => abrirActa(a.dataset.abrir)));

  cont.querySelectorAll(".cl-marcas tr[data-acta]").forEach(tr => {
    const acta = tr.dataset.acta;
    tr.querySelectorAll("[data-campo]").forEach(inp => inp.addEventListener("change", async () => {
      const campo = inp.dataset.campo;
      const valor = inp.type === "checkbox" ? inp.checked : inp.value.trim();
      try { await apiJson(`/api/cartera/marcas/${encodeURIComponent(acta)}`, "PUT", { [campo]: valor }); inp.style.outline = "2px solid var(--verde)"; setTimeout(() => { inp.style.outline = ""; }, 900); }
      catch (e) { alert(e.message); }
    }));
    tr.querySelector('[data-accion="ficha"]').addEventListener("click", () => {
      const { grupos, nombreDe } = gruposDeMarcas(d.marcas);
      const clave = [...grupos].find(([, ms]) => ms.some(m => m.acta === acta));
      abrirFichaMarca(clave ? nombreDe.get(clave[0]) : acta, clave ? clave[1].map(m => m.acta) : [acta]);
    });
    tr.querySelector('[data-accion="actualizar"]').addEventListener("click", async ev => {
      ev.currentTarget.disabled = true;
      try {
        const r = await apiJson(`/api/cartera/marcas/${encodeURIComponent(acta)}/actualizar`, "POST");
        if (r.aviso) alert(r.aviso);
        else if (r.novedades.length) alert("Novedades:\n• " + r.novedades.join("\n• "));
        await abrirCliente(c.id);
      } catch (e) { alert(e.message); ev.currentTarget.disabled = false; }
    });
    tr.querySelector('[data-accion="mover"]').addEventListener("click", async () => {
      const r = await api("/api/clientes?activos=true");
      const otros = r.clientes.filter(x => x.id !== c.id);
      if (!otros.length) return alert("No hay otros clientes.");
      const lista = otros.map((x, i) => `${i + 1}) ${x.nombre}`).join("\n");
      const n = parseInt(prompt(`¿A qué cliente se mueve el acta ${acta}?\n\n${lista}\n\nEscribí el número:`), 10);
      if (!n || !otros[n - 1]) return;
      try { await apiJson(`/api/cartera/marcas/${encodeURIComponent(acta)}/mover`, "POST", { cliente_id: otros[n - 1].id }); cargarResumen(); pintarClientes(); await abrirCliente(c.id); }
      catch (e) { alert(e.message); }
    });
    tr.querySelector('[data-accion="sacar"]').addEventListener("click", async () => {
      if (!confirm(`¿Sacar el acta ${acta} de la cartera de ${c.nombre}?`)) return;
      try { await apiJson(`/api/cartera/marcas/${encodeURIComponent(acta)}`, "DELETE"); cargarResumen(); pintarClientes(); await abrirCliente(c.id); }
      catch (e) { alert(e.message); }
    });
  });
  conectarAlertas(cont, () => abrirCliente(c.id));
}

/* ── Alertas de vigilancia ──────────────────────────────────────── */
// Sensibilidad por marca (juez con IA, 12/11/2026): qué veredictos se muestran como alerta.
const SENSIBILIDADES = { identicas: "Solo idénticas", similares: "Similares", amplia: "Amplia" };
const SENSIBILIDAD_AYUDA = {
  identicas: "Solo avisa si la IA ve el mismo nombre (o casi).",
  similares: "Avisa idénticas y confundibles (recomendado).",
  amplia: "Avisa también las cercanas: más alertas, más para revisar.",
};
const VEREDICTOS = { identica: ["mal", "Idéntica"], confundible: ["mal", "Confundible"], cercana: ["aviso", "Cercana"], no_confundible: ["", "No confundible"] };

function htmlActasCliente(a) {
  const lista = Array.isArray(a.actas_cliente) && a.actas_cliente.length ? a.actas_cliente : [{ acta: a.acta_cliente, clase: a.clase_cliente }];
  const clases = [...new Set(lista.map(x => x.clase).filter(x => x !== null && x !== undefined))];
  return `${clases.length > 1 ? "clases" : "clase"} ${clases.length ? clases.map(esc).join(", ") : "?"} · ${lista.length > 1 ? "actas" : "acta"} `
    + lista.map(x => `<a class="link-acta" href="javascript:void(0)" data-abrir="${esc(x.acta)}">${esc(x.acta)} ↗</a>`).join(", ");
}

// Ventaja de la detección temprana: cuántos días antes de salir en el boletín la vio el sistema.
function htmlDiasGanados(a) {
  const n = a.dias_antes_publicacion;
  if (n === null || n === undefined) {
    const d = a.dias_desde_deteccion;
    return d === null || d === undefined ? "" : ` <span class="vg-ganados" title="Cuándo la vio el sistema (escaneo diario de actas)">🕐 Detectada ${d === 0 ? "hoy" : d === 1 ? "ayer" : `hace ${d} días`}</span>`;
  }
  if (n > 0) return ` <span class="vg-ganados" title="Días entre que la vio el sistema (escaneo diario de actas) y su publicación en el boletín">🕐 Detectada <strong>${n} ${n === 1 ? "día" : "días"} antes</strong> de la publicación</span>`;
  if (n === 0) return ' <span class="vg-ganados">🕐 Detectada el día de la publicación</span>';
  return ` <span class="vg-ganados">🕐 Detectada ${-n} ${n === -1 ? "día" : "días"} después de la publicación</span>`;
}

function htmlAlerta(a, { sinCliente = false } = {}) {
  const abierta = ["nueva", "monitorear", "oponer"].includes(a.estado);
  const descIA = a.estado === "descartada_ia";
  const otro = a.tipo === "otro_agente";
  const agente = a.agente_nuevo ? ` · ${esc(a.agente_nuevo)}` : "";
  const plazo = !otro && a.plazo_oposicion
    ? `<div class="vg-plazo ${a.dias_oposicion !== null && a.dias_oposicion <= 7 ? "urgente" : ""}">⚠ ${a.dias_oposicion >= 0 ? "Posible oposición: tenés 30 días corridos desde la publicación (Art. 13, Ley 22.362), hasta el" : "El plazo de oposición (30 días corridos desde la publicación, Art. 13, Ley 22.362) cerró el"} <strong>${crmFecha(a.plazo_oposicion)}</strong> (${crmUrgencia({ dias: a.dias_oposicion })})${htmlDiasGanados(a)}</div>`
    : (!otro && abierta ? `<div class="vg-plazo vg-temprana">ℹ Detección temprana: todavía no fue publicada en el boletín, no corre plazo. Los 30 días corridos para oponerse (Art. 13, Ley 22.362) empiezan cuando se publique.${htmlDiasGanados(a)}</div>` : "");
  const REL = { misma: ["mal", "Misma clase", "La marca nueva está en la misma clase que la del cliente"],
    relacionada: ["aviso", "Clase conexa", "Clase distinta pero relacionada (tabla de Ajustes → Clases relacionadas)"],
    distinta: ["", "Clase distinta", "Clases sin relación: alerta porque el nombre es casi idéntico o la marca se vigila en todas las clases"] };
  const rel = !otro && REL[a.relacion_clases] ? `<span class="cl-tag ${REL[a.relacion_clases][0]}" title="${esc(REL[a.relacion_clases][2])}">${REL[a.relacion_clases][1]}</span>` : "";
  // Desde el 22/11/2026: «Hay que oponer» crea el trabajo en Seguimientos → Oposición + negociación (o lleva a él);
  // se sacaron «Monitorear» y «Oposición presentada».
  const botones = otro
    ? [["descartada", "Descartar"]]
    : [["oponer", a.estado === "oponer" ? "Ver el trabajo de oposición →" : "Hay que oponer"], ["descartada", "Descartar"]];
  return `
    <div class="vg-card ${otro ? "vg-otro" : "vg-" + esc(a.nivel)} ${abierta ? "" : "vg-cerrada"}" data-alerta="${a.id}">
      <div class="vg-cab">
        ${otro ? '<span class="cl-tag azul">🔀 OTRO AGENTE</span>' : `${tagNivel(a.nivel)} <span class="vg-puntaje">${a.puntaje}%</span> ${rel}${a.clase_nueva != null ? ` <span class="cl-tag" title="Clase de la solicitud nueva">Clase ${esc(a.clase_nueva)}</span>` : ""}`}
        <span class="cl-tag ${abierta ? "azul" : ""}">${esc(est.estadosAlerta[a.estado] || a.estado)}</span>
        ${sinCliente ? "" : `<a href="javascript:void(0)" data-cliente="${a.cliente_id}"><strong>${esc(a.cliente_nombre || "(cliente borrado)")}</strong></a>
          ${a.vigilancia_contratada ? '<span class="cl-tag ok">Contratada</span>' : '<span class="cl-tag" title="No paga la vigilancia: oportunidad para ofrecerla">Sin contratar</span>'}`}
        <span class="crm-gris" style="margin-left:auto">${fmtFechaHora(a.creada_en)}</span>
      </div>
      ${otro ? `<div><strong>${esc(a.titular_nuevo || "El cliente")}</strong> presentó <strong>${esc(a.denominacion_nueva || "una marca")}</strong> (clase ${esc(a.clase_nueva ?? "?")}, acta
            <a class="link-acta" href="javascript:void(0)" data-abrir="${esc(a.acta_nueva)}">${esc(a.acta_nueva)} ↗</a>)${agente}.
          <div class="vg-motivos">Un cliente nuestro presentó una marca nueva por otro lado: es el momento de hablar con él (¿la gestiona otro estudio? ¿la presentó solo?).</div></div>`
      : `<div class="vg-cols">
        <div class="vg-col"><small>Marca del cliente</small><strong>${esc(a.denominacion_cliente || "")}</strong>
          <div class="crm-gris">${htmlActasCliente(a)}</div></div>
        <div class="vg-col"><small>Solicitud nueva</small><strong>${esc(a.denominacion_nueva || "(sin nombre)")}</strong>
          <div class="crm-gris">clase ${esc(a.clase_nueva ?? "?")} · acta <a class="link-acta" href="javascript:void(0)" data-abrir="${esc(a.acta_nueva)}">${esc(a.acta_nueva)} ↗</a>
            · ${esc(tipoLegible(a.tipo_nuevo))}<br>Titular: ${esc(a.titular_nuevo || "?")}${agente}<br>${esc(a.fuente_nueva || "")}${a.fecha_presentacion_nueva ? " · presentada " + crmFecha(a.fecha_presentacion_nueva) : ""}</div></div>
      </div>${a.ia_veredicto ? `<div class="vg-ia"><span class="cl-tag ${(VEREDICTOS[a.ia_veredicto] || [""])[0]}" title="Veredicto del juez con IA (${esc(a.ia_modelo || "")})">🤖 ${esc((VEREDICTOS[a.ia_veredicto] || ["", a.ia_veredicto])[1])}</span>${a.ia_en ? ` <span class="crm-gris" title="Cuándo la analizó la IA">${fmtFechaHora(a.ia_en)}</span> ·` : ""}
          ${esc(a.ia_razon || "")}${a.ia_dominantes ? ` <span class="crm-gris">(elemento dominante: ${esc(a.ia_dominantes)})</span>` : ""}${a.ia_desacuerdo ? ' <span class="cl-tag azul" title="Alguien la sacó de «Descartada por IA»">no de acuerdo con la IA</span>' : ""}</div>
        <div class="vg-motivos">Motor: ${esc(a.motivos || "")}</div>`
      : `<div class="vg-motivos">${esc(a.motivos || "")}${!otro && a.estado === "nueva" ? ' <span class="crm-gris">· todavía sin revisar por la IA</span>' : ""}</div>`}`}
      ${plazo}
      <div class="vg-acciones">
        ${descIA ? `<button type="button" class="cl-btn sec mini" data-estado="nueva" title="Vuelve a las alertas abiertas y queda marcada para calibrar la IA">No estoy de acuerdo</button>`
          : botones.filter(([e]) => e !== a.estado || e === "oponer").map(([e, t]) => `<button type="button" class="cl-btn ${e === "descartada" ? "peligro" : "sec"} mini" data-estado="${e}">${t}</button>`).join("")}
        ${!descIA && a.estado !== "nueva" && abierta === false ? `<button type="button" class="cl-btn sec mini" data-estado="nueva">Reabrir</button>` : ""}
        <input class="cl-inline-input" data-nota placeholder="nota (se guarda al salir del campo)" value="${esc(a.nota || "")}">
      </div>
      ${a.decidido_por ? `<div class="crm-gris" style="font-size:11px;margin-top:4px">Último cambio: ${esc(a.decidido_por)} ${fmtFechaHora(a.decidido_en)}</div>` : ""}
    </div>`;
}

function conectarAlertas(cont, recargar) {
  cont.querySelectorAll(".vg-card").forEach(card => {
    const id = card.dataset.alerta;
    card.querySelectorAll("[data-estado]").forEach(b => b.addEventListener("click", async () => {
      try {
        if (b.dataset.estado === "oponer") {
          const r = await apiJson(`/api/trabajos/desde-alerta/${id}`, "POST", {});
          // a la ficha del trabajo en Seguimientos (si la ficha del cliente está dentro de Seguimientos, en esa misma pantalla)
          (window.top || window).location.href = `/seguimientos?trabajo=${r.id}`;
          return;
        }
        await apiJson(`/api/cartera/alertas/${id}`, "POST", { estado: b.dataset.estado }); cargarResumen(); await recargar();
      }
      catch (e) { alert(e.message); }
    }));
    const nota = card.querySelector("[data-nota]");
    nota.addEventListener("change", async () => {
      try { await apiJson(`/api/cartera/alertas/${id}`, "POST", { nota: nota.value }); nota.style.outline = "2px solid var(--verde)"; setTimeout(() => { nota.style.outline = ""; }, 900); }
      catch (e) { alert(e.message); }
    });
    card.querySelectorAll("[data-abrir]").forEach(a => a.addEventListener("click", () => abrirActa(a.dataset.abrir)));
    card.querySelectorAll("[data-cliente]").forEach(a => a.addEventListener("click", () => a.dataset.cliente && abrirCliente(+a.dataset.cliente)));
  });
}

async function pintarVigilancia() {
  const cont = vista("vigilancia");
  if (!cont.dataset.armado) {
    cont.dataset.armado = "1";
    cont.innerHTML = `
      <div class="cl-vista">
        <div style="margin-top:12px"><button type="button" class="vg-consumo-tag" id="vg-consumo-btn" title="Lo que se va gastando en la API de Claude (juez y conceptos)">💲 Consumo IA <span id="vg-consumo-mes"></span></button></div>
        <div class="cl-caja vg-consumo" id="vg-consumo" hidden></div>
        <div class="cl-caja" style="margin-top:12px">
          <strong>Probar un nombre</strong> <span class="crm-gris">— qué solicitudes conocidas se parecen a una marca (para chequear una marca nueva antes de presentarla)</span>
          <div class="cl-barra" style="padding:8px 0 0"><label>Nombre<input id="pr-nombre" style="min-width:220px"></label>
            <label>Clase (opcional)<input id="pr-clase" type="number" min="1" max="45" style="width:90px"></label>
            <button type="button" class="cl-btn" id="pr-ir">Buscar parecidas</button></div>
          <div id="pr-res"></div></div>
        <details class="cl-caja" id="vg-pagos-det" style="margin-top:12px">
          <summary><strong>Vigilancia paga por año</strong> <span class="crm-gris">— qué marcas pagaron la vigilancia y cuáles no, para ofrecerla el año que viene</span></summary>
          <div id="vg-pagos" style="margin-top:8px"></div></details>
        <details class="cl-caja" id="vg-marcas-det" style="margin-top:12px">
          <summary><strong>Qué se vigila</strong> <span class="crm-gris">— marcas vigiladas, umbral de parecido de cada una y alertas abiertas</span></summary>
          <div id="vg-marcas" style="margin-top:8px"></div></details>
        <div class="cl-barra">
          <label>Estado<select id="vg-estado"></select></label>
          <label>Nivel<select id="vg-nivel"><option value="">Todos</option><option value="alta">Alta</option><option value="media">Media</option><option value="baja">Baja</option></select></label>
          <label>Tipo<select id="vg-tipo"><option value="">Todos</option><option value="similitud">Parecidos</option></select></label>
          <label title="Cuándo la detectó el sistema o cuándo la analizó la IA">Cuándo<select id="vg-periodo"><option value="">Siempre</option>
            <option value="hoy">Hoy</option><option value="ayer">Ayer</option><option value="semana">Últimos 7 días</option>
            <option value="semana_pasada">La semana pasada</option><option value="mas_2_semanas">Hace más de 2 semanas</option>
            <option value="mas_1_mes">Hace más de un mes</option></select></label>
          <label>Según<select id="vg-segun"><option value="deteccion">Detección</option><option value="ia">Análisis de la IA</option></select></label>
          <label>Cliente<select id="vg-cliente"><option value="">Todos</option></select></label>
          <label class="check" style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="vg-sc"> Solo clientes sin vigilancia contratada</label>
        </div>
        <div id="vg-lista"></div>
      </div>`;
    const r = await api("/api/clientes?activos=true"); est.clientes = r.clientes; est.origenes = r.origenes;
    $("vg-cliente").innerHTML += r.clientes.map(c => `<option value="${c.id}">${esc(c.nombre)}</option>`).join("");
    const aj = await api("/api/cartera/alertas?estado=abiertas&cliente_id=-1"); est.estadosAlerta = aj.estados;
    $("vg-estado").innerHTML = `<option value="abiertas">Abiertas</option>` + Object.entries(aj.estados).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("") + `<option value="">Todas</option>`;
    ["vg-estado", "vg-nivel", "vg-tipo", "vg-periodo", "vg-segun", "vg-cliente", "vg-sc"].forEach(id => $(id).addEventListener("change", pintarVigilancia));
    $("vg-marcas-det").addEventListener("toggle", () => { if ($("vg-marcas-det").open) pintarVigilanciaMarcas(); });
    $("vg-pagos-det").addEventListener("toggle", () => { if ($("vg-pagos-det").open && !$("vg-pagos").dataset.armado) pintarPagosVigilancia(); });
    $("pr-ir").addEventListener("click", probarNombre);
    $("vg-consumo-btn").addEventListener("click", () => {
      const caja = $("vg-consumo"); caja.hidden = !caja.hidden;
      if (!caja.hidden) pintarConsumoIA();
    });
    cargarConsumoIA();
    $("pr-nombre").addEventListener("keydown", ev => { if (ev.key === "Enter") probarNombre(); });
  }
  const p = new URLSearchParams();
  p.set("estado", $("vg-estado").value);
  if ($("vg-nivel").value) p.set("nivel", $("vg-nivel").value);
  if ($("vg-tipo").value) p.set("tipo", $("vg-tipo").value);
  if ($("vg-periodo").value) { p.set("periodo", $("vg-periodo").value); p.set("segun", $("vg-segun").value); }
  if ($("vg-cliente").value) p.set("cliente_id", $("vg-cliente").value);
  if ($("vg-sc").checked) p.set("sin_contratar", "true");
  const lista = $("vg-lista");
  try {
    const r = await api(`/api/cartera/alertas?${p}`);
    est.estadosAlerta = r.estados;
    lista.innerHTML = r.alertas.length ? r.alertas.map(a => htmlAlerta(a)).join("") + `<p class="cl-pie">${r.alertas.length} alerta(s).</p>`
      : '<p class="vacio">No hay alertas con estos filtros. La vigilancia corre todos los días: cuando aparezca una solicitud parecida a una marca de la cartera, va a figurar acá.</p>';
    conectarAlertas(lista, pintarVigilancia);
    if ($("vg-marcas-det").open) pintarVigilanciaMarcas();
  } catch (e) { lista.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; }
}

/* «💲 Consumo IA»: lo que se gasta en la API de Claude (tabla ia_consumo). */
const usd = (v, dec = 2) => "USD " + (v ?? 0).toLocaleString("es-AR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
const usdFino = v => usd(v, (v ?? 0) < 0.1 ? 4 : 2);
const ORIGENES_IA = { vigilancia: "Corridas de la vigilancia (juez)", conceptos: "Listas de conceptos", prueba: "Probar conexión",
  ajuste: "Ajuste con la Consola (lo gastado antes de contar cada llamada)" };

async function cargarConsumoIA() {
  try {
    est.consumoIA = await api("/api/cartera/vigilancia/consumo-ia");
    $("vg-consumo-mes").textContent = `· ${usdFino(est.consumoIA.mes)} este mes`;
    marcarProblemaIA(est.consumoIA.problema);
  } catch (e) { $("vg-consumo-mes").textContent = ""; }
}

/* Costo de IA por cliente y marca (tabla ia_consumo_marca, desde el 30/11/2026) + calculadora de precio. */
async function pintarCostoClientes() {
  const caja = $("vg-costo-clientes");
  let r;
  try { r = est.costoMarcas = await api("/api/cartera/vigilancia/costo-marcas?dias=30"); }
  catch (e) { caja.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; return; }
  const guardado = (k, def) => { try { return localStorage.getItem(k) ?? def; } catch (_) { return def; } };
  caja.innerHTML = `
    <p class="crm-nota">${r.dias_medidos ? `Medido en ${r.dias_medidos} día(s) (${crmFecha(r.desde)} a ${crmFecha(r.hasta)}), llevado a 30 días.` : "Todavía no hay mediciones: se empieza a medir en la próxima corrida con la IA andando."}
      Cuenta lo que gastó el juez con cada marca (las solicitudes parecidas que tuvo que revisar) y, aparte, el armado de su lista de conceptos (se paga una vez, al dar de alta la marca o cambiarle el nombre). Promedio: <strong>${usdFino(r.promedio_marca_mes_usd)}</strong> por marca por mes · total ${usdFino(r.total_mes_usd)} por mes con ${r.marcas_vigiladas} marcas.</p>
    <div class="cl-barra">
      <label>Otros costos por marca por mes (USD)<input id="vg-precio-fijo" inputmode="decimal" style="width:80px" value="${esc(guardado("vg_precio_fijo", "0"))}"></label>
      <label>Ganancia (%)<input id="vg-precio-margen" inputmode="decimal" style="width:70px" value="${esc(guardado("vg_precio_margen", "100"))}"></label>
      <span class="crm-gris">Precio = (IA del mes + otros costos × marcas) × (1 + ganancia).</span>
    </div>
    <table class="cl-tabla"><thead><tr><th>Cliente</th><th class="num">Marcas</th><th class="num">Solicitudes revisadas</th><th class="num">IA en el período</th><th class="num">IA por mes</th><th class="num">Conceptos (una vez)</th><th class="num">Precio sugerido / mes</th></tr></thead>
      <tbody id="vg-costo-filas"></tbody></table>
    <details><summary>Ver por marca</summary><table class="cl-tabla"><thead><tr><th>Marca</th><th>Cliente</th><th class="num">Solicitudes revisadas</th><th class="num">IA en el período</th><th class="num">IA por mes</th><th class="num">Conceptos</th></tr></thead><tbody>
      ${r.marcas.map(m => `<tr><td>${esc(m.denominacion)} <span class="crm-gris">cl. ${esc(m.clase ?? "")}</span></td><td>${esc(m.cliente_nombre || "")}</td><td class="num">${fmtNum(+m.pares)}</td><td class="num">${usdFino(m.juez_usd)}</td><td class="num">${usdFino(m.mes_usd)}</td><td class="num">${usdFino(m.conceptos_usd)}</td></tr>`).join("")}
    </tbody></table></details>`;
  const num = id => parseFloat(($(id).value || "0").replace(",", ".")) || 0;
  const pintar = () => {
    const fijo = num("vg-precio-fijo"), margen = num("vg-precio-margen");
    try { localStorage.setItem("vg_precio_fijo", $("vg-precio-fijo").value); localStorage.setItem("vg_precio_margen", $("vg-precio-margen").value); } catch (_) {}
    $("vg-costo-filas").innerHTML = r.clientes.map(c => `<tr><td>${esc(c.cliente_nombre || "")}${c.contratada ? ' <span class="cl-tag">contratada</span>' : ""}</td>
      <td class="num">${c.marcas}</td><td class="num">${fmtNum(c.pares)}</td><td class="num">${usdFino(c.juez_usd)}</td><td class="num">${usdFino(c.mes_usd)}</td>
      <td class="num">${usdFino(c.conceptos_usd)}</td><td class="num"><strong>${usd((c.mes_usd + fijo * c.marcas) * (1 + margen / 100))}</strong></td></tr>`).join("")
      || '<tr><td colspan="7" class="crm-gris">Sin marcas vigiladas.</td></tr>';
  };
  ["vg-precio-fijo", "vg-precio-margen"].forEach(id => $(id).addEventListener("input", pintar));
  pintar();
}

function marcarProblemaIA(p) {
  const b = $("vg-consumo-btn");
  b.classList.toggle("vg-consumo-mal", !!p);
  let aviso = $("vg-ia-problema");
  if (!p) { if (aviso) aviso.remove(); return; }
  if (!aviso) { aviso = document.createElement("div"); aviso.id = "vg-ia-problema"; aviso.className = "cl-caja vg-ia-problema"; b.parentNode.after(aviso); }
  aviso.innerHTML = `⚠️ <strong>El juez con IA está frenado</strong> desde ${esc(fmtFechaHora(p.desde))}. ${esc(p.texto)} Se arregla solo en la próxima corrida que pueda llamar a la API.`;
}

async function pintarConsumoIA() {
  const caja = $("vg-consumo");
  caja.innerHTML = '<p class="crm-gris">Cargando…</p>';
  try {
    const r = est.consumoIA = await api("/api/cartera/vigilancia/consumo-ia");
    $("vg-consumo-mes").textContent = `· ${usdFino(r.mes)} este mes`;
    const maxDia = Math.max(0.0001, ...r.por_dia.map(d => d.usd || 0));
    const filasDia = r.por_dia.map(d => `<tr><td>${crmFecha(d.dia)}</td><td class="num">${usdFino(d.usd)}</td>
        <td><span class="vg-barra" style="width:${Math.max(2, Math.round((d.usd || 0) / maxDia * 160))}px"></span></td>
        <td class="num crm-gris">${usdFino(d.vigilancia || 0)} juez · ${usdFino(d.conceptos || 0)} conceptos</td><td class="num">${fmtNum(+d.llamadas)}</td></tr>`).join("");
    caja.innerHTML = `
      <div class="vg-consumo-kpis">
        <div><small>Este mes</small><strong>${usdFino(r.mes)}</strong></div>
        <div><small>Últimas 24 h</small><strong>${usdFino(r.ultimas_24h)}</strong></div>
        <div><small>Mes anterior</small><strong>${usdFino(r.mes_anterior)}</strong></div>
        <div><small>Histórico${r.desde ? " (desde " + crmFecha(r.desde) + ")" : ""}</small><strong>${usdFino(r.total)}</strong></div>
        <div><small>Llamadas a la API</small><strong>${fmtNum(r.llamadas)}</strong></div>
      </div>
      ${r.total_estimado ? `<p class="crm-nota">Incluye ${usdFino(r.total_estimado)} de lo gastado antes de que el panel contara cada llamada (13/11/2026)${r.por_origen.some(o => o.origen === "ajuste") ? ", tomado de la Consola de Claude" : ", calculado como máximo (a precio de Sonnet) y sin las corridas que se cortaron"}.</p>` : ""}
      <form class="cl-barra vg-consumo-ajuste" id="vg-consumo-ajuste">
        <span class="crm-gris">¿No coincide con la Consola de Claude (Gasto y uso → Coste, filtrando la clave del panel y con un rango que tome todo)? Copiá el total:</span>
        <label>USD<input id="vg-consumo-total" inputmode="decimal" placeholder="1,12" style="width:90px"></label>
        <button type="submit" class="cl-btn sec mini">Igualar con la Consola</button> <span id="vg-consumo-ajuste-res" class="crm-gris"></span>
      </form>
      <p class="crm-nota">La Consola cuenta en hora UTC (el panel, en hora de Argentina) y tarda un rato en sumar lo último: de un día para el otro puede haber unos centavos de diferencia.</p>
      <div class="vg-consumo-cols">
        <div><h4>Por mes</h4><table class="cl-tabla"><thead><tr><th>Mes</th><th class="num">Gasto</th><th class="num">Llamadas</th></tr></thead><tbody>
          ${r.por_mes.map(m => `<tr><td>${esc(m.mes)}</td><td class="num">${usdFino(m.usd)}</td><td class="num">${fmtNum(+m.llamadas)}</td></tr>`).join("") || '<tr><td colspan="3" class="crm-gris">Sin consumo todavía.</td></tr>'}</tbody></table>
          <h4>En qué se gastó</h4><table class="cl-tabla"><tbody>
          ${r.por_origen.map(o => `<tr><td>${esc(ORIGENES_IA[o.origen] || o.origen)}</td><td class="num">${usdFino(o.usd)}</td><td class="num">${fmtNum(+o.llamadas)} llamadas</td></tr>`).join("")}</tbody></table></div>
        <div><h4>Por día (últimos 45)</h4><table class="cl-tabla"><thead><tr><th>Día</th><th class="num">Gasto</th><th></th><th class="num">Detalle</th><th class="num">Llamadas</th></tr></thead><tbody>
          ${filasDia || '<tr><td colspan="5" class="crm-gris">Sin consumo en los últimos 45 días.</td></tr>'}</tbody></table></div>
      </div>
      <h4>Costo por cliente (para armar el precio del servicio)</h4>
      <div id="vg-costo-clientes"><p class="crm-gris">Cargando…</p></div>
      <h4>Últimas corridas de la vigilancia</h4><table class="cl-tabla"><thead><tr><th>Cuándo</th><th>Qué hizo</th><th class="num">Llamadas</th><th class="num">Gasto</th></tr></thead><tbody>
        ${r.corridas.map(c => `<tr><td>${fmtFechaHora(c.fecha)}</td><td>${esc(c.detalle || "")}${c.errores ? ` · ${c.errores} error(es)` : ""}</td><td class="num">${fmtNum(c.llamadas)}</td><td class="num">${usdFino(c.costo_usd)}${c.estimado ? " <small class=\"crm-gris\">(máx.)</small>" : ""}</td></tr>`).join("") || '<tr><td colspan="4" class="crm-gris">Todavía no hay corridas registradas.</td></tr>'}</tbody></table>
      <p class="crm-nota">Precios usados (USD por millón de tokens, entrada / salida / lectura de caché): ${Object.entries(r.precios).map(([k, v]) => `${esc(k)} ${v[0]} / ${v[1]} / ${v[2]}`).join(" · ")}. Escribir la caché cuesta 1,25× la entrada.</p>`;
    pintarCostoClientes();
    $("vg-consumo-ajuste").addEventListener("submit", async ev => {
      ev.preventDefault();
      const total = parseFloat($("vg-consumo-total").value.replace(/[^\d,.-]/g, "").replace(",", "."));
      if (!(total >= 0)) { $("vg-consumo-ajuste-res").textContent = "Escribí el total en dólares, por ejemplo 1,12"; return; }
      if (!confirm(`¿Igualar el histórico del panel con USD ${total.toFixed(2)}? Se reemplazan las estimaciones viejas por un ajuste.`)) return;
      try { await apiJson("/api/cartera/vigilancia/consumo-ia/ajuste", "POST", { total_usd: total }); pintarConsumoIA(); }
      catch (e) { $("vg-consumo-ajuste-res").textContent = e.message; }
    });
  } catch (e) { caja.innerHTML = `<p class="crm-error">No se pudo cargar el consumo (${esc(e.message)}).</p>`; }
}

/* Tabla «Qué se vigila»: una fila por marca vigilada, con su umbral (editable) y sus alertas abiertas. */
// ── Vigilancia paga por año (27/11/2026) ─────────────────────────────────────────────────────────────────
// Todas las marcas de la cartera (clientes activos) con su clase y tipo, y si pagaron la vigilancia en el año
// elegido. Sirve para ver quién pagó este año y a quién ofrecérsela el que viene. Se marca con el interruptor, en
// bloque (las filtradas) o pegando las filas de la planilla (MARCA, CLASE, TIPO).
const pagosVig = { anio: null, filtro: "", q: "", datos: null };
async function pintarPagosVigilancia() {
  const cont = $("vg-pagos");
  if (!cont.dataset.armado) {
    cont.dataset.armado = "1";
    cont.innerHTML = `
      <div class="cl-barra" style="padding:0 0 8px">
        <label>Año<select id="pg-anio"></select></label>
        <label>Ver<select id="pg-filtro"><option value="">Todas</option><option value="si">Pagaron</option><option value="no">No pagaron</option>
          <option value="antes">Pagaron el año anterior y este no</option></select></label>
        <label>Buscar<input type="search" id="pg-q" placeholder="marca, cliente o acta…"></label>
        <button type="button" class="cl-btn sec" id="pg-importar-btn">📋 Pegar desde la planilla</button>
        <button type="button" class="cl-btn sec" id="pg-csv">⬇ Descargar CSV</button>
      </div>
      <div class="cl-caja" id="pg-importar" hidden>
        <p class="crm-gris" style="margin:0 0 6px">Copiá de la planilla las columnas <strong>MARCA, CLASE y TIPO</strong> (con o sin encabezado) y pegalas acá. Se busca cada una en la cartera por nombre y clase (si en la clase hay un número de acta, por acta). Primero se muestra qué encontró; nada se marca hasta confirmar.</p>
        <textarea id="pg-texto" rows="6" placeholder="SI VIAJO	39	Denominativa"></textarea>
        <div class="cl-acciones"><button type="button" class="cl-btn" id="pg-revisar">Revisar</button><span class="cl-estado" id="pg-imp-estado"></span></div>
        <div id="pg-imp-res"></div>
      </div>
      <div id="pg-tabla"></div>`;
    $("pg-anio").addEventListener("change", () => { pagosVig.anio = +$("pg-anio").value; cargarPagosVigilancia(); });
    $("pg-filtro").addEventListener("change", () => { pagosVig.filtro = $("pg-filtro").value; tablaPagosVigilancia(); });
    let t; $("pg-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { pagosVig.q = $("pg-q").value.trim(); tablaPagosVigilancia(); }, 200); });
    $("pg-importar-btn").addEventListener("click", () => { $("pg-importar").hidden = !$("pg-importar").hidden; });
    $("pg-revisar").addEventListener("click", () => importarPagos(false));
    $("pg-csv").addEventListener("click", csvPagosVigilancia);
  }
  await cargarPagosVigilancia();
}

async function cargarPagosVigilancia() {
  $("pg-tabla").innerHTML = '<p class="crm-cargando">Cargando…</p>';
  try { pagosVig.datos = await api(`/api/cartera/vigilancia-pagos${pagosVig.anio ? `?anio=${pagosVig.anio}` : ""}`); }
  catch (e) { $("pg-tabla").innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; return; }
  pagosVig.anio = pagosVig.datos.anio;
  $("pg-anio").innerHTML = pagosVig.datos.anios.map(a => `<option ${a === pagosVig.anio ? "selected" : ""}>${a}</option>`).join("");
  tablaPagosVigilancia();
}

function filasPagosVisibles() {
  const q = pagosVig.q.toLowerCase(), anio = pagosVig.anio;
  return pagosVig.datos.marcas.filter(m => {
    if (pagosVig.filtro === "si" && !m.pago) return false;
    if (pagosVig.filtro === "no" && m.pago) return false;
    if (pagosVig.filtro === "antes" && (m.pago || !(m.anios || []).includes(anio - 1))) return false;
    return !q || [m.denominacion, m.cliente, m.acta].some(x => String(x || "").toLowerCase().includes(q));
  });
}

function tablaPagosVigilancia() {
  const d = pagosVig.datos, anio = pagosVig.anio, filas = filasPagosVisibles();
  const pagaron = d.marcas.filter(m => m.pago).length;
  let anterior = null, par = false;
  $("pg-tabla").innerHTML = `
    <p class="cl-pie" style="margin:0 0 6px"><strong>${pagaron}</strong> de ${d.marcas.length} marcas pagaron la vigilancia en ${anio}. Mostrando ${filas.length}.
      ${filas.length ? `Las que se ven: <button type="button" class="cl-link" data-pg-todas="1">marcar todas como pagas</button> · <button type="button" class="cl-link" data-pg-todas="0">desmarcar todas</button>` : ""}</p>
    <div class="pg-tabla-caja"><table class="cl-tabla cl-pagos"><colgroup><col class="c-marca"><col class="c-clase"><col class="c-tipo"><col class="c-cliente"><col class="c-vig"><col class="c-pago"><col class="c-otros"></colgroup><thead><tr><th>Marca</th><th>Clase</th><th>Tipo</th><th>Cliente</th><th>Vigila</th><th>Pagó ${anio}</th><th>Otros años</th></tr></thead><tbody>
    ${filas.map(m => {
      const nombre = (m.denominacion || "(sin nombre)").toUpperCase();
      if (nombre !== anterior) { par = !par; anterior = nombre; }
      const otros = (m.anios || []).filter(a => a !== anio);
      return `<tr class="${par ? "pg-par" : ""} ${m.pago ? "pg-pago" : ""}">
        <td><strong>${esc(nombre)}</strong><br><small class="crm-gris"><a href="javascript:void(0)" data-abrir-acta="${esc(m.acta)}">acta ${esc(m.acta)}</a>${m.estado_tramite ? " · " + esc(m.estado_tramite) : ""}</small></td>
        <td>${esc(m.clase ?? "")}</td><td>${esc(tipoLegible(m.tipo))}</td>
        <td><a href="javascript:void(0)" data-pg-cliente="${m.cliente_id}">${esc(m.cliente)}</a></td>
        <td>${m.vigilar ? "Sí" : '<span class="crm-gris">No</span>'}</td>
        <td><label class="cl-switch" title="Pagó la vigilancia de esta marca en ${anio}"><input type="checkbox" data-pg-acta="${esc(m.acta)}" ${m.pago ? "checked" : ""}><span></span></label></td>
        <td><small class="crm-gris">${otros.join(", ") || "—"}</small></td></tr>`;
    }).join("") || '<tr><td colspan="7" class="crm-gris">Nada con ese filtro.</td></tr>'}</tbody></table></div>`;
  const tabla = $("pg-tabla");
  tabla.querySelectorAll("[data-pg-acta]").forEach(inp => inp.addEventListener("change", async () => {
    try {
      await apiJson("/api/cartera/vigilancia-pagos", "PUT", { anio, actas: [inp.dataset.pgActa], pago: inp.checked });
      const m = d.marcas.find(x => x.acta === inp.dataset.pgActa); m.pago = inp.checked;
      m.anios = inp.checked ? [...new Set([...(m.anios || []), anio])].sort() : (m.anios || []).filter(a => a !== anio);
      tablaPagosVigilancia(); est.resumen = null;
    } catch (e) { alert(e.message); inp.checked = !inp.checked; }
  }));
  tabla.querySelectorAll("[data-pg-todas]").forEach(b => b.addEventListener("click", async () => {
    const pago = b.dataset.pgTodas === "1";
    if (!confirm(`¿${pago ? "Marcar" : "Desmarcar"} como pagas en ${anio} las ${filas.length} marcas que se ven?`)) return;
    try { await apiJson("/api/cartera/vigilancia-pagos", "PUT", { anio, actas: filas.map(m => m.acta), pago }); cargarPagosVigilancia(); }
    catch (e) { alert(e.message); }
  }));
  tabla.querySelectorAll("[data-pg-cliente]").forEach(a => a.addEventListener("click", () => abrirCliente(+a.dataset.pgCliente)));
  tabla.querySelectorAll("[data-abrir-acta]").forEach(a => a.addEventListener("click", () => abrirActa(a.dataset.abrirActa)));
}

async function importarPagos(confirmar) {
  const e = $("pg-imp-estado"), res = $("pg-imp-res"), anio = pagosVig.anio;
  const texto = $("pg-texto").value;
  if (!texto.trim()) { e.textContent = "Pegá las filas de la planilla."; e.className = "cl-estado mal"; return; }
  e.textContent = confirmar ? "Marcando…" : "Buscando en la cartera…"; e.className = "cl-estado";
  try {
    const r = await apiJson("/api/cartera/vigilancia-pagos/importar", "POST", { anio, texto, confirmar });
    if (confirmar) {
      e.textContent = `Listo: ${r.encontradas.length} marcas quedaron como pagas en ${anio}.`; res.innerHTML = "";
      $("pg-texto").value = ""; return cargarPagosVigilancia();
    }
    e.textContent = "";
    res.innerHTML = `
      <p style="margin:8px 0 4px"><strong>${r.encontradas.length}</strong> encontradas en la cartera${r.no_encontradas.length ? ` · <strong class="crm-error" style="padding:0">${r.no_encontradas.length} no encontradas</strong>` : ""}.</p>
      ${r.no_encontradas.length ? `<details open><summary>No encontradas (sumalas al cliente en su ficha → Marcas, o corregí el nombre y volvé a pegar)</summary>
        <ul class="cl-lista-simple">${r.no_encontradas.map(f => `<li>${esc(f.linea)} <span class="crm-gris">— ${esc(f.error)}</span></li>`).join("")}</ul></details>` : ""}
      ${r.encontradas.length ? `<details><summary>Ver las encontradas</summary><ul class="cl-lista-simple">${r.encontradas.map(m =>
        `<li>${esc(m.denominacion || "")} · clase ${esc(m.clase ?? "")} · ${esc(tipoLegible(m.tipo))} · acta ${esc(m.acta)} · ${esc(m.cliente)}</li>`).join("")}</ul></details>
        <div class="cl-acciones"><button type="button" class="cl-btn" id="pg-confirmar">Marcar las ${r.encontradas.length} como pagas en ${anio}</button></div>` : ""}`;
    const b = $("pg-confirmar"); if (b) b.addEventListener("click", () => importarPagos(true));
  } catch (err) { e.textContent = err.message; e.className = "cl-estado mal"; }
}

function csvPagosVigilancia() {
  const anio = pagosVig.anio, filas = filasPagosVisibles();
  const c = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const txt = [["Marca", "Clase", "Tipo", "Acta", "Cliente", "Vigilamos", `Pagó ${anio}`, "Años pagos"].map(c).join(";"),
    ...filas.map(m => [m.denominacion, m.clase, tipoLegible(m.tipo), m.acta, m.cliente, m.vigilar ? "Sí" : "No", m.pago ? "Sí" : "No", (m.anios || []).join(" ")].map(c).join(";"))].join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + txt], { type: "text/csv;charset=utf-8" }));
  a.download = `Vigilancia paga ${anio}.csv`; document.body.appendChild(a); a.click(); a.remove();
}

async function pintarVigilanciaMarcas() {
  const cont = $("vg-marcas");
  if (!est.vgMarcas) cont.innerHTML = '<p class="crm-cargando">Cargando…</p>';
  try {
    const r = await api("/api/cartera/vigilancia/marcas");
    est.vgMarcas = r;
    const o = est.vgOrden || (est.vgOrden = { col: "denominacion", dir: 1 });
    const valor = m => o.col === "alertas_abiertas" ? Number(m.alertas_abiertas) : o.col === "umbral" ? (m.umbral_vigilancia || r.umbral_general)
      : String(m[o.col] ?? "").toLowerCase();
    const marcas = [...r.marcas].sort((a, b) => (valor(a) > valor(b) ? 1 : valor(a) < valor(b) ? -1 : 0) * o.dir);
    const th = (col, t) => `<th class="vg-orden" data-orden="${col}">${t}${o.col === col ? (o.dir > 0 ? " ▲" : " ▼") : ""}</th>`;
    cont.innerHTML = `<p class="crm-gris" style="margin:0 0 6px">Juez con IA: <strong>${r.juez_activo ? "activo" : "apagado (falta ANTHROPIC_API_KEY en el servidor)"}</strong> <button type="button" class="cl-btn sec mini" id="vg-probar-juez">Probar conexión</button> <span id="vg-juez-res"></span> · Umbral general (Ajustes): <strong>${r.umbral_general}%</strong> · Última corrida: <strong>${r.ultima_vigilancia ? fmtFechaHora(r.ultima_vigilancia) : "todavía no corrió"}</strong> (la vigilancia corre todos los días).${r.conceptos_pendientes ? ` · <strong>${r.conceptos_pendientes}</strong> marca(s) todavía sin conceptos${r.ia_disponible ? " (la IA los arma sola, de a tandas cada 20 minutos)" : " (la IA no está configurada: falta IA_API_KEY)"}.` : ""}</p>
      ${marcas.length ? `<div style="overflow-x:auto"><table class="cl-tabla"><thead><tr>${th("denominacion", "Marca")}${th("clase", "Clase")}${th("cliente_nombre", "Cliente")}<th title="Qué veredictos del juez con IA se muestran como alerta. Vale para toda la marca.">Sensibilidad</th>${th("umbral", "Umbral")}<th>Otros nombres</th><th title="Traducciones y sinónimos: si una solicitud nueva nombra uno, se alerta como «mismo concepto». Se corrigen en la ficha de la marca.">Conceptos</th>${th("alertas_abiertas", "Alertas")}</tr></thead><tbody>
      ${marcas.map(m => `<tr data-acta="${esc(m.acta)}"><td><a href="javascript:void(0)" data-ficha-acta="${esc(m.acta)}" data-nombre="${esc(m.denominacion || m.acta)}"><strong>${esc(m.denominacion || "(sin nombre)")}</strong></a><br><small class="crm-gris">acta ${esc(m.acta)}</small></td>
        <td>${esc(m.clase ?? "")}${m.vigilar_todas_clases ? ' <span class="cl-tag azul" title="Se compara contra todas las clases">todas</span>' : ""}</td>
        <td><a href="javascript:void(0)" data-cliente="${m.cliente_id}">${esc(m.cliente_nombre)}</a></td>
        <td><select data-sens>${Object.entries(SENSIBILIDADES).map(([k, t]) => `<option value="${k}" ${(m.sensibilidad_vigilancia || r.sensibilidad_default) === k ? "selected" : ""}>${t}</option>`).join("")}</select></td>
        <td><input type="number" min="40" max="100" data-umbral value="${m.umbral_vigilancia ?? ""}" placeholder="${r.umbral_general}" style="width:72px" title="Vacío = el general (${r.umbral_general}%)"> %${m.umbral_vigilancia ? "" : ' <small class="crm-gris">general</small>'}</td>
        <td><small>${esc(m.terminos_vigilancia || "—")}</small></td>
        <td><small>${esc(m.conceptos_vigilancia || "—")}</small></td>
        <td>${m.alertas_abiertas ? `<span class="cl-tag mal">${m.alertas_abiertas}</span>` : "—"}</td></tr>`).join("")}</tbody></table></div>
      <p class="cl-pie">${marcas.length} marca(s) vigilada(s). La <strong>sensibilidad</strong> decide qué veredictos del juez con IA se muestran (se aplica enseguida a las alertas ya juzgadas). El <strong>umbral</strong> es el filtro previo del motor: qué pares llegan al juez; el propio de una marca reemplaza al general y se aplica en la próxima corrida.</p>` : '<p class="vacio">No hay marcas vigiladas.</p>'}`;
    cont.querySelectorAll("[data-orden]").forEach(h => h.addEventListener("click", () => {
      o.dir = o.col === h.dataset.orden ? -o.dir : 1; o.col = h.dataset.orden; pintarVigilanciaMarcas();
    }));
    cont.querySelectorAll("[data-cliente]").forEach(a => a.addEventListener("click", () => abrirCliente(+a.dataset.cliente)));
    cont.querySelectorAll("[data-ficha-acta]").forEach(a => a.addEventListener("click", () => abrirFichaMarca(a.dataset.nombre, [a.dataset.fichaActa], "vigilancia")));
    $("vg-probar-juez").addEventListener("click", async () => {
      const res = $("vg-juez-res"); res.textContent = "Probando…";
      try {
        const j = await api("/api/cartera/vigilancia/juez");
        res.innerHTML = `${j.ok ? "✅" : "⚠️"} ${esc(j.detalle)}${j.totales ? ` · ${j.totales.juzgadas} alertas juzgadas, ${j.totales.descartadas_ia} descartadas por IA, ${j.totales.desacuerdos} con «No estoy de acuerdo», ${j.totales.sin_juzgar} abiertas sin juzgar` : ""}`;
      } catch (e) { res.textContent = e.message; }
    });
    cont.querySelectorAll("tr[data-acta] [data-sens]").forEach(sel => sel.addEventListener("change", async () => {
      try {
        await apiJson(`/api/cartera/marcas/${encodeURIComponent(sel.closest("tr").dataset.acta)}`, "PUT", { sensibilidad_vigilancia: sel.value });
        cargarResumen(); pintarVigilanciaMarcas();
      } catch (e) { alert(e.message); }
    }));
    cont.querySelectorAll("tr[data-acta] [data-umbral]").forEach(inp => inp.addEventListener("change", async () => {
      const valor = inp.value.trim() === "" ? null : parseInt(inp.value, 10);
      try {
        await apiJson(`/api/cartera/marcas/${encodeURIComponent(inp.closest("tr").dataset.acta)}`, "PUT", { umbral_vigilancia: valor });
        pintarVigilanciaMarcas();
      } catch (e) { alert(e.message); }
    }));
  } catch (e) { cont.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; }
}

async function probarNombre() {
  const res = $("pr-res"); const nombre = $("pr-nombre").value.trim();
  if (nombre.length < 2) return;
  res.innerHTML = '<p class="crm-cargando">Buscando…</p>';
  try {
    const r = await apiJson("/api/cartera/probar", "POST", { nombre, clase: $("pr-clase").value ? +$("pr-clase").value : null });
    res.innerHTML = r.resultados.length ? `<div style="overflow-x:auto"><table class="cl-tabla" style="margin-top:8px"><thead><tr><th>Parecido</th><th>Marca</th><th>Clase</th><th>Acta</th><th>Titular</th><th>Dónde está</th></tr></thead><tbody>
      ${r.resultados.map(x => `<tr><td>${tagNivel(x.nivel)} ${x.puntaje}%<br><small class="crm-gris">${esc(x.motivos || "")}</small></td><td><strong>${esc(x.nombre)}</strong></td><td>${esc(x.clase ?? "")}</td>
        <td><a class="link-acta" href="javascript:void(0)" data-abrir="${esc(x.acta)}">${esc(x.acta)} ↗</a></td><td>${esc(x.titular || "")}</td>
        <td>${x.boletin ? "boletín " + esc(x.boletin) : "pre-boletín"}${x.fecha_publicacion ? " · publicada " + crmFecha(x.fecha_publicacion) : ""}</td></tr>`).join("")}</tbody></table></div>
      <p class="crm-nota">Solo ve lo que pasó por los boletines procesados y el escaneo de actas: no es una búsqueda de anterioridades en toda la base de INPI.</p>`
      : '<p class="crm-gris" style="margin-top:8px">No hay nada parecido entre las solicitudes que conocemos.</p>';
    res.querySelectorAll("[data-abrir]").forEach(a => a.addEventListener("click", () => abrirActa(a.dataset.abrir)));
  } catch (e) { res.innerHTML = `<p class="crm-error">${esc(e.message)}</p>`; }
}

/* ── Vencimientos ───────────────────────────────────────────────── */
async function pintarVencimientos() {
  const cont = vista("vencimientos");
  cont.innerHTML = '<div class="cl-vista"><p class="crm-cargando">Cargando…</p></div>';
  try {
    const r = await api("/api/cartera/agenda");
    const grupos = [
      ["Vencidos o de hoy", p => p.dias <= 0], ["Próximos 7 días", p => p.dias > 0 && p.dias <= 7],
      ["Próximos 30 días", p => p.dias > 7 && p.dias <= 30], ["Próximos 90 días", p => p.dias > 30 && p.dias <= 90],
      ["Más adelante", p => p.dias > 90],
    ];
    const hechos = new Set();
    let html = "";
    grupos.forEach(([titulo, f]) => {
      const items = r.plazos.filter(f);
      if (!items.length) return;
      html += `<div class="cl-venc-sec"><h4>${titulo} (${items.length})</h4>${items.map(p => `
        <div class="cl-venc u-${p.urgencia}" data-cliente="${p.cliente_id}" ${p.trabajo_id ? `data-trabajo="${p.trabajo_id}" title="Abrir el trabajo en Seguimientos"` : ""}>
          <span class="f">${crmFecha(p.fecha)}<small>${crmUrgencia(p)}</small></span>
          <span><strong>${esc(p.titulo)}</strong><br><span class="crm-gris">${esc(p.cliente || "")}${p.marca ? " · " + esc(p.marca) : ""}${p.clase ? " (clase " + esc(p.clase) + ")" : ""}${p.acta ? " · acta " + esc(p.acta) : ""}</span>
          ${p.detalle ? `<br><small class="crm-gris">${esc(p.detalle)}</small>` : ""}</span></div>`).join("")}</div>`;
    });
    cont.innerHTML = `<div class="cl-vista">${html || '<p class="vacio">No hay plazos a la vista en la cartera.</p>'}
      <p class="crm-nota">Incluye los vencimientos de los trabajos abiertos en Seguimientos (un clic abre el trabajo), renovaciones, DJ de uso de medio término, cierre de oposiciones de terceros, oposiciones recibidas y los plazos para oponerse a marcas parecidas detectadas por la vigilancia. Fechas orientativas: confirmar siempre en el expediente.</p></div>`;
    cont.querySelectorAll("[data-cliente]").forEach(el => el.addEventListener("click", () => el.dataset.trabajo ? irATrabajo(el.dataset.trabajo)
      : el.dataset.cliente && el.dataset.cliente !== "null" && abrirCliente(+el.dataset.cliente)));
  } catch (e) { cont.innerHTML = `<div class="cl-vista"><p class="crm-error">No se pudo cargar (${esc(e.message)}).</p></div>`; }
}

/* ── Por matrícula ──────────────────────────────────────────────── */
async function pintarMatricula() {
  const cont = vista("matricula");
  cont.innerHTML = '<div class="cl-vista"><p class="crm-cargando">Cargando…</p></div>';
  try {
    const [r, cl] = await Promise.all([api("/api/cartera/por-matricula"), api("/api/clientes?activos=true")]);
    est.clientes = cl.clientes; est.origenes = cl.origenes;
    $("badge-matricula").textContent = r.grupos.length ? String(r.grupos.length) : "";
    const chips = r.matriculas.map(m => `<span class="cl-chip">${esc(m)}<button type="button" data-borrar-mat="${esc(m)}" title="Quitar">×</button></span>`).join("");
    const opcionesClientes = cl.clientes.map(c => `<option value="${c.id}">${esc(c.nombre)}</option>`).join("");
    cont.innerHTML = `<div class="cl-vista">
      <div class="cl-caja" style="margin-top:12px"><strong>Matrículas del estudio</strong>
        <p class="crm-gris" style="margin:4px 0">Todo lo que se presente con estas matrículas aparece acá. Si el CUIT es de un cliente, entra solo a su cartera; si no, queda como propuesta para que decidas.</p>
        <div class="cl-chips">${chips || '<span class="crm-gris">Todavía no cargaste ninguna.</span>'}</div>
        <div class="cl-barra" style="padding:0"><label>Matrícula<input id="mat-num" style="width:130px" placeholder="número"></label>
          <label>Nombre (opcional)<input id="mat-nom" placeholder="ej. Socio"></label>
          <button type="button" class="cl-btn" id="mat-add">Agregar</button></div></div>
      <h4 style="margin:18px 0 6px">Propuestas para sumar a la cartera (${r.total_marcas} marca(s) de ${r.grupos.length} titular(es))</h4>
      ${r.grupos.length ? "" : '<p class="vacio">No hay propuestas pendientes.</p>'}
      ${r.grupos.map((g, i) => `<div class="cl-grupo" data-g="${i}">
        <h4>${esc(g.titular || "(sin titular)")} <span class="crm-gris" style="font-weight:400">${g.cuit ? "CUIT " + esc(g.cuit) : "sin CUIT"}</span>
          ${g.clientes_posibles.length ? g.clientes_posibles.map(c => `<span class="cl-tag ok">cliente: ${esc(c.nombre)}</span>`).join(" ") : ""}</h4>
        <div style="overflow-x:auto"><table class="cl-tabla"><tbody>${g.marcas.map(m => `<tr><td style="width:24px"><input type="checkbox" checked data-acta="${esc(m.acta)}"></td>
          <td>${esc(m.acta)}</td><td><strong>${esc(m.denominacion_inpi || "(sin nombre)")}</strong></td><td>clase ${esc(m.clase ?? "?")}</td>
          <td>mat. ${esc(m.matricula_agente)}</td><td>${m.fecha_presentacion ? crmFecha(m.fecha_presentacion) : ""}</td><td>${m.boletin ? "boletín " + esc(m.boletin) : "pre-boletín"}</td></tr>`).join("")}</tbody></table></div>
        <div class="cl-acciones"><select data-cliente-sel><option value="">Sumar a un cliente existente…</option>${opcionesClientes}</select>
          <button type="button" class="cl-btn sec" data-ir-existente>Sumar</button>
          <button type="button" class="cl-btn" data-ir-nuevo>Crear cliente nuevo con estos datos</button>
          <button type="button" class="cl-btn peligro" data-descartar>No es de cartera (descartar)</button></div></div>`).join("")}</div>`;
    $("mat-add").addEventListener("click", async () => {
      try { await apiJson("/api/cartera/matriculas", "POST", { matricula: $("mat-num").value, nombre: $("mat-nom").value }); pintarMatricula(); cargarResumen(); }
      catch (e) { alert(e.message); }
    });
    cont.querySelectorAll("[data-borrar-mat]").forEach(b => b.addEventListener("click", async () => {
      if (!confirm(`¿Quitar la matrícula ${b.dataset.borrarMat}?`)) return;
      await pedir(() => apiJson(`/api/cartera/matriculas/${encodeURIComponent(b.dataset.borrarMat)}`, "DELETE")); pintarMatricula();
    }));
    cont.querySelectorAll(".cl-grupo").forEach(div => {
      const g = r.grupos[+div.dataset.g];
      const actas = () => [...div.querySelectorAll("[data-acta]:checked")].map(i => i.dataset.acta);
      const despues = () => { cargarResumen(); pintarMatricula(); pintarClientes(); };
      div.querySelector("[data-ir-existente]").addEventListener("click", async () => {
        const id = div.querySelector("[data-cliente-sel]").value;
        if (!id) return alert("Elegí el cliente al que se suman.");
        if (!actas().length) return;
        try { const x = await apiJson("/api/cartera/por-matricula/asignar", "POST", { actas: actas(), cliente_id: +id }); despues(); alert(`${x.sumadas} marca(s) sumada(s).`); }
        catch (e) { alert(e.message); }
      });
      div.querySelector("[data-ir-nuevo]").addEventListener("click", async () => {
        if (!actas().length) return;
        await abrirModalNuevoCliente({ nombre: g.titular || "", cuit: g.cuit || "", origen: "cartera" }, async cliente => {
          try { await apiJson("/api/cartera/por-matricula/asignar", "POST", { actas: actas(), cliente_id: cliente.id }); cerrarModal(); despues(); abrirCliente(cliente.id); }
          catch (e) { alert(e.message); }
        });
      });
      div.querySelector("[data-descartar]").addEventListener("click", async () => {
        if (!actas().length || !confirm(`¿Descartar ${actas().length} marca(s)? No vuelven a proponerse.`)) return;
        await pedir(() => apiJson("/api/cartera/por-matricula/descartar", "POST", { actas: actas() })); despues();
      });
    });
  } catch (e) { cont.innerHTML = `<div class="cl-vista"><p class="crm-error">No se pudo cargar (${esc(e.message)}).</p></div>`; }
}

/* ── Ajustes ────────────────────────────────────────────────────── */
async function pintarAjustes() {
  const cont = vista("ajustes");
  cont.innerHTML = '<div class="cl-vista"><p class="crm-cargando">Cargando…</p></div>';
  try {
    const r = await api("/api/cartera/ajustes");
    const c = r.config;
    cont.innerHTML = `<div class="cl-vista">
      <h4 style="margin:16px 0 6px">Sensibilidad de la vigilancia</h4>
      <div class="cl-caja"><form class="cl-form" id="aj-form">
        <label>Puntaje mínimo para crear una alerta<input type="number" name="umbral" min="40" max="100" value="${esc(c.umbral)}"></label>
        <label>Nivel «media» desde<input type="number" name="nivel_media" min="40" max="100" value="${esc(c.nivel_media)}"></label>
        <label>Nivel «alta» desde<input type="number" name="nivel_alta" min="40" max="100" value="${esc(c.nivel_alta)}"></label>
        <label>Comparar contra solicitudes de los últimos (meses)<input type="number" name="meses_universo" min="1" max="60" value="${esc(c.meses_universo)}"></label></form>
        <div class="cl-acciones"><button type="button" class="cl-btn" id="aj-guardar">Guardar</button><span class="cl-estado" id="aj-estado"></span></div>
        <p class="crm-nota">Bajar el puntaje mínimo genera más alertas (más falsos positivos). Un cambio se aplica desde la próxima corrida de la vigilancia; las alertas ya creadas no se tocan.</p></div>

      <h4 style="margin:18px 0 6px">Poder: datos del apoderado</h4>
      <div class="cl-caja"><p class="crm-gris" style="margin:0 0 6px">Va en el poder después de «Por el presente otorgo a…». Dejalo vacío y guardá para volver al texto original.</p>
        <textarea id="aj-apoderado" rows="3"></textarea>
        <div class="cl-acciones"><button type="button" class="cl-btn" id="aj-apoderado-guardar">Guardar</button><span class="cl-estado" id="aj-apoderado-estado"></span></div></div>

      <h4 style="margin:18px 0 6px">Clases relacionadas</h4>
      <p class="crm-gris" style="margin:0 0 4px">Clases de Niza que suelen chocar entre sí (por ejemplo indumentaria 25 y su venta, 35). Una marca parecida en una clase relacionada alerta con un descuento chico; en una clase sin relación solo alerta si es casi idéntica (o si la marca se vigila «en todas las clases»).</p>
      <div class="cl-chips">${r.clases_relacionadas.map(p => `<span class="cl-chip">${p.clase_a} ↔ ${p.clase_b}<button type="button" data-quitar-par="${p.clase_a},${p.clase_b}" title="Quitar">×</button></span>`).join("")}</div>
      <div class="cl-barra" style="padding:0"><label>Clase<input id="par-a" type="number" min="1" max="45" style="width:80px"></label>
        <label>Clase<input id="par-b" type="number" min="1" max="45" style="width:80px"></label>
        <button type="button" class="cl-btn sec" id="par-add">Agregar par</button></div>

      <h4 style="margin:18px 0 6px">Palabras genéricas</h4>
      <p class="crm-gris" style="margin:0 0 4px">Palabras que no distinguen una marca (GRUPO, SERVICIOS, ARGENTINA…): el sistema las ignora al comparar, para no alertar por «GRUPO ALFA» vs «GRUPO BETA».</p>
      <div class="cl-chips">${r.palabras_genericas.map(p => `<span class="cl-chip">${esc(p)}<button type="button" data-quitar-pal="${esc(p)}" title="Quitar">×</button></span>`).join("")}</div>
      <div class="cl-barra" style="padding:0"><label>Palabra<input id="pal-new" style="width:180px"></label>
        <button type="button" class="cl-btn sec" id="pal-add">Agregar</button></div></div>`;
    api("/api/poderes-apoderado").then(a => { $("aj-apoderado").value = a.texto; }).catch(() => {});
    $("aj-apoderado-guardar").addEventListener("click", async () => {
      const e = $("aj-apoderado-estado");
      try { await apiJson("/api/poderes-apoderado", "PUT", { texto: $("aj-apoderado").value }); e.textContent = "Guardado."; e.className = "cl-estado";
            const a = await api("/api/poderes-apoderado"); $("aj-apoderado").value = a.texto; }
      catch (err) { e.textContent = err.message; e.className = "cl-estado mal"; }
    });
    $("aj-guardar").addEventListener("click", async () => {
      const f = $("aj-form").elements; const e = $("aj-estado");
      try {
        await apiJson("/api/cartera/ajustes", "PUT", { umbral: +f.umbral.value, nivel_media: +f.nivel_media.value, nivel_alta: +f.nivel_alta.value, meses_universo: +f.meses_universo.value });
        e.textContent = "Guardado ✓"; e.className = "cl-estado";
      } catch (x) { e.textContent = x.message; e.className = "cl-estado mal"; }
    });
    $("par-add").addEventListener("click", async () => {
      try { await apiJson("/api/cartera/ajustes/clases", "POST", { clase_a: +$("par-a").value, clase_b: +$("par-b").value }); pintarAjustes(); } catch (e) { alert(e.message); }
    });
    cont.querySelectorAll("[data-quitar-par]").forEach(b => b.addEventListener("click", async () => {
      const [a, bb] = b.dataset.quitarPar.split(",");
      await pedir(() => apiJson(`/api/cartera/ajustes/clases?clase_a=${a}&clase_b=${bb}`, "DELETE")); pintarAjustes();
    }));
    $("pal-add").addEventListener("click", async () => {
      try { await apiJson("/api/cartera/ajustes/palabras", "POST", { palabra: $("pal-new").value }); pintarAjustes(); } catch (e) { alert(e.message); }
    });
    cont.querySelectorAll("[data-quitar-pal]").forEach(b => b.addEventListener("click", async () => {
      await pedir(() => apiJson(`/api/cartera/ajustes/palabras?palabra=${encodeURIComponent(b.dataset.quitarPal)}`, "DELETE")); pintarAjustes();
    }));
  } catch (e) { cont.innerHTML = `<div class="cl-vista"><p class="crm-error">No se pudo cargar (${esc(e.message)}).</p></div>`; }
}


/* ── Formularios para clientes ─────────────────────────────────── */
function tamanoLegible(b) { return b >= 1024 * 1024 ? (b / 1024 / 1024).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB"; }

/* ── Poder para firmar ─────────────────────────────────────────── */
async function bajarArchivo(url, opciones, nombreDefecto) {
  const r = await fetch(url, { credentials: "include", ...opciones });
  if (r.status === 401 && typeof irAlLogin === "function") irAlLogin();
  if (!r.ok) {
    let d = `${r.status}`; try { d = (await r.json()).detail || d; } catch (_) {}
    throw new Error(d);
  }
  const cd = r.headers.get("Content-Disposition") || "";
  const m = cd.match(/filename\*=UTF-8''([^;]+)/);
  const nombre = m ? decodeURIComponent(m[1]) : nombreDefecto;
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = nombre;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

function htmlPoderes(lista) {
  if (!lista || !lista.length) return "";
  return `<ul class="cl-lista-simple">${lista.map(p => `<li data-poder="${p.id}">
      <span class="crm-gris">${fmtFechaHora(p.generado_en)}${p.generado_por ? " · " + esc(p.generado_por) : ""}</span> ·
      ${p.datos.modelo === "simple_marcas" ? '<span class="cl-tag">Poder simple marcas</span> ' : ""}${p.datos.firmantes > 1 ? `<span class="cl-tag">${p.datos.firmantes} titulares</span> ` : ""}${esc((p.datos.otorgante || "").slice(0, 60))} · lugar y fecha: ${esc(p.datos.lugar)}, ${crmFecha(p.datos.fecha)}
      <button type="button" class="cl-btn sec mini" data-bajar-poder="pdf">PDF</button>
      <button type="button" class="cl-btn sec mini" data-bajar-poder="docx">Word</button>
      <button type="button" class="cl-btn peligro mini" data-borrar-poder title="Saca este poder de la lista">×</button></li>`).join("")}</ul>`;
}

// Los generadores de escritos viven en escritos.js (27/11/2026): se usan igual desde la ficha del trabajo en
// Seguimientos. Acá solo se abre / cierra cada caja y, al generar un poder, se recarga la lista de poderes.
function _cajaEscrito(id) {
  const caja = $(id);
  if (!caja.hidden) { caja.hidden = true; return null; }
  caja.hidden = false;
  return caja;
}
async function _recargarPoderes(clienteId) {
  const d = await api(`/api/clientes/${clienteId}`);
  $("cli-poderes-lista").innerHTML = "<h4>Poderes generados</h4>" + htmlPoderes(d.poderes);
  conectarPoderes(clienteId);
}
function abrirGeneradorPoder(clienteId) {
  const caja = _cajaEscrito("cli-poder");
  if (caja) Escritos.poder(caja, clienteId, { tiposPersona: est.tiposPersona, alListo: () => _recargarPoderes(clienteId) });
}
function abrirGeneradorPoderSimple(clienteId) {
  const caja = _cajaEscrito("cli-poder-simple");
  if (caja) Escritos.poderSimple(caja, clienteId, { alListo: () => _recargarPoderes(clienteId) });
}
function abrirGeneradorToma(clienteId) {
  const caja = _cajaEscrito("cli-toma");
  if (caja) Escritos.toma(caja, clienteId);
}
function abrirGeneradorDesiste(clienteId) {
  const caja = _cajaEscrito("cli-desiste");
  if (caja) Escritos.desiste(caja, clienteId);
}

function conectarPoderes(clienteId) {
  const cont = $("cli-poderes-lista");
  if (!cont) return;
  cont.querySelectorAll("[data-bajar-poder]").forEach(b => b.addEventListener("click", () =>
    pedir(() => bajarArchivo(`/api/poderes/${b.closest("[data-poder]").dataset.poder}?formato=${b.dataset.bajarPoder}`, {}, "Poder." + b.dataset.bajarPoder))));
  cont.querySelectorAll("[data-borrar-poder]").forEach(b => b.addEventListener("click", async () => {
    await pedir(() => apiJson(`/api/poderes/${b.closest("[data-poder]").dataset.poder}`, "DELETE"));
    b.closest("li").remove();
  }));
}

/* ── Informes (viabilidad marcaria para el cliente + informe IA interno + Informe Oposición IA + Informe Vista IA) ── */
function htmlInformes(lista) {
  if (!lista || !lista.length) return '<p class="crm-gris" style="margin-top:12px">Todavía no hay informes. Pegá el JSON que generó la IA con alguno de los botones.</p>';
  const cli = lista.filter(i => i.tipo === "cliente"), inte = lista.filter(i => i.tipo === "interno"), opo = lista.filter(i => i.tipo === "oposicion"),
    vis = lista.filter(i => i.tipo === "vista"), avz = lista.filter(i => i.tipo === "oposicion_avanzado" || i.tipo === "vista_avanzado");
  const quien = i => `<span class="crm-gris">${fmtFechaHora(i.generado_en)}${i.generado_por ? " · " + esc(i.generado_por) : ""}</span>`;
  let h = "";
  if (cli.length) h += `<h4>Informes preliminares (para el cliente)</h4><ul class="cl-lista-simple">${cli.map(i => `<li data-informe="${i.id}">
      ${quien(i)} · <strong>${esc(i.marca || "")}</strong>${i.referencia ? ` · <span class="cl-tag">${esc(i.referencia)}</span>` : ""}${i.fecha_informe ? " · fecha del informe " + esc(i.fecha_informe) : ""}${i.formato === 1 ? ' <span class="crm-gris">(formato anterior)</span>' : ""}
      <a class="cl-btn mini" style="text-decoration:none;display:inline-block" href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abre el PDF en una pestaña nueva, con su propio link">Abrir link ↗</a>
      <button type="button" class="cl-btn sec mini" data-inf-pdf>PDF</button>
      <button type="button" class="cl-btn sec mini" data-inf-json title="Bajar el JSON con el que se armó">JSON</button>
      <button type="button" class="cl-btn peligro mini" data-inf-borrar title="Borrar este informe">×</button></li>`).join("")}</ul>`;
  if (opo.length) h += `<h4>Informes Oposición IA</h4><ul class="cl-lista-simple">${opo.map(i => {
    const r = i.resumen || {};
    const col = /^(muy bajas|bajas)$/.test(r.chances || "") ? "mal" : /^(bajas a medias|medias)$/.test(r.chances || "") ? "aviso" : r.chances ? "ok" : "";
    const vto = /^(\d{4})-(\d{2})-(\d{2})$/.exec(r.vencimiento || "");
    return `<li data-informe="${i.id}">
      ${quien(i)} · <strong>${esc(i.marca || "")}</strong>${(r.oponentes || []).length ? ` vs. ${esc(r.oponentes.join(", "))}` : ""}
      ${r.chances ? ` · <span class="cl-tag ${col}">chances ${esc(r.chances)}</span>` : ""}${(r.actas || []).length ? ` · actas ${esc(r.actas.join(", "))}` : ""}${vto ? ` · vencen los 3 meses el ${vto[3]}/${vto[2]}/${vto[1]}` : ""}
      <a class="cl-btn mini" style="text-decoration:none;display:inline-block" href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abre el informe completo en una pestaña nueva">Abrir link ↗</a>
      <button type="button" class="cl-btn sec mini" data-inf-json title="Bajar el JSON completo">JSON</button>
      <button type="button" class="cl-btn peligro mini" data-inf-borrar title="Borrar este informe">×</button>
      ${r.camino ? `<div class="crm-gris" style="margin-top:4px;font-size:12.5px">→ ${esc(r.camino)}</div>` : ""}</li>`; }).join("")}</ul>`;
  if (vis.length) h += `<h4>Informes Vista IA</h4><ul class="cl-lista-simple">${vis.map(i => {
    const r = i.resumen || {};
    const col = /^(muy bajas|bajas)$/.test(r.chances || "") ? "mal" : /^(bajas a medias|medias)$/.test(r.chances || "") ? "aviso" : r.chances ? "ok" : "";
    const vto = /^(\d{4})-(\d{2})-(\d{2})$/.exec(r.vencimiento || "");
    return `<li data-informe="${i.id}">
      ${quien(i)} · <strong>${esc(i.marca || "")}</strong>${(r.articulos || []).length ? ` · ${esc(r.articulos.join(", "))}` : ""}
      ${r.chances ? ` · <span class="cl-tag ${col}">chances ${esc(r.chances)}</span>` : ""}${(r.actas || []).length ? ` · actas ${esc(r.actas.join(", "))}` : ""}${vto ? ` · vence la vista el ${vto[3]}/${vto[2]}/${vto[1]}` : ""}
      <a class="cl-btn mini" style="text-decoration:none;display:inline-block" href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abre el informe completo en una pestaña nueva">Abrir link ↗</a>
      <button type="button" class="cl-btn sec mini" data-inf-json title="Bajar el JSON completo">JSON</button>
      <button type="button" class="cl-btn peligro mini" data-inf-borrar title="Borrar este informe">×</button>
      ${r.camino ? `<div class="crm-gris" style="margin-top:4px;font-size:12.5px">→ ${esc(r.camino)}</div>` : ""}</li>`; }).join("")}</ul>`;
  if (avz.length) h += `<h4>Informes avanzados (para el cliente, en Word)</h4><ul class="cl-lista-simple">${avz.map(i => {
    const r = i.resumen || {};
    const col = /^(muy bajas|bajas)$/.test(r.chances || "") ? "mal" : /^(bajas a medias|medias)$/.test(r.chances || "") ? "aviso" : r.chances ? "ok" : "";
    return `<li data-informe="${i.id}">
      ${quien(i)} · <strong>${esc(i.marca || "")}</strong> · ${i.tipo === "vista_avanzado" ? "vista" : "oposición"}${(r.oponentes || []).length ? ` vs. ${esc(r.oponentes.join(", "))}` : ""}
      ${r.chances ? ` · <span class="cl-tag ${col}">chances ${esc(r.chances)}</span>` : ""}${r.pendientes ? ` · <span class="cl-tag aviso">${r.pendientes} pendiente(s)</span>` : ""}
      <a class="cl-btn mini" style="text-decoration:none;display:inline-block" href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abre el informe en una pestaña nueva">Abrir link ↗</a>
      <a class="cl-btn sec mini" style="text-decoration:none;display:inline-block" href="/api/informes/${i.id}/word" title="Bajar el Word con el formato de Smarties">Word</a>
      <button type="button" class="cl-btn sec mini" data-inf-json title="Bajar el JSON completo">JSON</button>
      <button type="button" class="cl-btn peligro mini" data-inf-borrar title="Borrar este informe">×</button></li>`; }).join("")}</ul>`;
  if (inte.length) h += `<h4>Informes IA internos</h4><ul class="cl-lista-simple">${inte.map(i => {
    const r = i.resumen || {};
    return `<li data-informe="${i.id}">
      ${quien(i)} · <strong>${esc(i.marca || "")}</strong>${r.referencia ? ` · <span class="cl-tag">${esc(r.referencia)}</span>` : ""} · ${r.identicas ? `<span class="cl-tag mal">${r.identicas} coincidencia(s) exacta(s)</span>` : '<span class="cl-tag ok">sin coincidencias exactas</span>'}
      · ${(r.relevantes || []).length} antecedente(s) relevante(s)${r.antecedentes_listados ? ` · ${r.antecedentes_listados} listados` : ""}
      <a class="cl-btn mini" style="text-decoration:none;display:inline-block" href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abre el informe completo en una pestaña nueva, con su propio link">Abrir link ↗</a>
      <button type="button" class="cl-btn sec mini" data-inf-ver>Ver resumen</button>
      <button type="button" class="cl-btn sec mini" data-inf-json title="Bajar el JSON completo">JSON</button>
      <button type="button" class="cl-btn peligro mini" data-inf-borrar title="Borrar este informe">×</button>
      <div class="cl-caja" data-inf-detalle hidden style="margin-top:8px">
        ${r.fecha_consulta ? `<p class="crm-gris" style="margin:0 0 6px">Consulta a INPI: ${esc(r.fecha_consulta)}</p>` : ""}
        ${r.observaciones ? `<p style="margin:0 0 8px"><strong>Para revisar:</strong> ${esc(r.observaciones)}</p>` : ""}
        ${(r.relevantes || []).length ? `<div style="overflow-x:auto"><table class="cl-tabla"><thead><tr><th>Acta</th><th>Marca</th><th>Clase</th><th>Titular</th><th>Vigencia</th><th>Por qué importa</th></tr></thead><tbody>
          ${r.relevantes.map(a => `<tr><td>${a.acta ? `<a class="link-acta" href="javascript:void(0)" data-inf-acta="${esc(a.acta)}" data-nombre="${esc(a.denominacion)}">${esc(a.acta)} ↗</a>` : ""}</td><td>${esc(a.denominacion)}</td><td>${esc(a.clase)}</td><td>${esc(a.titular)}</td><td>${esc(a.vigencia)}</td><td><small>${esc(a.por_que_es_relevante)}</small></td></tr>`).join("")}
          </tbody></table></div>` : ""}
        ${(r.limitaciones || []).length ? `<p class="crm-nota" style="margin-top:8px">Limitaciones: ${r.limitaciones.map(esc).join(" · ")}</p>` : ""}
      </div></li>`; }).join("")}</ul>`;
  return h;
}

function conectarInformes(clienteId) {
  const cont = $("cli-informes-lista");
  if (!cont) return;
  const iid = b => b.closest("[data-informe]").dataset.informe;
  cont.querySelectorAll("[data-inf-pdf]").forEach(b => b.addEventListener("click", () =>
    pedir(() => bajarArchivo(`/api/informes/${iid(b)}/pdf`, {}, "Informe_Preliminar.pdf"))));
  cont.querySelectorAll("[data-inf-json]").forEach(b => b.addEventListener("click", () =>
    pedir(() => bajarArchivo(`/api/informes/${iid(b)}/json`, {}, "Informe.json"))));
  cont.querySelectorAll("[data-inf-ver]").forEach(b => b.addEventListener("click", () => {
    const det = b.closest("li").querySelector("[data-inf-detalle]");
    det.hidden = !det.hidden; b.textContent = det.hidden ? "Ver resumen" : "Ocultar";
  }));
  cont.querySelectorAll("[data-inf-borrar]").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("¿Borrar este informe? No se puede deshacer.")) return;
    await pedir(() => apiJson(`/api/informes/${iid(b)}`, "DELETE"));
    recargarInformes(clienteId);
  }));
  cont.querySelectorAll("[data-inf-acta]").forEach(a => a.addEventListener("click", () => {
    abrirActa(a.dataset.infActa);
  }));
}

async function recargarInformes(clienteId) {
  const r = await api(`/api/clientes/${clienteId}/informes`);
  $("cli-informes-lista").innerHTML = htmlInformes(r.informes);
  const n = document.querySelector('[data-ctab="informes"]');
  if (n) n.innerHTML = `Informes${r.informes.length ? ` <span class="fm-n">${r.informes.length}</span>` : ""}`;
  conectarInformes(clienteId);
}

// Vista previa local del JSON pegado (el panel lo vuelve a validar al guardar).
function previaInforme(texto, tipo) {
  const t = texto.trim().replace(/^```[a-zA-Z]*\s*|\s*```$/g, "");
  if (!t) return { ok: false, html: "" };
  let d;
  try { d = JSON.parse(t); } catch (e) { return { ok: false, html: `<span class="crm-error" style="padding:0">No es un JSON válido: ${esc(e.message)}</span>` }; }
  if (tipo === "cliente") {
    if (d.tipo === "informe_viabilidad_interno") return { ok: false, html: '<span class="crm-error" style="padding:0">Ese es el JSON interno: va en «Adjuntar informe IA interno».</span>' };
    const e = d.encabezado || {}, sec = Array.isArray(d.secciones) ? d.secciones : [];
    // Formato 2 (modelo ATELIER ASTRANITY, desde el 28/10/2026): trae título, referencia INFPR y firma en líneas.
    const v2 = Number(d.version || 0) >= 2 || "titulo" in d || "referencia" in e || typeof e.web === "object";
    const textos = JSON.stringify(v2 ? [d.titulo, sec] : [e.actividad, e.antecedentes, e.logo, d.introduccion, sec]);
    const clase = textos.match(/\bclases?\s*(n[°ºo.]*\s*)?\d+/i);
    const corchete = v2 && textos.match(/\[[A-ZÁÉÍÓÚÑ ]{3,}\]/);
    const sinTitulo = v2 && sec.some(s => s && typeof s === "object" && !String(s.titulo || "").trim());
    const ref = e.referencia && !/^INFPR-?$/i.test(String(e.referencia).trim()) ? esc(e.referencia) : "se asigna sola al generar";
    return { ok: !!e.marca_pretendida && sec.length > 0 && !clase && !corchete && !sinTitulo, html:
      `Marca: <strong>${esc(e.marca_pretendida || "— falta —")}</strong> · fecha ${esc(e.fecha || e.fecha_informe || (v2 ? "hoy" : "—"))}` +
      (v2 ? ` · referencia ${ref}` : ' · <span class="crm-gris">formato anterior</span>') + ` · ${sec.length} sección(es)` +
      (clase ? `<br><span class="crm-error" style="padding:0">Menciona «${esc(clase[0])}»: el informe al cliente no puede mostrar números de clase.</span>` : "") +
      (corchete ? `<br><span class="crm-error" style="padding:0">Quedó «${esc(corchete[0])}» sin reemplazar.</span>` : "") +
      (sinTitulo ? '<br><span class="crm-error" style="padding:0">Hay una sección sin título: en este formato todas llevan título.</span>' : "") };
  }
  if (d.tipo === "informe_viabilidad_cliente" || (d.secciones && d.encabezado)) return { ok: false, html: '<span class="crm-error" style="padding:0">Ese es el JSON para el cliente: va en «Generar informe de viabilidad marcaria».</span>' };
  const marca = (d.caso || {}).marca_pretendida || d.marca_pretendida || "";
  const b = d.busqueda_inpi || {};
  const exactas = (b.coincidencias_exactas || b.identicas || []).length;
  return { ok: !!marca, html: `Marca: <strong>${esc(marca || "— falta caso.marca_pretendida —")}</strong> · ${exactas} coincidencia(s) exacta(s) · ${(b.antecedentes_relevantes || []).length} antecedente(s) relevante(s)` };
}

function abrirCajaInforme(clienteId, tipo) {
  const caja = $(tipo === "cliente" ? "cli-inf" : "cli-iai");
  const otra = $(tipo === "cliente" ? "cli-iai" : "cli-inf");
  otra.hidden = true;
  if (!caja.hidden) { caja.hidden = true; return; }
  caja.hidden = false;
  caja.innerHTML = tipo === "cliente" ? `
    <p class="crm-gris" style="margin:0 0 8px">Pegá el JSON <strong>para el cliente</strong> que generó la IA (skill «informe-viabilidad-marcaria», archivo <em>…_cliente.json</em>). El panel arma el PDF «Informe preliminar de viabilidad marcaria» con el formato aprobado (modelo ATELIER ASTRANITY) y lo guarda acá. Si el JSON no trae la <strong>referencia INFPR</strong>, el panel asigna la siguiente; si es una corrección de la misma marca, conserva la que ya tenía. No deja generarlo si el texto menciona un número de clase o usa expresiones que los criterios no permiten.</p>
    <textarea id="inf-texto" rows="8" spellcheck="false" placeholder='{ "tipo": "informe_viabilidad_cliente", "encabezado": { … }, "secciones": [ … ] }' style="font-family:ui-monospace,monospace;font-size:12px"></textarea>
    <div class="crm-gris" id="inf-previa" style="margin-top:6px"></div>
    <div class="cl-acciones"><button type="button" class="cl-btn" id="inf-ir" disabled>Generar PDF</button>
      <span class="cl-estado" id="inf-estado"></span></div>` : `
    <p class="crm-gris" style="margin:0 0 8px">Pegá el JSON <strong>interno</strong> que generó la IA (archivo <em>…_interno.json</em>): búsquedas, antecedentes y observaciones. Queda guardado en la ficha para el análisis completo; no se manda al cliente.</p>
    <textarea id="inf-texto-i" rows="8" spellcheck="false" placeholder='{ "tipo": "informe_viabilidad_interno", "caso": { … }, "busqueda_inpi": { … } }' style="font-family:ui-monospace,monospace;font-size:12px"></textarea>
    <div class="crm-gris" id="inf-previa-i" style="margin-top:6px"></div>
    <div class="cl-acciones"><button type="button" class="cl-btn" id="inf-ir-i" disabled>Guardar informe interno</button>
      <span class="cl-estado" id="inf-estado-i"></span></div>`;
  const suf = tipo === "cliente" ? "" : "-i";
  const ta = $("inf-texto" + suf), previa = $("inf-previa" + suf), ir = $("inf-ir" + suf), estado = $("inf-estado" + suf);
  ta.addEventListener("input", () => { const p = previaInforme(ta.value, tipo); previa.innerHTML = p.html; ir.disabled = !p.ok; });
  ta.focus();
  ir.addEventListener("click", async () => {
    estado.className = "cl-estado"; estado.textContent = tipo === "cliente" ? "Generando…" : "Guardando…"; ir.disabled = true;
    try {
      const r = await apiJson(`/api/clientes/${clienteId}/informes/${tipo}`, "POST", { texto: ta.value });
      if (tipo === "cliente") await bajarArchivo(`/api/informes/${r.id}/pdf`, {}, r.archivo || "Informe_Preliminar.pdf");
      estado.textContent = tipo === "cliente" ? `Listo${r.referencia ? " (" + r.referencia + ")" : ""}: se descargó el PDF y quedó guardado abajo.` : "Listo: quedó guardado abajo.";
      ta.value = ""; previa.innerHTML = "";
      await recargarInformes(clienteId);
    } catch (e) { estado.textContent = e.message; estado.className = "cl-estado mal"; ir.disabled = false; }
  });
}

function htmlRespuesta(f, { enFicha = false } = {}) {
  window._formsDescripcion = window._formsDescripcion || {}; window._formsDescripcion[f.id] = f;
  // 01/12/2026: un formulario con el mismo CUIT o mail que quedó vinculado a otro cliente (posible duplicado)
  const otro = enFicha && f.otro_cliente_id ? `<p class="cl-res-forms-otro">⚠ Este formulario quedó vinculado a otro cliente (<a href="/clientes?cliente=${f.otro_cliente_id}&ctab=datos">${esc(f.otro_cliente_nombre || "#" + f.otro_cliente_id)}</a>) que tiene el mismo CUIT o mail: puede ser un duplicado. Si es el mismo, usá «🔗 Unir otro cliente a este» para pasar todo a un solo cliente.</p>` : "";
  const archivos = f.archivos.length ? `<div class="fm-archivos">${f.archivos.map(a => `
      <span class="fm-archivo"><span class="crm-gris">${esc(a.etiqueta)}:</span>
        <a href="/api/formularios/archivos/${a.id}?ver=1" target="_blank" rel="noopener">${esc(a.nombre)}</a>
        <small class="crm-gris">(${tamanoLegible(a.tamano)})</small>
        <a href="/api/formularios/archivos/${a.id}" title="Descargar">⬇</a></span>`).join("")}</div>` : "";
  const filas = f.respuestas.map(r => `<tr><td>${esc(r.etiqueta)}</td><td>${esc(r.valor).replace(/\n/g, "<br>")}</td></tr>`).join("");
  const corrs = f.correcciones || [];
  const htmlCorrs = corrs.length ? `<details class="fm-corrs"><summary>Correcciones del cliente (${corrs.length})</summary>
      ${corrs.map(c => `<div class="fm-corr"><strong>${fmtFechaHora(c.editado_en)}</strong>${c.cambios.length ? `<table class="fm-tabla">
        ${c.cambios.map(x => `<tr><td>${esc(x.etiqueta)}</td><td><s class="crm-gris">${esc(x.antes)}</s> → <strong>${esc(x.despues)}</strong></td></tr>`).join("")}
        </table>` : ' <span class="crm-gris">· no cambió nada</span>'}</div>`).join("")}</details>` : "";
  const lk = f.link_correccion;
  const urlCorr = lk ? location.origin + lk.ruta : "";
  const htmlLink = lk ? `<div class="fm-link-corr">
      <div><strong>🔗 Link para que corrija sus datos</strong> <small class="crm-gris">· sirve una sola vez · vence ${fmtFechaHora(lk.vence_en)}${lk.creado_por ? " · lo pidió " + esc(lk.creado_por) : ""}</small></div>
      <input readonly value="${esc(urlCorr)}" onclick="this.select()">
      <div class="cl-acciones" style="margin-top:0">
        <button type="button" class="cl-btn mini" data-fm="copiar-link" data-url="${esc(urlCorr)}">Copiar link</button>
        <a class="cl-btn sec mini" href="https://wa.me/?text=${encodeURIComponent("Hola! Te paso el link para corregir los datos del formulario que completaste. Ya están cargadas tus respuestas: cambiá lo que haga falta y tocá «Guardar cambios». " + urlCorr)}" target="_blank" rel="noopener">WhatsApp</a>
        <a class="cl-btn sec mini" href="${esc(urlCorr)}" target="_blank" rel="noopener" title="Ojo: si guardás desde acá, se usa el link.">Abrir</a>
        <button type="button" class="cl-btn sec mini" data-fm="renovar-link" title="Arma un link nuevo; el anterior deja de andar.">Link nuevo</button>
        <button type="button" class="cl-btn peligro mini" data-fm="anular-link">Anular link</button></div></div>` : "";
  const aviso = f.aviso_enviado_en ? `mail enviado ${fmtFechaHora(f.aviso_enviado_en)}`
    : f.aviso_error ? `<span class="crm-error" style="padding:0" title="${esc(f.aviso_error)}">mail pendiente (se reintenta solo)</span>` : "mail pendiente (se envía en minutos)";
  return `<div class="fm-resp cl-caja" data-resp="${f.id}">${otro}
    <div class="fm-cab"><strong>${esc(f.tipo_legible)}</strong> · recibido ${fmtFechaHora(f.recibido_en)}
      ${f.estado === "nueva" ? '<span class="cl-tag azul">Nueva</span>' : f.estado === "archivada" ? '<span class="cl-tag">Archivada</span>' : `<span class="cl-tag ok" title="${esc(f.revisado_por || "")}">Revisada</span>`}
      ${f.cliente_nuevo ? '<span class="cl-tag">creó el cliente</span>' : '<span class="cl-tag">actualizó datos del cliente</span>'}
      ${f.editado_en ? `<span class="cl-tag aviso" title="Corrigió los datos con el link">✏️ corregido ${fmtFechaHora(f.editado_en)}</span>` : ""}
      <small class="crm-gris">· ${aviso}</small></div>
    <details ${enFicha ? "" : "open"}><summary>Ver respuestas${f.archivos.length ? ` y ${f.archivos.length} archivo(s)` : ""}</summary>
      <table class="fm-tabla">${filas}</table>${archivos}</details>
    ${htmlCorrs}${htmlLink}
    <div class="cl-acciones">
      <button type="button" class="cl-btn mini" data-ver-desc-form="${f.id}" title="Lo que contó el cliente sobre los productos o servicios de su marca, para copiarlo en el informe">📝 Ver descripción de la actividad</button>
      ${lk ? "" : '<button type="button" class="cl-btn mini" data-fm="link" title="Arma un link para mandarle al cliente: abre el formulario con lo que ya completó, para que corrija lo que haga falta.">🔗 Link para corregir datos</button>'}
      ${f.estado === "nueva" ? '<button type="button" class="cl-btn sec mini" data-fm="revisada">✓ Marcar revisada</button>' : f.estado === "revisada" ? '<button type="button" class="cl-btn sec mini" data-fm="nueva">Volver a «nueva»</button>' : ""}
      ${f.estado === "archivada" ? '<button type="button" class="cl-btn sec mini" data-fm="revisada">Desarchivar</button>' : '<button type="button" class="cl-btn sec mini" data-fm="archivada" title="La saca de la lista; se ve en «Ver archivados».">Archivar</button>'}
      <button type="button" class="cl-btn peligro mini" data-fm="borrar" title="Borra la respuesta y sus archivos. El cliente queda.">Borrar respuesta</button></div>
  </div>`;
}

function conectarRespuestas(cont, recargar) {
  cont.querySelectorAll("[data-fm]").forEach(b => b.addEventListener("click", async () => {
    const id = b.closest("[data-resp]").dataset.resp;
    const acc = b.dataset.fm;
    if (acc === "copiar-link") {
      try { await navigator.clipboard.writeText(b.dataset.url); }
      catch (_) { b.closest(".fm-link-corr").querySelector("input").select(); document.execCommand("copy"); }
      b.textContent = "¡Copiado!"; setTimeout(() => { b.textContent = "Copiar link"; }, 1800);
      return;
    }
    if (acc === "borrar" && !confirm("¿Borrar esta respuesta y sus archivos? El cliente y sus datos quedan como están.")) return;
    if (acc === "anular-link" && !confirm("¿Anular el link? Si el cliente lo abre, le va a decir que ya no está disponible.")) return;
    if (acc === "renovar-link" && !confirm("¿Armar un link nuevo? El que ya mandaste deja de andar.")) return;
    b.disabled = true;
    try {
      if (acc === "link" || acc === "renovar-link") {
        await apiJson(`/api/formularios/${id}/link-correccion`, "POST", { renovar: acc === "renovar-link" });
        recargar();
        return;
      }
      if (acc === "anular-link") { await apiJson(`/api/formularios/${id}/link-correccion`, "DELETE"); recargar(); return; }
      if (acc === "borrar") await apiJson(`/api/formularios/${id}`, "DELETE");
      else await apiJson(`/api/formularios/${id}/estado`, "POST", { estado: acc });
      cargarBadgeFormularios();
      recargar();
    } catch (e) { alert(e.message); b.disabled = false; }
  }));
}

async function cargarBadgeFormularios() {
  try { const r = await api("/api/formularios?estado=nueva"); $("badge-formularios").textContent = r.nuevas ? String(r.nuevas) : ""; } catch (_) {}
}

async function pintarFormularios() {
  const cont = vista("formularios");
  if (!cont.dataset.armado) {
    cont.dataset.armado = "1";
    cont.innerHTML = `<div class="cl-vista">
      <div id="fm-links"></div>
      <div class="cl-barra" style="margin-top:14px"><label>Mostrar<select id="fm-estado">
        <option value="">Todas</option><option value="nueva" selected>Nuevas (sin revisar)</option><option value="revisada">Revisadas</option><option value="archivada">Archivadas</option></select></label>
        <button type="button" class="cl-btn sec mini" id="fm-ver-arch"></button></div>
      <div id="fm-lista"></div></div>`;
    $("fm-estado").addEventListener("change", pintarFormularios);
    $("fm-ver-arch").addEventListener("click", () => {
      $("fm-estado").value = $("fm-estado").value === "archivada" ? "nueva" : "archivada";
      pintarFormularios();
    });
  }
  const lista = $("fm-lista");
  try {
    const r = await api(`/api/formularios?estado=${$("fm-estado").value}`);
    $("badge-formularios").textContent = r.nuevas ? String(r.nuevas) : "";
    const verArch = $("fm-estado").value === "archivada";
    $("fm-ver-arch").textContent = verArch ? "← Volver a los formularios" : `🗄 Ver archivados (${r.archivadas})`;
    $("fm-links").innerHTML = `<div class="fm-links">${r.formularios.map(f => {
      const url = location.origin + f.ruta;
      return `<div class="cl-caja fm-link"><div><strong>${esc(f.tipo)}</strong><br><small class="crm-gris">${esc(f.titulo)}</small></div>
        <input readonly value="${esc(url)}" onclick="this.select()">
        <div class="cl-acciones" style="margin-top:0"><button type="button" class="cl-btn mini" data-copiar="${esc(url)}">Copiar link</button>
          <a class="cl-btn sec mini" href="${esc(url)}" target="_blank" rel="noopener">Abrir</a>
          <a class="cl-btn sec mini" href="https://wa.me/?text=${encodeURIComponent("Hola! Te paso el formulario para iniciar el registro de tu marca: " + url)}" target="_blank" rel="noopener">WhatsApp</a></div></div>`;
    }).join("")}</div>
      <p class="cl-pie">Estos links son públicos: el cliente los abre sin usuario ni clave. Al enviarlo se crea el cliente con todos sus datos (o, si ya existía uno con ese CUIT, se le actualizan) y llega un mail a marcas@komunikacion.com.ar con las respuestas y los archivos.</p>`;
    $("fm-links").querySelectorAll("[data-copiar]").forEach(b => b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(b.dataset.copiar); b.textContent = "¡Copiado!"; }
      catch (_) { b.closest(".fm-link").querySelector("input").select(); document.execCommand("copy"); b.textContent = "¡Copiado!"; }
      setTimeout(() => { b.textContent = "Copiar link"; }, 1800);
    }));
    if (!r.respuestas.length) {
      lista.innerHTML = `<p class="vacio">${verArch ? "No hay formularios archivados." : $("fm-estado").value === "nueva" ? "No hay formularios nuevos sin revisar." : "Todavía no llegó ningún formulario."}</p>`;
      return;
    }
    lista.innerHTML = `<div style="overflow-x:auto"><table class="cl-tabla"><thead><tr><th>Recibido</th><th>Tipo</th><th>Titular</th><th>CUIT</th><th>Marca</th><th>Archivos</th><th>Estado</th><th></th></tr></thead><tbody>
      ${r.respuestas.map(f => `<tr data-resp="${f.id}">
        <td>${fmtFechaHora(f.recibido_en)}</td>
        <td>${esc(est.tiposPersona[f.tipo_persona] || f.tipo_persona)}</td>
        <td><strong>${esc(f.nombre || "")}</strong><br><small class="crm-gris">${esc(f.email || "")}</small></td>
        <td>${esc(f.cuit || "")}</td>
        <td>${esc(f.marca || "—")}</td>
        <td>${f.archivos ? "📎 " + f.archivos : "—"}</td>
        <td>${f.estado === "nueva" ? '<span class="cl-tag azul">Nueva</span>' : f.estado === "archivada" ? '<span class="cl-tag">Archivada</span>' : '<span class="cl-tag ok">Revisada</span>'}
          ${f.cliente_nuevo ? "" : '<br><small class="crm-gris">ya era cliente</small>'}
          ${f.editado_en ? `<br><span class="cl-tag aviso" title="Corrigió los datos con el link">✏️ corregido</span>` : ""}</td>
        <td style="white-space:nowrap">${f.cliente_id ? `<button type="button" class="cl-btn mini" data-ver-cliente="${f.cliente_id}">Ver cliente</button>` : '<small class="crm-gris">cliente borrado</small>'}
          <button type="button" class="cl-btn sec mini" data-ver-resp="${f.id}">Respuestas</button>
          <button type="button" class="cl-btn sec mini" data-fm-fila="${f.estado === "archivada" ? "revisada" : "archivada"}">${f.estado === "archivada" ? "Desarchivar" : "Archivar"}</button>
          <button type="button" class="cl-btn peligro mini" data-fm-fila="borrar" title="Borra la respuesta y sus archivos. El cliente queda.">Borrar</button></td></tr>`).join("")}
      </tbody></table></div><p class="cl-pie">${r.respuestas.length} formulario(s).</p>`;
    lista.querySelectorAll("[data-ver-cliente]").forEach(b => b.addEventListener("click", () => abrirCliente(+b.dataset.verCliente)));
    lista.querySelectorAll("[data-ver-resp]").forEach(b => b.addEventListener("click", () => abrirRespuesta(+b.dataset.verResp)));
    lista.querySelectorAll("[data-fm-fila]").forEach(b => b.addEventListener("click", async () => {
      const id = b.closest("[data-resp]").dataset.resp, acc = b.dataset.fmFila;
      if (acc === "borrar" && !confirm("¿Borrar esta respuesta y sus archivos? El cliente y sus datos quedan como están.")) return;
      b.disabled = true;
      try {
        if (acc === "borrar") await apiJson(`/api/formularios/${id}`, "DELETE");
        else await apiJson(`/api/formularios/${id}/estado`, "POST", { estado: acc });
        pintarFormularios();
      } catch (e) { alert(e.message); b.disabled = false; }
    }));
  } catch (e) {
    lista.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`;
  }
}

async function abrirRespuesta(id) {
  $("modal-cliente").classList.add("abierto");
  const cont = $("modal-cliente-contenido");
  cont.dataset.id = "";
  cont.innerHTML = '<p class="crm-cargando">Cargando…</p>';
  try {
    const f = await api(`/api/formularios/${id}`);
    cont.innerHTML = `<div class="cl-ficha"><h3>${esc(f.datos.nombre || "Formulario")}</h3>
      ${f.cliente_id ? `<div class="cl-acciones" style="margin-top:0"><button type="button" class="cl-btn sec" id="fm-ir-cliente">Abrir ficha del cliente</button></div>` : ""}
      ${htmlRespuesta(f)}</div>`;
    if (f.cliente_id) $("fm-ir-cliente").addEventListener("click", () => abrirCliente(f.cliente_id));
    conectarRespuestas(cont, () => { pintarFormularios(); abrirRespuesta(id); });
  } catch (e) { cont.innerHTML = `<p class="crm-error">No se pudo cargar (${esc(e.message)}).</p>`; }
}

/* ── Arranque ───────────────────────────────────────────────────── */
document.querySelectorAll("#pestanas button").forEach(b => b.addEventListener("click", () => cambiarVista(b.dataset.vista)));
(async function () {
  const p = new URLSearchParams(location.search);
  const v = VISTAS.includes(p.get("vista")) ? p.get("vista") : "marcas";
  if (EMBEBIDO) est.vista = v;   // embebida solo se muestra la ficha: no se cargan las listas
  else { cargarResumen(); cambiarVista(v, { sinURL: true }); }
  if (p.get("cliente")) {
    // ?ctab=informes (desde Más → Informes) abre la ficha directo en esa solapa
    if (p.get("ctab") === "alertas") p.set("ctab", "vigilancia");
    if (p.get("ctab") === "novedades") p.set("ctab", "historial");
    if (["poderes", "informes", "formularios"].includes(p.get("ctab"))) p.set("ctab", "documentos");
    if (["resumen", "datos", "trabajos", "documentos", "poderes", "informes", "formularios", "marcas", "vigilancia", "plazos", "historial"].includes(p.get("ctab"))) { est.clienteTab = p.get("ctab"); est.clienteTabId = +p.get("cliente"); }
    abrirCliente(+p.get("cliente"));
  }
  if (EMBEBIDO) return;
  cargarBadgeFormularios();
  // el badge de "Por matrícula" se llena sin entrar a la pestaña
  try { const r = await api("/api/cartera/por-matricula"); $("badge-matricula").textContent = r.grupos.length ? String(r.grupos.length) : ""; } catch (_) {}
})();


// Descripción de la actividad del formulario (14/12/2026): popup con el texto y el botón de copiar (comun.js).
window._formsDescripcion = window._formsDescripcion || {};
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-ver-desc-form]");
  if (!b || typeof _asegurarModalOposicion !== "function") return;
  const f = window._formsDescripcion[b.dataset.verDescForm];
  if (!f) return;
  const d = f.datos || {};
  let texto = String(d.marca_descripcion || d.actividad_descripcion || "").trim();
  if (!texto) for (const [k, v] of Object.entries(d)) if (/descrip/i.test(k) && typeof v === "string" && v.trim()) { texto = v.trim(); break; }
  _asegurarModalOposicion();
  const marca = d.marca_nombre || d.empresa_nombre || "";
  document.getElementById("modal-oposicion-contenido").innerHTML = `<h3 style="color:inherit">📝 Descripción de la actividad${marca ? ` · ${esc(marca)}` : ""}</h3>
    <p class="mo-doc">Lo que escribió el cliente en el formulario: los servicios y/o productos que brinda su marca.</p>
    ${texto ? `<div style="white-space:pre-wrap;font-size:14.5px;line-height:1.55;margin-top:10px">${esc(texto)}</div>` : "<p><i>El cliente dejó vacío este campo en el formulario.</i></p>"}`;
  document.getElementById("modal-oposicion").classList.add("abierto");
});
