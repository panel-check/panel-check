/* Seguimientos (/seguimientos): tablero de trabajos puntuales por servicio + ficha lateral.
 * La lógica de plazos y orden viene calculada del servidor (trabajos_core.py). */

const sg = {
  estado: "activo",       // activo | cerrado | todos
  filtro: "",             // filtro rápido del resumen: urgentes | vencidos | falta | ""
  q: "",
  datos: null,            // respuesta de /api/trabajos
  abierto: null,          // id del trabajo con la ficha abierta
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function pedir(path, opciones = {}) {
  const o = { credentials: "include", ...opciones };
  if (o.body && typeof o.body !== "string" && !(o.body instanceof FormData)) {
    o.body = JSON.stringify(o.body);
    o.headers = { "Content-Type": "application/json", ...(o.headers || {}) };
  }
  const r = await fetch(path, o);
  if (r.status === 401 && typeof irAlLogin === "function") return irAlLogin();
  let j = null;
  try { j = await r.json(); } catch (_) { /* sin cuerpo */ }
  if (!r.ok) throw new Error((j && j.detail) || `Error ${r.status}`);
  return j;
}

function fecha(iso, larga) {
  if (!iso) return "";
  const [a, m, d] = String(iso).slice(0, 10).split("-").map(Number);
  const f = new Date(a, m - 1, d);
  return larga
    ? f.toLocaleDateString("es-AR", { weekday: "short", day: "numeric", month: "long", year: "numeric" })
    : f.toLocaleDateString("es-AR", { day: "2-digit", month: "2-digit", year: "2-digit" });
}

function servicioDe(id) {
  return (sg.datos?.servicios || []).find((s) => s.id === id) || { nombre: id, color: "#9aa1ab", etapas: [] };
}

function chipAlerta(a, chico) {
  if (!a) return "";
  return `<span class="sg-alerta ${esc(a.nivel)}"><span class="dot"></span>${esc(a.texto)}</span>`;
}

// ── Tablero ─────────────────────────────────────────────────────

async function cargar() {
  const p = new URLSearchParams({ estado: sg.estado });
  if (sg.q) p.set("q", sg.q);
  try {
    sg.datos = await pedir(`/api/trabajos?${p}`);
  } catch (e) {
    $("tablero").innerHTML = `<p class="sg-vacio-total">No se pudo cargar: ${esc(e.message)}</p>`;
    return;
  }
  $("link-procesos").href = sg.datos.notion_procesos;
  $("btn-orden").hidden = !sg.datos.orden_personal;
  pintar();
}

// ── Orden de las columnas (27/11/2026): cada usuario las ordena a su gusto arrastrando la cabecera. Se guarda
// en el panel (por usuario), así se ve igual en cualquier compu. «↺ Orden original» vuelve al de siempre. ──
async function guardarOrden(orden) {
  try {
    const r = await pedir("/api/trabajos-columnas", { method: "PUT", body: { orden } });
    sg.datos.servicios = r.servicios;
    sg.datos.orden_personal = r.orden.length > 0;
    $("btn-orden").hidden = !sg.datos.orden_personal;
    pintar();
  } catch (e) { mostrarAviso(`No se guardó el orden: ${e.message}`, "aviso"); }
}
document.addEventListener("dragstart", (ev) => {
  const cab = ev.target.closest?.(".sg-col-cab");
  if (!cab) return;
  sg.arrastrando = cab.closest(".sg-col").dataset.col;
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", sg.arrastrando);
  cab.closest(".sg-col").classList.add("arrastrando");
});
document.addEventListener("dragover", (ev) => {
  const col = ev.target.closest?.(".sg-col");
  if (!sg.arrastrando || !col) return;
  ev.preventDefault();
  document.querySelectorAll(".sg-col.destino").forEach((c) => c !== col && c.classList.remove("destino"));
  if (col.dataset.col !== sg.arrastrando) col.classList.add("destino");
});
document.addEventListener("dragend", () => {
  sg.arrastrando = null;
  document.querySelectorAll(".sg-col.arrastrando, .sg-col.destino").forEach((c) => c.classList.remove("arrastrando", "destino"));
});
document.addEventListener("drop", (ev) => {
  const col = ev.target.closest?.(".sg-col");
  const desde = sg.arrastrando;
  if (!desde || !col) return;
  ev.preventDefault();
  const hasta = col.dataset.col;
  if (hasta === desde) return;
  const ids = sg.datos.servicios.map((s) => s.id);
  const a = ids.indexOf(desde), b = ids.indexOf(hasta);
  ids.splice(a, 1);
  ids.splice(b, 0, desde);   // queda en el lugar de la columna donde se soltó
  guardarOrden(ids);
});
document.addEventListener("click", (ev) => {
  if (ev.target.closest("#btn-orden")) guardarOrden([]);
});

function pasaFiltro(t) {
  const n = t.alerta?.nivel;
  if (sg.filtro === "urgentes") return n === "rojo" || n === "amarillo";
  if (sg.filtro === "vencidos") return n === "vencido";
  if (sg.filtro === "falta") return n === "falta";
  return true;
}

function pintarResumen(trabajos) {
  const cuenta = (f) => trabajos.filter(f).length;
  const stats = [
    { id: "", txt: sg.estado === "cerrado" ? "cerrados" : "trabajos", n: trabajos.length, cls: "" },
    { id: "urgentes", txt: "vencen en 7 días", n: cuenta((t) => ["rojo", "amarillo"].includes(t.alerta?.nivel)), cls: "rojo" },
    { id: "vencidos", txt: "vencidos", n: cuenta((t) => t.alerta?.nivel === "vencido"), cls: "negro" },
    { id: "falta", txt: "sin notificación", n: cuenta((t) => t.alerta?.nivel === "falta"), cls: "ambar" },
  ];
  $("resumen").innerHTML = stats
    .filter((s) => s.id === "" || s.n > 0 || sg.filtro === s.id)
    .map((s) => `<button type="button" class="sg-stat ${s.cls} ${sg.filtro === s.id ? "activa" : ""}" data-filtro="${s.id}" title="${s.id ? "Ver solo estos" : "Ver todos"}"><b>${s.n}</b>${esc(s.txt)}</button>`)
    .join("");
}

function tarjeta(t) {
  const s = servicioDe(t.servicio);
  const barra = s.etapas.map((_, i) => `<span class="${i < t.etapa ? "hecha" : ""}"></span>`).join("");
  const venc = t.vencimiento && t.alerta?.nivel !== "cumplido" ? `<span class="venc-fecha">${fecha(t.vencimiento)}</span>` : "";
  const inf = t.informes ? `<span class="sg-inf" title="${t.informes} informe${t.informes > 1 ? "s" : ""} de esta marca">📄 ${t.informes}</span>` : "";
  // Con un dictamen o resolución del INPI (27/11/2026) la «próxima etapa» deja de tener sentido: manda el aviso.
  const sigue = t.estado !== "cerrado" && t.proxima_etapa && !t.resultado_inpi
    ? `<div class="sg-sigue" title="Próxima etapa"><span class="prox">Prox.</span>${esc(t.proxima_etapa)}</div>` : "";
  const extra = (t.actas_extra || []).length;
  const acta = t.acta_efectiva ? `<span class="acta" ${extra ? `title="También: ${esc(t.actas_extra.join(", "))}"` : ""}>Acta ${esc(t.acta_efectiva)}${extra ? ` +${extra}` : ""}</span>` : `<span class="acta">Sin acta</span>`;
  const movible = t.estado !== "cerrado" && t.servicio !== "vigilancia";
  return `<button type="button" class="sg-card ${t.estado === "cerrado" ? "cerrado" : ""}" data-id="${t.id}" style="--sg-color:${s.color}" ${movible ? `draggable="true" data-mover-trabajo="${t.id}" title="Arrastrala a otra columna para cambiarle el servicio"` : ""}>
    <div class="marca">${esc(t.marca)}</div>
    <div class="cliente">${esc(t.cliente)}${t.sin_cargo ? ` <span class="sg-sin-cargo" title="Trámite sin cargo: no se cobró seña">Sin cargo</span>` : ""}${t.informe_sobre_nombre ? ` <span class="sg-sin-cargo sg-inf-av" title="Informe avanzado por ${esc(t.informe_sobre_nombre.toLowerCase())}: ${esc(t.informe_precio_texto)}, se descuenta si contrata el servicio completo">${esc(t.informe_sobre_nombre)} · ${esc(t.informe_precio_texto)}</span>` : ""}</div>
    ${t.nos_oponemos ? `<div class="sg-contra" title="Oposición que presentamos nosotros (sale de una alerta de vigilancia)">Nos oponemos a <b>${esc(t.contraparte || "marca nueva")}</b></div>` : ""}
    ${t.resultado_inpi ? `<div class="sg-resultado ${esc(t.resultado_inpi.nivel)}" title="${esc(t.resultado_inpi.explicacion)} (acta ${esc(t.resultado_inpi.acta)})">${t.resultado_inpi.icono} ${esc(t.resultado_inpi.titulo)}${t.resultado_inpi.fecha ? ` · ${esc(t.resultado_inpi.fecha.slice(0, 5))}` : ""}</div>` : ""}
    ${chipOponente(t)}
    <div class="fila">${t.alerta?.nivel === "ninguno" ? `<span class="contratado">Contratado el ${fecha(t.contratacion)}</span>` : chipAlerta(t.alerta) + venc}${inf}</div>
    <div class="sg-avance"><div class="barra">${barra}</div>
      <div class="txt"><span><b>${esc(t.etapa_nombre)}</b>${t.etapas_total ? ` · ${t.etapa}/${t.etapas_total}` : ""}</span>${acta}</div></div>
    ${sigue}
  </button>`;
}

// Última columna: los clientes que tienen la vigilancia marcaria contratada de verdad (Clientes → «Vigilancia
// contratada»), más los trabajos de vigilancia que haya cargados. Un clic abre la ficha del cliente encima.
// Cartel al pasar el mouse: las marcas vigiladas, una por renglón con sus clases (MARCA · clases 9, 35).
function tituloVigilancia(c) {
  const porMarca = new Map();
  for (const m of c.marcas_lista || []) {
    const d = (m.d || "(sin denominación)").trim();
    if (!porMarca.has(d)) porMarca.set(d, []);
    if (m.c != null && !porMarca.get(d).includes(m.c)) porMarca.get(d).push(m.c);
  }
  const lineas = [...porMarca].map(([d, cl]) => `• ${d}${cl.length ? ` · clase${cl.length > 1 ? "s" : ""} ${cl.join(", ")}` : ""}`);
  return lineas.length ? `Marcas con vigilancia paga:\n${lineas.join("\n")}\n\nClic para ver las alertas` : `Ver las alertas de ${c.nombre}`;
}
function tarjetaVigilancia(c) {
  const alertas = c.alertas_nuevas
    ? `<span class="sg-alerta rojo"><span class="dot"></span>${c.alertas_nuevas} alerta${c.alertas_nuevas > 1 ? "s" : ""} sin revisar</span>`
    : `<span class="sg-alerta verde"><span class="dot"></span>Sin alertas nuevas</span>`;
  const curso = c.alertas_en_curso ? `<span class="sg-vig-dato">${c.alertas_en_curso} en seguimiento</span>` : "";
  return `<button type="button" class="sg-card sg-vig" data-vig-cliente="${c.id}" title="${esc(tituloVigilancia(c))}">
    <div class="marca">${esc(c.nombre)}</div>
    <div class="cliente">${c.marcas} marca${c.marcas === 1 ? "" : "s"} con vigilancia paga${c.vigilancia_desde ? ` · desde el ${fecha(c.vigilancia_desde)}` : ""}</div>
    <div class="fila">${alertas}${curso}</div>
  </button>`;
}
function columnaVigilancia(s, trabajos) {
  if (sg.filtro || sg.estado === "cerrado") return trabajos.length ? columnaSimple(s, trabajos.map(tarjeta).join(""), trabajos.length) : "";
  const conTrabajo = new Set(trabajos.map((t) => t.cliente_id));
  const clientes = (sg.datos.vigilancia || []).filter((c) => !conTrabajo.has(c.id));
  if (!trabajos.length && !clientes.length && sg.q) return "";
  return columnaSimple(s, trabajos.map(tarjeta).join("") + clientes.map(tarjetaVigilancia).join(""), trabajos.length + clientes.length,
    "Clientes que la tienen contratada · alertas nuevas primero");
}
// ── Columna «Follow ups» (30/11/2026) ─────────────────────────────────────────────────────────────────────
// Una tarjeta por cada reunión o llamada agendada en el Calendario (de las últimas 3 semanas y el próximo mes).
// Las que ya pasaron quedan arriba, en ámbar, hasta que se marca «✓ Follow-up hecho».
const DIAS_SEMANA = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
function diaCorto(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return `${DIAS_SEMANA[d.getDay()]} ${fecha(iso)}`;
}
function cuandoReunion(f) {
  if (f.dias === 0) return `hoy ${f.hora}`;
  if (f.dias === 1) return `mañana ${f.hora}`;
  if (f.dias === -1) return `ayer ${f.hora}`;
  return `${diaCorto(f.fecha)} ${f.hora}`;
}
// El follow-up (seguimiento de la charla y la propuesta) es 3 días después de la reunión; si cae en fin de semana,
// el lunes. 30/11/2026.
function chipFollowup(f) {
  if (f.estado === "reunion") return `<span class="sg-fu-chip azul">📅 Reunión ${esc(cuandoReunion(f))}</span>
    <span class="sg-fu-sub">Follow-up el ${esc(diaCorto(f.fecha_followup))}</span>`;
  const reunion = `<span class="sg-fu-sub">${f.manual ? `Llamada: ${esc(f.dias === 0 ? "hoy" : f.dias === -1 ? "ayer" : diaCorto(f.fecha))}` : `Reunión: ${esc(cuandoReunion(f))}`}</span>`;
  if (f.estado === "hoy") return `<span class="sg-fu-chip ambar">📞 Follow-up hoy${f.pospuesto ? " · pospuesto" : ""}</span>${reunion}`;
  if (f.estado === "atrasado") return `<span class="sg-fu-chip rojo">📞 Follow-up atrasado · era el ${esc(diaCorto(f.fecha_followup))}</span>${reunion}`;
  return `<span class="sg-fu-chip">⏳ Follow-up el ${esc(diaCorto(f.fecha_followup))}${f.dias_followup === 1 ? " (mañana)" : ""}${f.pospuesto ? " · pospuesto" : ""}</span>${reunion}`;
}
// Los follow-ups creados a mano desde un informe (llamadas espontáneas) tienen id «m<n>». 30/11/2026.
function urlFollowupHecho(id) {
  const s = String(id);
  return s.startsWith("m") ? `/api/trabajos-followups/manual/${s.slice(1)}/hecho?hecho=true` : `/api/trabajos-followups/${s}/hecho?hecho=true`;
}
function tarjetaFollowup(f) {
  const quien = f.quien || f.titulo;
  return `<article class="sg-card sg-fu ${f.estado}" style="--sg-color:#0ea5e9" draggable="true" data-mover-fu="${f.id}" title="Arrastrala a una columna de servicio para crearle el trabajo">
    <a class="sg-fu-abrir" href="${f.manual ? (f.informe_id ? `/informes/${f.informe_id}` : f.cliente_id ? `/clientes?cliente=${f.cliente_id}` : f.clave ? `/titular/${encodeURIComponent(f.clave)}` : "#") : `/calendario?evento=${f.id}&fecha=${f.fecha}`}" title="${f.manual ? (f.informe_id ? "Abrir el informe desde el que se creó" : "Abrir la ficha") : "Abrir la reunión en el Calendario"}">
      <div class="marca">${esc(quien)}</div>
      ${f.quien && f.titulo !== f.quien ? `<div class="cliente">${esc(f.titulo)}</div>` : ""}
      ${f.marcas.length ? `<div class="cliente">${esc(f.marcas.join(" · "))}</div>` : ""}
      ${chipFollowup(f)}
      ${f.nota ? `<span class="sg-fu-sub">📝 ${esc(f.nota)}</span>` : ""}
    </a>
    ${(f.informes || []).length ? `<div class="sg-fu-inf">${f.informes.map((i) => `<a href="/informes/${i.id}${i.c ? `?c=${encodeURIComponent(i.c)}` : ""}" target="_blank" rel="noopener" title="Abrir el informe${i.marca ? ` de ${esc(i.marca)}` : ""}">📄 ${esc(i.nombre)}${i.marca && f.marcas.length !== 1 ? ` · ${esc(i.marca)}` : ""}</a>`).join("")}</div>` : ""}
    <div class="sg-fu-acc">
      ${f.estado !== "reunion" ? `<button type="button" class="sg-btn ${f.estado === "espera" ? "sg-btn-suave " : ""}sg-btn-mini" data-fu-hecho="${f.id}" title="Ya se hizo el seguimiento de la charla y la propuesta: anotá cómo salió (queda en el Historial) y la tarjeta sale de la columna">✓ Hecho</button>
        <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-fu-posponer="${f.id}" title="Correr el follow-up 1, 2 o 4 días">⏰ Posponer</button>` : ""}
      ${f.manual ? `<button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-fu-editar="${f.id}" title="Editar el día de la llamada, la marca o la nota, o borrar el follow-up">✎</button>` : ""}
      ${f.cliente_id ? `<a class="sg-btn sg-btn-suave sg-btn-mini" href="/clientes?cliente=${f.cliente_id}" data-cliente-popup="${f.cliente_id}">Cliente</a>`
        : f.clave ? `<a class="sg-btn sg-btn-suave sg-btn-mini" href="/titular/${encodeURIComponent(f.clave)}" target="_blank" rel="noopener">Lead</a>` : ""}
      ${f.meet_url && f.estado === "reunion" ? `<a class="sg-btn sg-btn-suave sg-btn-mini" href="${esc(f.meet_url)}" target="_blank" rel="noopener">Meet</a>` : ""}
    </div></article>`;
}
function columnaFollowups(s) {
  if (sg.estado === "cerrado" || sg.filtro) return "";
  const fu = sg.datos.followups || [];
  const pendientes = fu.filter((f) => f.estado === "hoy" || f.estado === "atrasado").length;
  return `<section class="sg-col" data-col="${s.id}" data-n="${fu.length}" style="--sg-color:${s.color}">
      <div class="sg-col-cab" draggable="true" title="Arrastrá para cambiar el orden de las columnas"><span class="agarre" aria-hidden="true">⠿</span><span class="punto" style="background:${s.color}"></span>${esc(s.nombre)}<span class="cant">${fu.length}</span></div>
      <div class="sg-col-sub">Seguimiento 3 días después de cada reunión del Calendario o llamada cargada desde un informe${pendientes ? ` · <b>${pendientes} para hacer hoy</b>` : ""}</div>
      <div class="sg-cards">${fu.map(tarjetaFollowup).join("") || '<div class="sg-col-vacia">No hay reuniones agendadas</div>'}</div>
    </section>`;
}
// ── Follow ups: hecho (con resultado y deshacer), posponer y editar (30/11/2026) ──────────────────────────────
const fuDe = (id) => (sg.datos.followups || []).find((f) => String(f.id) === String(id));
function fuQuitar(id) { sg.datos.followups = (sg.datos.followups || []).filter((f) => String(f.id) !== String(id)); }
function avisoDeshacer(texto, deshacer) {
  let el = document.getElementById("sg-deshacer");
  if (!el) {
    el = document.createElement("div");
    el.id = "sg-deshacer";
    el.className = "sg-deshacer";
    el.setAttribute("role", "status");
    document.body.appendChild(el);
  }
  document.getElementById("aviso-panel")?.classList.remove("visible");   // que no se pisen los dos avisos
  el.innerHTML = `<span>${esc(texto)}</span><button type="button">Deshacer</button>`;
  el.hidden = false;
  clearTimeout(avisoDeshacer._t);
  avisoDeshacer._t = setTimeout(() => { el.hidden = true; }, 8000);
  el.querySelector("button").onclick = async () => { el.hidden = true; clearTimeout(avisoDeshacer._t); await deshacer(); };
}
function dialogoHecho(f) {
  let dlg = $("sg-fu-hecho-dlg");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "sg-fu-hecho-dlg";
    dlg.className = "sg-fu-dlg";
    document.body.appendChild(dlg);
  }
  const donde = f.cliente_id ? "el Historial del cliente" : f.clave ? "la actividad del lead (pestaña CRM)" : "";
  dlg.innerHTML = `<form method="dialog" class="sg-fu-form">
    <h3>✓ Follow-up hecho · ${esc(f.quien || f.titulo)}</h3>
    <label>¿Cómo salió? <small>(opcional${donde ? `; queda en ${donde}` : ""})</small>
      <textarea id="sg-fu-resultado" rows="3" maxlength="2000" placeholder="Ej.: le reenvié la propuesta, decide el lunes; no atiende, le escribí por WhatsApp…"></textarea></label>
    <div class="sg-fu-dlg-acc"><button type="button" class="sg-btn sg-btn-suave" data-cancelar>Cancelar</button><button type="button" class="sg-btn" data-ok>Marcar hecho</button></div></form>`;
  dlg.showModal();
  dlg.querySelector("[data-cancelar]").onclick = () => dlg.close();
  dlg.querySelector("[data-ok]").onclick = async (e) => {
    e.target.disabled = true;
    const cuerpo = { id: String(f.id), hecho: true, resultado: $("sg-fu-resultado").value || null,
      cliente_id: f.cliente_id || null, clave: f.clave || null, marca: (f.marcas || []).join(" · ") || null };
    try {
      await pedir("/api/trabajos-followups/hecho", { method: "POST", body: cuerpo });
      dlg.close();
      fuQuitar(f.id);
      pintar();
      avisoDeshacer(`Follow-up de ${f.quien || f.titulo} hecho${donde ? `: quedó en ${donde}` : ""}.`, async () => {
        try { await pedir("/api/trabajos-followups/hecho", { method: "POST", body: { id: String(f.id), hecho: false } }); await cargar(); mostrarAviso("Listo: el follow-up volvió a la columna."); }
        catch (err) { mostrarAviso(`No se pudo deshacer: ${err.message}`, "aviso"); }
      });
    } catch (err) { e.target.disabled = false; mostrarAviso(`No se pudo marcar: ${err.message}`, "aviso"); }
  };
}
function menuPosponer(b, f) {
  document.querySelectorAll(".sg-fu-menu").forEach((m) => m.remove());
  const m = document.createElement("div");
  m.className = "sg-fu-menu";
  m.innerHTML = [1, 2, 4].map((d) => `<button type="button" data-dias="${d}">+${d} día${d > 1 ? "s" : ""}</button>`).join("");
  document.body.appendChild(m);
  const r = b.getBoundingClientRect();
  m.style.top = `${window.scrollY + r.bottom + 4}px`;
  m.style.left = `${Math.max(8, Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - m.offsetWidth - 8))}px`;
  m.addEventListener("click", async (ev) => {
    const o = ev.target.closest("[data-dias]");
    if (!o) return;
    m.remove();
    try {
      const res = await pedir("/api/trabajos-followups/posponer", { method: "POST",
        body: { id: String(f.id), dias: Number(o.dataset.dias), fecha_followup: f.fecha_followup } });
      await cargar();
      mostrarAviso(`Follow-up pospuesto al ${diaCorto(res.fecha_followup)}.`);
    } catch (err) { mostrarAviso(`No se pudo posponer: ${err.message}`, "aviso"); }
  });
  setTimeout(() => document.addEventListener("click", function cerrar(ev) {
    if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("click", cerrar); }
  }), 0);
}
document.addEventListener("click", (ev) => {
  const h = ev.target.closest("[data-fu-hecho]");
  if (h) { const f = fuDe(h.dataset.fuHecho); if (f) dialogoHecho(f); return; }
  const p = ev.target.closest("[data-fu-posponer]");
  if (p) { const f = fuDe(p.dataset.fuPosponer); if (f) menuPosponer(p, f); return; }
  const e = ev.target.closest("[data-fu-editar]");
  if (e && window.fuDialogo) {
    const f = fuDe(e.dataset.fuEditar);
    if (f) fuDialogo({ editar: { id: f.id, fecha: f.fecha, nota: f.nota, marca: (f.marcas || [])[0] || "" }, alListo: () => cargar() });
  }
});

