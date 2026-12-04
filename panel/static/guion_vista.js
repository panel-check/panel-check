/* Guion de la reunión con el cliente para un Informe Vista IA (04/12/2026).
 * Botón «🎤 Leer guion» en /informes/ID (informes de vista; el de oposición está en guion_oposicion.js): abre un cuadro con el guion de la llamada
 * ya completado con los datos del informe (marca, vencimiento, qué objeta, chances, poder, preguntas),
 * dividido en secciones. El objetivo de la reunión: dar la info básica y vender el informe avanzado, que es
 * el que dice si conviene contestar la vista o registrar una marca nueva. */

// Precios de referencia (noviembre 2026). Si cambian, se actualizan acá.
const GV_PRECIOS = {
  informe: "$70.000",
  respuesta: "$140.000",
  marcaNueva: "$180.000 + tasas del INPI por clase",
};

function gvEsc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// Primer nombre para el saludo; si es una empresa o no se puede saber, queda el nombre completo.
function gvNombre(titular) {
  const t = String(titular || "").trim();
  if (!t) return "";
  if (/\b(S\.?A\.?S?|S\.?R\.?L\.?|SOCIEDAD|COOPERATIVA|ASOCIACI[OÓ]N|LTDA|FUNDACI[OÓ]N|CLUB|INC|LLC)\b/i.test(t) || t.includes(",")) return t;
  const p = t.split(/\s+/)[0];
  return p.charAt(0).toUpperCase() + p.slice(1).toLowerCase();
}

// Qué significa el artículo invocado, en palabras para el cliente.
function gvMotivo(arts) {
  const a = arts.join(" ").toLowerCase().replace(/\s+/g, " ");
  const partes = [];
  if (/2\s*(inc\.?)?\s*a\b/.test(a)) partes.push("el INPI entiende que el nombre describe lo que ofrecés o es un término común del rubro, y esas palabras no pueden quedar en exclusiva para nadie");
  if (/2\s*(inc\.?)?\s*b\b/.test(a)) partes.push("el INPI entiende que es un término de uso general en el rubro");
  if (/3\s*(inc\.?)?\s*e\b/.test(a)) partes.push("el INPI entiende que el nombre o el dibujo pueden resultar ofensivos o contrarios a la moral y las buenas costumbres");
  if (/3\s*(inc\.?)?\s*j\b/.test(a)) partes.push("el INPI entiende que es una frase publicitaria y no una marca");
  if (/3\s*(inc\.?)?\s*[a-d]\b/.test(a) || /6\s*bis/.test(a)) partes.push("el INPI entiende que se parece a una marca anterior o muy conocida");
  if (/6\s*ter/.test(a)) partes.push("el INPI entiende que usa un emblema o símbolo oficial protegido");
  return partes.length ? partes.join("; además, ") : "el INPI encontró un problema de registrabilidad en el signo";
}

function gvChances(nivel) {
  const n = String(nivel || "").toLowerCase();
  if (/^(muy bajas|bajas)$/.test(n)) return { txt: "en una primera mirada, el caso viene complicado: el INPI viene resolviendo en contra en casos parecidos", dificil: true };
  if (/^(bajas a medias|medias)$/.test(n)) return { txt: "en una primera mirada, hay argumentos, pero no es un caso fácil", dificil: false };
  if (n) return { txt: "en una primera mirada, hay buenos argumentos para defenderlo", dificil: false };
  return { txt: "hay que analizarlo a fondo para saber qué tan defendible es", dificil: false };
}

function gvFecha(ddmmaaaa) {
  const m = String(ddmmaaaa || "").match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if (!m) return null;
  return new Date(Number(m[3]), Number(m[2]) - 1, Number(m[1]));
}

function gvDias(d) {
  if (!d) return null;
  const hoy = new Date(); hoy.setHours(0, 0, 0, 0);
  return Math.round((d - hoy) / 86400000);
}

