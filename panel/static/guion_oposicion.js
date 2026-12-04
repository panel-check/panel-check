/* Guion de la reunión con el cliente para un Informe Oposición IA (04/12/2026).
 * Botón «🎤 Leer guion» en /informes/ID (informes de oposición). Reutiliza el cuadro y las funciones de
 * guion_vista.js (gvAbrir, gvEsc, gvNombre, gvFecha, gvDias): solo cambian las secciones y los precios.
 * El objetivo de la llamada: dar la info básica y vender el informe avanzado, que dice si conviene
 * negociar con el oponente o cambiar de nombre / registrar una marca nueva. */

// Precios de referencia (diciembre 2026). Si cambian, se actualizan acá.
const GO_PRECIOS = {
  informe: "$80.000",            // informe avanzado, por oposición (se descuenta del servicio elegido)
  negociar: "$350.000",          // negociación, por oposición (incluye hasta 3 hs profesionales)
  marcaNueva: "$180.000 + tasas del INPI por clase",
  desistir: "$90.000",           // desistir de cada acta
};

function goChances(nivel) {
  const n = String(nivel || "").toLowerCase();
  if (/^(muy bajas|bajas)$/.test(n)) return { txt: "en una primera mirada, el caso viene complicado: el oponente tiene registros anteriores y bastante parecidos", dificil: true };
  if (/^(bajas a medias|medias)$/.test(n)) return { txt: "en una primera mirada, hay argumentos, pero no es un caso fácil", dificil: false };
  if (n) return { txt: "en una primera mirada, hay buenos argumentos para defender tu marca", dificil: false };
  return { txt: "hay que analizarlo a fondo para saber qué tan defendible es", dificil: false };
}