// ── Mover tarjetas entre columnas arrastrándolas (30/11/2026) ───────────────────────────────────────────────
// · Un trabajo a otra columna de servicio: le cambia el servicio (la etapa se mantiene si existe en el nuevo).
// · Una tarjeta de Follow ups a una columna de servicio: abre «Nuevo trabajo» con el cliente (o el lead, que pasa a
//   cliente al guardar), la marca, el acta y el servicio de esa columna; al guardar, el follow-up queda hecho.
// No se puede soltar en Follow ups ni en Vigilancia marcaria (esas columnas se arman solas).
function destinoDe(ev) {
  return ev.target.closest?.(".sg-col, [data-soltar]");
}
function destinoValido(col) {
  if (!sg.carta || !col) return false;
  const id = col.dataset.col || col.dataset.soltar;
  if (id === "followups" || id === "vigilancia") return false;
  return !(sg.carta.tipo === "trabajo" && sg.carta.servicio === id);
}
document.addEventListener("dragstart", (ev) => {
  const c = ev.target.closest?.("[data-mover-trabajo], [data-mover-fu]");
  if (!c) return;
  if (c.dataset.moverTrabajo) {
    const t = sg.datos.trabajos.find((x) => x.id === Number(c.dataset.moverTrabajo));
    sg.carta = { tipo: "trabajo", id: t.id, servicio: t.servicio };
  } else {
    sg.carta = { tipo: "fu", id: c.dataset.moverFu };
  }
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", "tarjeta");
  c.classList.add("arrastrando");
  // Barra arriba con todos los servicios (también los que hoy no tienen columna porque están vacíos)
  const barra = $("sg-soltar");
  barra.innerHTML = `<span>Soltala en:</span>${sg.datos.servicios.filter((s) => !s.virtual && s.id !== "vigilancia"
    && !(sg.carta.tipo === "trabajo" && sg.carta.servicio === s.id))
    .map((s) => `<span class="sg-soltar-op" data-soltar="${s.id}" style="--sg-color:${s.color}"><span class="punto"></span>${esc(s.nombre)}</span>`).join("")}`;
  barra.hidden = false;
});
document.addEventListener("dragover", (ev) => {
  if (!sg.carta) return;
  const col = destinoDe(ev);
  document.querySelectorAll(".destino-carta").forEach((x) => x !== col && x.classList.remove("destino-carta"));
  if (!destinoValido(col)) return;
  ev.preventDefault();
  col.classList.add("destino-carta");
});
document.addEventListener("dragend", () => {
  sg.carta = null;
  $("sg-soltar").hidden = true;
  document.querySelectorAll(".arrastrando, .destino-carta").forEach((x) => x.classList.remove("arrastrando", "destino-carta"));
});
document.addEventListener("drop", async (ev) => {
  const carta = sg.carta, col = destinoDe(ev);
  if (!carta || !destinoValido(col)) return;
  ev.preventDefault();
  sg.carta = null;
  $("sg-soltar").hidden = true;
  const destino = servicioDe(col.dataset.col || col.dataset.soltar);
  if (carta.tipo === "trabajo") {
    try {
      await pedir(`/api/trabajos/${carta.id}`, { method: "PUT", body: { servicio: destino.id } });
      await cargar();
      mostrarAviso(`Pasó a «${destino.nombre}».${destino.es_informe_avanzado ? " Elegí en Datos si es por una vista o una oposición." : ""}`);
      if (destino.es_informe_avanzado) abrirFicha(carta.id);
    } catch (e) { mostrarAviso(`No se pudo mover: ${e.message}`, "aviso"); }
    return;
  }
  const f = (sg.datos.followups || []).find((x) => String(x.id) === String(carta.id));
  if (!f) return;
  abrirNuevo();
  $("n-servicio").value = destino.id;
  actualizarNotif();
  $("n-marca").value = f.marcas[0] || "";
  $("n-acta").value = (f.actas || []).join(", ");
  const inf = (f.informes || []).find((i) => i.tipo === "oposicion" || i.tipo === "vista");
  if (inf && destino.es_informe_avanzado) { $("n-vistas").value = inf.tipo === "vista" ? 1 : 0; $("n-oposiciones").value = inf.tipo === "oposicion" ? 1 : 0; precioInforme(); }
  const quien = f.quien || f.titulo;
  if (f.cliente_id) {
    $("n-cliente").value = `${quien} · #${f.cliente_id}`;
    $("n-cliente-ayuda").textContent = "✓ Cliente de la reunión.";
    $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
    sg.fuPendiente = { id: f.id };
  } else if (f.clave) {
    const texto = `${quien} (lead)`;
    $("n-cliente").value = texto;
    $("n-cliente-ayuda").textContent = "Es un lead: al guardar se pasa a cliente (con sus marcas a la cartera).";
    $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
    sg.fuPendiente = { id: f.id, clave: f.clave, texto };
  } else {
    sg.fuPendiente = { id: f.id };
    $("n-cliente-ayuda").textContent = "La reunión no tiene actas cargadas: elegí el cliente o crealo.";
  }
  $("n-marca").focus();
});

function columnaSimple(s, html, n, sub = "Más nuevos arriba") {
  return `<section class="sg-col" data-col="${s.id}" data-n="${n}" style="--sg-color:${s.color}">
      <div class="sg-col-cab" draggable="true" title="Arrastrá para cambiar el orden de las columnas"><span class="agarre" aria-hidden="true">⠿</span><span class="punto" style="background:${s.color}"></span>${esc(s.nombre)}<span class="cant">${n}</span></div>
      <div class="sg-col-sub">${sub}</div>
      <div class="sg-cards">${html || '<div class="sg-col-vacia">Ningún cliente tiene la vigilancia contratada</div>'}</div>
    </section>`;
}

// En el celular las columnas no se apilan: arriba hay una pestaña por servicio y se ve una columna a la vez.
function pestanasMovil(cols) {
  const tmp = document.createElement("div");
  tmp.innerHTML = cols;
  const lista = [...tmp.querySelectorAll(".sg-col")].map((c) => ({ id: c.dataset.col, n: Number(c.dataset.n || 0) }));
  if (!lista.some((c) => c.id === sg.colMovil)) sg.colMovil = (lista.find((c) => c.n > 0) || lista[0])?.id;
  $("tablero").dataset.colMovil = sg.colMovil || "";
  return `<nav class="sg-tabs-movil" aria-label="Servicios">${lista.map((c) => {
    const s = servicioDe(c.id);
    return `<button type="button" data-col-movil="${c.id}" class="${c.id === sg.colMovil ? "activa" : ""}" style="--sg-color:${s.color}">
      <span class="punto"></span>${esc(s.corto || s.nombre)}<b>${c.n}</b></button>`;
  }).join("")}</nav>`;
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-col-movil]");
  if (!b) return;
  sg.colMovil = b.dataset.colMovil;
  $("tablero").dataset.colMovil = sg.colMovil;
  document.querySelectorAll("[data-col-movil]").forEach((x) => x.classList.toggle("activa", x === b));
  window.scrollTo({ top: 0, behavior: "smooth" });
});

function pintar() {
  const todos = sg.datos.trabajos;
  pintarResumen(todos);
  const visibles = todos.filter(pasaFiltro);
  const cols = sg.datos.servicios.map((s) => {
    if (s.id === "followups") return columnaFollowups(s);
    const suyos = visibles.filter((t) => t.servicio === s.id);
    if (s.id === "vigilancia") return columnaVigilancia(s, suyos);
    // Todas las columnas de servicio se ven siempre, aunque estén vacías (30/11/2026), así se puede crear o
    // soltar ahí el primer trabajo; con una búsqueda o un filtro puestos, solo las que tienen resultados.
    if (!suyos.length && (sg.filtro || sg.q)) return "";
    const sub = s.plazo_desde === "contratacion" ? "Ordenado por entrega · 7 a 10 días desde el pago"
      : s.con_vencimiento ? `Ordenado por vencimiento · ${esc(s.plazo_texto)} desde la notificación` : "Más nuevos arriba";
    return `<section class="sg-col" data-col="${s.id}" data-n="${suyos.length}" style="--sg-color:${s.color}">
      <div class="sg-col-cab" draggable="true" title="Arrastrá para cambiar el orden de las columnas"><span class="agarre" aria-hidden="true">⠿</span><span class="punto" style="background:${s.color}"></span>${esc(s.nombre)}<span class="cant">${suyos.length}</span></div>
      <div class="sg-col-sub">${sub}</div>
      <div class="sg-cards">${suyos.map(tarjeta).join("") || '<div class="sg-col-vacia">Nada por acá</div>'}</div>
    </section>`;
  }).join("");
  $("tablero").innerHTML = cols ? pestanasMovil(cols) + cols : `<p class="sg-vacio-total">${sg.q || sg.filtro ? "No hay trabajos con ese filtro." : "Todavía no hay trabajos. Creá el primero con «＋ Nuevo trabajo»."}</p>`;
}

// ── Ficha ───────────────────────────────────────────────────────

// Campo de link (Drive, comprobante): siempre cerrado. Con URL muestra «✓ cargada · Cambiar»
// (el botón para abrirlo está arriba, en la cabecera); vacío, «Sin cargar · ＋ Agregar».
function campoLink(campo, nombre, valor, placeholder, cargado) {
  const input = `<input type="url" data-campo="${campo}" value="${esc(valor || "")}" placeholder="${placeholder}" />`;
  const boton = valor
    ? `<button type="button" class="sg-link-cambiar" data-cambiar-link title="Editar el link">✓ ${cargado} · <u>Cambiar</u></button>`
    : `<button type="button" class="sg-link-cambiar vacio" data-cambiar-link title="Cargar el link">Sin cargar · <u>＋ Agregar</u></button>`;
  return `<div class="ancho sg-link plegado"><div class="sg-link-cab"><span>${nombre}</span>${boton}</div>${input}</div>`;
}

async function abrirFicha(id) {
  if (typeof id === "string" && id.startsWith("vig:")) return abrirVigilancia(Number(id.slice(4)));
  const f = $("ficha");
  // Si la ficha ya está abierta con este trabajo, se refresca sin vaciarla
  // (así no parpadea en blanco al cambiar una etapa o un dato).
  const refresco = sg.abierto === id && f.classList.contains("abierta") && !f.querySelector(".sg-cargando");
  sg.abierto = id;
  if (!refresco) f.innerHTML = '<div class="sg-f-cab"><p class="sg-cargando">Cargando…</p></div>';
  f.classList.add("abierta"); f.setAttribute("aria-hidden", "false");
  $("velo").hidden = false;
  history.replaceState(null, "", `/seguimientos?trabajo=${id}`);
  try {
    const d = await pedir(`/api/trabajos/${id}`);
    if (sg.abierto !== id) return;
    const scroll = f.scrollTop;
    pintarFicha(d);
    if (refresco) f.scrollTop = scroll;
  } catch (e) {
    f.innerHTML = `<div class="sg-f-cab"><button class="cerrar" type="button" data-cerrar aria-label="Cerrar">×</button><p>No se pudo abrir: ${esc(e.message)}</p></div>`;
  }
}

// ── Ficha de Vigilancia marcaria (panel lateral, como los trabajos) ─────────────
// Muestra las alertas del cliente con los mismos botones que en Clientes (POST /api/cartera/alertas/{id}).
// El nombre del cliente abre su ficha completa encima.
const VIG = {
  estados: { nueva: "Nueva", monitorear: "Monitorear", oponer: "Oponer", opuesta: "Oposición presentada", descartada: "Descartada", descartada_ia: "Descartada por IA" },
  veredictos: { identica: ["rojo", "Idéntica"], confundible: ["rojo", "Confundible"], cercana: ["amarillo", "Cercana"], no_confundible: ["", "No confundible"] },
  relacion: { misma: ["rojo", "Misma clase"], relacionada: ["amarillo", "Clase conexa"], distinta: ["", "Clase distinta"] },
  tipos: { D: "Denominativa", M: "Mixta", F: "Figurativa", T: "Tridimensional" },
};
const ABIERTAS = ["nueva", "monitorear", "oponer"];

