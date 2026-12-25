const GITHUB_ACTIONS_URL = "https://github.com/macacooss/sportsbetting/actions";
const AUTO_REFRESH_MS = 5 * 60 * 1000;

let state = {
  datos: null,
  historial: null,
  activeTab: "fuentes",
};

const SPORT_META = {
  futbol: {
    titulo: "Fútbol",
    desc: "LaLiga ★ · Champions League ★ · Premier League · Europa League",
    heroClass: "hero-futbol",
    img: "./img/futbol.jpg",
  },
  americano: {
    titulo: "Fútbol americano",
    desc: "NFL ★ · NCAA",
    heroClass: "hero-americano",
    img: "./img/nfl.jpg",
  },
  balonmano: {
    titulo: "Balonmano",
    desc: "EHF Champions League ★ · Bundesliga · Liga Asobal",
    heroClass: "hero-balonmano",
    img: "./img/balonmano.jpg",
  },
};

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeUrl(url) {
  if (!url) return "";
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch {
    return "";
  }
}

function getHeroImg(key) {
  try {
    const custom = localStorage.getItem(`sb_hero_img_${key}`);
    if (custom && custom.startsWith("data:image/")) return { src: custom, isCustom: true };
  } catch {
    // localStorage no disponible
  }
  return { src: SPORT_META[key].img, isCustom: false };
}

function fmtNum(v, dec = 2) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return Number(v).toLocaleString("es-ES", {
    minimumFractionDigits: dec,
    maximumFractionDigits: dec,
  });
}

function fmtPct(v, signed = false) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const pct = Number(v) * 100;
  const sign = signed && pct > 0 ? "+" : "";
  return `${sign}${pct.toLocaleString("es-ES", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })}%`;
}