// Arma el guion como lista de secciones { id, titulo, tiempo, html, copiar? } (misma forma que gvSecciones).
function goSecciones(r) {
  const d = r.datos || {}, mc = d.marca_cliente || {}, rx = d.resumen_express || {};
  const ops = (Array.isArray(d.oposiciones) ? d.oposiciones : []).filter(o => o && typeof o === "object");
  const pcs = (Array.isArray(d.para_cliente) ? d.para_cliente : []).filter(p => p && typeof p === "object");
  const ch = typeof d.chances === "string" ? { nivel: d.chances } : (d.chances || {});
  const orden = f => String(f || "").split("/").reverse().join("");
  const primera = campo => ops.map(o => o[campo]).filter(Boolean).sort((a, b) => orden(a).localeCompare(orden(b)))[0] || "";
  const vto = primera("vencimiento_negociacion");
  // Solo cuenta como notificada si es real: una fecha «esperada» es una estimación.
  const reales = ops.filter(o => o.fecha_notificacion && o.notificacion !== "esperada");
  const notif = reales.map(o => o.fecha_notificacion).sort((a, b) => orden(a).localeCompare(orden(b)))[0] || "";
  const notifEsperada = primera("fecha_notificacion");
  const esperada = !notif;
  const dias = gvDias(gvFecha(vto));
  const actas = [...new Set(ops.map(o => o.acta_cliente).filter(Boolean))];
  const oponentes = [...new Set(ops.map(o => o.oponente).filter(Boolean))];
  const oponente = oponentes.join(" y ") || "una empresa";
  const marca = mc.denominacion || r.marca || "tu marca";
  const nombre = gvNombre(mc.titular || r.cliente_nombre || r.lead_nombre);
  const sinAgente = /sin agente|particular|representaci[oó]n 0/i.test(String(mc.agente || ""));
  const chances = goChances(ch.nivel);
  const sugerido = (d.caminos || []).find(c => c && typeof c === "object" && c.recomendado);
  const preguntas = (d.preguntas_cliente || []).filter(Boolean);
  const plural = ops.length > 1;
  const notifTxt = notif ? `notificada el ${notif}` : `todavía sin notificar${notifEsperada ? ` (se espera el ${notifEsperada})` : ""}`;
  const vtoTxt = vto
    ? `${esperada ? "estimado " : ""}el ${vto}${dias != null ? (dias >= 0 ? ` (faltan ${dias} días)` : ` (ya venció hace ${-dias} días)`) : ""}`
    : "[fecha de vencimiento]";

  const nota = t => `<div class="gv-nota"><b>Para vos (no leer):</b> ${t}</div>`;
  const decir = t => `<p class="gv-decir">«${t}»</p>`;
  const ul = arr => `<ul>${arr.map(x => `<li>${x}</li>`).join("")}</ul>`;
  const S = [];

  S.push({
    id: "prep", titulo: "Antes de llamar", tiempo: "2 min",
    html: ul([
      `<b>Marca:</b> ${gvEsc(marca)}${actas.length ? ` · acta${actas.length > 1 ? "s" : ""} ${gvEsc(actas.join(", "))}` : ""}`,
      `<b>Titular:</b> ${gvEsc(mc.titular || "—")} (el INPI guarda el nombre como apellido + nombre: confirmá cómo saludarlo)`,
      `<b>Oponente:</b> ${gvEsc(oponente)}`,
      `<b>Qué cita:</b> ${gvEsc(rx.que_cita || "—")}`,
      `<b>Plazos:</b> ${gvEsc(notifTxt)}; los 3 meses para negociar vencen ${gvEsc(vtoTxt)}`,
      `<b>Chances:</b> ${gvEsc(ch.nivel || "—")}${ch.motivo ? ` — ${gvEsc(ch.motivo)}` : ""}`,
      `<b>Poder:</b> ${sinAgente ? "tramitó sin agente: hay que pedirle el poder (el INPI exige agente matriculado una vez notificada la oposición)" : gvEsc(mc.agente || "revisar")}`,
    ]) + nota("los antecedentes y la estrategia no se cuentan en la llamada: es lo que se entrega en el informe avanzado."),
  });

  S.push({
    id: "apertura", titulo: "1. Apertura", tiempo: "1 min",
    html: decir(`Hola${nombre ? " " + gvEsc(nombre) : ""}, te llamo de Smarties; trabajo con Pamela Guzzardi, agente de la propiedad industrial. ${gvEsc(oponente === "una empresa" ? "Una empresa" : oponente)} se opuso al registro de ${gvEsc(marca)}. No es un rechazo: es un reclamo de un tercero, y tiene plazo. Te cuento qué es, qué opciones tenés y cómo te podemos ayudar.`),
  });

  S.push({
    id: "oposicion", titulo: "2. Qué es una oposición", tiempo: "2 min",
    html: decir("Antes de dar una marca, el INPI la publica y quien se sienta afectado tiene 30 días para oponerse. No significa que te la rechacen: abre una etapa en la que se puede negociar.")
      + ul([
        `<b>Notificación:</b> el INPI se la notifica al titular por el portal de trámites, no por mail. ${notif ? `A vos te la notificaron el ${gvEsc(notif)}.` : `Todavía no te la notificaron${notifEsperada ? `: se espera para el ${gvEsc(notifEsperada)}` : ": suele tardar unas semanas"}.`}`,
        `<b>3 meses para negociar</b> desde esa notificación (retiro, coexistencia o carta compromiso)${vto ? `; hoy vencerían ${gvEsc(vtoTxt)}` : ""}.`,
        "Si no hay acuerdo, el INPI le pide al oponente que confirme que mantiene la oposición y pague una tasa (15 días hábiles). Si la mantiene, se abre una instancia administrativa, más larga y mucho más cara.",
      ]),
  });

  const coinc = pcs.map(p => `${gvEsc(p.coinciden || "")}${p.explicacion ? ` — ${gvEsc(p.explicacion)}` : ""}`).filter(Boolean);
  S.push({
    id: "vimos", titulo: "3. Lo que vimos", tiempo: "3 min",
    html: decir(`${gvEsc(oponente === "una empresa" ? "La empresa" : oponente)} ${plural ? "tienen" : "tiene"} registros anteriores${rx.que_cita ? ` (${gvEsc(rx.que_cita)})` : ""} y dice que tu marca se parece y podría confundir al público.`)
      + (pcs.length ? decir(`Por lo que vimos, ${pcs.map(p => p.oponente_se_dedica ? gvEsc(p.oponente_se_dedica) : "").filter(Boolean)[0] || "el oponente trabaja en un rubro que hay que comparar con el tuyo"}. ${pcs.map(p => p.cliente_se_dedica ? "Vos, en cambio: " + gvEsc(String(p.cliente_se_dedica).replace(/\.\s*$/, "")) + "." : "").filter(Boolean)[0] || ""}`.trim()) : "")
      + decir(`${chances.txt.charAt(0).toUpperCase() + chances.txt.slice(1)}.`)
      + nota(`¿coinciden los rubros? ${coinc.join(" | ") || "—"}. No des los números de acta del oponente ni los antecedentes: eso va en el informe.`),
  });

  S.push({
    id: "caminos", titulo: "4. Los caminos", tiempo: "3 min",
    html: `<div class="gv-camino"><b>A) Negociar con el oponente</b> una coexistencia o carta compromiso: vos limitás lo que pediste y te comprometés a cómo usar la marca. Conserva la fecha de presentación, pero depende de que el oponente acepte.</div>
      <div class="gv-camino"><b>B) Cambiar de nombre / registrar una marca nueva</b>, que no tenga el problema. Arranca de cero, pero es lo más seguro.</div>
      <div class="gv-camino"><b>C) Esperar a ver si el oponente mantiene la oposición</b> después de los 3 meses. No cuesta, pero se pierde tiempo de negociación.</div>`
      + decir("Cuál te conviene depende del análisis, no de una opinión rápida. Por eso no te recomiendo ninguno sin ver el caso a fondo.")
      + (sugerido ? nota(`el análisis sugiere «${gvEsc(sugerido.titulo || "")}». No lo adelantes como decisión: lo confirma el informe.`) : ""),
  });

  S.push({
    id: "informe", titulo: "5. El informe avanzado", tiempo: "3 min",
    html: decir("Antes de que gastes en negociar o en una marca nueva, te proponemos un informe avanzado:")
      + ul([
        "revisamos cómo resolvió el INPI casos parecidos;",
        "medimos las chances reales;",
        "te decimos qué camino conviene.",
      ])
      + `<p class="gv-precio">Cuesta <b>${GO_PRECIOS.informe}</b> por oposición y se descuenta del servicio que elijas después:</p>`
      + ul([
        `si conviene negociar, <b>${GO_PRECIOS.negociar}</b> por oposición en total (incluye hasta 3 horas profesionales);`,
        `si conviene una marca nueva, <b>${GO_PRECIOS.marcaNueva}</b>.`,
      ])
      + decir("Es decir, si avanzás con alguno de los dos, el informe no es un costo extra.")
      + nota(`desistir de cada acta: ${GO_PRECIOS.desistir}. No lo adelantes salvo que lo pregunten.`),
  });

  if (chances.dificil) {
    S.push({
      id: "transparente", titulo: "Caso complicado: sé transparente", tiempo: "1 min",
      html: decir("Te adelanto que no es un caso fácil: el oponente es anterior y tiene registros parecidos. El informe sirve para ver si hay una forma de negociar o si conviene un nombre nuevo, antes de que gastes más.")
        + nota("con chances bajas no conviene vender la negociación como si fuera a salir. La transparencia sostiene la confianza y el informe sigue teniendo valor."),
    });
  }

  S.push({
    id: "cierre", titulo: "6. Cierre", tiempo: "2 min",
    html: ul([
      `Para arrancar: pago del informe (transferencia inicial del 50% si avanzan)${sinAgente ? " y los datos para el poder (tramitó sin agente: el INPI exige agente matriculado desde la notificación)" : ""}.`,
      `Entrega del informe 7 a 10 días después del pago, con margen antes del ${gvEsc(vto || "vencimiento de los 3 meses")}.`,
      "Pedirle que no siga contestando solo al oponente ni a su estudio sin hablar con nosotros.",
    ]) + (preguntas.length ? `<h4>Preguntas para hacerle</h4>${ul(preguntas.map(gvEsc))}` : ""),
  });

  S.push({
    id: "objeciones", titulo: "Objeciones frecuentes", tiempo: "",
    html: `<dl class="gv-obj">
      <dt>«¿Por qué no contestan directamente?»</dt><dd>Porque todavía no hay nada que contestar: primero hay que decidir si conviene negociar o cambiar de nombre. El informe evita que gastes en el camino equivocado.</dd>
      <dt>«¿Me asegurás que sale?»</dt><dd>Nadie puede asegurarlo: depende del oponente y del INPI. Lo que sí hacemos es decirte con fundamento qué camino tiene más chances.</dd>
      <dt>«Lo pienso.»</dt><dd>Dale. Tené en cuenta que los 3 meses vencen ${gvEsc(vto ? "el " + vto : "pronto")} y el informe lleva unos días. Si querés, lo dejamos agendado.</dd>
      <dt>«Contesto yo solo.»</dt><dd>Podés, pero lo que digas puede condicionar la negociación y el INPI te va a exigir un agente matriculado. Mejor encararlo con una estrategia.</dd>
    </dl>`,
  });

  const msg = `Hola${nombre ? " " + nombre : ""}, ¿cómo estás? Te escribo de Smarties, trabajo con Pamela Guzzardi, agente de la propiedad industrial. ${oponentes.length ? oponente : "Una empresa"} se opuso al registro de tu marca ${marca}${vto ? " y hay plazos para actuar (los 3 meses para negociar vencen el " + vto + ")" : ""}. ¿Tenés 15 minutos [hoy/mañana] para una llamada? Te explico qué significa y qué opciones tenés.`;
  S.push({
    id: "whatsapp", titulo: "Mensaje para agendar (WhatsApp)", tiempo: "",
    html: `<div class="gv-msg" id="gv-msg">${gvEsc(msg)}</div><button type="button" class="cl-btn sec mini" data-gv-copiar="msg">⧉ Copiar mensaje</button>`,
    copiar: msg,
  });
  return S;
}