async function abrirVigilancia(cid) {
  const f = $("ficha");
  const clave = `vig:${cid}`;
  const refresco = sg.abierto === clave && f.classList.contains("abierta") && !f.querySelector(".sg-cargando");
  sg.abierto = clave;
  if (!refresco) f.innerHTML = '<div class="sg-f-cab"><p class="sg-cargando">Cargando…</p></div>';
  f.classList.add("abierta"); f.setAttribute("aria-hidden", "false");
  $("velo").hidden = false;
  history.replaceState(null, "", `/seguimientos?vigilancia=${cid}`);
  try {
    const d = await pedir(`/api/clientes/${cid}`);
    if (sg.abierto !== clave) return;
    const scroll = f.scrollTop;
    pintarVigilancia(d);
    if (refresco) f.scrollTop = scroll;
  } catch (e) {
    f.innerHTML = `<div class="sg-f-cab"><button class="cerrar" type="button" data-cerrar aria-label="Cerrar">×</button><p>No se pudo abrir: ${esc(e.message)}</p></div>`;
  }
}

function alertaVig(a) {
  const abierta = ABIERTAS.includes(a.estado);
  const otro = a.tipo === "otro_agente";
  const nivel = a.nivel === "alta" ? "rojo" : a.nivel === "media" ? "amarillo" : "";
  const rel = VIG.relacion[a.relacion_clases];
  const ver = VIG.veredictos[a.ia_veredicto];
  const actasCli = (Array.isArray(a.actas_cliente) && a.actas_cliente.length ? a.actas_cliente : [{ acta: a.acta_cliente, clase: a.clase_cliente }])
    .filter((x) => x.acta);
  // «Hay que oponer» crea el trabajo en Oposición + negociación (o lleva a él si ya existe); «Descartar» la cierra.
  const trabajo = (sg.datos?.trabajos || []).find((t) => t.alerta_id === a.id);
  const botones = a.estado === "descartada_ia"
    ? [["nueva", "No estoy de acuerdo"]]
    : (otro ? [["descartada", "Descartar"]]
      : [["oponer", trabajo ? "Ver el trabajo de oposición →" : "Hay que oponer"], ["descartada", "Descartar"]])
      .filter(([e]) => e !== a.estado || e === "oponer").concat(!abierta ? [["nueva", "Reabrir"]] : []);
  const plazo = !otro && a.plazo_oposicion
    ? `<div class="sg-vig-plazo ${a.dias_oposicion !== null && a.dias_oposicion <= 7 ? "urgente" : ""}">⚠ ${a.dias_oposicion >= 0 ? "Plazo para oponerse hasta el" : "El plazo para oponerse cerró el"} <b>${fecha(a.plazo_oposicion)}</b>${a.dias_oposicion >= 0 ? ` (${a.dias_oposicion === 0 ? "hoy" : `${a.dias_oposicion} día${a.dias_oposicion === 1 ? "" : "s"}`})` : ""}</div>`
    : (!otro && abierta ? `<div class="sg-vig-plazo temprana">Todavía no salió en el boletín: el plazo de 30 días para oponerse empieza cuando se publique.</div>` : "");
  return `<div class="sg-vig-alerta ${abierta ? "" : "cerrada"}" data-alerta-vig="${a.id}">
    <div class="cab">
      ${otro ? '<span class="sg-tag azul">🔀 Otro agente</span>' : `<span class="sg-tag ${nivel}">${esc((a.nivel || "").toUpperCase())}</span><b class="pct">${a.puntaje ?? ""}%</b>${rel ? `<span class="sg-tag ${rel[0]}">${rel[1]}</span>` : ""}`}
      <span class="sg-tag ${abierta ? "azul" : ""}">${esc(VIG.estados[a.estado] || a.estado)}</span>
      <span class="cuando">${fecha(a.creada_en)}</span>
    </div>
    ${otro ? `<div class="txt"><b>${esc(a.titular_nuevo || "El cliente")}</b> presentó <b>${esc(a.denominacion_nueva || "una marca")}</b> (clase ${esc(a.clase_nueva ?? "?")}, acta ${linkActa(a.acta_nueva)})${a.agente_nuevo ? ` · ${esc(a.agente_nuevo)}` : ""}.</div>`
      : `<div class="cols">
      <div><small>Marca del cliente</small><b>${esc(a.denominacion_cliente || "")}</b>
        <span class="dato">${actasCli.map((x) => `cl. ${esc(x.clase ?? "?")} · ${linkActa(x.acta)}`).join("<br>")}</span></div>
      <div><small>Solicitud nueva</small><b>${esc(a.denominacion_nueva || "(sin nombre)")}</b>
        <span class="dato">cl. ${esc(a.clase_nueva ?? "?")} · ${linkActa(a.acta_nueva)}${a.tipo_nuevo ? ` · ${esc(VIG.tipos[a.tipo_nuevo] || a.tipo_nuevo)}` : ""}<br>
        ${esc(a.titular_nuevo || "")}${a.agente_nuevo ? ` · ${esc(a.agente_nuevo)}` : ""}${a.fecha_presentacion_nueva ? `<br>presentada ${fecha(a.fecha_presentacion_nueva)}` : ""}</span></div>
    </div>
    ${a.ia_veredicto ? `<div class="ia"><span class="sg-tag ${ver ? ver[0] : ""}">🤖 ${esc(ver ? ver[1] : a.ia_veredicto)}</span> ${textoNota(a.ia_razon || "")}</div>` : ""}`}
    ${plazo}
    <div class="acciones">${botones.map(([e, txt]) => `<button type="button" class="sg-btn sg-btn-mini ${e === "descartada" ? "sg-btn-peligro" : "sg-btn-suave"}" data-alerta-estado="${e}">${txt}</button>`).join("")}
      <input class="nota" data-alerta-nota placeholder="nota (se guarda al salir del campo)" value="${esc(a.nota || "")}"></div>
  </div>`;
}

function pintarVigilancia(d) {
  sg.ficha = { vigilancia: d };
  const c = d.cliente;
  const s = servicioDe("vigilancia");
  const f = $("ficha");
  f.style.setProperty("--sg-color", s.color);
  const alertas = (d.alertas || []).filter((a) => a.estado !== "pendiente_ia");
  const abiertas = alertas.filter((a) => ABIERTAS.includes(a.estado));
  const nuevas = abiertas.filter((a) => a.estado === "nueva").length;
  const revisadas = alertas.filter((a) => !ABIERTAS.includes(a.estado));
  const vigiladas = (d.marcas || []).filter((m) => m.vigilar !== false);
  const verRev = sg.vigRevisadas === c.id;
  f.innerHTML = `
    <div class="sg-f-cab">
      <button class="cerrar" type="button" data-cerrar aria-label="Cerrar">×</button>
      <span class="sg-f-serv">● ${esc(s.nombre)}</span>
      <div class="sg-f-marca"><span class="nombre">${esc(c.nombre)}</span></div>
      <div class="sg-f-cliente"><a href="/clientes?cliente=${c.id}" data-cliente-popup="${c.id}" title="Ver la ficha completa del cliente">Ver la ficha del cliente</a>${c.telefono ? ` · ${esc(c.telefono)}` : ""}${c.email ? ` · ${esc(c.email)}` : ""}</div>
      <div class="sg-f-links"><button type="button" class="sg-btn sg-btn-mini" data-armar-mail title="Armar un mail o WhatsApp con una plantilla y los datos del cliente">✉️ Mail</button></div>
    </div>
    <div class="sg-f-cuerpo">
      <div class="sg-cuenta ${nuevas ? "rojo" : "verde"}"><div class="det"><b>${nuevas ? `${nuevas} alerta${nuevas > 1 ? "s" : ""} sin revisar` : "Sin alertas nuevas"}</b><br>
        ${vigiladas.length} marca${vigiladas.length === 1 ? "" : "s"} vigilada${vigiladas.length === 1 ? "" : "s"}${c.vigilancia_desde ? ` · contratada el ${fecha(c.vigilancia_desde)}` : ""}${abiertas.length > nuevas ? ` · ${abiertas.length - nuevas} en seguimiento` : ""}</div></div>
      <div class="sg-bloque"><h3>🛡️ Alertas abiertas <span class="der">${abiertas.length}</span></h3>
        ${abiertas.length ? abiertas.map(alertaVig).join("") : '<p class="sg-vacio-chico">No hay alertas abiertas.</p>'}</div>
      ${revisadas.length ? `<div class="sg-bloque"><h3 class="plegable" data-vig-revisadas>Revisadas <span class="der">${revisadas.length} <span class="mas">${verRev ? "−" : "+"}</span></span></h3>
        ${verRev ? revisadas.slice(0, 40).map(alertaVig).join("") : ""}</div>` : ""}
      <div class="sg-bloque"><h3>Marcas vigiladas <span class="der">${vigiladas.length}</span></h3>
        <ul class="sg-vig-marcas">${vigiladas.map((m) => `<li><b>${esc(m.denominacion || "(sin nombre)")}</b><span>cl. ${esc(m.clase ?? "?")} · ${linkActa(m.acta)}</span></li>`).join("") || '<li class="sg-vacio-chico">Sin marcas vigiladas.</li>'}</ul></div>
    </div>`;
}

document.addEventListener("click", async (ev) => {
  const card = ev.target.closest("[data-vig-cliente]");
  if (card) return abrirVigilancia(Number(card.dataset.vigCliente));
  if (ev.target.closest("[data-vig-revisadas]")) {
    const cid = Number(String(sg.abierto).slice(4));
    sg.vigRevisadas = sg.vigRevisadas === cid ? null : cid;
    return abrirVigilancia(cid);
  }
  const b = ev.target.closest("[data-alerta-estado]");
  if (!b) return;
  const id = b.closest("[data-alerta-vig]").dataset.alertaVig;
  b.disabled = true;
  try {
    if (b.dataset.alertaEstado === "oponer") {
      const r = await pedir(`/api/trabajos/desde-alerta/${id}`, { method: "POST" });
      if (r.creado) mostrarAviso("Se creó el trabajo en Oposición + negociación", "ok");
      await cargar();
      return abrirFicha(r.id);
    }
    await pedir(`/api/cartera/alertas/${id}`, { method: "POST", body: { estado: b.dataset.alertaEstado } });
    abrirVigilancia(Number(String(sg.abierto).slice(4)));
    cargar();
  } catch (e) { b.disabled = false; mostrarAviso(`No se pudo cambiar la alerta: ${e.message}`, "aviso"); }
});
document.addEventListener("change", async (ev) => {
  const n = ev.target.closest("[data-alerta-nota]");
  if (!n) return;
  const id = n.closest("[data-alerta-vig]").dataset.alertaVig;
  try {
    await pedir(`/api/cartera/alertas/${id}`, { method: "POST", body: { nota: n.value } });
    mostrarAviso("Nota guardada", "ok");
  } catch (e) { mostrarAviso(`No se guardó la nota: ${e.message}`, "aviso"); }
});

function cerrarFicha() {
  sg.abierto = null;
  $("ficha").classList.remove("abierta");
  $("ficha").setAttribute("aria-hidden", "true");
  $("velo").hidden = true;
  history.replaceState(null, "", "/seguimientos");
}

// Vencimiento en dos renglones, sin el número grande: «Vence en 15 días (4 diciembre 2026)» / «Notificado el 04/11/26».
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
function fechaLarga(iso) {
  const [a, m, d] = String(iso || "").slice(0, 10).split("-").map(Number);
  return a ? `${d} ${MESES.at(m - 1)} ${a}` : "";
}
function bloqueCuenta(t, s) {
  const a = t.alerta;
  if (a.nivel === "ninguno") return "";
  const caja = (nivel, l1, l2) => `<div class="sg-cuenta ${nivel}"><div class="det"><b>${l1}</b>${l2 ? `<br>${l2}` : ""}</div></div>`;
  if (a.nivel === "cerrado") return caja("cerrado", "Trabajo cerrado", "Ya no cuenta para los vencimientos.");
  if (a.nivel === "cumplido")
    return caja("cumplido", `✓ ${esc(a.texto.replace("✓ ", ""))}`, t.vencimiento ? `${s.plazo_desde === "contratacion" ? "La entrega vencía" : "El plazo vencía"} el ${fechaLarga(t.vencimiento)}` : "");
  if (s.plazo_desde === "contratacion") {   // informe avanzado: 7 a 10 días desde el pago
    if (a.nivel === "falta") return caja("falta", "Falta la fecha de pago", "Cargala en Datos (Contratación) y la entrega se calcula sola: 10 días corridos.");
    return caja(a.nivel, `${esc(a.texto)} <span class="fecha">(${fechaLarga(t.vencimiento)})</span>`, `Pagado el ${fecha(t.contratacion)} · se entrega en 7 a 10 días${t.notificacion ? ` · notificación de la ${t.informe_sobre === "oposicion" ? "oposición" : "vista"}: ${fecha(t.notificacion)}` : ""}`);
  }
  if (a.nivel === "falta" && t.nos_oponemos)
    return caja("falta", `«${esc(t.contraparte || "La marca")}» todavía no salió publicada`, "Los 30 días corridos para presentar la oposición empiezan con la publicación: el panel los carga solo.");
  if (a.nivel === "falta")
    return caja("falta", "Falta la fecha de notificación", `Cargala en Datos y el vencimiento se calcula solo (${esc(t.plazo_texto || s.plazo_texto)}).`);
  if (t.vence_presentar)
    return caja(a.nivel, `${esc(a.texto)} <span class="fecha">(${fechaLarga(t.vencimiento)})</span>`, "Plazo para presentar la oposición · 30 días corridos desde la publicación. Con la notificación cargada pasa a los 3 meses de negociación.");
  const plazoVista = t.servicio === "vista" && t.plazo_texto
    ? ` · ${esc(t.plazo_texto)}${t.plazo_origen === "inpi" ? " (lo dice la vista)" : t.plazo_origen === "manual" ? " (elegido a mano)" : ""} <button type="button" class="sg-cambiar-plazo" data-ir-plazo title="Cambiar el plazo en Datos">cambiar</button>` : "";
  return caja(a.nivel, `${esc(a.texto)} <span class="fecha">(${fechaLarga(t.vencimiento)})</span>`, `Notificado el ${fecha(t.notificacion)}${plazoVista}`);
}
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("[data-ir-plazo]")) return;
  const sel = document.querySelector('#ficha [data-campo="plazo_vista"]');
  if (sel) { sel.scrollIntoView({ block: "center", behavior: "smooth" }); sel.focus(); }
});

