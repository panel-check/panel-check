/* Plantillas de mails (22/11/2026): formato del texto, datos a completar y el «armador» de mails que se
 * abre desde la ficha de un trabajo, la de vigilancia o Mails → «Plantillas para clientes». Se copia con formato (negritas, listas,
 * tabla) para pegar directo en Gmail. Expone window.Plantillas. Ver panel/plantillas_core.py. */
(function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];

  async function pedir(path, opciones = {}) {
    const o = { credentials: "include", ...opciones };
    if (o.body && typeof o.body !== "string") {
      o.body = JSON.stringify(o.body);
      o.headers = { "Content-Type": "application/json", ...(o.headers || {}) };
    }
    const r = await fetch(path, o);
    let j = null;
    try { j = await r.json(); } catch (_) { /* sin cuerpo */ }
    if (!r.ok) throw new Error((j && j.detail) || `Error ${r.status}`);
    return j;
  }

  // ── Datos a completar: [nombre], [marca], [fecha de publicación]… ───────────────────────────────
  const clave = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
    .replace(/[º°.]/g, "").replace(/\s+/g, " ").trim();
  const RE_DATO = /\[([^\[\]\n]{1,80})\]/g;
  // Dato con opciones (01/12/2026): «[la oposición recibida / las oposiciones recibidas]» se elige de una lista.
  // Si las opciones hablan de oposiciones o vistas y el trabajo sabe cuántas son, se elige sola: la primera
  // opción para una, la segunda para dos o más.
  const opcionesDe = (etiqueta) => { const o = String(etiqueta).split(/\s+\/\s+/).map((x) => x.trim()).filter(Boolean); return o.length > 1 ? o : null; };

  function datosDe(...textos) {
    const vistos = new Map();
    for (const t of textos) for (const m of String(t || "").matchAll(RE_DATO)) if (!vistos.has(clave(m[1]))) vistos.set(clave(m[1]), m[1]);
    return [...vistos].map(([k, etiqueta]) => ({ k, etiqueta }));
  }
  function completar(texto, valores) {
    return String(texto || "").replace(RE_DATO, (todo, nombre) => {
      const v = valores[clave(nombre)];
      return v ? String(v) : todo;
    });
  }

  // ── Formato: **negrita**, _cursiva_, listas «- », tablas «|», párrafos separados por renglón en blanco ──
  function enLinea(s) {
    return esc(s)
      .replace(/\*\*([^*]+?)\*\*/g, "<b>$1</b>")
      .replace(/(^|[\s(])_([^_\n]+?)_(?=[\s).,;:!?]|$)/g, "$1<i>$2</i>")
      .replace(/(https?:\/\/[^\s<]+[^\s<.,;:)])/g, '<a href="$1">$1</a>')
      .replace(/\[([^\[\]\n]{1,80})\]/g, '<mark class="pl-falta">[$1]</mark>');
  }
  function bloques(texto) {
    return String(texto || "").replace(/\r/g, "").split(/\n\s*\n/).map((b) => b.replace(/^\n+|\n+$/g, "")).filter(Boolean);
  }
  function html(texto) {
    return bloques(texto).map((b) => {
      const lineas = b.split("\n");
      if (lineas.every((l) => /^\s*[-•]\s+/.test(l)))
        return `<ul>${lineas.map((l) => `<li>${enLinea(l.replace(/^\s*[-•]\s+/, ""))}</li>`).join("")}</ul>`;
      if (lineas.every((l) => /^\s*\|/.test(l))) {
        const filas = lineas.filter((l) => !/^\s*\|?\s*-{2,}/.test(l))
          .map((l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
        const td = "border:1px solid #ccc;padding:4px 10px;text-align:left";
        return `<table style="border-collapse:collapse">${filas.map((f, i) => `<tr>${f.map((c) => i === 0 ? `<th style="${td};background:#f3f4f6">${enLinea(c)}</th>` : `<td style="${td}">${enLinea(c)}</td>`).join("")}</tr>`).join("")}</table>`;
      }
      return `<p>${lineas.map(enLinea).join("<br>")}</p>`;
    }).join("");
  }
  function plano(texto) {
    return bloques(texto).map((b) => b.split("\n").map((l) => {
      if (/^\s*\|/.test(l)) return /^\s*\|?\s*-{2,}/.test(l) ? null : l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()).join("  |  ");
      return l.replace(/^\s*-\s+/, "• ");
    }).filter((l) => l !== null).join("\n")).join("\n\n").replace(/\*\*([^*]+?)\*\*/g, "$1").replace(/(^|[\s(])_([^_\n]+?)_/g, "$1$2");
  }

  async function copiar(textoHtml, textoPlano) {
    try {
      if (textoHtml && window.ClipboardItem) {
        await navigator.clipboard.write([new ClipboardItem({
          "text/html": new Blob([`<div style="font-family:Arial,sans-serif;font-size:14px">${textoHtml}</div>`], { type: "text/html" }),
          "text/plain": new Blob([textoPlano], { type: "text/plain" }),
        })]);
      } else {
        await navigator.clipboard.writeText(textoPlano);
      }
      return true;
    } catch (_) {
      try { await navigator.clipboard.writeText(textoPlano); return true; } catch (__) { return false; }
    }
  }

  // ── Valores conocidos a partir del trabajo / cliente ───────────────────────────────────────────
  const fechaCorta = (iso) => { if (!iso) return ""; const [a, m, d] = String(iso).slice(0, 10).split("-"); return a ? `${d}/${m}/${a}` : ""; };
  const sumarAnios = (iso, n) => { if (!iso) return ""; const [a, m, d] = String(iso).slice(0, 10).split("-"); return a ? `${d}/${m}/${Number(a) + n}` : ""; };
  const capital = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : "");

  /** contexto → {clave normalizada: valor}. Acepta {nombre, email, telefono, marca, clase, clases, acta, tipo,
   *  fecha_publicacion, fecha_concesion, fecha_vencimiento, oponente}. */
  function valoresDe(c = {}) {
    const v = {
      "nombre": c.nombre, "marca": c.marca, "nombre de la marca": c.marca, "clase": c.clase, "clases": c.clases || c.clase,
      "acta": c.acta, "tipo": c.tipo ? capital(c.tipo) : "", "oponente": c.oponente,
      "fecha de publicacion": fechaCorta(c.fecha_publicacion), "fecha de concesion": fechaCorta(c.fecha_concesion),
      "fecha de vencimiento": fechaCorta(c.fecha_vencimiento),
      "fecha del primer contacto": fechaCorta(c.fecha_contacto_oponente),
      "fecha 5 ano": sumarAnios(c.fecha_concesion, 5), "fecha 6 ano": sumarAnios(c.fecha_concesion, 6),
    };
    for (const k of Object.keys(v)) if (v[k] === undefined || v[k] === null) v[k] = "";
    return v;
  }

  // ── El armador (modal) ─────────────────────────────────────────────────────────────────────────
  let estado = null;   // {plantillas, servicios, canales, ctx, valores, elegida, editado}

  function caja() {
    let m = document.getElementById("pl-modal");
    if (!m) {
      m = document.createElement("div");
      m.id = "pl-modal"; m.className = "pl-fondo"; m.hidden = true;
      m.innerHTML = '<div class="pl-caja" role="dialog" aria-modal="true" aria-label="Armar mail"></div>';
      document.body.appendChild(m);
      m.addEventListener("click", (ev) => { if (ev.target === m) cerrar(); });
      m.addEventListener("click", alClic);
      m.addEventListener("input", alEscribir);
      document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !m.hidden) { ev.stopImmediatePropagation(); cerrar(); } }, true);
    }
    return m;
  }
  function cerrar() { const m = document.getElementById("pl-modal"); if (m) m.hidden = true; }

  function orden(ctx, lista) {
    const sid = ctx.servicio, et = Number(ctx.etapa ?? -1);
    const puntos = (p) => p.servicio === sid ? (p.para_etapa === et ? 0 : p.para_etapa === et + 1 ? 1 : 2) : (p.servicio === "general" ? 3 : 4);
    return [...lista].sort((a, b) => puntos(a) - puntos(b) || (a.orden - b.orden) || (a.id - b.id));
  }

  async function abrir(ctx = {}) {
    const m = caja();
    m.hidden = false;
    m.firstElementChild.innerHTML = '<p class="pl-cargando">Cargando plantillas…</p>';
    try {
      const d = await pedir("/api/plantillas");
      const lista = orden(ctx, d.plantillas);
      const et = Number(ctx.etapa ?? -1);
      const primera = lista.find((x) => !(ctx.servicio && et >= 0 && x.servicio === ctx.servicio && x.para_etapa != null && x.para_etapa < et)) || lista[0];
      estado = { ...d, plantillas: lista, ctx, valores: valoresDe(ctx), elegida: ctx.plantilla_id || primera?.id, editado: null, todas: false, verPasadas: false };
      pintar();
    } catch (e) {
      m.firstElementChild.innerHTML = `<p class="pl-cargando">No se pudieron cargar las plantillas: ${esc(e.message)}</p>`;
    }
  }

  function elegida() { return estado.plantillas.find((p) => p.id === estado.elegida); }

  function pintar() {
    const m = caja().firstElementChild;
    const { ctx } = estado;
    const p = elegida();
    const sid = ctx.servicio;
    const et = Number(ctx.etapa ?? -1);
    // Las plantillas de etapas que el trabajo ya pasó (por ejemplo el presupuesto cuando ya pagó la seña) no se
    // muestran: quedan detrás de «Ver las de etapas anteriores».
    const pasada = (x) => sid && et >= 0 && x.servicio === sid && x.para_etapa != null && x.para_etapa < et;
    const pasadas = estado.plantillas.filter(pasada);
    const propias = estado.plantillas.filter((x) => (!sid || x.servicio === sid || x.servicio === "general") && !pasada(x));
    const lista = (estado.todas || !sid ? estado.plantillas : propias.concat(estado.verPasadas ? pasadas : []))
      .filter((x) => estado.todas || estado.verPasadas || !pasada(x) || x.id === estado.elegida);
    const item = (x) => `<button type="button" class="pl-item ${x.id === estado.elegida ? "activa" : ""}" data-pl-elegir="${x.id}">
        <span class="tit">${x.canal === "whatsapp" ? "💬" : "✉️"} ${esc(x.titulo)}</span>
        ${sid && x.servicio === sid && (x.para_etapa === et || x.para_etapa === et + 1) ? '<span class="pl-sug">Sugerida</span>' : ""}
        ${!sid || estado.todas ? `<small>${esc(estado.servicios[x.servicio] || x.servicio)}</small>` : ""}</button>`;
    const datos = p ? datosDe(p.asunto, p.cuerpo) : [];
    for (const x of datos) {
      const ops = opcionesDe(x.etiqueta);
      if (!ops || estado.valores[x.k]) continue;
      const n = /oposici/i.test(x.etiqueta) ? Number(ctx.oposiciones) : /vista/i.test(x.etiqueta) ? Number(ctx.vistas) : 0;
      if (n > 0) estado.valores[x.k] = n > 1 ? ops[1] : ops[0];
    }
    const campoDato = (x) => {
      const ops = opcionesDe(x.etiqueta), v = estado.valores[x.k] || "";
      return ops
        ? `<select data-pl-dato="${esc(x.k)}"><option value="">— elegir —</option>${ops.map((o) => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`
        : `<input data-pl-dato="${esc(x.k)}" value="${esc(v)}">`;
    };
    m.innerHTML = `
      <div class="pl-cab"><b>Armar ${p && p.canal === "whatsapp" ? "mensaje" : "mail"}</b>${ctx.titulo ? ` <span class="pl-ctx">· ${esc(ctx.titulo)}</span>` : ""}
        <button type="button" class="pl-x" data-pl-cerrar aria-label="Cerrar">×</button></div>
      <div class="pl-cuerpo">
        <aside class="pl-lista">${lista.map(item).join("") || '<p class="pl-vacio">No hay plantillas.</p>'}
          ${pasadas.length && !estado.todas ? `<button type="button" class="pl-mas" data-pl-pasadas>${estado.verPasadas ? "Ocultar las de etapas anteriores" : `Ver las de etapas anteriores (${pasadas.length})`}</button>` : ""}
          ${sid && propias.length < estado.plantillas.length ? `<button type="button" class="pl-mas" data-pl-todas>${estado.todas ? "Ver solo las de este servicio" : "Ver todas las plantillas"}</button>` : ""}
          <a class="pl-mas" href="/mails?tab=clientes" target="_blank" rel="noopener">Editar plantillas ↗</a></aside>
        <section class="pl-armado">${p ? `
          ${p.cuando ? `<p class="pl-cuando">${esc(p.cuando)}</p>` : ""}
          ${p.canal === "mail" ? `<div class="pl-campo"><span>Para</span><input data-pl-para value="${esc(ctx.email || "")}" placeholder="mail del cliente"><button type="button" class="pl-btn" data-pl-copiar="para">Copiar</button></div>
          <div class="pl-campo"><span>Asunto</span><input data-pl-asunto value="${esc(completar(p.asunto || "", estado.valores))}" placeholder="(sin asunto)"><button type="button" class="pl-btn" data-pl-copiar="asunto">Copiar</button></div>` : ""}
          ${datos.length ? `<details class="pl-datos" open><summary>Datos a completar (${datos.filter((x) => !estado.valores[x.k]).length} sin completar)</summary>
            <div class="pl-grilla">${datos.map((x) => `<label class="${estado.valores[x.k] ? "" : "falta"}"><span>${esc(opcionesDe(x.etiqueta) ? "Elegí: " + opcionesDe(x.etiqueta).join(" o ") : x.etiqueta)}</span>${campoDato(x)}</label>`).join("")}</div></details>` : ""}
          <div class="pl-vista" id="pl-vista">${html(cuerpoFinal())}</div>
          ${pdfDe(p) ? `<div class="pl-adjunto">📎 Adjuntar: <b>Presupuesto de registro de marca (PDF)</b>${pdfDe(p).honorarios ? ` · honorarios $${Number(pdfDe(p).honorarios).toLocaleString("es-AR")} por clase` : ""}${pdfDe(p).titulo_costo ? ` · título $${Number(pdfDe(p).titulo_costo).toLocaleString("es-AR")}` : ""}
            <button type="button" class="pl-btn" data-pl-pdf>Bajar PDF</button></div>` : ""}
          <div class="pl-acciones">
            <button type="button" class="pl-btn pl-ppal" data-pl-copiar="cuerpo">📋 Copiar ${p.canal === "whatsapp" ? "mensaje" : "texto del mail"}</button>
            ${p.canal === "mail" ? `<button type="button" class="pl-btn" data-pl-gmail title="Abre un mail nuevo en Gmail con el destinatario y el asunto, y deja el texto copiado con formato: pegalo en el cuerpo con Cmd/Ctrl + V (así no se pierden las negritas)">Abrir en Gmail ↗</button>
              <label class="pl-cuenta" title="Con qué cuenta de Gmail se abre (el número que aparece en mail.google.com/mail/u/N, o el mail de la cuenta). Queda guardado en esta computadora.">Cuenta
                <select data-pl-cuenta>${[0, 1, 2, 3, 4, 5].map((n) => `<option value="${n}" ${String(n) === cuentaGmail() ? "selected" : ""}>/u/${n}</option>`).join("")}</select></label>`
              : (ctx.telefono ? '<button type="button" class="pl-btn" data-pl-wa>Abrir WhatsApp ↗</button>' : "")}
            <span class="pl-aviso" id="pl-aviso"></span>
          </div>` : '<p class="pl-vacio">Elegí una plantilla.</p>'}
        </section>
      </div>`;
  }

  // Plantillas que van con el PDF del presupuesto de registro de marca (18/12/2026): se arma solo, con los datos
  // de «Datos del presupuesto» (Mails) y, si hace falta, otros montos para esta plantilla. Se baja con el botón
  // «📎 Bajar PDF» y también al tocar «Abrir en Gmail», para adjuntarlo.
  const PDF_PRESUPUESTO = {
    "panel:vista-informe-avanzado": { honorarios: 140000, titulo_costo: 60000 },   // nueva marca después de una vista
    "panel:opo-informe-avanzado": {},                                               // los valores guardados en Mails
  };
  const pdfDe = (p) => (p && Object.prototype.hasOwnProperty.call(PDF_PRESUPUESTO, p.clave_carga) ? PDF_PRESUPUESTO[p.clave_carga] : null);
  async function bajarPdf(p) {
    const r = await fetch("/api/mails/prospecto_presupuesto_registro/presupuesto/pdf", {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ presupuesto: pdfDe(p) || {} }),
    });
    if (!r.ok) { let m = `Error ${r.status}`; try { m = (await r.json()).detail || m; } catch (_) { /* no es JSON */ } throw new Error(m); }
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    const marca = String(estado.ctx.marca || "").replace(/[^A-Za-z0-9ÁÉÍÓÚÑáéíóúñ ]+/g, " ").trim().slice(0, 40);
    a.href = url; a.download = `Presupuesto Registro de Marca${marca ? ` - ${marca}` : ""}.pdf`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function cuerpoFinal() { const p = elegida(); return p ? completar(p.cuerpo, estado.valores) : ""; }
  function aviso(t) { const a = document.getElementById("pl-aviso"); if (a) { a.textContent = t; clearTimeout(aviso._t); aviso._t = setTimeout(() => { a.textContent = ""; }, 2500); } }

  // Cuenta de Gmail con la que se abre el mail (mail.google.com/mail/u/N). Cada uno la elige una vez y queda
  // guardada en su navegador.
  function cuentaGmail() {
    try { return localStorage.getItem("plantillas.cuentaGmail") || "2"; } catch (_) { return "2"; }
  }
  document.addEventListener("change", (ev) => {
    const sel = ev.target.closest("[data-pl-cuenta]");
    if (!sel) return;
    try { localStorage.setItem("plantillas.cuentaGmail", sel.value); } catch (_) { /* sin almacenamiento */ }
    aviso(`Se va a abrir con la cuenta /u/${sel.value}`);
  });

  function alEscribir(ev) {
    const d = ev.target.closest("[data-pl-dato]");
    if (!d) return;
    estado.valores[d.dataset.plDato] = d.value.trim();
    d.closest("label").classList.toggle("falta", !d.value.trim());
    const p = elegida();
    const as = document.querySelector("[data-pl-asunto]");
    if (as) as.value = completar(p.asunto || "", estado.valores);
    document.getElementById("pl-vista").innerHTML = html(cuerpoFinal());
  }

  async function alClic(ev) {
    const b = ev.target.closest("[data-pl-elegir], [data-pl-cerrar], [data-pl-todas], [data-pl-pasadas], [data-pl-copiar], [data-pl-gmail], [data-pl-wa], [data-pl-pdf]");
    if (!b) return;
    if (b.dataset.plCerrar !== undefined) return cerrar();
    if (b.dataset.plTodas !== undefined) { estado.todas = !estado.todas; return pintar(); }
    if (b.dataset.plPasadas !== undefined) { estado.verPasadas = !estado.verPasadas; return pintar(); }
    if (b.dataset.plElegir) { estado.elegida = Number(b.dataset.plElegir); return pintar(); }
    const p = elegida();
    const texto = cuerpoFinal();
    const faltan = datosDe(texto).length;
    if (b.dataset.plPdf !== undefined) {
      try { await bajarPdf(p); aviso("PDF bajado: adjuntalo al mail"); } catch (e) { aviso(`No se pudo armar el PDF: ${e.message}`); }
      return;
    }
    if (b.dataset.plCopiar === "para") return aviso(await copiar(null, document.querySelector("[data-pl-para]").value) ? "Mail copiado" : "No se pudo copiar");
    if (b.dataset.plCopiar === "asunto") return aviso(await copiar(null, document.querySelector("[data-pl-asunto]").value) ? "Asunto copiado" : "No se pudo copiar");
    if (b.dataset.plCopiar === "cuerpo") {
      const ok = await copiar(p.canal === "mail" ? html(texto).replace(/<mark class="pl-falta">/g, "<mark>") : null, plano(texto));
      return aviso(ok ? (faltan ? `Copiado (quedan ${faltan} dato${faltan > 1 ? "s" : ""} sin completar)` : "Copiado: pegalo en Gmail con Cmd/Ctrl + V") : "No se pudo copiar");
    }
    if (b.dataset.plGmail !== undefined) {
      // 01/12/2026: el link de Gmail solo acepta texto sin formato (se perdían las negritas). Ahora se abre el mail
      // nuevo con el destinatario y el asunto, y el texto CON formato queda copiado para pegarlo en el cuerpo.
      const ok = await copiar(html(texto).replace(/<mark class="pl-falta">/g, "<mark>"), plano(texto));
      const para = document.querySelector("[data-pl-para]").value.trim();
      const asunto = document.querySelector("[data-pl-asunto]").value.trim();
      const q = `view=cm&fs=1&to=${encodeURIComponent(para)}&su=${encodeURIComponent(asunto)}${ok ? "" : `&body=${encodeURIComponent(plano(texto))}`}`;
      window.open(`https://mail.google.com/mail/u/${encodeURIComponent(cuentaGmail())}/?${q}`, "_blank", "noopener");
      if (pdfDe(p)) bajarPdf(p).catch((e) => aviso(`No se pudo armar el PDF: ${e.message}`));
      return aviso(ok
        ? `Se abrió Gmail con el asunto: pegá el texto en el cuerpo con Cmd/Ctrl + V (va con negritas)${pdfDe(p) ? " y adjuntá el PDF del presupuesto que se bajó" : ""}${faltan ? `. Ojo: quedan ${faltan} dato${faltan > 1 ? "s" : ""} sin completar` : ""}`
        : "Se abrió Gmail con el texto sin formato (no se pudo copiar la versión con negritas)");
    }
    if (b.dataset.plWa !== undefined) {
      let tel = String(estado.ctx.telefono || "").replace(/\D/g, "").replace(/^0/, "");
      if (tel.length === 10) tel = "549" + tel;
      window.open(`https://wa.me/${tel}?text=${encodeURIComponent(plano(texto))}`, "_blank", "noopener");
    }
  }

  window.Plantillas = { abrir, html, plano, datosDe, completar, valoresDe, copiar, MESES };
})();