// Arma el guion como lista de secciones { id, titulo, tiempo, html, texto (para copiar) }.
function gvSecciones(r) {
  const d = r.datos || {}, mc = d.marca_cliente || {}, rx = d.resumen_express || {};
  const vs = Array.isArray(d.vistas) ? d.vistas : [];
  const ch = typeof d.chances === "string" ? { nivel: d.chances } : (d.chances || {});
  const orden = f => String(f || "").split("/").reverse().join("");
  const vto = vs.map(v => v.vencimiento).filter(Boolean).sort((a, b) => orden(a).localeCompare(orden(b)))[0] || "";
  const dias = gvDias(gvFecha(vto));
  const arts = [...new Set(vs.flatMap(v => Array.isArray(v.articulos) ? v.articulos : v.articulos ? [v.articulos] : []))];
  const actas = [...new Set(vs.map(v => v.acta_cliente).filter(Boolean))];
  const marca = mc.denominacion || r.marca || "tu marca";
  const nombre = gvNombre(mc.titular || r.cliente_nombre || r.lead_nombre);
  const sinAgente = /sin agente|particular|representaci[oó]n 0/i.test(String(mc.agente || ""));
  const chances = gvChances(ch.nivel);
  const sugerido = (d.caminos || []).find(c => c && typeof c === "object" && c.recomendado);
  const preguntas = (d.preguntas_cliente || []).filter(Boolean);
  const vtoTxt = vto ? `el ${vto}${dias != null ? (dias >= 0 ? ` (faltan ${dias} días)` : ` (ya venció hace ${-dias} días)`) : ""}` : "[fecha de vencimiento]";

  const nota = t => `<div class="gv-nota"><b>Para vos (no leer):</b> ${t}</div>`;
  const decir = t => `<p class="gv-decir">«${t}»</p>`;
  const ul = arr => `<ul>${arr.map(x => `<li>${x}</li>`).join("")}</ul>`;
  const S = [];

  S.push({
    id: "prep", titulo: "Antes de llamar", tiempo: "2 min",
    html: ul([
      `<b>Marca:</b> ${gvEsc(marca)}${actas.length ? ` · acta${actas.length > 1 ? "s" : ""} ${gvEsc(actas.join(", "))}` : ""}`,
      `<b>Vence:</b> ${gvEsc(vtoTxt)}`,
      `<b>Qué objeta:</b> ${gvEsc(rx.que_objeta || arts.join(", ") || "—")}`,
      `<b>Chances:</b> ${gvEsc(ch.nivel || "—")}${ch.motivo ? ` — ${gvEsc(ch.motivo)}` : ""}`,
      `<b>Poder:</b> ${sinAgente ? "tramitó sin agente: hay que pedirle el poder" : gvEsc(mc.agente || "revisar")}`,
    ]) + nota("los antecedentes y la estrategia no se cuentan en la llamada: es lo que se entrega en el informe avanzado."),
  });

  S.push({
    id: "apertura", titulo: "1. Apertura", tiempo: "1 min",
    html: decir(`Hola${nombre ? " " + gvEsc(nombre) : ""}, te llamo de Smarties; trabajo con Pamela Guzzardi, agente de la propiedad industrial. El INPI dejó una observación en tu solicitud de ${gvEsc(marca)}. No es un rechazo: es un pedido de explicación, y tiene plazo. Te cuento qué es, qué opciones tenés y cómo te podemos ayudar.`),
  });

  S.push({
    id: "vista", titulo: "2. Qué es una vista", tiempo: "2 min",
    html: decir("El INPI revisó tu marca y, antes de decidir, te da la oportunidad de responder.")
      + ul([
        "Se contesta con un escrito formal en el expediente. Un mail al INPI no sirve.",
        "Si no se contesta a tiempo, la solicitud se deniega y se pierde lo pagado en esa presentación.",
        `<b>Plazo:</b> vence ${gvEsc(vtoTxt)}. Se puede extender, pagando un arancel al INPI.`,
      ]),
  });

  S.push({
    id: "vimos", titulo: "3. Lo que vimos", tiempo: "3 min",
    html: decir(`En tu caso, ${gvMotivo(arts)}.`)
      + decir(`${chances.txt.charAt(0).toUpperCase() + chances.txt.slice(1)}.`)
      + nota(`artículo invocado: ${gvEsc(arts.join(", ") || "—")}. No des los antecedentes ni cuántas marcas se rechazaron: eso va en el informe.`),
  });

  S.push({
    id: "caminos", titulo: "4. Los dos caminos", tiempo: "3 min",
    html: `<div class="gv-camino"><b>A) Contestar la vista</b> y defender esta solicitud. Conserva la fecha de presentación y lo ya pagado, pero depende de que haya argumentos sólidos.</div>
      <div class="gv-camino"><b>B) Registrar una marca nueva</b>, ajustada para que no tenga el problema que marca el INPI. Arranca de cero, pero con más chances de llegar al registro.</div>`
      + decir("Cuál te conviene depende del análisis, no de una opinión rápida. Por eso no te recomiendo ninguno sin ver el caso a fondo.")
      + (sugerido ? nota(`el análisis sugiere «${gvEsc(sugerido.titulo || "")}». No lo adelantes como decisión: lo confirma el informe.`) : ""),
  });

  S.push({
    id: "informe", titulo: "5. El informe avanzado", tiempo: "3 min",
    html: decir("Antes de que gastes en contestar o en una marca nueva, te proponemos un informe avanzado:")
      + ul([
        "revisamos cómo resolvió el INPI casos parecidos;",
        "medimos las chances reales;",
        "te decimos cuál de los dos caminos conviene.",
      ])
      + `<p class="gv-precio">Cuesta <b>${GV_PRECIOS.informe}</b> y se descuenta del servicio que elijas después:</p>`
      + ul([
        `si conviene contestar, la respuesta queda en <b>${GV_PRECIOS.respuesta}</b> en total;`,
        `si conviene una marca nueva, <b>${GV_PRECIOS.marcaNueva}</b>.`,
      ])
      + decir("Es decir, si avanzás con alguno de los dos, el informe no es un costo extra."),
  });

  if (chances.dificil) {
    S.push({
      id: "transparente", titulo: "Caso complicado: sé transparente", tiempo: "1 min",
      html: decir("Te adelanto que el camino más probable es una marca nueva. El informe sirve para confirmarlo y para armar una versión que sí pueda pasar.")
        + nota("con chances bajas no conviene vender la respuesta como si fuera a salir. La transparencia sostiene la confianza y el informe sigue teniendo valor."),
    });
  }

  S.push({
    id: "cierre", titulo: "6. Cierre", tiempo: "2 min",
    html: ul([
      `Para arrancar: pago del informe${sinAgente ? " y los datos para el poder (tramitó sin agente: Pame necesita el poder para contestar)" : ""}.`,
      `Fecha de entrega del informe, con margen antes del ${gvEsc(vto || "vencimiento")}.`,
    ]) + (preguntas.length ? `<h4>Preguntas para hacerle</h4>${ul(preguntas.map(gvEsc))}` : ""),
  });

  S.push({
    id: "objeciones", titulo: "Objeciones frecuentes", tiempo: "",
    html: `<dl class="gv-obj">
      <dt>«¿Por qué no contestan directamente?»</dt><dd>Porque si las chances son bajas, gastarías ${GV_PRECIOS.respuesta} para que te la denieguen igual. El informe te evita ese riesgo.</dd>
      <dt>«¿Me asegurás que sale?»</dt><dd>Nadie puede asegurarlo: decide el INPI. Lo que sí hacemos es decirte con fundamento qué camino tiene más chances.</dd>
      <dt>«Lo pienso.»</dt><dd>Dale. Tené en cuenta que el plazo vence ${gvEsc(vto ? "el " + vto : "pronto")} y el informe lleva unos días. Si querés, lo dejamos agendado.</dd>
      <dt>«Contesto yo solo.»</dt><dd>Podés, pero tiene que ser un escrito formal en el expediente y con argumentos. Un mail no sirve.</dd>
    </dl>`,
  });

  const msg = `Hola${nombre ? " " + nombre : ""}, ¿cómo estás? Te escribo de Smarties, trabajo con Pamela Guzzardi, agente de la propiedad industrial. El INPI dejó una observación en tu marca ${marca}${vto ? " y tiene plazo hasta el " + vto : ""}. ¿Tenés 15 minutos [hoy/mañana] para una llamada? Te explico qué significa y qué opciones tenés.`;
  S.push({
    id: "whatsapp", titulo: "Mensaje para agendar (WhatsApp)", tiempo: "",
    html: `<div class="gv-msg" id="gv-msg">${gvEsc(msg)}</div><button type="button" class="cl-btn sec mini" data-gv-copiar="msg">⧉ Copiar mensaje</button>`,
    copiar: msg,
  });
  return S;
}