// Texto de una nota: respeta los saltos de línea, pone en negrita lo que va entre *asteriscos* y, si es largo, se muestra plegado con «Ver más».
function textoNota(texto) {
  const t = String(texto || "");
  const largo = t.length > 260 || t.split("\n").length > 4;
  // *texto* → negrita (como en WhatsApp). Se aplica después de escapar, así no se puede inyectar HTML.
  let html = esc(t).replace(/\*([^*\n]+?)\*/g, "<b>$1</b>");
  // «@pame»: las menciones a usuarios del panel se resaltan (26/11/2026)
  const todos = [...(menciones.usuarios || []), menciones.yo].filter(Boolean);
  if (todos.length) {
    const alt = todos.sort((a, b) => b.length - a.length).map((u) => u.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    html = html.replace(new RegExp(`(^|[^\\w@.])@(${alt})(?![\\w@]|[.\\-]\\w)`, "gi"), '$1<span class="sg-mencion">@$2</span>');
  }
  return `<div class="sg-nota-txt${largo ? " plegada" : ""}">${html}</div>${largo ? '<button type="button" class="sg-ver-mas" data-ver-mas>Ver más</button>' : ""}`;
}

// «/Date(1793715300000)/ - Vista de Marcas - None» (así viene del INPI) → «04/11/26 · Vista de Marcas».
function detalleOposicion(v) {
  if (!v) return "Sí";
  return String(v).replace(/\/Date\((\d+)\)\//g, (_, ms) => fecha(new Date(Number(ms)).toLocaleDateString("sv-SE", { timeZone: "America/Argentina/Buenos_Aires" })))
    .split(/\s+-\s+/).map((x) => x.trim()).filter((x) => x && x !== "None" && x !== "null").join(" · ") || "Sí";
}

function lineaTiempo(d) {
  const t = d.trabajo, ex = d.expediente;
  const items = [];
  (d.bitacora || []).forEach((b) => items.push({ fecha: b.fecha, orden: b.creado_en, tipo: "Nota", color: "#2563eb", texto: b.texto, quien: b.usuario, id: b.id }));
  (ex?.novedades || []).forEach((n) => items.push({
    fecha: n.detectado_en, orden: n.detectado_en, color: n.importante?.nivel === "rojo" ? "#dc2626" : n.importante?.nivel === "verde" ? "#16a34a" : "#7c3aed",
    tipo: n.importante ? `${n.importante.icono} ${n.importante.titulo}` : "INPI",
    texto: (n.mostrar_acta ? `Acta ${n.acta} · ` : "") + n.texto + (n.importante ? `\n${n.importante.explicacion}` : ""),
    importante: !!n.importante }));
  if (ex?.marca?.fecha_publicacion) items.push({ fecha: ex.marca.fecha_publicacion, orden: ex.marca.fecha_publicacion, tipo: "INPI", color: "#7c3aed", texto: "Publicada en el boletín" + (ex.marca.boletin ? " N° " + ex.marca.boletin : "") });
  if (ex?.marca?.fecha_presentacion) items.push({ fecha: ex.marca.fecha_presentacion, orden: ex.marca.fecha_presentacion, tipo: "INPI", color: "#7c3aed", texto: "Solicitud presentada" });
  if (t.notificacion) items.push({ fecha: t.notificacion, orden: t.notificacion, tipo: "Plazo", color: "#ea580c", texto: `Notificación (${t.servicio_nombre})` });
  if (t.contratacion) items.push({ fecha: t.contratacion, orden: t.contratacion, tipo: "Contratación", color: "#16a34a", texto: "Nos contrató" });
  items.sort((a, b) => String(b.fecha).localeCompare(String(a.fecha)) || String(b.orden).localeCompare(String(a.orden)));
  if (!items.length) return '<p class="sg-exp-aviso">Todavía no hay movimientos.</p>';
  return `<ul class="sg-linea">${items.map((i) => `<li style="--c:${i.color}"${i.importante ? ' class="importante"' : ""}>
      <div class="cuando"><span class="tag" style="color:${i.color}">${esc(i.tipo)}</span>${fecha(i.fecha)}${i.quien ? ` · ${esc(i.quien)}` : ""}
        ${i.id ? `<button type="button" class="borrar" data-borrar-nota="${i.id}" title="Borrar esta nota">✕</button>` : ""}</div>
      ${textoNota(i.texto)}</li>`).join("")}</ul>`;
}

// Número de acta que abre la ficha del expediente en el portal del INPI (abrirActa de comun.js: es un
// POST, porque por GET el INPI muestra la ficha recortada).
function linkActa(acta) {
  return `<a href="#" class="sg-link-acta" data-acta-inpi="${esc(acta)}" title="Abrir el acta en el INPI">${esc(acta)} ↗</a>`;
}

// Texto para pegar en el mail: «MÁS (clase 36, acta 4790681, MIXTA)». Si el trabajo tiene varias actas,
// todas juntas («… y …»); si todavía no hay datos del INPI, la marca con el acta que haya.
function textoParaCopiar(d) {
  const t = d.trabajo, sols = d.solicitudes || [];
  const propias = new Set([t.acta_efectiva, ...(t.actas_extra || [])].filter(Boolean));
  let elegidas = sols.filter((m) => propias.has(m.acta));
  if (!elegidas.length) elegidas = sols.filter((m) => m.con_problema);
  if (!elegidas.length && !propias.size) elegidas = sols;
  const textos = elegidas.map((m) => m.para_copiar).filter(Boolean);
  if (!textos.length && d.expediente?.para_copiar) return d.expediente.para_copiar;
  if (!textos.length) return t.acta_efectiva ? `${t.marca} (acta ${t.acta_efectiva})` : t.marca;
  return textos.length === 1 ? textos[0] : `${textos.slice(0, -1).join(", ")} y ${textos[textos.length - 1]}`;
}

function botonCopiar(texto) {
  return `<button type="button" class="sg-copiar" data-copiar="${esc(texto)}" title="Copiar «${esc(texto)}»" aria-label="Copiar para el mail">⧉</button>`;
}

// Todas las solicitudes de la marca (una por clase). Primero la que tiene la vista u oposición por la
// que contrataron; la principal (la del expediente de arriba) va marcada.
function listaSolicitudes(d) {
  const sols = d.solicitudes || [];
  const t = d.trabajo;
  if (!sols.length || (sols.length === 1 && sols[0].acta === t.acta_efectiva)) return "";
  const que = t.servicio === "vista" ? "Vista" : t.servicio === "oposicion" ? "Oposición" : "";
  const fila = (m) => {
    const notif = t.servicio === "vista" ? m.vista_fecha_notificacion : m.oposicion_fecha_notificacion;
    const estado = m.con_problema && que
      ? `<span class="sg-sol-tag">${que}${notif ? ` · notif. ${fecha(notif)}` : ""}</span>`
      : `<span class="sg-sol-estado">${esc(m.estado_tramite || m.ultimo_movimiento || (m.tuvo_vista ? "Con vista" : m.tuvo_oposicion ? "Con oposición" : "Sin vista ni oposición"))}</span>`;
    return `<li class="${m.con_problema ? "con-problema" : ""}">
      <div class="izq"><span>${linkActa(m.acta)}${m.acta === t.acta_efectiva ? ' <small class="sg-sol-ppal">principal</small>' : ""}
        ${botonCopiar(m.para_copiar)}</span>
        <small>${[m.clase ? `cl. ${m.clase}` : "", m.tipo_texto ? m.tipo_texto.toLowerCase() : "", m.fecha_presentacion ? `presentada ${fecha(m.fecha_presentacion)}` : ""].filter(Boolean).join(" · ")}</small></div>
      ${estado}</li>`;
  };
  const abierta = sg.solsAbiertas === t.id;
  return `<div class="sg-sols ${abierta ? "abierta" : ""}">
    <button type="button" class="sg-sols-tit" data-sols-toggle aria-expanded="${abierta}">
      <span>Solicitudes de ${esc(t.marca)} (${sols.length})</span><span class="mas" aria-hidden="true">${abierta ? "−" : "+"}</span></button>
    <ul>${sols.map(fila).join("")}</ul></div>`;
}

function avisoResultado(d) {
  const r = d.trabajo.resultado_inpi;
  if (!r) return "";
  const varias = [d.trabajo.acta_efectiva, ...(d.trabajo.actas_extra || [])].filter(Boolean).length > 1;
  return `<div class="sg-resultado-ficha ${esc(r.nivel)}"><b>${r.icono} ${esc(r.titulo)}</b>${r.fecha ? ` · ${esc(r.fecha)}` : ""}${varias ? ` · acta ${esc(r.acta)}` : ""}<br><span class="dato">INPI: «${esc(r.texto)}»</span><br>${esc(r.explicacion)}</div>`;
}

function bloqueExpediente(d) {
  const t = d.trabajo, ex = d.expediente;
  let datos = "";
  if (!ex) {
    const conflicto = t.servicio === "vista" || t.servicio === "oposicion" || t.servicio === "informe_avanzado";
    datos = `<div class="sg-exp-aviso">${conflicto
      ? `Sin número de acta todavía. El panel busca solo las actas de este cliente con ${t.servicio === "vista" ? "vista" : "oposición"} (por su CUIT, su nombre como titular y sus marcas de Clientes) y carga las que tienen el mismo nombre de marca, con la fecha de notificación si ya la tiene.`
      : t.servicio === "desistimiento"
      ? `Sin número de acta todavía. La marca ya existe: el panel busca sola la solicitud del cliente con este nombre (por su CUIT, su nombre como titular y sus marcas de Clientes; primero las que tienen oposición) y la carga al crear el trabajo, al abrir la ficha y cada 10 minutos. El botón también la busca en vivo en el INPI.`
      : `Sin número de acta todavía. El panel la busca sola todos los días en las solicitudes nuevas del INPI (también las que presentamos con agente) y la carga cuando es seguro que es esta marca.`}
      <div class="sg-buscar-acta"><button type="button" class="sg-btn sg-btn-mini" data-buscar-acta>${conflicto ? `🔎 Buscar las actas con ${t.servicio === "vista" ? "vista" : t.servicio === "oposicion" ? "oposición" : "vista u oposición"}` : t.servicio === "desistimiento" ? "🔎 Buscar la solicitud del cliente" : "🔎 Buscar el acta en el INPI"}</button></div>
      <div id="resultado-acta"></div></div>`;
  } else if (!ex.en_cartera) {
    datos = `<p class="sg-exp-aviso">Acta <b>${linkActa(ex.acta)}</b>. Esta marca todavía no está en Clientes → Marcas, por eso no hay datos del INPI. Agregala ahí (en la ficha del cliente) y el expediente se completa solo.</p>`;
  } else {
    // Una ficha de datos por acta (18/12/2026): TODAS las solicitudes de la marca, con la etiqueta del resultado de
    // cada una. Primero la principal y las que tienen la vista u oposición del trabajo; después las demás clases
    // (cada grupo por clase, 30/11/2026 ITERRA: primero la 35 y después la 42).
    const celda = (k, v) => (v ? `<div><span>${k}</span><b>${esc(v)}</b></div>` : "");
    const estados = ex.estados || {};
    const principal = { ...ex.marca, en_cartera: true, para_copiar: ex.para_copiar, principal: true };
    const porClase = (a, b) => (Number(a.clase) || 99) - (Number(b.clase) || 99);
    const conProb = (m) => m.principal || (estados[m.acta] || {}).con_problema;
    const delTrabajo = [principal, ...(ex.marcas_extra || [])];
    const todas = [principal, ...delTrabajo.slice(1).filter(conProb).sort(porClase),
      ...delTrabajo.slice(1).filter((m) => !conProb(m)).sort(porClase), ...(ex.otras_marcas || []).sort(porClase)];
    const varias = todas.length > 1;
    const tag = (m) => { const e = estados[m.acta]; return e ? `<span class="sg-acta-tag ${esc(e.nivel)}">${e.icono} ${esc(e.texto)}${e.fecha ? ` · ${esc(e.fecha.slice(0, 5))}` : ""}</span>` : ""; };
    const rol = (m) => m.principal ? (t.servicio === "vista" ? "principal · la de la vista" : t.servicio === "oposicion" || t.servicio === "informe_avanzado" ? "principal · la del problema" : "principal")
      : m.fuera_del_trabajo ? "otra clase de la marca (no está en este trabajo)" : conProb(m) ? `también con ${t.servicio === "vista" ? "vista" : "oposición"}` : "otra clase del trabajo";
    const resumen = varias ? `<div class="sg-actas-resumen"><b>${todas.length} actas de ${esc(t.marca)}</b>
      <ul>${todas.map((m) => `<li><a href="#acta-${esc(m.acta)}" data-ir-acta="${esc(m.acta)}">Cl. ${esc(m.clase ?? "—")} · ${esc(m.acta)}</a>${m.principal ? ' <small class="sg-sol-ppal">principal</small>' : ""} ${tag(m)}</li>`).join("")}</ul></div>` : "";
    const ficha = (m) => !m.en_cartera
      ? `${varias ? `<div class="sg-exp-subtit" id="acta-${esc(m.acta)}">Clase ${esc(m.clase ?? "—")} · Acta ${esc(m.acta)} ${tag(m)}<small class="sg-acta-rol">${esc(rol(m))}</small></div>` : ""}<p class="sg-exp-aviso">Acta <b>${linkActa(m.acta)}</b>${m.estado_tramite || m.ultimo_movimiento ? ` · ${esc(m.estado_tramite || m.ultimo_movimiento)}` : ""}: todavía no está en Clientes → Marcas, por eso no hay más datos del INPI. Agregala en la ficha del cliente y se completa sola.</p>`
      : `${varias ? `<div class="sg-exp-subtit" id="acta-${esc(m.acta)}">Clase ${esc(m.clase ?? "—")} · Acta ${esc(m.acta)} ${tag(m)}<small class="sg-acta-rol">${esc(rol(m))}</small></div>` : `<div class="sg-exp-unica">${tag(m)}</div>`}<div class="sg-exp-datos">
      <div><span>Acta</span><b>${linkActa(m.acta)}${m.para_copiar ? botonCopiar(m.para_copiar) : ""}${m.principal && ex.automatica ? ` <small class="sg-quieto">(vinculada sola por el nombre)</small>` : ""}</b>
        <small class="sg-acta-links"><a href="#" data-grilla-inpi="${esc(m.acta)}">Grilla digital ↗</a></small></div>
      ${celda("Estado del trámite", m.estado_tramite)}
      ${celda("Último movimiento", [m.ultimo_movimiento, m.ultimo_movimiento_fecha && fecha(m.ultimo_movimiento_fecha)].filter(Boolean).join(" · "))}
      ${celda("Clase", m.clase)}${celda("Titular", m.titular)}
      ${celda("Presentada", m.fecha_presentacion && fecha(m.fecha_presentacion))}
      ${celda("Publicada", m.fecha_publicacion && (fecha(m.fecha_publicacion) + (m.boletin ? ` · Boletín N° ${m.boletin}` : "")))}
      ${celda("Concedida", m.fecha_concesion && fecha(m.fecha_concesion))}
      ${m.tuvo_oposicion ? `<div data-opo-celda="${esc(m.acta)}"><span>Oposición / vista</span><b>${esc(detalleOposicion(m.detalle_oposicion))}</b></div>` : ""}
    </div>${m.tuvo_oposicion ? `<div class="sg-ver-opo"><button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-ver-opo="${esc(m.acta)}">Ver detalle</button></div>` : ""}`;
    datos = resumen + todas.map(ficha).join("");
  }
  // con el expediente a la vista, todas las solicitudes ya están arriba con su ficha: la lista plegada sobra
  const lista = ex && ex.en_cartera ? "" : listaSolicitudes(d);
  return `<div class="sg-bloque"><h3>📂 Expediente y bitácora</h3>${avisoResultado(d)}${datos}${lista}
    <form class="sg-nota-nueva" id="form-nota"><textarea id="nota-texto" rows="1" placeholder="Agregar una nota… (@ para avisarle a alguien)" title="Enter: salto de línea · Cmd/Ctrl + Enter: guardar · *texto* en negrita · @usuario le avisa en su campanita" maxlength="50000"></textarea>
      <button type="submit" class="sg-btn sg-btn-mini">Agregar</button></form>
    ${lineaTiempo(d)}</div>`;
}

// ── Informe avanzado → decisión del cliente (30/11/2026) ───────────────────────────────────────────────────
// Con el informe entregado, el cliente decide: contratar la respuesta de vista / la negociación de la oposición,
// desistir o registrar una marca nueva. El botón crea ese trabajo (con las actas y una nota para descontar lo que
// pagó por el informe) y cierra el informe.
function bloqueDecisionInforme(d) {
  const t = d.trabajo;
  if (t.servicio !== "informe_avanzado" || t.estado === "cerrado") return "";
  const principal = t.informe_oposiciones && !t.informe_vistas ? "oposicion" : t.informe_vistas && !t.informe_oposiciones ? "vista" : "";
  const b = (serv, txt) => `<button type="button" class="sg-btn sg-btn-mini ${serv === principal ? "" : "sg-btn-suave"}" data-convertir="${serv}">${txt}</button>`;
  return `<div class="sg-bloque sg-decision"><h3>🧭 Qué decidió el cliente</h3>
    <p class="sg-exp-aviso">Al tocar una opción se crea ese trabajo en Seguimientos (con las actas${t.notificacion ? " y la notificación" : ""}) y este informe se cierra.
      ${t.informe_precio_texto ? `Queda anotado que pagó <b>${esc(t.informe_precio_texto)}</b> por el informe, para descontarlo del saldo.` : "Cargá en Datos si es por una vista o una oposición para que quede el monto a descontar."}</p>
    <div class="sg-escritos">
      ${t.informe_vistas || !t.informe_oposiciones ? b("vista", "Contrata la respuesta de vista") : ""}
      ${t.informe_oposiciones || !t.informe_vistas ? b("oposicion", "Contrata la negociación de la oposición") : ""}
      ${b("registro", "Registra una marca nueva")}
      ${b("desistimiento", "Desiste")}
    </div></div>`;
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-convertir]");
  if (!b || !sg.abierto) return;
  const serv = b.dataset.convertir, body = { servicio: serv };
  if (serv === "registro") {
    const m = prompt("¿Cómo se llama la marca nueva que va a registrar?");
    if (!m || !m.trim()) return;
    body.marca = m.trim();
  } else if (!confirm(`¿Crear el trabajo «${b.textContent.trim()}» y cerrar este informe?`)) return;
  b.disabled = true;
  try {
    const r = await pedir(`/api/trabajos/${sg.abierto}/convertir`, { method: "POST", body });
    await cargar();
    abrirFicha(r.id);
    mostrarAviso("Listo: se creó el trabajo y quedó anotado lo pagado por el informe avanzado.");
  } catch (e) { b.disabled = false; mostrarAviso(`No se pudo: ${e.message}`, "aviso"); }
});