function fmtFecha(iso) {
  if (!iso || iso === "pendiente") return "Pendiente de primera ejecución";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return esc(iso);
  return d.toLocaleString("es-ES", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function estadoBadge(estado) {
  const map = {
    Recomendada: "badge-ok",
    Acertada: "badge-ok",
    Conectada: "badge-ok",
    "Sin cuota": "badge-info",
    Pendiente: "badge-info",
    "No apostar": "badge-neutral",
    Nula: "badge-neutral",
    "Sin datos": "badge-warn",
    "Sin verificar": "badge-warn",
    "Anomalía >25%": "badge-warn",
    "Valor bajo": "badge-neutral",
    "Sin ventaja": "badge-neutral",
    Fallada: "badge-bad",
    Error: "badge-bad",
    "Por conectar": "badge-warn",
  };
  return `<span class="badge ${map[estado] || "badge-neutral"}">${esc(estado)}</span>`;
}

async function cargarDatos() {
  const bust = `?t=${Date.now()}`;
  const updatedEl = document.getElementById("last-updated");
  try {
    const [resDatos, resHist] = await Promise.all([
      fetch(`./datos.json${bust}`, { cache: "no-store" }),
      fetch(`./historial.json${bust}`, { cache: "no-store" }),
    ]);
    if (!resDatos.ok) throw new Error(`datos.json HTTP ${resDatos.status}`);
    if (!resHist.ok) throw new Error(`historial.json HTTP ${resHist.status}`);

    state.datos = await resDatos.json();
    state.historial = await resHist.json();

    updatedEl.textContent = `Actualizado: ${fmtFecha(state.datos.ultima_actualizacion)}`;
    document.getElementById("demo-badge").classList.toggle("hidden", !state.datos.modo_demo);
    renderTodo();
  } catch (err) {
    updatedEl.textContent = "Error al cargar los archivos JSON";
    document.getElementById("panel-fuentes").innerHTML = `
      <div class="callout callout-warn">
        <strong>No se pudieron cargar los datos.</strong>
        <p class="muted" style="margin:6px 0 0">Asegúrate de haber creado <code>datos.json</code> e <code>historial.json</code> junto a <code>index.html</code>. Detalle: ${esc(err.message)}</p>
      </div>`;
  }
}

function renderTodo() {
  renderFuentes();
  renderDeporte("futbol");
  renderDeporte("americano");
  renderDeporte("balonmano");
  renderResultados();
}

function renderFuentes() {
  const panel = document.getElementById("panel-fuentes");
  const datos = state.datos;
  if (!datos) return;

  const cfg = datos.config || { min_ev_pct: 2, max_ev_pct: 25, max_recomendadas: 5 };
  const fuentes = datos.fuentes || [];

  const avisoDemo = datos.modo_demo
    ? `<div class="callout callout-warn">
        <strong>Modo demostración activo.</strong>
        <p class="muted" style="margin:6px 0 0">Las cifras actuales son ejemplos generados por <code>actualizar.py</code> para probar los 3 deportes, las 9 ligas y el motor +EV. Cuando añadas tus API keys en <strong>Settings → Secrets and variables → Actions</strong> y conectes los <em>endpoints</em> reales en <code>obtener_datos_reales()</code>, la web pasará a datos en directo automáticamente.</p>
      </div>`
    : "";

  const filas = fuentes
    .map(
      (f) => `
      <tr>
        <td><strong>${esc(f.nombre)}</strong></td>
        <td>${esc(f.tipo)}</td>
        <td>${esc(f.cobertura)}</td>
        <td>${estadoBadge(f.estado)}</td>
        <td><code>${esc(f.variable_entorno || "—")}</code></td>
        <td class="muted">${esc(f.nota || "")}</td>
      </tr>`
    )
    .join("");

  panel.innerHTML = `
    ${avisoDemo}
    <div class="card">
      <div class="section-head" style="margin-top:0">
        <h3>Origen de estadísticas y cuotas</h3>
        <span class="badge badge-info">Automatizado con GitHub Actions</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Proveedor</th><th>Tipo</th><th>Cobertura prevista</th><th>Estado</th><th>Secret</th><th>Notas</th>
            </tr>
          </thead>
          <tbody>
            ${filas || '<tr><td colspan="6" class="muted">Sin fuentes todavía. Ejecuta el workflow en la pestaña Actions de GitHub.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <h3 style="margin-top:0">Cómo calcula el motor la mejor cuota (+EV)</h3>
      <ul style="margin:0; padding-left:20px; color:#cbd5e1">
        <li><strong>Probabilidad implícita:</strong> <code>1 / cuota decimal</code>.</li>
        <li><strong>Valor esperado (+EV):</strong> <code>prob. acierto × (cuota − 1) − prob. fallo</code> (contempla devolución/<em>push</em> en hándicaps y totales enteros).</li>
        <li><strong>Filtro de seguridad:</strong> solo recomienda apuestas entre <strong>+${fmtNum(cfg.min_ev_pct, 1)}%</strong> y <strong>+${fmtNum(cfg.max_ev_pct, 1)}%</strong> de EV; por encima del 25% se descartan como posible anomalía del modelo.</li>
        <li><strong>Top por deporte:</strong> máximo <strong>1 apuesta por partido</strong> y tope de <strong>${esc(cfg.max_recomendadas)}</strong> apuestas recomendadas (con 1 partido sale 1, con 2 salen 2... hasta 5).</li>
        <li><strong>Datos faltantes:</strong> los mercados sin estadísticas o cuotas reales (córners, tarjetas, props de jugadores, etc.) se marcan como <em>Sin datos</em>.</li>
      </ul>
    </div>
  `;
}

function renderHero(key) {
  const meta = SPORT_META[key];
  const img = getHeroImg(key);
  return `
    <div class="hero ${meta.heroClass}">
      <img src="${esc(img.src)}" alt="${esc(meta.titulo)}" onerror="this.style.display='none'" />
      <div class="hero-content">
        <div>
          <h2>${esc(meta.titulo)}</h2>
          <p>${esc(meta.desc)}</p>
        </div>
        <div class="hero-actions">
          <label class="btn-hero">
            Poner mi foto
            <input type="file" accept="image/*" class="hidden" data-photo-sport="${key}" />
          </label>
          ${img.isCustom ? `<button type="button" class="btn-hero" data-reset-photo="${key}">Quitar foto</button>` : ""}
        </div>
      </div>
    </div>`;
}

function renderDeporte(key) {
  const panel = document.getElementById(`panel-${key}`);
  const sportData = state.datos?.deportes?.[key];

  if (!sportData || (!sportData.partidos?.length && state.datos?.ultima_actualizacion === "pendiente")) {
    panel.innerHTML = `
      ${renderHero(key)}
      <div class="callout">
        <strong>Esperando la primera actualización.</strong>
        <p class="muted" style="margin:6px 0 0">Ve a la pestaña <strong>Actions</strong> de tu repositorio en GitHub y pulsa <em>Run workflow</em> en <strong>Actualizar datos SportsBetting</strong>.</p>
      </div>`;
    enlazarFotosHero(panel);
    return;
  }

  const recs = (sportData.recomendadas || []).slice(0, 5);
  const partidos = [...(sportData.partidos || [])].sort((a, b) => {
    if (Boolean(b.destacada) !== Boolean(a.destacada)) return b.destacada ? 1 : -1;
    return String(a.fecha_utc || "").localeCompare(String(b.fecha_utc || ""));
  });

  const recsHtml = recs.length
    ? recs
        .map(
          (r) => `
          <article class="card rec-card ${r.cuota ? "" : "candidate"}">
            <div style="display:flex; justify-content:space-between; gap:8px; align-items:center">
              <span class="muted">${r.destacada ? '<span class="star">★</span> ' : ""}${esc(r.liga)}</span>
              ${estadoBadge(r.cuota ? "Recomendada" : "Sin cuota")}
            </div>
            <p class="rec-title">${esc(r.local)} vs ${esc(r.visitante)}</p>
            <div class="rec-pick">${esc(r.mercado)} — ${esc(r.seleccion)}</div>
            <div class="metrics-row">
              <div>
                <span class="metric-val">${r.cuota ? fmtNum(r.cuota) : `≥ ${fmtNum(r.cuota_minima)}`}</span>
                <span class="metric-lbl">${r.cuota ? "Cuota" : "Cuota mín."}</span>
              </div>
              <div>
                <span class="metric-val">${fmtPct(r.prob_estimada)}</span>
                <span class="metric-lbl">Prob. real</span>
              </div>
              <div>
                <span class="metric-val">${r.prob_implicita ? fmtPct(r.prob_implicita) : "—"}</span>
                <span class="metric-lbl">Implícita</span>
              </div>
              <div>
                <span class="metric-val ${r.ev > 0 ? "ev-pos" : ""}">${r.ev !== null && r.ev !== undefined ? fmtPct(r.ev, true) : "—"}</span>
                <span class="metric-lbl">EV</span>
              </div>
            </div>
            <p class="muted" style="margin:2px 0 0">${esc(r.motivo)}</p>
          </article>`
        )
        .join("")
    : `<div class="callout"><strong>No hay apuestas recomendadas con +EV válido ahora mismo.</strong> <span class="muted">Ninguna cuota disponible supera el filtro mínimo de ventaja.</span></div>`;

  const partidosHtml = partidos
    .map((p) => {
      const statsRows = (p.estadisticas_resumen || [])
        .map((s) => `<tr><td>${esc(s.label)}</td><td>${esc(s.local)}</td><td>${esc(s.visitante)}</td></tr>`)
        .join("");

      const jugadoresRows = (p.jugadores || [])
        .map(
          (j) => `
          <tr>
            <td>${esc(j.nombre)}</td>
            <td>${esc(j.equipo)}</td>
            <td>${esc(j.metrica)}: <strong>${esc(j.valor)}</strong></td>
            <td>${j.linea !== null && j.linea !== undefined ? esc(j.linea) : "—"}</td>
          </tr>`
        )
        .join("");

      const mercadosHtml = (p.mercados || [])
        .map((m) => {
          const opsRows = (m.opciones || [])
            .map(
              (o) => `
              <tr>
                <td>${esc(o.seleccion)}</td>
                <td>${fmtPct(o.prob_estimada)}</td>
                <td>${o.cuota ? fmtNum(o.cuota) : "—"}</td>
                <td>${o.prob_implicita ? fmtPct(o.prob_implicita) : "—"}</td>
                <td class="${o.ev > 0 ? "ev-pos" : o.ev < 0 ? "ev-neg" : ""}">${o.ev !== null && o.ev !== undefined ? fmtPct(o.ev, true) : "—"}</td>
                <td>${estadoBadge(o.etiqueta)}</td>
              </tr>`
            )
            .join("");

          return `
            <div class="market-block">
              <div class="market-head">
                <strong>${esc(m.nombre)}</strong>
                ${estadoBadge(m.estado === "OK" ? "Conectada" : "Sin datos")}
              </div>
              ${m.nota ? `<p class="muted" style="margin:0 0 6px">${esc(m.nota)}</p>` : ""}
              ${
                m.opciones?.length
                  ? `<div class="table-wrap"><table>
                      <thead><tr><th>Opción</th><th>Prob. real</th><th>Cuota</th><th>Implícita</th><th>EV</th><th>Estado</th></tr></thead>
                      <tbody>${opsRows}</tbody>
                    </table></div>`
                  : `<p class="muted" style="margin:0">Sin datos disponibles para este mercado.</p>`
              }
            </div>`;
        })
        .join("");

      const mejor = p.mejor_apuesta || { estado: "No apostar", motivo: "" };

      return `
        <article class="card">
          <div class="match-header">
            <div>
              <span class="muted">${p.destacada ? '<span class="star">★</span> ' : ""}${esc(p.liga)} · ${fmtFecha(p.fecha_utc)}</span>
              <p class="match-teams">${esc(p.local)} vs ${esc(p.visitante)}</p>
            </div>
            <div>${estadoBadge(mejor.estado)}</div>
          </div>

          <p class="muted" style="margin:0 0 8px">
            <strong>Selección del partido:</strong>
            ${
              mejor.estado === "Recomendada"
                ? `${esc(mejor.mercado)} — <strong>${esc(mejor.seleccion)}</strong> (${fmtNum(mejor.cuota)} · EV ${fmtPct(mejor.ev, true)})`
                : esc(mejor.motivo || "No apostar")
            }
          </p>

          <div class="match-grid">
            <div class="table-wrap">
              <table>
                <thead><tr><th>Estadística</th><th>${esc(p.local)}</th><th>${esc(p.visitante)}</th></tr></thead>
                <tbody>${statsRows || '<tr><td colspan="3" class="muted">Sin medias cargadas.</td></tr>'}</tbody>
              </table>
            </div>
            ${
              jugadoresRows
                ? `<div class="table-wrap">
                    <table>
                      <thead><tr><th>Jugador</th><th>Equipo</th><th>Media</th><th>Línea</th></tr></thead>
                      <tbody>${jugadoresRows}</tbody>
                    </table>
                  </div>`
                : ""
            }
          </div>

          <details class="markets-box">
            <summary>Ver todos los mercados analizados (${(p.mercados || []).length})</summary>
            ${mercadosHtml}
          </details>
        </article>`;
    })
    .join("");

  panel.innerHTML = `
    ${renderHero(key)}
    <div class="section-head">
      <h3>Top apuestas recomendadas (${recs.length} / 5 máx.)</h3>
      <span class="muted">1 apuesta por partido · ordenadas por mayor +EV válido</span>
    </div>
    <div class="grid-recs">${recsHtml}</div>

    <div class="section-head">
      <h3>Todos los partidos analizados (${partidos.length})</h3>
      <span class="muted">Ligas destacadas (<span class="star">★</span>) primero</span>
    </div>
    <div class="match-list">${partidosHtml}</div>
  `;

  enlazarFotosHero(panel);
}

function enlazarFotosHero(panel) {
  panel.querySelectorAll("input[data-photo-sport]").forEach((input) => {
    input.addEventListener("change", () => {
      const key = input.dataset.photoSport;
      const file = input.files?.[0];
      if (!file || !file.type.startsWith("image/")) return;
      if (file.size > 3 * 1024 * 1024) {
        alert("Elige una imagen de menos de 3 MB para poder guardarla en el navegador.");
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        try {
          localStorage.setItem(`sb_hero_img_${key}`, String(reader.result));
          renderDeporte(key);
        } catch {
          alert("No se pudo guardar la foto en el almacenamiento del navegador.");
        }
      };
      reader.readAsDataURL(file);
    });
  });

  panel.querySelectorAll("button[data-reset-photo]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.resetPhoto;
      try {
        localStorage.removeItem(`sb_hero_img_${key}`);
      } catch {
        // Ignorar
      }
      renderDeporte(key);
    });
  });
}