// Abre el cuadro del guion. Por defecto arma el de vistas; el de oposiciones pasa su propio generador (goSecciones).
function gvAbrir(r, generador) {
  let modal = document.getElementById("gv-modal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "gv-modal"; modal.className = "gv-modal";
    modal.innerHTML = `<div class="gv-dialogo" role="dialog" aria-modal="true" aria-labelledby="gv-titulo">
      <div class="gv-cab"><h3 id="gv-titulo">🎤 Guion de la reunión</h3><button type="button" class="gv-cerrar" aria-label="Cerrar">&times;</button></div>
      <nav class="gv-indice" id="gv-indice"></nav>
      <div class="gv-cuerpo" id="gv-cuerpo"></div>
      <div class="gv-pie"><span class="gv-estado" id="gv-estado"></span>
        <button type="button" class="cl-btn sec" data-gv-copiar="todo">⧉ Copiar todo</button>
        <button type="button" class="cl-btn" data-gv-cerrar>Cerrar</button></div>
    </div>`;
    document.body.appendChild(modal);
    const cerrar = () => modal.classList.remove("abierto");
    modal.addEventListener("click", ev => { if (ev.target === modal || ev.target.closest(".gv-cerrar,[data-gv-cerrar]")) cerrar(); });
    document.addEventListener("keydown", ev => { if (ev.key === "Escape" && modal.classList.contains("abierto")) cerrar(); });
  }
  const secciones = (typeof generador === "function" ? generador : gvSecciones)(r);
  const cuerpo = modal.querySelector("#gv-cuerpo");
  modal.querySelector("#gv-titulo").textContent = `🎤 Guion de la reunión · ${(r.datos?.marca_cliente?.denominacion) || r.marca || ""}`;
  modal.querySelector("#gv-indice").innerHTML = secciones.map(s => `<a href="#gv-${s.id}" data-gv-ir="${s.id}">${gvEsc(s.titulo)}</a>`).join("");
  cuerpo.innerHTML = secciones.map(s => `<section class="gv-sec" id="gv-${s.id}">
      <h4 class="gv-sec-tit">${gvEsc(s.titulo)}${s.tiempo ? `<span class="gv-tiempo">${gvEsc(s.tiempo)}</span>` : ""}</h4>${s.html}</section>`).join("");
  const estado = modal.querySelector("#gv-estado");
  const copiar = async (txt, ok) => {
    try { await navigator.clipboard.writeText(txt); estado.textContent = ok; }
    catch (e) { prompt("Copiá el texto:", txt); }
    setTimeout(() => { estado.textContent = ""; }, 2500);
  };
  modal.querySelectorAll("[data-gv-ir]").forEach(a => a.onclick = ev => {
    ev.preventDefault();
    const sec = cuerpo.querySelector("#gv-" + a.dataset.gvIr);
    if (sec) cuerpo.scrollTo({ top: sec.offsetTop - cuerpo.offsetTop, behavior: "smooth" });
  });
  modal.querySelectorAll("[data-gv-copiar]").forEach(b => b.onclick = () => {
    if (b.dataset.gvCopiar === "msg") return copiar(secciones.find(s => s.id === "whatsapp").copiar, "✓ Mensaje copiado");
    const txt = secciones.map(s => `${s.titulo.toUpperCase()}\n${(s.copiar || cuerpo.querySelector("#gv-" + s.id).innerText.split("\n").slice(1).join("\n")).trim()}`).join("\n\n");
    copiar(txt, "✓ Guion copiado");
  });
  cuerpo.scrollTop = 0;
  modal.classList.add("abierto");
}