// ── Escritos y documentos firmados (27/11/2026) ─────────────────────────────────────────────────────────────
// Desde la ficha del trabajo se genera el poder, la toma de intervención o el desiste (con las actas del trabajo
// ya tildadas), y después se sube la foto de lo firmado (JPG, PNG… o PDF, una o varias páginas): el panel arma un
// solo PDF liviano para subir al Portal de Trámites del INPI, y queda guardado en el trabajo para bajarlo cuando haga falta.
const ESCRITOS = {
  poder: ["📄 Poder", "Poder completo, con el modelo del estudio"],
  poderSimple: ["📄 Poder simple marcas", "Poder acotado a marcas (persona humana)"],
  toma: ["📑 Toma de intervención", "Un documento por acta"],
  desiste: ["🚫 Desiste", "Escrito para desistir de la solicitud"],
};
function escritosDelServicio(servicio) {
  if (servicio === "desistimiento") return ["desiste", "poder", "poderSimple", "toma"];
  if (servicio === "vista" || servicio === "oposicion" || servicio === "oposicion_adm") return ["toma", "poder", "poderSimple", "desiste"];
  return ["poder", "poderSimple", "toma", "desiste"];
}
function tipoDocPorDefecto(servicio) { return servicio === "desistimiento" ? "desiste" : servicio === "vista" ? "contestacion" : "poder"; }
function tamano(b) { return b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`; }

// Formularios que completó el cliente (01/12/2026, ITERRA): fecha, tipo, archivos y link a las respuestas.
function bloqueFormularios(d) {
  const fs = d.formularios || [], t = d.trabajo;
  if (!fs.length) return "";
  const tipo = { fisica: "persona física", juridica: "persona jurídica" };
  return `<section class="sg-bloque sg-forms"><h3>📝 Formulario del cliente</h3><ul class="sg-docs">${fs.map((f) => `<li>
      <div><b>Recibido el ${fecha(String(f.recibido_en).slice(0, 10))}</b>${f.tipo_persona ? ` · ${esc(tipo[f.tipo_persona] || f.tipo_persona)}` : ""}${f.marca ? ` · ${esc(f.marca)}` : ""}${f.estado === "nueva" ? ' <span class="sg-chip-nuevo">sin revisar</span>' : ""}
        ${f.archivos.length ? `<br><small>📎 ${f.archivos.map((a) => `<a href="/api/formularios/archivos/${a.id}?ver=1" target="_blank" rel="noopener">${esc(a.nombre)}</a>`).join(" · ")}</small>` : ""}
        ${f.otro_cliente_id ? `<br><small class="sg-forms-otro">⚠ Llegó vinculado a otro cliente (${esc(f.otro_cliente_nombre || "#" + f.otro_cliente_id)}), con el mismo CUIT o mail: puede ser un duplicado. <a href="/clientes?cliente=${f.otro_cliente_id}&ctab=datos" target="_blank" rel="noopener">Abrirlo</a></small>` : ""}</div>
      <span class="acc sg-forms-acc"><a class="sg-btn sg-btn-suave sg-btn-mini" href="/clientes?cliente=${f.otro_cliente_id || t.cliente_id}&ctab=formularios" target="_blank" rel="noopener" title="Ver todas las respuestas en la ficha del cliente">Ver respuestas</a>
        <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-ver-descripcion="${f.id}" title="Lo que contó el cliente sobre los productos o servicios de la marca, para copiarlo en el informe">📝 Ver descripción de la actividad</button></span></li>`).join("")}</ul></section>`;
}

// Descripción de la actividad del formulario (14/12/2026): popup con el texto y el botón de copiar.
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-ver-descripcion]");
  if (!b || !sg.ficha) return;
  const f = (sg.ficha.formularios || []).find((x) => String(x.id) === b.dataset.verDescripcion);
  if (!f || typeof _asegurarModalOposicion !== "function") return;
  _asegurarModalOposicion();
  $("modal-oposicion-contenido").innerHTML = `<h3 class="sg-desc-tit">📝 Descripción de la actividad${f.marca ? ` · ${esc(f.marca)}` : ""}</h3>
    <p class="mo-doc">Lo que escribió el cliente en el formulario del ${fecha(String(f.recibido_en).slice(0, 10))}: los servicios y/o productos que brinda su marca.</p>
    ${f.descripcion ? `<div class="sg-desc-texto">${esc(f.descripcion)}</div>` : '<p class="sg-desc-texto"><i>El cliente dejó vacío este campo en el formulario.</i></p>'}`;
  $("modal-oposicion").classList.add("abierto");
});

function bloqueDocumentos(d) {
  const t = d.trabajo, docs = d.documentos || [], tipos = d.tipos_documento || {};
  const botones = escritosDelServicio(t.servicio).map((k) =>
    `<button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-escrito="${k}" title="${esc(ESCRITOS[k][1])}">${ESCRITOS[k][0]}</button>`).join("");
  const lista = docs.length ? `<ul class="sg-docs">${docs.map((x) => `<li>
      <div><b>${esc(tipos[x.tipo] || x.tipo)}</b> · ${x.paginas} pág. · ${tamano(x.bytes)}
        <br><small>${esc(x.nombre)} · ${fecha(String(x.subido_en).slice(0, 10))}${x.subido_por ? ` · ${esc(x.subido_por)}` : ""}</small></div>
      <span class="acc"><a class="sg-btn sg-btn-mini" href="/api/trabajos/${t.id}/documentos/${x.id}" download>⬇ PDF</a>
        <a class="sg-btn sg-btn-suave sg-btn-mini" href="/api/trabajos/${t.id}/documentos/${x.id}?ver=1" target="_blank" rel="noopener" title="Verlo en otra pestaña">Ver</a>
        <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-borrar-doc="${x.id}" title="Borrar este PDF">×</button></span></li>`).join("")}</ul>` : "";
  const opTipos = Object.entries(tipos).map(([k, v]) => `<option value="${k}" ${k === tipoDocPorDefecto(t.servicio) ? "selected" : ""}>${esc(v)}</option>`).join("");
  // Plegado por defecto (27/11/2026): se abre con un clic y queda abierto mientras se trabaja en esa ficha.
  const abierto = sg.docsAbierto === t.id;
  return `<details class="sg-bloque sg-plegable" id="bloque-docs" ${abierto ? "open" : ""}>
    <summary><h3>📑 Escritos y firmados ${docs.length ? `<span class="sg-cant-docs">${docs.length} firmado${docs.length === 1 ? "" : "s"}</span>` : ""}<span class="der sg-plegar-ico" aria-hidden="true">▾</span></h3></summary>
    <div class="sg-escritos"><span class="sg-escritos-lbl">Generar:</span>${botones}</div>
    <div class="sg-escrito-caja" id="escrito-caja" hidden></div>
    <div class="sg-docs-cab"><span>Firmados, en PDF para el INPI</span>
      <span class="sg-docs-botones">${t.servicio === "vista" && tipos.contestacion ? `<button type="button" class="sg-btn sg-btn-mini" data-subir-doc="contestacion" title="Fotos de la contestación de vista firmada: se ordenan y se arma un solo PDF para el INPI">⬆ Subir contestación de vista</button>` : ""}
      <button type="button" class="sg-btn ${t.servicio === "vista" ? "sg-btn-suave " : ""}sg-btn-mini" data-subir-doc>⬆ Subir firmado</button></span></div>
    <form class="sg-subir" id="form-subir-doc" hidden>
      <p class="sg-exp-aviso">Sacale una foto a cada hoja firmada (o subí el PDF). <b>Podés elegir varias fotos juntas</b> (o arrastrarlas acá): cada foto es una página. Ordenalas <b>arrastrándolas</b> o con ↑ ↓ y el panel las endereza, las achica y arma un solo PDF en ese orden.</p>
      <div class="sg-subir-fila">
        <label>Qué es <select name="tipo">${opTipos}</select></label>
        <label class="sg-check"><input type="checkbox" name="escaneo" checked /> Blanco y negro, como escaneo</label>
      </div>
      <label class="sg-subir-archivos" id="subir-zona">📷 Elegir fotos o PDF (varias a la vez)<input type="file" name="archivos" multiple accept="image/*,application/pdf" /></label>
      <ol class="sg-subir-lista" id="subir-lista"></ol>
      <div class="sg-subir-fila"><button type="submit" class="sg-btn sg-btn-mini" id="subir-ir" disabled>Armar el PDF</button>
        <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-cancelar-subida>Cancelar</button><span class="sg-subir-estado" id="subir-estado"></span></div>
    </form>
    ${lista || '<p class="sg-quieto sg-docs-vacio">Todavía no se subió nada firmado.</p>'}</details>`;
}
document.addEventListener("toggle", (ev) => {
  if (ev.target.id !== "bloque-docs" || !sg.ficha?.trabajo) return;
  sg.docsAbierto = ev.target.open ? sg.ficha.trabajo.id : null;
}, true);

// Generar: abre el generador en la caja de la ficha (el mismo de Clientes → Poderes), con las actas del trabajo tildadas.
document.addEventListener("click", (ev) => {
  // 04/12/2026: solo los botones. La caja guardaba el escrito abierto en data-escrito y un clic adentro (tildar
  // la segunda marca) la tomaba como el botón y la cerraba.
  const b = ev.target.closest("button[data-escrito]");
  if (!b || !sg.ficha || !sg.ficha.trabajo) return;
  const caja = $("escrito-caja"), k = b.dataset.escrito, t = sg.ficha.trabajo;
  if (!caja.hidden && caja.dataset.abierto === k) { caja.hidden = true; caja.dataset.abierto = ""; b.classList.remove("activo"); return; }
  document.querySelectorAll("button[data-escrito]").forEach((x) => x.classList.toggle("activo", x === b));
  caja.hidden = false; caja.dataset.abierto = k;
  const actas = [t.acta_efectiva, ...(t.actas_extra || [])].filter(Boolean);
  Escritos[k](caja, t.cliente_id, { actas });
});

// Subir lo firmado: se eligen los archivos, se ordenan con ↑ ↓ y se manda todo junto.
const subida = { archivos: [] };
function pintarSubida() {
  const ol = $("subir-lista");
  if (!ol) return;
  subida.urls?.forEach((u) => URL.revokeObjectURL(u));
  subida.urls = [];
  ol.innerHTML = subida.archivos.map((f, i) => {
    const img = f.type.startsWith("image/") && !/hei[cf]/i.test(f.type) ? URL.createObjectURL(f) : null;
    if (img) subida.urls.push(img);
    return `<li draggable="true" data-pag="${i}" title="Arrastrá para cambiar el orden"><span class="pag">${i + 1}</span>${img ? `<img src="${img}" alt="" />` : `<span class="ico">${/pdf/i.test(f.type) ? "PDF" : "?"}</span>`}
      <span class="nom">${esc(f.name)} <small>${tamano(f.size)}</small></span>
      <span class="acc"><button type="button" data-mover="${i}" data-dir="-1" ${i ? "" : "disabled"} title="Subir">↑</button>
        <button type="button" data-mover="${i}" data-dir="1" ${i < subida.archivos.length - 1 ? "" : "disabled"} title="Bajar">↓</button>
        <button type="button" data-quitar="${i}" title="Sacar">✕</button></span></li>`;
  }).join("");
  $("subir-ir").disabled = !subida.archivos.length;
  $("subir-ir").textContent = subida.archivos.length > 1 ? `Armar el PDF (${subida.archivos.length} archivos)` : "Armar el PDF";
}
document.addEventListener("click", async (ev) => {
  const sb = ev.target.closest("[data-subir-doc]");
  if (sb) {
    const f = $("form-subir-doc"), tipo = sb.dataset.subirDoc;
    f.hidden = !(f.hidden || (tipo && f.elements.tipo.value !== tipo));
    if (!f.hidden) {
      subida.archivos = []; f.reset(); $("subir-estado").textContent = ""; pintarSubida();
      if (tipo) f.elements.tipo.value = tipo;
      f.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    return;
  }
  if (ev.target.closest("[data-cancelar-subida]")) { $("form-subir-doc").hidden = true; subida.archivos = []; pintarSubida(); return; }
  const mv = ev.target.closest("[data-mover]");
  if (mv) {
    const i = Number(mv.dataset.mover), j = i + Number(mv.dataset.dir);
    [subida.archivos[i], subida.archivos[j]] = [subida.archivos[j], subida.archivos[i]];
    return pintarSubida();
  }
  const q = ev.target.closest("[data-quitar]");
  if (q) { subida.archivos.splice(Number(q.dataset.quitar), 1); return pintarSubida(); }
  const del = ev.target.closest("[data-borrar-doc]");
  if (del && sg.abierto && confirm("¿Borrar este PDF firmado del trabajo?")) {
    try { await pedir(`/api/trabajos/${sg.abierto}/documentos/${del.dataset.borrarDoc}`, { method: "DELETE" }); abrirFicha(sg.abierto); }
    catch (e) { mostrarAviso(`No se pudo borrar: ${e.message}`, "aviso"); }
  }
});
// Ordenar las páginas arrastrándolas (03/12/2026) y soltar fotos sobre la zona de «Elegir fotos».
document.addEventListener("dragstart", (ev) => {
  const li = ev.target.closest?.("#subir-lista li[data-pag]");
  if (!li) return;
  subida.arrastrando = Number(li.dataset.pag);
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", li.dataset.pag);
  li.classList.add("arrastrando");
});
document.addEventListener("dragover", (ev) => {
  const li = ev.target.closest?.("#subir-lista li[data-pag]");
  const zona = ev.target.closest?.("#subir-zona");
  if (li && subida.arrastrando != null) {
    ev.preventDefault();
    document.querySelectorAll("#subir-lista li.destino").forEach((x) => x.classList.remove("destino"));
    li.classList.add("destino");
  } else if (zona && ev.dataTransfer?.types?.includes("Files")) {
    ev.preventDefault(); zona.classList.add("encima");
  }
});
document.addEventListener("dragleave", (ev) => { ev.target.closest?.("#subir-zona")?.classList.remove("encima"); });
document.addEventListener("drop", (ev) => {
  const li = ev.target.closest?.("#subir-lista li[data-pag]");
  const zona = ev.target.closest?.("#subir-zona, #form-subir-doc");
  if (li && subida.arrastrando != null) {
    ev.preventDefault();
    const de = subida.arrastrando, a = Number(li.dataset.pag);
    subida.arrastrando = null;
    if (de !== a) { const [x] = subida.archivos.splice(de, 1); subida.archivos.splice(a, 0, x); }
    return pintarSubida();
  }
  if (zona && ev.dataTransfer?.files?.length) {
    ev.preventDefault();
    $("subir-zona")?.classList.remove("encima");
    subida.archivos.push(...[...ev.dataTransfer.files].filter((f) => /^image\//.test(f.type) || /pdf/i.test(f.type)));
    pintarSubida();
  }
});
document.addEventListener("dragend", () => {
  subida.arrastrando = null;
  document.querySelectorAll("#subir-lista li.arrastrando, #subir-lista li.destino").forEach((x) => x.classList.remove("arrastrando", "destino"));
});
document.addEventListener("change", (ev) => {
  const inp = ev.target.closest('#form-subir-doc input[type="file"]');
  if (!inp) return;
  subida.archivos.push(...inp.files);   // se pueden elegir de a tandas: se suman al final
  inp.value = "";
  pintarSubida();
});
document.addEventListener("submit", async (ev) => {
  const f = ev.target.closest("#form-subir-doc");
  if (!f) return;
  ev.preventDefault();
  const est = $("subir-estado"), boton = $("subir-ir"), tid = sg.abierto;
  const fd = new FormData();
  fd.append("tipo", f.elements.tipo.value);
  fd.append("escaneo", f.elements.escaneo.checked ? "1" : "0");
  subida.archivos.forEach((a) => fd.append("archivos", a, a.name));
  boton.disabled = true; est.className = "sg-subir-estado"; est.textContent = "Armando el PDF…";
  try {
    const r = await pedir(`/api/trabajos/${tid}/documentos`, { method: "POST", body: fd });
    subida.archivos = [];
    await Escritos.bajar(`/api/trabajos/${tid}/documentos/${r.id}`, {}, r.nombre);   // se baja solo, listo para el INPI
    mostrarAviso(`Listo: «${r.nombre}» (${r.paginas} pág., ${tamano(r.bytes)}) se descargó y quedó guardado en el trabajo.`);
    abrirFicha(tid);
  } catch (e) {
    est.className = "sg-subir-estado mal"; est.textContent = e.message; boton.disabled = false;
  }
});

// Otros trabajos del mismo cliente (27/11/2026): chips arriba de la ficha para pasar de TIMBEROS a MAPIAPPS sin volver al tablero.
function otrosTrabajos(d) {
  const otros = d.otros_trabajos || [];
  if (!otros.length) return "";
  const chip = (o) => { const s = servicioDe(o.servicio) || {}; return `<button type="button" class="sg-otro ${o.estado === "cerrado" ? "cerrado" : ""}" data-abrir-trabajo="${o.id}" style="--sg-color:${s.color || "#64748b"}" title="${esc(o.servicio_nombre || "")} · ${esc(o.etapa_nombre || "")}${o.estado === "cerrado" ? " · cerrado" : ""}"><span class="punto"></span>${esc(o.marca)} <small>${esc(s.corto || o.servicio_nombre || "")}</small></button>`; };
  return `<div class="sg-otros"><span>Otros trabajos del cliente:</span>${otros.map(chip).join("")}</div>`;
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-abrir-trabajo]");
  if (b) abrirFicha(Number(b.dataset.abrirTrabajo));
});

// «Ver oposición» / «Ver vista» de un acta (14/12/2026): el mismo popup que en Leads, con el oponente, el
// fundamento, los plazos y la marca que invoca; o el detalle de la vista.
// Qué es cada una (14/12/2026): el INPI anota «Vista de Marcas» también cuando notifica una oposición, así que se
// decide con lo que sabe Leads del acta: con oponente o fundamento es oposición; con vista leída, vista.
const filasOpo = {};
function tipoOpo(row) {
  if (!row) return null;
  if (row.oponente_nombre || row.fundamento_oposicion || /OPO/i.test(row.detalle_oposicion || "")) return "oposicion";
  if (row.tuvo_vista || /VISTA/i.test(row.detalle_oposicion || "")) return "vista";
  return null;
}
async function etiquetarOposiciones() {
  const actas = [...new Set([...document.querySelectorAll("[data-ver-opo]")].map((b) => b.dataset.verOpo))];
  if (!actas.length) return;
  try {
    const r = await pedir(`/api/marcas/por-actas?actas=${encodeURIComponent(actas.join(","))}`);
    for (const row of r.rows || []) filasOpo[row.acta] = row;
  } catch (_) { return; }
  for (const a of actas) {
    const tipo = tipoOpo(filasOpo[a]);
    if (!tipo) continue;
    document.querySelectorAll(`[data-ver-opo="${a}"]`).forEach((b) => {
      b.textContent = tipo === "vista" ? "👁 Ver vista" : "⚠ Ver oposición";
      b.dataset.esVista = tipo === "vista" ? "1" : "";
    });
    document.querySelectorAll(`[data-opo-celda="${a}"] > span`).forEach((s) => { s.textContent = tipo === "vista" ? "Vista" : "Oposición"; });
  }
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-ver-opo]");
  if (!b) return;
  const acta = b.dataset.verOpo;
  b.disabled = true;
  try {
    const row = filasOpo[acta] || ((await pedir(`/api/marcas/por-actas?actas=${encodeURIComponent(acta)}`)).rows || [])[0];
    if (row) b.dataset.esVista = tipoOpo(row) === "vista" ? "1" : "";
    if (row && b.dataset.esVista && row.tuvo_vista && typeof abrirModalVistaPre === "function") {
      window._filasVistaPre[acta] = row; abrirModalVistaPre(acta);
    } else if (row && (row.oponente_nombre || row.fundamento_oposicion || !b.dataset.esVista) && typeof abrirModalOposicion === "function") {
      window._filasOposicion = window._filasOposicion || {}; window._filasOposicion[acta] = row; abrirModalOposicion(acta);
    } else {
      mostrarAviso(row ? `La vista del acta ${acta} todavía no se leyó en detalle: abrí la grilla digital para verla.` : `El acta ${acta} no está en la base de Leads, así que no hay detalle guardado. Mirala en la grilla digital.`, "aviso");
    }
  } catch (e) { mostrarAviso(`No se pudo abrir: ${e.message}`, "aviso"); }
  finally { b.disabled = false; }
});

function bloqueInformes(d) {
  const item = (i) => `<li><a href="/informes/${i.id}" target="_blank" rel="noopener"><b>${esc(i.tipo_nombre)}</b>${i.marca ? ` · ${esc(i.marca)}` : ""}</a>
      <small>${fecha(i.generado_en)}${i.generado_por ? ` · ${esc(i.generado_por)}` : ""}</small></li>`;
  const suyos = d.informes || [], otros = d.otros_informes || [];
  if (!suyos.length && !otros.length) return "";
  return `<div class="sg-bloque"><h3>📄 Informes <span class="der"><a href="/clientes?cliente=${d.trabajo.cliente_id}&ctab=informes" data-cliente-popup="${d.trabajo.cliente_id}" data-ctab="informes">Ver en el cliente →</a></span></h3>
    ${suyos.length ? `<ul class="sg-informes">${item(suyos[0])}</ul>` : '<p class="sg-exp-aviso">No hay informes de esta marca.</p>'}
    ${suyos.length > 1 ? `<details class="sg-otros"><summary>Ver informes anteriores (${suyos.length - 1})</summary><ul class="sg-informes">${suyos.slice(1).map(item).join("")}</ul></details>` : ""}
    ${otros.length ? `<details class="sg-otros"><summary>Otros informes del cliente (${otros.length})</summary><ul class="sg-informes">${otros.map(item).join("")}</ul></details>` : ""}
  </div>`;
}

