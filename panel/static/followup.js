/* Follow-ups creados a mano (30/11/2026): después de una llamada espontánea con un cliente o un lead que no
 * está en el Calendario. Se crean desde un informe, desde la ficha del cliente o desde la del lead, y aparecen
 * en Seguimientos → columna Follow ups (seguimiento 3 días después de la llamada; fin de semana → lunes).
 * El mismo cuadro sirve para editarlos o borrarlos desde la tarjeta. Uso:
 *   fuDialogo({ informe_id | cliente_id | lead_clave, quien?, marca?, marcas?, alListo(r) })
 *   fuDialogo({ editar: { id: "m12", fecha, nota, marca }, alListo(r) })
 *   fuBoton(boton, { informe_id | cliente_id | lead_clave }) → muestra en el botón el follow-up pendiente. */
(function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const hoyIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  const dia = (iso) => { const [a, m, d] = String(iso).slice(0, 10).split("-").map(Number); return new Date(a, m - 1, d).toLocaleDateString("es-AR", { weekday: "short", day: "numeric", month: "numeric" }); };
  async function pedirFu(url, metodo = "GET", cuerpo) {
    const r = await fetch(url, { method: metodo, credentials: "include",
      headers: cuerpo ? { "Content-Type": "application/json" } : {}, body: cuerpo ? JSON.stringify(cuerpo) : undefined });
    if (!r.ok) {
      let msg = `${r.status}`;
      try { const j = await r.json(); if (j.detail) msg = typeof j.detail === "string" ? j.detail : msg; } catch (_) { /* sin cuerpo */ }
      throw new Error(msg);
    }
    return r.json();
  }
  function avisar(texto, tipo) {
    if (typeof mostrarAviso === "function") mostrarAviso(texto, tipo);
    else if (tipo === "aviso") alert(texto);
  }
  function estilos() {
    if (document.getElementById("fu-estilos")) return;
    const st = document.createElement("style");
    st.id = "fu-estilos";
    st.textContent = `
      .fu-dlg { border: 0; border-radius: 14px; padding: 0; width: min(440px, calc(100vw - 32px)); box-shadow: 0 20px 60px rgba(0,0,0,.25); color: #1f2430; }
      .fu-dlg::backdrop { background: rgba(15, 23, 42, .35); }
      .fu-form { padding: 20px 22px; display: grid; gap: 12px; font-size: 14px; }
      .fu-form h3 { margin: 0; font-size: 17px; }
      .fu-form p { margin: 0; font-size: 13px; color: #5b6475; }
      .fu-form label { display: grid; gap: 4px; font-size: 13px; font-weight: 600; }
      .fu-form input, .fu-form textarea, .fu-form select { font: inherit; font-weight: 400; padding: 8px 10px; border: 1px solid #d1d5db; border-radius: 8px; }
      .fu-acc { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
      .fu-acc .fu-borrar { margin-right: auto; background: none; border: 0; color: #b42318; font: inherit; font-weight: 600; cursor: pointer; padding: 8px 0; }
      .fu-acc button.fu-b { font: inherit; font-weight: 600; border-radius: 8px; padding: 8px 14px; cursor: pointer; border: 1px solid #1d4ed8; }
      .fu-acc button.fu-b.sec { background: #fff; color: #1d4ed8; }
      .fu-acc button.fu-b.pri { background: #1d4ed8; color: #fff; }
      .fu-acc button:disabled { opacity: .5; cursor: wait; }`;
    document.head.appendChild(st);
  }
  function dialogo(html) {
    estilos();
    let dlg = document.getElementById("fu-dlg");
    if (!dlg) {
      dlg = document.createElement("dialog");
      dlg.id = "fu-dlg";
      dlg.className = "fu-dlg";
      document.body.appendChild(dlg);
    }
    dlg.innerHTML = `<form method="dialog" class="fu-form">${html}</form>`;
    dlg.showModal();
    dlg.querySelector("[data-fu-cancelar]").onclick = () => dlg.close();
    return dlg;
  }

  window.fuDialogo = function (o) {
    const ed = o.editar;
    const marcas = (o.marcas || []).filter(Boolean);
    const marcaActual = ed ? (ed.marca || "") : (o.marca || marcas[0] || "");
    const campoMarca = marcas.length > 1
      ? `<label>Marca <select id="fu-marca">${[...new Set([marcaActual, ...marcas])].map((m) => `<option ${m === marcaActual ? "selected" : ""}>${esc(m)}</option>`).join("")}<option value="">(sin marca)</option></select></label>`
      : `<label>Marca (opcional) <input type="text" id="fu-marca" maxlength="200" value="${esc(marcaActual)}"></label>`;
    const dlg = dialogo(`
      <h3>📞 ${ed ? "Editar follow-up" : "Crear follow-up"}</h3>
      <p>${ed ? "Si cambiás el día de la llamada, el follow-up se vuelve a calcular (3 días después)." : `Aparece en <b>Seguimientos → Follow ups</b>${o.quien ? ` con <b>${esc(o.quien)}</b>` : ""}. El seguimiento va 3 días después de la llamada (si cae en fin de semana, el lunes).`}</p>
      <label>Día de la llamada <input type="date" id="fu-fecha" value="${esc(ed ? ed.fecha : hoyIso())}" max="${hoyIso()}"></label>
      ${o.informe_id && !ed ? "" : campoMarca}
      <label>Nota (opcional) <textarea id="fu-nota" rows="3" maxlength="2000" placeholder="Qué se habló, qué propuesta se le pasó…">${esc(ed ? ed.nota : "")}</textarea></label>
      <div class="fu-acc">${ed ? '<button type="button" class="fu-borrar" data-fu-borrar>Borrar</button>' : ""}<button type="button" class="fu-b sec" data-fu-cancelar>Cancelar</button><button type="button" class="fu-b pri" data-fu-ok>${ed ? "Guardar" : "Crear follow-up"}</button></div>`);
    const val = (id) => { const el = dlg.querySelector(id); return el ? el.value : undefined; };
    dlg.querySelector("[data-fu-ok]").onclick = async (e) => {
      e.target.disabled = true;
      try {
        let r;
        if (ed) {
          r = await pedirFu(`/api/trabajos-followups/manual/${String(ed.id).replace(/^m/, "")}`, "PUT",
            { fecha: val("#fu-fecha") || null, nota: val("#fu-nota") || null, marca: val("#fu-marca") ?? null });
          avisar("Follow-up actualizado.");
        } else {
          r = await pedirFu("/api/trabajos-followups", "POST", {
            informe_id: o.informe_id || null, cliente_id: o.cliente_id || null, lead_clave: o.lead_clave || null,
            quien: o.quien || null, marca: val("#fu-marca") ?? (o.marca || null),
            fecha: val("#fu-fecha") || null, nota: val("#fu-nota") || null });
          avisar(`Follow-up creado para el ${dia(r.fecha_followup)}: está en Seguimientos → Follow ups.`);
        }
        dlg.close();
        if (o.alListo) o.alListo(r);
      } catch (err) { e.target.disabled = false; avisar(`No se pudo guardar el follow-up (${err.message}).`, "aviso"); }
    };
    const borrar = dlg.querySelector("[data-fu-borrar]");
    if (borrar) borrar.onclick = async () => {
      if (!confirm("¿Borrar este follow-up? La tarjeta sale de la columna y no deja nota.")) return;
      try {
        await pedirFu(`/api/trabajos-followups/manual/${String(ed.id).replace(/^m/, "")}`, "DELETE");
        dlg.close();
        avisar("Follow-up borrado.");
        if (o.alListo) o.alListo({ borrado: true });
      } catch (err) { avisar(`No se pudo borrar (${err.message}).`, "aviso"); }
    };
  };

  // Muestra en el botón el follow-up pendiente que ya tiene ese informe, cliente o lead.
  window.fuBoton = async function (b, filtro) {
    if (!b) return;
    const q = new URLSearchParams(Object.entries(filtro).filter(([, v]) => v != null && v !== "")).toString();
    try {
      const r = await pedirFu(`/api/trabajos-followups/de?${q}`);
      const p = (r.followups || [])[0];
      b.textContent = p ? `📞 Follow-up el ${dia(p.fecha_followup)}` : "📞 Crear follow-up";
      b.title = p ? "Ya hay un follow-up pendiente (se ve en Seguimientos → Follow ups). Clic para crear otro."
        : "Después de una llamada que no está en el Calendario: crea la tarjeta en Seguimientos → Follow ups, para el seguimiento 3 días después";
    } catch (e) { /* queda el texto que tenía */ }
  };
  window.fuDia = dia;
})();