function renderResultados() {
  const panel = document.getElementById("panel-resultados");
  const hist = state.historial;

  const actionsBar = `
    <div class="actions-bar">
      <button id="btn-recargar" class="btn btn-primary">↻ Actualizar resultados y estadísticas</button>
      <a class="btn btn-secondary" href="${safeUrl(GITHUB_ACTIONS_URL) || "#"}" target="_blank" rel="noopener noreferrer">Ejecutar robot en GitHub Actions</a>
      <span class="muted">Última verificación: ${fmtFecha(hist?.ultima_actualizacion)}</span>
    </div>`;

  if (!hist || !hist.resumen) {
    panel.innerHTML = `${actionsBar}<div class="callout"><strong>Sin historial todavía.</strong> <span class="muted">Ejecuta el workflow en GitHub Actions para inicializar <code>historial.json</code>.</span></div>`;
    enlazarBotonRecarga();
    return;
  }

  const rTotal = hist.resumen.total || {};
  const deportesResumen = [
    ["Fútbol", hist.resumen.futbol || {}],
    ["Fútbol americano", hist.resumen.americano || {}],
    ["Balonmano", hist.resumen.balonmano || {}],
    ["TOTAL GLOBAL", rTotal],
  ];

  const tablaResumen = deportesResumen
    .map(
      ([nombre, s]) => `
      <tr>
        <td><strong>${esc(nombre)}</strong></td>
        <td><span class="ev-pos">${esc(s.acertadas ?? 0)}</span></td>
        <td><span class="ev-neg">${esc(s.falladas ?? 0)}</span></td>
        <td>${esc(s.nulas ?? 0)}</td>
        <td>${esc(s.pendientes ?? 0)}</td>
        <td>${esc(s.sin_verificar ?? 0)}</td>
        <td>${s.tasa_acierto_pct !== null && s.tasa_acierto_pct !== undefined ? `${fmtNum(s.tasa_acierto_pct, 1)}%` : "—"}</td>
        <td class="${(s.unidades_netas ?? 0) > 0 ? "ev-pos" : (s.unidades_netas ?? 0) < 0 ? "ev-neg" : ""}">${fmtNum(s.unidades_netas ?? 0, 2)} u</td>
      </tr>`
    )
    .join("");

  const registros = hist.registros || [];
  const filasRegistros = registros
    .map((reg) => {
      const link = safeUrl(reg.fuente_url);
      return `
        <tr>
          <td>${fmtFecha(reg.fecha_utc)}</td>
          <td>${esc(reg.deporte)} · <span class="muted">${esc(reg.liga)}</span></td>
          <td><strong>${esc(reg.local)} vs ${esc(reg.visitante)}</strong></td>
          <td>${esc(reg.mercado)} — ${esc(reg.seleccion)}</td>
          <td>${reg.cuota_prepartido ? fmtNum(reg.cuota_prepartido) : "—"}</td>
          <td>${esc(reg.marcador || "Pendiente")}</td>
          <td>${estadoBadge(reg.estado)}</td>
          <td>${reg.unidades !== null && reg.unidades !== undefined ? `${fmtNum(reg.unidades, 2)} u` : "—"}</td>
          <td>${link ? `<a href="${link}" target="_blank" rel="noopener noreferrer" class="badge badge-info">Fuente</a>` : "—"}</td>
        </tr>`;
    })
    .join("");

  panel.innerHTML = `
    ${actionsBar}
    ${
      hist.modo_demo
        ? `<div class="callout callout-warn"><strong>Historial en modo demo (arranca a cero en aciertos y fallos).</strong> <span class="muted">No inventa un historial previo: registra las apuestas recomendadas como pendientes y las verificará cuando se conecten resultados reales.</span></div>`
        : ""
    }

    <div class="grid-kpis">
      <div class="card kpi-card">
        <span class="muted">Acertadas (total)</span>
        <div class="kpi-val ev-pos">${esc(rTotal.acertadas ?? 0)}</div>
      </div>
      <div class="card kpi-card">
        <span class="muted">Falladas (total)</span>
        <div class="kpi-val ev-neg">${esc(rTotal.falladas ?? 0)}</div>
      </div>
      <div class="card kpi-card">
        <span class="muted">% de acierto</span>
        <div class="kpi-val">${rTotal.tasa_acierto_pct !== null && rTotal.tasa_acierto_pct !== undefined ? `${fmtNum(rTotal.tasa_acierto_pct, 1)}%` : "—"}</div>
      </div>
      <div class="card kpi-card">
        <span class="muted">Balance plano (1u/apuesta)</span>
        <div class="kpi-val ${(rTotal.unidades_netas ?? 0) >= 0 ? "ev-pos" : "ev-neg"}">${fmtNum(rTotal.unidades_netas ?? 0, 2)} u</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:18px">
      <h3 style="margin-top:0">Estadísticas por deporte y suma global</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Bloque</th><th>Acertadas</th><th>Falladas</th><th>Nulas</th>
              <th>Pendientes</th><th>Sin verificar</th><th>% Acierto</th><th>Balance (1u)</th>
            </tr>
          </thead>
          <tbody>${tablaResumen}</tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <h3 style="margin-top:0">Comparativa de apuestas recomendadas vs resultados reales</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Fecha</th><th>Deporte / Liga</th><th>Partido</th><th>Apuesta</th>
              <th>Cuota pre</th><th>Marcador</th><th>Estado</th><th>Balance</th><th>Enlace</th>
            </tr>
          </thead>
          <tbody>
            ${filasRegistros || '<tr><td colspan="9" class="muted">Aún no hay apuestas registradas.</td></tr>'}
          </tbody>
        </table>
      </div>
      <p class="muted" style="margin:10px 0 0">Las apuestas de jugadores (touchdowns, yardas y goleador) quedan como <em>Sin verificar</em> si la API conectada no devuelve estadísticas individuales finales.</p>
    </div>
  `;

  enlazarBotonRecarga();
}

function enlazarBotonRecarga() {
  const btn = document.getElementById("btn-recargar");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "Recargando...";
    await cargarDatos();
    btn.disabled = false;
    btn.textContent = "↻ Actualizar resultados y estadísticas";
  });
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    const target = tab.dataset.tab;
    state.activeTab = target;
    document.querySelectorAll(".tab").forEach((t) => {
      const isAct = t.dataset.tab === target;
      t.classList.toggle("active", isAct);
      t.setAttribute("aria-selected", isAct ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `panel-${target}`);
    });
  });
});

cargarDatos();
setInterval(cargarDatos, AUTO_REFRESH_MS);