function pintarFicha(d) {
  sg.ficha = d;
  const t = d.trabajo;
  const s = servicioDe(t.servicio);
  const f = $("ficha");
  f.style.setProperty("--sg-color", s.color);
  const r = t.resultado_inpi;
  const filaEstado = r ? `<li class="sg-paso sg-paso-estado ${esc(r.nivel)}" title="${esc(r.explicacion)}">
      <span class="bola">${r.icono}</span><span class="nombre"><b>${esc(r.titulo)}</b>${r.fecha ? ` · ${esc(r.fecha)}` : ""}<small>${esc(r.explicacion)}</small></span><span class="sg-auto">INPI</span></li>` : "";
  const boletin = d.expediente?.marca?.boletin;   // «Marca en boletín N° 11156» (30/11/2026)
  const pasos = (t.etapas || s.etapas).map((e, i) => {
    const n = i + 1;
    const cls = n <= t.etapa ? "hecho" : "";
    const auto = (s.auto_desde && n >= s.auto_desde) || (s.auto_etapas || []).includes(n);
    return `<li class="sg-paso ${cls} ${n === t.etapa ? "actual" : ""}" data-etapa="${n}" title="${auto ? `Se marca sola cuando el INPI lo muestra (también se puede marcar a mano)` : `Marcar «${esc(e)}» como etapa actual`}">
      <span class="bola">${n <= t.etapa ? "✓" : ""}</span><span class="nombre">${esc(e)}${/bolet[ií]n/i.test(e) && boletin ? ` N° ${esc(boletin)}` : ""}</span>${auto ? '<span class="sg-auto">INPI</span>' : ""}</li>`
      + (n === Math.max(t.etapa, 1) ? filaEstado : "");
  }).join("");
  const inpi = d.inpi;
  const bloqueInpi = !s.auto_desde ? "" : !inpi || !inpi.actas.length
    ? `<p class="sg-inpi-nota">Desde «${esc(s.etapas[s.auto_desde - 1])}» la etapa avanza sola con lo que el panel lee del INPI. Para eso el trabajo necesita su acta: se busca sola o se carga en Datos.</p>`
    : `<div class="sg-inpi"><div class="sg-inpi-tit">Según el INPI${inpi.actas.length > 1 ? ` · ${inpi.actas.length} actas (cuenta la más atrasada)` : ""}</div>
        <ul>${inpi.actas.map((a) => `<li><span class="acta">Acta ${esc(a.acta)}${a.clase ? ` · cl. ${a.clase}` : ""}</span>
          <span class="est ${a.etapa ? "" : "den"}">${a.pendiente ? "Pendiente de leer en el INPI" : esc(a.nombre)}</span></li>`).join("")}</ul>
        ${inpi.actas.length === 1 ? `<p class="sg-inpi-nota">¿La marca tiene más clases? Las otras actas se suman solas si están en Clientes → Marcas con el mismo nombre.</p>` : ""}</div>`;
  const opServ = d.servicios.map((x) => `<option value="${x.id}" ${x.id === t.servicio ? "selected" : ""}>${esc(x.nombre)}</option>`).join("");
  const enlace = (url, txt) => (url ? `<a class="sg-btn sg-btn-suave sg-btn-mini" href="${esc(url)}" target="_blank" rel="noopener">${txt}</a>` : "");
  f.innerHTML = `
    <div class="sg-f-cab">
      <button class="cerrar" type="button" data-cerrar aria-label="Cerrar">×</button>
      <span class="sg-f-serv">● ${esc(s.nombre)}</span>
      <div class="sg-f-marca"><span class="nombre" data-editar-marca title="Clic para editar el nombre de la marca">${esc(t.marca)}</span><button type="button" class="sg-f-lapiz" data-editar-marca title="Editar el nombre de la marca" aria-label="Editar el nombre de la marca">✎</button></div>
      <div class="sg-f-cliente"><a href="/clientes?cliente=${t.cliente_id}" data-cliente-popup="${t.cliente_id}" title="Ver la ficha del cliente">${esc(t.cliente)}</a>${t.cliente_telefono ? ` · ${esc(t.cliente_telefono)}` : ""}${t.cliente_email ? ` · ${esc(t.cliente_email)}` : ""}</div>
      ${t.nos_oponemos ? `<div class="sg-f-contra">Nos oponemos a <b>${esc(t.contraparte || "la marca nueva")}</b>${t.acta_contraria ? ` · acta ${linkActa(t.acta_contraria)}` : ""} <small>(desde una alerta de vigilancia)</small></div>` : ""}
      ${otrosTrabajos(d)}
      <div class="sg-f-links">
        ${enlace(t.carpeta_drive, "📁 Carpeta Drive")}
        <button type="button" class="sg-btn sg-btn-mini" data-armar-mail title="Armar un mail o WhatsApp con una plantilla y los datos de este trabajo ya completados">✉️ Mail</button>
        ${t.acta_efectiva ? `<button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-actualizar-inpi title="Volver a leer ahora en el INPI el expediente de ${[t.acta_efectiva, ...(t.actas_extra || [])].length > 1 ? "las actas" : "el acta"} de este trabajo (${esc([t.acta_efectiva, ...(t.actas_extra || [])].join(", "))})">↻ Actualizar INPI</button>` : ""}
        <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-copiar="${esc(textoParaCopiar(d))}" data-etiqueta="⧉ Copiar marca" title="Copiar «${esc(textoParaCopiar(d))}» para pegar en un mail">⧉ Copiar marca</button>
        <a class="sg-btn sg-btn-suave sg-btn-mini" href="/mails?tab=clientes" target="_blank" rel="noopener" title="Plantillas para clientes (en Mails)">📋 Plantillas</a>
      </div>
    </div>
    <div class="sg-f-cuerpo">
      ${bloqueCuenta(t, s)}
      <div class="sg-bloque"><h3>Etapas <span class="der">${r ? `Estado: <b class="sg-estado-${esc(r.nivel)}">${r.icono} ${esc(r.titulo)}</b>` : t.proxima_etapa ? `Sigue: <b>${esc(t.proxima_etapa)}</b>` : "✓ Todas completas"}</span></h3>
        <ol class="sg-pasos">${pasos}</ol>${bloqueInpi}</div>
      ${bloqueDecisionInforme(d)}
      ${bloqueOponente(d)}
      ${bloqueFormularios(d)}
      ${bloqueDocumentos(d)}
      ${bloqueInformes(d)}
      ${bloqueExpediente(d)}
      <div class="sg-bloque"><h3>Datos <span class="der sg-guardado" id="guardado">✓ Guardado</span></h3>
        <div class="sg-datos">
          <label>Servicio <select data-campo="servicio">${opServ}</select></label>
          <label>Acta <input type="text" data-campo="acta" title="Varias actas: separalas con coma" value="${esc(t.acta ? [t.acta, ...(t.actas_extra || [])].join(", ") : "")}" placeholder="${t.acta_auto ? esc(t.acta_efectiva) + " (sola)" : "Sin presentar"}" />${(t.actas_extra || []).length ? `<small class="sg-actas-extra">También: ${t.actas_extra.map(linkActa).join(", ")}</small>` : ""}</label>
          <label>Contratación <input type="date" data-campo="contratacion" value="${esc(t.contratacion || "")}" /></label>
          ${s.es_informe_avanzado ? `<label>Vistas <input type="number" min="0" max="50" data-campo="informe_vistas" value="${t.informe_vistas ?? 0}" title="$70.000 cada una" /></label>
            <label>Oposiciones <input type="number" min="0" max="50" data-campo="informe_oposiciones" value="${t.informe_oposiciones ?? 0}" title="$80.000 cada una" />${t.informe_precio_texto ? `<small>Total del informe: ${esc(t.informe_precio_texto)}</small>` : ""}</label>` : ""}
          ${s.permite_sin_cargo ? `<label class="sg-check"><input type="checkbox" data-campo="sin_cargo" ${t.sin_cargo ? "checked" : ""} /> Trámite sin cargo <small>(no se cobró seña)</small></label>` : ""}
          ${s.plazos_vista ? `<label>Plazo de la vista <select data-campo="plazo_vista" title="Vista de fondo: 30 días corridos. Vista formal o de productos/servicios: 10 días hábiles (sin fines de semana ni feriados).">
              <option value="" ${!t.plazo_vista ? "selected" : ""}>Automático${t.plazo_origen === "inpi" ? ` · ${esc(t.plazo_texto)} (lo dice la vista)` : " · 30 días corridos"}</option>
              ${Object.entries(s.plazos_vista).map(([k, v]) => `<option value="${k}" ${t.plazo_vista === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>` : ""}
          ${s.con_vencimiento ? `<label>Notificación <input type="date" data-campo="notificacion" value="${esc(t.notificacion || "")}" /></label>
          <label>Vencimiento <span class="calc">${t.vencimiento ? fecha(t.vencimiento, true) : "—"}</span></label>` : ""}
          ${campoLink("carpeta_drive", "Carpeta de Drive", t.carpeta_drive, "https://drive.google.com/…", "cargada")}
          ${campoLink("comprobante", "Comprobante", t.comprobante, "Link al comprobante de pago", "cargado")}
          <label class="ancho">Notas <textarea data-campo="notas" rows="3">${esc(t.notas || "")}</textarea></label>
        </div></div>
      <div class="sg-pie">
        <button type="button" class="sg-btn sg-btn-suave" data-estado-trabajo="${t.estado === "cerrado" ? "activo" : "cerrado"}">${t.estado === "cerrado" ? "↩ Reabrir trabajo" : "✓ Cerrar trabajo"}</button>
        <button type="button" class="sg-btn sg-btn-peligro" data-borrar-trabajo>🗑 Borrar</button>
      </div>
    </div>`;  etiquetarOposiciones();
}

function pintarCandidatas(r) {
  const cont = $("resultado-acta");
  if (!cont) return;
  const filas = (r.candidatas || []).map((c) => `<li class="sg-cand ${c.segura ? "segura" : ""}">
      <div><b>Acta ${esc(c.acta)}</b> · ${esc(c.denominacion || "")}${c.clase ? ` · clase ${esc(c.clase)}` : ""}${c.fecha ? ` · ${fecha(c.fecha)}` : ""}
        <br><small>${esc(c.titular || "Titular sin dato")}${c.estado ? ` · ${esc(c.estado)}` : ""}${c.motivos && c.motivos.length ? ` · ✓ ${esc(c.motivos.join(", "))}` : ""}</small></div>
      <button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-usar-acta="${esc(c.acta)}">Usar esta</button></li>`).join("");
  cont.innerHTML = `<p class="sg-cand-txt">${esc(r.texto || "")}</p>${filas ? `<ul class="sg-cands">${filas}</ul>` : ""}`;
}

async function guardar(cambios, repintar = true) {
  const id = sg.abierto;
  try {
    await pedir(`/api/trabajos/${id}`, { method: "PUT", body: cambios });
    const g = $("guardado");
    if (g) { g.classList.add("ver"); setTimeout(() => g.classList.remove("ver"), 1500); }
    if (repintar) await abrirFicha(id);
    cargar();
  } catch (e) {
    mostrarAviso(`No se guardó: ${e.message}`, "aviso");
  }
}

// ── Nuevo trabajo ───────────────────────────────────────────────

let clientesSugeridos = [];
async function buscarClientes(q) {
  try {
    const d = await pedir(`/api/clientes?q=${encodeURIComponent(q)}`);
    clientesSugeridos = d.clientes.slice(0, 30);
    $("n-clientes").innerHTML = clientesSugeridos.map((c) => `<option value="${esc(c.nombre)} · #${c.id}"></option>`).join("");
  } catch (_) { /* nada */ }
}

// Buscar leads (de los boletines) por marca o titular para el alta del trabajo (30/11/2026)
let leadsSugeridos = [], timerLeads = null;
async function buscarLeads(q) {
  const caja = $("nc-leads");
  if (!q || q.trim().length < 2) { caja.innerHTML = ""; return; }
  caja.innerHTML = '<small class="sg-ayuda-campo">Buscando…</small>';
  try {
    const d = await pedir(`/api/informes/destinos?q=${encodeURIComponent(q.trim())}`);
    leadsSugeridos = d.leads || [];
    const clis = (d.clientes || []).slice(0, 5);
    caja.innerHTML = (clis.length ? `<small class="sg-ayuda-campo">Ya son clientes:</small>${clis.map((c) => `<button type="button" class="sg-lead" data-elegir-cliente="${c.id}" data-nombre="${esc(c.nombre)}"><b>${esc(c.nombre)}</b>${(c.marcas || []).length ? `<small>${esc(c.marcas.join(" · "))}</small>` : ""}</button>`).join("")}` : "")
      + (leadsSugeridos.length ? `<small class="sg-ayuda-campo">Leads:</small>${leadsSugeridos.map((l, i) => `<button type="button" class="sg-lead" data-elegir-lead="${i}"><b>${esc(l.titular)}</b>${l.cliente ? ' <span class="sg-sin-cargo">ya es cliente</span>' : ""}
          <small>${l.marcas.map((m) => `${esc(m.denominacion)} (cl. ${esc(m.clase ?? "")}, acta ${esc(m.acta)})`).join(" · ")}</small></button>`).join("")}` : "")
      || '<small class="sg-ayuda-campo">No encontré leads ni clientes con eso. Cargalo a mano abajo.</small>';
  } catch (e) { caja.innerHTML = `<small class="sg-ayuda-campo">No se pudo buscar: ${esc(e.message)}</small>`; }
}
document.addEventListener("input", (ev) => {
  if (ev.target.id !== "nc-lead-q") return;
  clearTimeout(timerLeads);
  timerLeads = setTimeout(() => buscarLeads(ev.target.value), 300);
});
document.addEventListener("click", (ev) => {
  const c = ev.target.closest("[data-elegir-cliente]");
  if (!c) return;
  $("n-cliente").value = `${c.dataset.nombre} · #${c.dataset.elegirCliente}`;
  $("n-cliente-ayuda").textContent = "✓ Cliente elegido.";
  $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
  $("n-crear-cliente").hidden = true;
  $("n-marca").focus();
});

// Cliente nuevo desde el alta del trabajo (27/11/2026): se crea en Clientes con lo básico y queda elegido.
// Los demás datos (DNI, domicilio…) se completan después en su ficha o con el formulario.
document.addEventListener("click", async (ev) => {
  if (ev.target.closest("[data-crear-cliente]")) {
    const caja = $("n-crear-cliente");
    caja.hidden = !caja.hidden;
    if (!caja.hidden) {
      const escrito = $("n-cliente").value.trim();
      if (escrito && !clienteElegido()) { $("nc-nombre").value = escrito; $("nc-lead-q").value = escrito; buscarLeads(escrito); }
      else { $("nc-leads").innerHTML = ""; }
      $("nc-estado").textContent = ""; $("nc-lead-q").focus();
    }
    return;
  }
  // Elegir un lead (30/11/2026): si ya es cliente se elige ese; si no, queda como lead y se pasa a cliente al
  // guardar el trabajo (con sus marcas a la cartera). La marca y el acta se completan si estaban vacías.
  const ld = ev.target.closest("[data-elegir-lead]");
  if (ld) {
    const l = leadsSugeridos[Number(ld.dataset.elegirLead)], m = l.marcas[Number(ld.dataset.marca || 0)] || l.marcas[0];
    if (l.cliente) {
      $("n-cliente").value = `${l.cliente.nombre} · #${l.cliente.id}`;
      $("n-cliente-ayuda").textContent = "✓ Ya era cliente: quedó elegido.";
    } else {
      const texto = `${l.titular} (lead)`;
      $("n-cliente").value = texto;
      sg.fuPendiente = { id: sg.fuPendiente?.id || null, clave: l.clave, texto };
      $("n-cliente-ayuda").textContent = "Es un lead: al guardar se pasa a cliente (con sus marcas a la cartera).";
    }
    $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
    if (m && !$("n-marca").value.trim()) $("n-marca").value = m.denominacion || "";
    if (m && !$("n-acta").value.trim()) $("n-acta").value = m.acta || "";
    $("n-crear-cliente").hidden = true;
    $("n-marca").focus();
    return;
  }
  if (!ev.target.closest("#nc-crear")) return;
  const nombre = $("nc-nombre").value.trim(), est = $("nc-estado");
  if (!nombre) { est.textContent = "Falta el nombre."; $("nc-nombre").focus(); return; }
  est.textContent = "Creando…";
  try {
    const r = await pedir("/api/clientes", { method: "POST", body: { nombre, cuit: $("nc-cuit").value.trim() || null,
      email: $("nc-email").value.trim() || null, telefono: $("nc-telefono").value.trim() || null } });
    $("n-cliente").value = `${r.cliente.nombre} · #${r.cliente.id}`;
    $("n-crear-cliente").hidden = true;
    $("n-cliente-ayuda").textContent = "✓ Cliente creado en Clientes. Completá el resto de sus datos en su ficha cuando puedas.";
    $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
    ["nc-nombre", "nc-cuit", "nc-email", "nc-telefono"].forEach((id) => { $(id).value = ""; });
    $("n-marca").focus();
  } catch (e) { est.textContent = e.message; }
});

// Informe avanzado: total según cuántas vistas y oposiciones abarca ($70.000 / $80.000 cada una). 30/11/2026.
function precioInforme() {
  const v = Number($("n-vistas")?.value || 0), o = Number($("n-oposiciones")?.value || 0);
  const total = v * 70000 + o * 80000;
  if ($("n-precio-inf")) $("n-precio-inf").textContent = total
    ? `Total: $${total.toLocaleString("es-AR")} ($70.000 por cada vista y $80.000 por cada oposición).`
    : "Poné cuántas vistas y oposiciones abarca: $70.000 por cada vista y $80.000 por cada oposición.";
}
document.addEventListener("input", (ev) => { if (ev.target.id === "n-vistas" || ev.target.id === "n-oposiciones") precioInforme(); });

function nuevoConCliente(id, nombre) {
  abrirNuevo();
  if (!id) return;
  $("n-cliente").value = `${nombre || "Cliente"} · #${id}`;
  $("n-cliente-ayuda").textContent = "✓ Cliente elegido desde su ficha.";
  $("n-cliente-ayuda").classList.add("ok"); mostrarMarcasCliente();
  $("n-marca").focus();
}

// Marcas del cliente elegido (03/12/2026): al elegir el cliente aparecen sus marcas para tocar una (completa la
// marca y sus actas) o «＋ Marca nueva», que deja la marca en blanco y elige Registro de marca.
const marcasCli = { id: null, grupos: [] };
async function mostrarMarcasCliente() {
  const caja = $("n-marcas-cli");
  if (!caja) return;
  const id = clienteElegido();
  if (!id) { marcasCli.id = null; caja.hidden = true; caja.innerHTML = ""; return; }
  if (marcasCli.id === id && caja.innerHTML) { caja.hidden = false; return; }
  marcasCli.id = id;
  caja.hidden = false;
  caja.innerHTML = '<small class="sg-ayuda-campo">Buscando sus marcas…</small>';
  try {
    let d = await pedir(`/api/clientes/${id}`);
    if (marcasCli.id !== id) return;
    if (!(d.marcas || []).length) {   // 11/12/2026: sin marcas → se buscan en INPI con su CUIT y se suman a la ficha
      caja.innerHTML = '<small class="sg-ayuda-campo">No tiene marcas en la cartera: buscándolas en INPI con su CUIT…</small>';
      try {
        const r = await pedir(`/api/clientes/${id}/sumar-por-cuit`, { method: "POST" });
        if (r.sumadas?.length) d = await pedir(`/api/clientes/${id}`);
        marcasCli.enOtro = r.en_otro_cliente || [];
        marcasCli.sinCuit = !r.cuit;
      } catch (_) { /* sigue sin marcas */ }
      if (marcasCli.id !== id) return;
    } else { marcasCli.enOtro = []; marcasCli.sinCuit = false; }
    const grupos = new Map();
    for (const m of d.marcas || []) {
      const k = String(m.denominacion || m.acta).trim().toUpperCase();
      if (!grupos.has(k)) grupos.set(k, { nombre: m.denominacion || m.acta, actas: [], clases: [] });
      const g = grupos.get(k);
      g.actas.push(m.acta);
      if (m.clase != null && !g.clases.includes(m.clase)) g.clases.push(m.clase);
    }
    marcasCli.grupos = [...grupos.values()];
    caja.innerHTML = `<small class="sg-ayuda-campo">${marcasCli.grupos.length ? "Sus marcas: tocá una para completar la marca y el acta" : (marcasCli.sinCuit ? "Este cliente no tiene marcas en la cartera ni CUIT para buscarlas en INPI." : marcasCli.enOtro?.length ? `Sus marcas de INPI ya están en otro cliente (${esc(marcasCli.enOtro.map((x) => x.cliente).filter((v, i, a) => a.indexOf(v) === i).join(", "))}): puede ser un duplicado.` : "No encontramos marcas en INPI con su CUIT.")}</small>
      <div class="sg-marcas-chips">${marcasCli.grupos.map((g, i) => `<button type="button" class="sg-marca-chip" data-marca-cli="${i}" title="Acta${g.actas.length > 1 ? "s" : ""} ${esc(g.actas.join(", "))}"><b>${esc(g.nombre)}</b> <small>${g.clases.length ? `cl. ${esc(g.clases.join(", "))} · ` : ""}${g.actas.length > 1 ? `${g.actas.length} actas` : `acta ${esc(g.actas[0])}`}</small></button>`).join("")}
        <button type="button" class="sg-marca-chip nueva" data-marca-nueva title="Una marca que todavía no se presentó: queda en blanco para escribirla y se elige Registro de marca">＋ Marca nueva (a registrar)</button></div>`;
  } catch (e) { caja.innerHTML = `<small class="sg-ayuda-campo">No se pudieron traer sus marcas: ${esc(e.message)}</small>`; }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-marca-cli], [data-marca-nueva]");
  if (!b || !b.closest("#n-marcas-cli")) return;
  document.querySelectorAll("#n-marcas-cli .sg-marca-chip").forEach((x) => x.classList.toggle("activo", x === b));
  if (b.dataset.marcaNueva !== undefined) {
    $("n-marca").value = ""; $("n-acta").value = "";
    if ([...$("n-servicio").options].some((o) => o.value === "registro")) { $("n-servicio").value = "registro"; actualizarNotif(); }
    $("n-marca").placeholder = "Nombre de la marca nueva";
    $("n-marca").focus();
    return;
  }
  const g = marcasCli.grupos[Number(b.dataset.marcaCli)];
  if (!g) return;
  $("n-marca").value = g.nombre;
  $("n-acta").value = g.actas.join(", ");
  $("n-servicio").focus();
});

function clienteElegido() {
  const m = $("n-cliente").value.match(/#(\d+)\s*$/);
  return m ? Number(m[1]) : null;
}

function abrirNuevo() {
  const f = $("form-nuevo");
  f.reset();
  sg.fuPendiente = null;
  $("n-error").hidden = true;
  $("n-servicio").innerHTML = sg.datos.servicios.filter((s) => !s.virtual).map((s) => `<option value="${s.id}">${esc(s.nombre)}</option>`).join("");
  $("n-contratacion").value = sg.datos.hoy;
  actualizarNotif();
  $("n-cliente-ayuda").innerHTML = 'Elegilo de la lista. Si es nuevo, <button type="button" class="sg-link-btn" data-crear-cliente>＋ crealo acá</button>.';
  $("n-cliente-ayuda").classList.remove("ok");
  $("n-crear-cliente").hidden = true;
  $("n-marcas-cli").hidden = true; $("n-marcas-cli").innerHTML = "";
  buscarClientes("");
  $("modal-nuevo").showModal();
  $("n-cliente").focus();
}

function actualizarNotif() {
  const s = servicioDe($("n-servicio").value);
  $("n-notif-label").hidden = !s.con_vencimiento;
  $("n-sin-cargo-label").hidden = !s.permite_sin_cargo;
  $("n-sobre-label").hidden = !s.es_informe_avanzado;
  precioInforme();
}

async function crearTrabajo(ev) {
  ev.preventDefault();
  let cliente_id = clienteElegido();
  const err = $("n-error");
  // Desde una tarjeta de Follow ups de un lead: se pasa a cliente recién al guardar (30/11/2026).
  if (!cliente_id && sg.fuPendiente && sg.fuPendiente.clave && $("n-cliente").value === sg.fuPendiente.texto) {
    try {
      const r = await pedir(`/api/clientes/desde-lead?clave=${encodeURIComponent(sg.fuPendiente.clave)}`, { method: "POST" });
      cliente_id = r.cliente.id;
      $("n-cliente").value = `${r.cliente.nombre} · #${r.cliente.id}`;
    } catch (e) { err.textContent = `No se pudo pasar el lead a cliente: ${e.message}`; err.hidden = false; return; }
  }
  if (!cliente_id) { err.textContent = "Elegí el cliente de la lista (tiene que aparecer con su #número)."; err.hidden = false; return; }
  const body = {
    cliente_id, marca: $("n-marca").value, servicio: $("n-servicio").value,
    contratacion: $("n-contratacion").value || null,
    notificacion: servicioDe($("n-servicio").value).con_vencimiento ? ($("n-notificacion").value || null) : null,
    sin_cargo: servicioDe($("n-servicio").value).permite_sin_cargo ? $("n-sin-cargo").checked : false,
    _fu: sg.fuPendiente ? sg.fuPendiente.id : null,
    ...(servicioDe($("n-servicio").value).es_informe_avanzado
      ? { informe_vistas: Number($("n-vistas").value || 0), informe_oposiciones: Number($("n-oposiciones").value || 0) } : {}),
    acta: $("n-acta").value || null, carpeta_drive: $("n-drive").value || null, notas: $("n-notas").value || null,
  };
  try {
    $("n-guardar").disabled = true;
    const fu = body._fu; delete body._fu;
    const r = await pedir("/api/trabajos", { method: "POST", body });
    if (fu) { try { await pedir(urlFollowupHecho(fu), { method: "POST" }); } catch (_) {} }
    sg.fuPendiente = null;
    $("modal-nuevo").close();
    await cargar();
    abrirFicha(r.trabajo.id);
  } catch (e) {
    err.textContent = e.message; err.hidden = false;
  } finally {
    $("n-guardar").disabled = false;
  }
}

// ── Eventos ─────────────────────────────────────────────────────

document.addEventListener("click", async (ev) => {
  const el = ev.target.closest("[data-id], [data-filtro], [data-estado], [data-cerrar], [data-etapa], [data-estado-trabajo], [data-borrar-trabajo], [data-borrar-nota], [data-buscar-acta], [data-usar-acta]");
  if (!el) return;
  if (el.matches(".sg-card[data-id]")) return abrirFicha(Number(el.dataset.id));
  if (el.matches("[data-filtro]")) { sg.filtro = sg.filtro === el.dataset.filtro ? "" : el.dataset.filtro; return pintar(); }
  if (el.matches(".sg-estado [data-estado]")) {
    sg.estado = el.dataset.estado; sg.filtro = "";
    document.querySelectorAll(".sg-estado button").forEach((b) => b.classList.toggle("activa", b === el));
    return cargar();
  }
  if (el.matches("[data-cerrar]")) return cerrarFicha();
  if (el.matches("[data-etapa]")) {
    const n = Number(el.dataset.etapa);
    const actual = Number($("ficha").querySelector(".sg-paso.actual")?.dataset.etapa || 0);
    const nueva = n === actual ? n - 1 : n;
    // Oposición (18/12/2026): al marcar «Contacto con el oponente» se pide la fecha del primer mail al oponente
    const tf = sg.ficha?.trabajo;
    if (tf && tf.servicio === "oposicion" && nueva === ETAPA_OPO_CONTACTO && !tf.oponente_contacto) {
      const f = pedirFecha("¿Qué día le escribieron al oponente por primera vez? (dd/mm/aaaa)");
      if (f === null) return;
      return accionOponente("contacto", f);
    }
    // Se marca al instante; el guardado y el refresco van por detrás.
    $("ficha").querySelectorAll(".sg-paso").forEach((li) => {
      const k = Number(li.dataset.etapa);
      li.classList.toggle("hecho", k <= nueva);
      li.classList.toggle("actual", k === nueva);
      li.querySelector(".bola").textContent = k <= nueva ? "✓" : "";
    });
    return guardar({ etapa: nueva });   // tocar la etapa actual la desmarca
  }
  if (el.matches("[data-estado-trabajo]")) return guardar({ estado: el.dataset.estadoTrabajo });
  if (el.matches("[data-usar-acta]")) {
    await guardar({ acta: el.dataset.usarActa });
    return mostrarAviso(`Acta ${el.dataset.usarActa} cargada`);
  }
  if (el.matches("[data-buscar-acta]")) {
    const id = sg.abierto;
    el.disabled = true; el.textContent = "Buscando en el INPI…";
    try {
      const r = await pedir(`/api/trabajos/${id}/buscar-acta`, { method: "POST" });
      if (r.asignada) {
        mostrarAviso(`Acta ${r.asignada} encontrada y cargada`);
        await abrirFicha(id); cargar();
      } else {
        pintarCandidatas(r);
        el.disabled = false; el.textContent = "🔎 Buscar de nuevo";
      }
    } catch (e) {
      el.disabled = false; el.textContent = "🔎 Buscar el acta en el INPI";
      mostrarAviso(`No se pudo buscar: ${e.message}`, "aviso");
    }
    return;
  }
  if (el.matches("[data-borrar-trabajo]")) {
    if (!confirm("¿Borrar este trabajo y su bitácora? No se puede deshacer. (Si terminó, mejor «Cerrar trabajo»)")) return;
    try {
      await pedir(`/api/trabajos/${sg.abierto}`, { method: "DELETE" });
      cerrarFicha(); cargar(); mostrarAviso("Trabajo borrado");
    } catch (e) { mostrarAviso(`No se pudo borrar: ${e.message}`, "aviso"); }
    return;
  }
  if (el.matches("[data-borrar-nota]")) {
    if (!confirm("¿Borrar esta nota?")) return;
    try {
      await pedir(`/api/trabajos/${sg.abierto}/bitacora/${el.dataset.borrarNota}`, { method: "DELETE" });
      abrirFicha(sg.abierto);
    } catch (e) { mostrarAviso(`No se pudo borrar: ${e.message}`, "aviso"); }
  }
});

// Datos de la ficha: se guardan solos al salir del campo (o al elegir en un select / fecha).
document.addEventListener("change", (ev) => {
  const c = ev.target.closest("#ficha [data-campo]");
  if (!c) return;
  const campo = c.dataset.campo;
  const valor = c.type === "checkbox" ? c.checked : (c.value.trim() || null);
  // Los campos que cambian cálculos o el diseño de la ficha la redibujan; el resto no (así no se pierde el foco).
  guardar({ [campo]: valor }, ["servicio", "notificacion", "acta", "contratacion", "carpeta_drive", "comprobante", "sin_cargo", "informe_sobre", "informe_vistas", "informe_oposiciones", "plazo_vista"].includes(campo));
});

// ── ↻ Actualizar INPI desde la ficha del trabajo (27/11/2026): lo mismo que el botón de la ficha de la marca en
// Clientes, para todas las actas del trabajo, sin salir de Seguimientos. ──────────────────────────────────
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-actualizar-inpi]");
  if (!b || b.disabled) return;
  const t = sg.ficha?.trabajo;
  const actas = t ? [t.acta_efectiva, ...(t.actas_extra || [])].filter(Boolean) : [];
  if (!actas.length) return;
  b.disabled = true;
  const txt = b.textContent;
  let ok = 0, nuevas = 0, fuera = 0, fallas = 0;
  for (const [i, acta] of actas.entries()) {
    b.textContent = `↻ Leyendo ${actas.length > 1 ? `${i + 1}/${actas.length}` : "el INPI"}…`;
    try {
      const r = await pedir(`/api/cartera/marcas/${encodeURIComponent(acta)}/actualizar`, { method: "POST" });
      if (r.ok) { ok++; nuevas += (r.novedades || []).length; } else fallas++;
    } catch (e) {
      if (/no está en la cartera/i.test(e.message)) fuera++; else fallas++;
    }
  }
  b.disabled = false;
  b.textContent = txt;
  const partes = [];
  if (ok) partes.push(`${ok === actas.length ? (actas.length > 1 ? "Actas actualizadas" : "Acta actualizada") : `${ok} de ${actas.length} actas actualizadas`}: ${nuevas ? `${nuevas} novedad${nuevas > 1 ? "es" : ""}` : "sin novedades"}`);
  if (fuera) partes.push(`${fuera} no ${fuera > 1 ? "están" : "está"} en Clientes → Marcas (agregala ahí para leerla)`);
  if (fallas) partes.push(`el INPI no respondió en ${fallas}: probá de nuevo en unos minutos`);
  mostrarAviso(partes.join(" · ") || "Sin cambios", fallas && !ok ? "error" : "ok");
  if (ok) {
    if (typeof cargar === "function") cargar();
    if (sg.abierto) abrirFicha(sg.abierto);
  }
});

// ── Menciones en las notas (26/11/2026): «@» + usuario le avisa en su campanita 🔔 ──────────────
const menciones = { usuarios: [], yo: null, lista: [], sel: 0, cargado: false, pidiendo: null };
function cargarUsuariosMencion() {
  if (!menciones.pidiendo) {
    menciones.pidiendo = fetch("/api/trabajos-usuarios", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d) { menciones.usuarios = d.usuarios || []; menciones.yo = d.yo; menciones.cargado = true; } })
      .catch(() => {})
      .finally(() => { menciones.pidiendo = null; });
  }
  return menciones.pidiendo;
}
cargarUsuariosMencion();

function cajaMenciones() {
  const form = $("form-nota");
  if (!form) return null;
  let c = form.querySelector(".sg-menciones");
  if (!c) {
    c = document.createElement("ul");
    c.className = "sg-menciones";
    c.setAttribute("role", "listbox");
    form.appendChild(c);
  }
  return c;
}
function cerrarMenciones() { const c = $("form-nota")?.querySelector(".sg-menciones"); if (c) c.hidden = true; menciones.lista = []; }
function abiertoMenciones() { return menciones.lista.length > 0; }
function visibleMenciones() { const c = $("form-nota")?.querySelector(".sg-menciones"); return !!(c && !c.hidden); }
function buscarMencion(caja) {
  const antes = caja.value.slice(0, caja.selectionStart);
  const m = antes.match(/(^|[\s(¿¡,;:])@([\w.\-]*)$/);
  if (!m) return cerrarMenciones();
  const q = m[2].toLowerCase();
  // Si la lista de usuarios todavía no llegó (o falló), se pide de nuevo y se vuelve a buscar.
  if (!menciones.cargado) { cargarUsuariosMencion().then(() => { if (menciones.cargado && document.activeElement === caja) buscarMencion(caja); }); }
  // Primero los que empiezan con lo escrito («@pa» → pame), después los que lo contienen.
  const empiezan = menciones.usuarios.filter((u) => u.toLowerCase().startsWith(q));
  const contienen = menciones.usuarios.filter((u) => !u.toLowerCase().startsWith(q) && u.toLowerCase().includes(q));
  menciones.lista = [...empiezan, ...contienen];
  const c = cajaMenciones();
  if (!menciones.lista.length) {
    c.innerHTML = `<li class="ayuda">${menciones.cargado ? (q ? `Ningún usuario coincide con «${esc(q)}»` : "No hay otros usuarios en el panel") : "Buscando usuarios…"}</li>`;
    c.hidden = false;
    return;
  }
  menciones.sel = Math.min(menciones.sel, menciones.lista.length - 1);
  c.innerHTML = menciones.lista.map((u, i) => `<li role="option" data-mencion="${esc(u)}" class="${i === menciones.sel ? "sel" : ""}"><span class="ini">${esc(u[0].toUpperCase())}</span>@${esc(u)}</li>`).join("")
    + '<li class="ayuda">Le llega en su campanita 🔔</li>';
  c.hidden = false;
}
function elegirMencion(u) {
  const caja = $("nota-texto");
  const pos = caja.selectionStart;
  const antes = caja.value.slice(0, pos).replace(/@([\w.\-]*)$/, `@${u} `);
  caja.value = antes + caja.value.slice(pos);
  caja.focus();
  caja.setSelectionRange(antes.length, antes.length);
  cerrarMenciones();
}
document.addEventListener("input", (ev) => { if (ev.target.id === "nota-texto") buscarMencion(ev.target); });
document.addEventListener("keydown", (ev) => {
  if (ev.target.id !== "nota-texto" || !visibleMenciones()) return;
  if (!abiertoMenciones()) {   // solo el cartel de ayuda: Escape lo cierra, lo demás sigue normal
    if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); cerrarMenciones(); }
    return;
  }
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    const n = menciones.lista.length;
    menciones.sel = (menciones.sel + (ev.key === "ArrowDown" ? 1 : n - 1)) % n;
    buscarMencion(ev.target);
  } else if ((ev.key === "Enter" && !ev.metaKey && !ev.ctrlKey) || ev.key === "Tab") {
    ev.preventDefault();
    ev.stopImmediatePropagation();
    elegirMencion(menciones.lista[menciones.sel]);
  } else if (ev.key === "Escape") {
    ev.preventDefault();
    ev.stopPropagation();
    cerrarMenciones();
  }
}, true);
document.addEventListener("mousedown", (ev) => {
  const li = ev.target.closest("[data-mencion]");
  if (li) { ev.preventDefault(); elegirMencion(li.dataset.mencion); }
  else if (!ev.target.closest(".sg-menciones") && ev.target.id !== "nota-texto") cerrarMenciones();
});

document.addEventListener("submit", async (ev) => {
  if (ev.target.id === "form-nota") {
    ev.preventDefault();
    const caja = $("nota-texto");
    const texto = caja.value.trim();
    if (!texto) return;
    const boton = ev.target.querySelector("button[type=submit]");
    boton.disabled = true;
    try {
      const r = await pedir(`/api/trabajos/${sg.abierto}/bitacora`, { method: "POST", body: { texto } });
      caja.value = "";
      cerrarMenciones();
      if (r && (r.mencionados || []).length) mostrarAviso(`Le avisamos en la campanita a ${r.mencionados.map((u) => "@" + u).join(", ")}.`, "ok");
      abrirFicha(sg.abierto);
    } catch (e) {
      boton.disabled = false;   // el texto queda en la caja para reintentar
      mostrarAviso(`No se guardó la nota: ${e.message}`, "aviso");
    }
  }
});

// Caja de la nota: crece al escribir (hasta un tope, después scrollea). Enter hace salto de línea;
// Cmd/Ctrl + Enter la agrega.
document.addEventListener("input", (ev) => {
  if (ev.target.id !== "nota-texto") return;
  const c = ev.target;
  c.style.height = "auto";
  c.style.height = Math.min(c.scrollHeight + 2, 320) + "px";
});
document.addEventListener("keydown", (ev) => {
  if (ev.target.id === "nota-texto" && ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) {
    ev.preventDefault();
    ev.target.form.requestSubmit();
  }
});
// Actas: abren el expediente o la Grilla Digital en el portal del INPI (pestaña nueva)
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("[data-acta-inpi], [data-grilla-inpi]");
  if (!a) return;
  ev.preventDefault();
  if (a.dataset.actaInpi) abrirActa(a.dataset.actaInpi);
  else abrirGrilla(a.dataset.grillaInpi);
});

// Solicitudes de la marca: se abren con el «+» (y quedan abiertas mientras se mira ese trabajo)
document.addEventListener("click", async (ev) => {
  const cp = ev.target.closest("[data-copiar]");
  if (cp) {
    ev.preventDefault();
    try {
      await navigator.clipboard.writeText(cp.dataset.copiar);
      const etiqueta = cp.dataset.etiqueta || "⧉";
      cp.textContent = cp.dataset.etiqueta ? "✓ Copiado" : "✓"; cp.classList.add("ok");
      mostrarAviso(`Copiado: ${cp.dataset.copiar}`, "ok");
      setTimeout(() => { cp.textContent = etiqueta; cp.classList.remove("ok"); }, 1500);
    } catch { mostrarAviso("No se pudo copiar (el navegador no dio permiso).", "aviso"); }
    return;
  }
  const tg = ev.target.closest("[data-sols-toggle]");
  if (!tg) return;
  const caja = tg.closest(".sg-sols");
  const abierta = caja.classList.toggle("abierta");
  tg.setAttribute("aria-expanded", abierta);
  tg.querySelector(".mas").textContent = abierta ? "−" : "+";
  sg.solsAbiertas = abierta ? sg.abierto : null;
});

// ✉️ Mail: arma el mail con una plantilla (plantillas.js) y los datos del trabajo o del cliente ya completados
function contextoMail() {
  const d = sg.ficha || {};
  if (d.vigilancia) {
    const c = d.vigilancia.cliente;
    const marcas = (d.vigilancia.marcas || []).filter((m) => m.vigilar !== false);
    const nombres = [...new Set(marcas.map((m) => m.denominacion).filter(Boolean))];
    return { titulo: `Vigilancia · ${c.nombre}`, servicio: "vigilancia", nombre: c.contacto || c.nombre, email: c.email, telefono: c.telefono,
      marca: nombres.length === 1 ? nombres[0] : "", clases: [...new Set(marcas.map((m) => m.clase).filter((x) => x != null))].join(", ") };
  }
  const t = d.trabajo;
  const sols = d.solicitudes || [];
  const ppal = sols.find((m) => m.acta === t.acta_efectiva) || sols[0] || {};
  const ex = d.expediente?.marca || {};
  return {
    titulo: `${t.marca} · ${t.cliente}`, servicio: t.servicio, etapa: t.etapa,
    nombre: t.cliente_contacto || t.cliente, email: t.cliente_email, telefono: t.cliente_telefono,
    marca: t.marca, acta: t.acta_efectiva, clase: ppal.clase ?? ex.clase, tipo: ppal.tipo_texto || ex.tipo,
    clases: [...new Set(sols.map((m) => m.clase).filter((x) => x != null))].join(", ") || (ppal.clase ?? ex.clase),
    fecha_publicacion: ex.fecha_publicacion, fecha_concesion: ex.fecha_concesion, fecha_vencimiento: ex.fecha_vencimiento_marca,
    // cuántas oposiciones / vistas (para elegir singular o plural en las plantillas); hoy solo lo sabe el informe avanzado
    oposiciones: t.informe_oposiciones || null, vistas: t.informe_vistas || null,
    fecha_contacto_oponente: t.oponente_contacto || null,
  };
}
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("[data-armar-mail]")) return;
  if (window.Plantillas) Plantillas.abrir(contextoMail());
});

// «Ver más / Ver menos» de las notas largas
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-ver-mas]");
  if (!b) return;
  const txt = b.previousElementSibling;
  const abierta = txt.classList.toggle("plegada") === false;
  b.textContent = abierta ? "Ver menos" : "Ver más";
});

$("velo").addEventListener("click", cerrarFicha);
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && sg.abierto && !popupClienteAbierto()) cerrarFicha(); });

// ── Nombre de la marca editable ─────────────────────────────────
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("#ficha [data-editar-marca]")) return;
  const caja = $("ficha").querySelector(".sg-f-marca");
  if (!caja || caja.querySelector("input")) return;
  const actual = caja.querySelector(".nombre").textContent;
  caja.innerHTML = `<input type="text" class="sg-f-marca-input" maxlength="200" value="${esc(actual)}" aria-label="Nombre de la marca" />`;
  const inp = caja.querySelector("input");
  inp.focus(); inp.select();
  let listo = false;
  const terminar = (guardarlo) => {
    if (listo) return; listo = true;
    const nuevo = inp.value.trim();
    if (guardarlo && nuevo && nuevo.toUpperCase() !== actual.toUpperCase()) return guardar({ marca: nuevo });
    abrirFicha(sg.abierto);   // sin cambios: vuelve a mostrar el nombre
  };
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); terminar(true); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); terminar(false); }
  });
  inp.addEventListener("blur", () => terminar(true));
});

// ── Ficha del cliente en un popup (la misma de Clientes, embebida) ─
function popupClienteAbierto() { const c = $("popcli"); return !!(c && !c.hidden); }
function abrirClientePopup(id, ctab) {
  let c = $("popcli");
  if (!c) {
    c = document.createElement("div");
    c.id = "popcli"; c.className = "sg-popcli";
    c.innerHTML = '<p class="sg-popcli-carga">Cargando la ficha del cliente…</p><iframe title="Ficha del cliente"></iframe>';
    document.body.appendChild(c);
  }
  const fr = c.querySelector("iframe");
  c.classList.remove("listo");
  fr.onload = () => { if (fr.src !== "about:blank") c.classList.add("listo"); };
  fr.src = `/clientes?cliente=${id}&embebido=1${ctab ? `&ctab=${ctab}` : ""}`;
  c.hidden = false;
}
function cerrarClientePopup() {
  const c = $("popcli");
  if (!c || c.hidden) return;
  c.hidden = true;
  c.querySelector("iframe").src = "about:blank";
  if (sg.abierto) abrirFicha(sg.abierto);   // por si se cambió el teléfono, el mail o un informe
  cargar();
}
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("[data-cliente-popup]");
  if (!a || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button !== 0) return;   // con Cmd/Ctrl se sigue abriendo en otra pestaña
  ev.preventDefault();
  abrirClientePopup(a.dataset.clientePopup, a.dataset.ctab);
});
window.addEventListener("message", (ev) => {
  if (ev.origin !== location.origin || !ev.data) return;
  if (ev.data.tipo === "panel-cerrar-cliente") cerrarClientePopup();
  // Desde la ficha del cliente abierta acá (27/11/2026): abrir uno de sus trabajos o el alta de uno nuevo
  if (ev.data.tipo === "panel-abrir-trabajo" && ev.data.id) { sg.abierto = Number(ev.data.id); cerrarClientePopup(); }
  if (ev.data.tipo === "panel-followup") { cargar(); return; }   // follow-up creado desde la ficha del cliente (panel lateral)
  if (ev.data.tipo === "panel-nuevo-trabajo") { cerrarClientePopup(); nuevoConCliente(ev.data.cliente_id, ev.data.nombre); }
});
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && popupClienteAbierto()) cerrarClientePopup(); });

let timerBuscar = null;
$("buscar").addEventListener("input", (ev) => {
  clearTimeout(timerBuscar);
  timerBuscar = setTimeout(() => { sg.q = ev.target.value.trim(); cargar(); }, 250);
});

$("btn-nuevo").addEventListener("click", abrirNuevo);
$("n-cancelar").addEventListener("click", () => $("modal-nuevo").close());
$("n-servicio").addEventListener("change", actualizarNotif);
$("form-nuevo").addEventListener("submit", crearTrabajo);
let timerClientes = null;
$("n-cliente").addEventListener("input", (ev) => {
  const id = clienteElegido();
  const ayuda = $("n-cliente-ayuda");
  if (id) { ayuda.textContent = "✓ Cliente elegido"; ayuda.classList.add("ok"); mostrarMarcasCliente(); return; }
  ayuda.classList.remove("ok");
  mostrarMarcasCliente();
  ayuda.innerHTML = 'Elegilo de la lista. Si es nuevo, <button type="button" class="sg-link-btn" data-crear-cliente>＋ crealo acá</button>.';
  clearTimeout(timerClientes);
  timerClientes = setTimeout(() => buscarClientes(ev.target.value), 250);
});

document.addEventListener("click", (ev) => {
  const b = ev.target.closest("#ficha [data-cambiar-link]");
  if (!b) return;
  const caja = b.closest(".sg-link");
  caja.classList.remove("plegado");
  const inp = caja.querySelector("input");
  inp.focus(); inp.select();
  inp.addEventListener("blur", () => { if (!inp.value.trim() && inp.defaultValue === "") caja.classList.add("plegado"); }, { once: true });
});

(async function iniciar() {
  await cargar();
  const p = new URLSearchParams(location.search);
  const id = Number(p.get("trabajo"));
  if (id) abrirFicha(id);
  else if (Number(p.get("vigilancia"))) abrirVigilancia(Number(p.get("vigilancia")));
  else if (p.get("nuevo")) {
    // Desde la ficha del cliente (Clientes → Trabajos → «＋ Nuevo trabajo»): el alta ya con el cliente elegido.
    nuevoConCliente(Number(p.get("cliente")), p.get("cliente_nombre"));
    history.replaceState(null, "", "/seguimientos");
  }
})();

// Resumen de actas del expediente: el clic baja hasta la ficha de esa acta (18/12/2026)
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("[data-ir-acta]");
  if (!a) return;
  ev.preventDefault();
  document.getElementById(`acta-${a.dataset.irActa}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
});

// ── Oposición: contacto con el oponente (18/12/2026) ─────────────────────────────────────────────────────────
// Se carga la fecha del primer mail al oponente; cada tanto el panel pregunta si respondió (cada 10 días desde el
// último mail; con menos de un mes de plazo, cada 5; con menos de 10 días, cada 2, y uno último 3 días antes del
// fin de los 3 meses). Si no respondió, se le manda un follow-up al primer mail y se anota; si respondió, pasa a
// «Negociando» y se terminan los recordatorios.
const ETAPA_OPO_CONTACTO = 5;
function hoyISO() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
function pedirFecha(pregunta) {
  const h = hoyISO();
  const r = prompt(pregunta, `${h.slice(8, 10)}/${h.slice(5, 7)}/${h.slice(0, 4)}`);
  if (r === null) return null;
  const m = String(r).trim().match(/^(\d{1,2})[\/\-.](\d{1,2})[\/\-.](\d{2,4})$/);
  if (!m) { mostrarAviso("Fecha inválida: usá dd/mm/aaaa.", "aviso"); return null; }
  const a = m[3].length === 2 ? `20${m[3]}` : m[3];
  return `${a}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
}
async function accionOponente(accion, fechaISO) {
  try {
    await pedir(`/api/trabajos/${sg.abierto}/oponente`, { method: "POST", body: { accion, fecha: fechaISO || undefined } });
    await abrirFicha(sg.abierto);
    cargar();
  } catch (e) { mostrarAviso(`No se guardó: ${e.message}`, "aviso"); }
}
function chipOponente(t) {
  const r = t.recordatorio_oponente;
  if (!r || t.estado === "cerrado") return "";
  return r.debido
    ? `<div class="sg-resultado ambar" title="Primer contacto: ${fecha(r.contacto)}${r.followups.length ? ` · ${r.followups.length} follow-up${r.followups.length > 1 ? "s" : ""}` : ""}">📨 ¿Respondió el oponente? · ${r.dias_desde_ultimo} días sin respuesta</div>`
    : `<div class="sg-oponente-prox" title="Primer contacto: ${fecha(r.contacto)}">📨 Sin respuesta del oponente · consultar el ${fecha(r.proxima)}</div>`;
}
function bloqueOponente(d) {
  const t = d.trabajo;
  if (t.servicio !== "oposicion" || (!t.oponente_contacto && (t.etapa || 0) < ETAPA_OPO_CONTACTO)) return "";
  const r = t.recordatorio_oponente;
  const fus = (t.oponente_followups || []).map((f) => String(f).slice(0, 10)).sort();
  let cuerpo;
  if (!t.oponente_contacto) {
    cuerpo = `<p class="sg-exp-aviso">Cargá el día en que le escribieron al oponente por primera vez: desde ahí el panel te va a preguntar cada tanto si respondió.</p>
      <div class="sg-escritos"><button type="button" class="sg-btn sg-btn-mini" data-oponente="contacto">📅 Cargar fecha del primer contacto</button></div>`;
  } else if (t.oponente_respondio) {
    cuerpo = `<p class="sg-oponente-ok">✓ El oponente respondió el <b>${fecha(t.oponente_respondio)}</b>.</p>
      <div class="sg-escritos"><button type="button" class="sg-btn sg-btn-suave sg-btn-mini" data-oponente="sin_respuesta">↩ Deshacer (no respondió)</button></div>`;
  } else if (r) {
    const plazo = r.dias_al_vencimiento == null ? "" : r.dias_al_vencimiento >= 0
      ? ` Quedan <b>${r.dias_al_vencimiento} días</b> del plazo de 3 meses para el acuerdo.` : " <b>El plazo de 3 meses ya venció.</b>";
    cuerpo = `${r.debido
      ? `<div class="sg-oponente-pregunta"><b>¿Respondió el oponente?</b> El último mail fue el ${fecha(r.base)} (hace ${r.dias_desde_ultimo} días).${plazo}</div>
        <div class="sg-escritos">
          <button type="button" class="sg-btn sg-btn-mini" data-oponente="respondio">✓ Sí, respondió</button>
          <button type="button" class="sg-btn sg-btn-mini sg-btn-suave" data-oponente="followup">✉ No: le mandé un follow-up hoy</button>
          <button type="button" class="sg-btn sg-btn-mini sg-btn-suave" data-armar-mail title="Plantilla «Oposición: follow-up al oponente»">Armar el follow-up</button>
        </div>`
      : `<p class="sg-exp-aviso">Sin respuesta por ahora. El panel vuelve a preguntar el <b>${fecha(r.proxima, true)}</b> (cada ${r.intervalo} días desde el último mail).${plazo}</p>
        <div class="sg-escritos">
          <button type="button" class="sg-btn sg-btn-mini sg-btn-suave" data-oponente="respondio">✓ Ya respondió</button>
          <button type="button" class="sg-btn sg-btn-mini sg-btn-suave" data-oponente="followup">✉ Le mandé otro follow-up</button>
        </div>`}`;
  } else {
    cuerpo = `<p class="sg-exp-aviso">Sin recordatorios: el trabajo ya está en «Acuerdo o retiro» o cerrado.</p>`;
  }
  const hist = `<ul class="sg-oponente-hist">
      ${t.oponente_contacto ? `<li>📤 Primer contacto: <b>${fecha(t.oponente_contacto)}</b> <button type="button" class="sg-link" data-oponente="contacto" title="Cambiar la fecha">cambiar</button></li>` : ""}
      ${fus.map((f, i) => `<li>✉ Follow-up ${i + 1}: <b>${fecha(f)}</b> <button type="button" class="sg-link" data-oponente-quitar="${esc(f)}" title="Borrar este follow-up">quitar</button></li>`).join("")}
    </ul>`;
  return `<div class="sg-bloque sg-oponente"><h3>📨 Contacto con el oponente</h3>${hist}${cuerpo}</div>`;
}
document.addEventListener("click", (ev) => {
  const q = ev.target.closest("[data-oponente-quitar]");
  if (q && sg.abierto) {
    if (confirm(`¿Borrar el follow-up del ${fecha(q.dataset.oponenteQuitar)}?`)) accionOponente("quitar_followup", q.dataset.oponenteQuitar);
    return;
  }
  const b = ev.target.closest("[data-oponente]");
  if (!b || !sg.abierto) return;
  const a = b.dataset.oponente;
  if (a === "contacto") {
    const f = pedirFecha("¿Qué día le escribieron al oponente por primera vez? (dd/mm/aaaa)");
    if (f) accionOponente("contacto", f);
  } else if (a === "followup") {
    const f = pedirFecha("¿Qué día le mandaron el follow-up? (dd/mm/aaaa)");
    if (f) accionOponente("followup", f);
  } else if (a === "respondio") {
    const f = pedirFecha("¿Qué día respondió el oponente? (dd/mm/aaaa)");
    if (f) accionOponente("respondio", f);
  } else if (a === "sin_respuesta") accionOponente("sin_respuesta");
});
