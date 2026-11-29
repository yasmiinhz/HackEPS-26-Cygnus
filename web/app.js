/* Rodi Vision · app móvil (P4)
 *
 * Flujo: matrícula -> 4 flancos (N2) -> 4 bandas (N3) -> vuelta 360 (N5) -> informe (N4).
 * Habla con la API de api/main.py. Si la API no responde, usa datos
 * de prueba con la misma forma que core/schemas.py y lo avisa en un banner.
 *
 * Parámetros de URL:
 *   ?api=http://localhost:8000   API en otro origen (por defecto, el mismo)
 *   ?mock                        forzar datos de prueba
 */

const params = new URLSearchParams(location.search);
const API = (params.get('api') || '').replace(/\/$/, '');
let MOCK = params.has('mock');

const POSICIONES = ['DI', 'DD', 'TI', 'TD'];
const NOMBRE_POS = { DI: 'Delantero izquierdo', DD: 'Delantero derecho', TI: 'Trasero izquierdo', TD: 'Trasero derecho' };
const LIMITE_SEG = 180; // < 3 min por vehículo (requisito de Rodi)

// Tramos de la vuelta guiada. Izquierda = lado del conductor.
// Se envían al backend con su segundo de inicio para que el N5 sepa qué lado se ve en cada momento.
const TRAMOS = [
  { id: 'frontal',               seg: 6, x: 50, y: 8,   txt: 'Frontal: que se vea la matrícula entera' },
  { id: 'esquina_delantera_izq', seg: 4, x: 14, y: 14,  txt: 'Camina hacia el lado del conductor' },
  { id: 'lateral_izquierdo',     seg: 8, x: 10, y: 70,  txt: 'Lateral del conductor: despacio, a 1,5–2 m' },
  { id: 'esquina_trasera_izq',   seg: 4, x: 14, y: 126, txt: 'Gira por la esquina trasera' },
  { id: 'trasera',               seg: 6, x: 50, y: 132, txt: 'Trasera: que se vea la matrícula' },
  { id: 'esquina_trasera_dcha',  seg: 4, x: 86, y: 126, txt: 'Sigue hacia el lado del copiloto' },
  { id: 'lateral_derecho',       seg: 8, x: 90, y: 70,  txt: 'Lateral del copiloto: despacio, a 1,5–2 m' },
  { id: 'esquina_delantera_dcha',seg: 4, x: 86, y: 14,  txt: 'Termina en la esquina delantera. ¡Ya casi!' },
];

// Guía por voz de la vuelta 360: audios pregenerados (tools/generar_voz.py) y, si falta alguno, la voz del navegador
const voz = new Audio();
const FRASES = {};
fetch('audio/frases.json').then(r => r.json()).then(j => Object.assign(FRASES, j)).catch(() => {});

function hablarNavegador(texto) {
  if (!window.speechSynthesis || !texto) return;
  const u = new SpeechSynthesisUtterance(texto);
  u.lang = 'es-ES';
  speechSynthesis.cancel();
  speechSynthesis.speak(u);
}

let cola = [];

function decir(id, respaldo) {
  const texto = FRASES[id] || respaldo;
  cola = [];
  try { window.speechSynthesis?.cancel(); } catch (e) {}
  voz.pause();
  voz.src = `audio/${id}.mp3`;
  voz.play().catch(() => hablarNavegador(texto));
}

// Guía por voz de las bandas: audios de web/audio/ayuda/, en cola (si uno falta, se salta)
const AYUDA = id => `audio/ayuda/${id}.mp3`;
// Qué audios suenan en cada momento (cambia aquí los ficheros si alguno no encaja)
const GUIA_VOZ = {
  flancoCamara: ['03_plantilla'],                         // al abrir la cámara con guía del flanco
  bandasEntrada: ['01_intro'],                            // cada vez que se entra en Bandas
  bandasPrimeraFoto: ['05_moneda', '06_movil', '07_foto'], // una sola vez, antes de la primera foto de banda
};
let explicacionMonedaDada = false;

// Safari solo deja sonar audio si el primer play() sale de un toque: lo desbloqueamos en el primer toque
document.addEventListener('pointerdown', function desbloquear() {
  voz.muted = true;
  voz.src = AYUDA('02_rueda_DI');
  voz.play().then(() => { voz.pause(); voz.muted = false; }).catch(() => { voz.muted = false; });
}, { once: true });
const AUDIO_RUEDA = { DI: '02_rueda_DI', DD: '11_rueda_DD', TI: '12_rueda_TI', TD: '13_rueda_TD' };
const AUDIO_ZONA = { interior: '04_zona_interior', centro: '08_zona_centro', exterior: '09_zona_exterior' };
const ZONAS = ['interior', 'centro', 'exterior'];
const FOTOS_BANDA = {};

function siguienteCola() {
  const src = cola.shift();
  if (!src) return;
  voz.pause();
  voz.src = src;
  voz.play().catch(siguienteCola);
}
voz.addEventListener('ended', siguienteCola);

function reproducirCola(ids) {
  try { window.speechSynthesis?.cancel(); } catch (e) {}
  cola = ids.map(AYUDA);
  siguienteCola();
}

function guiarSiguienteBanda(posActual) {
  let sig = null;
  for (const p of POSICIONES) {
    const z = ZONAS.find(z => !FOTOS_BANDA[p]?.[z]);
    if (z) { sig = { pos: p, zona: z }; break; }
  }
  if (!sig) return reproducirCola(['10_rueda_lista', '15_fin']);
  if (sig.pos === posActual) return reproducirCola([AUDIO_ZONA[sig.zona]]);
  reproducirCola(['10_rueda_lista', AUDIO_RUEDA[sig.pos], AUDIO_ZONA[sig.zona]]);
}

const state = {
  id: null,
  matricula: '',
  t0: null,
  neumaticos: Object.fromEntries(POSICIONES.map(p => [p, { n2: null, n3: null }])),
  ficha: null,
};

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

/* ---------------- API (con datos de prueba si no responde) ---------------- */

function avisoMock(motivo) {
  if (!MOCK) {
    MOCK = true;
    const b = $('#banner');
    b.textContent = `API no disponible (${motivo}): usando datos de prueba.`;
    b.hidden = false;
  }
}

async function api(method, path, body) {
  if (MOCK) return mock(method, path, body);
  const opts = { method };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers = { 'Content-Type': 'application/json' }; }
  try {
    const r = await fetch(API + path, opts);
    if (r.status === 404 && path === '/inspeccion') throw new Error('endpoint no implementado');
    if (!r.ok) throw new Error(`HTTP ${r.status}: ${await r.text()}`);
    return await r.json();
  } catch (e) {
    if (e instanceof TypeError || /no implementado/.test(e.message)) { // red caída o API vacía
      avisoMock(e.message);
      return mock(method, path, body);
    }
    throw e;
  }
}

/* Texto del aviso cuando no se puede abrir la cámara desde la página.
 * Los navegadores solo dan acceso a la cámara (getUserMedia) en un "contexto seguro":
 * páginas servidas por HTTPS o desde localhost. Si se abre por http://IP:puerto
 * (p. ej. desde el móvil en la misma wifi), navigator.mediaDevices no existe.
 * - Sin HTTPS: dice desde qué dirección está abierta y que use una https://.
 * - Con HTTPS: el navegador no soporta la cámara en la página; que pruebe con otro.
 * Se usa en las cámaras de flancos, bandas y vuelta 360, y en el banner del arranque. */
function avisoSinHttps() {
  if (!window.isSecureContext)
    return `La cámara no funciona porque la página está abierta sin HTTPS (${location.origin}). ` +
           'Ábrela con una dirección https://.';
  return 'Este navegador no deja usar la cámara desde la página. Prueba con Chrome o Firefox actualizados.';
}

const espera = ms => new Promise(r => setTimeout(r, ms));

async function mock(method, path, body) {
  await espera(600);
  const m = path.match(/^\/inspeccion\/[^/]+\/(flanco|banda|neumatico|video360|informe|matricula)\/?([A-Z]{2})?/);
  if (path === '/inspeccion') return { id_inspeccion: 'mock-' + Date.now() };
  if (path.endsWith('/informe/enviar')) return { estado: body?.mostrar ? 'borrador' : 'enviado', enviado: !body?.mostrar,
                                                 email: body?.email, adjunto: 'mock.pdf', aviso: null };
  const tipo = m && m[1], pos = m && m[2];
  if (tipo === 'flanco') return {
    nivel: 2, id: `flanco_${pos}`, ancho_mm: 205, perfil_pct: 55, construccion: 'R', construccion_texto: 'radial',
    llanta_pulgadas: 16, indice_carga: 91, carga_max_kg: 615, codigo_velocidad: 'V', velocidad_max_kmh: 240,
    dot: '3423',
    texto_leido: '205/55 R16 91V DOT 4B2X 3423', confianza: 'alta', errores: [],
  };
  if (tipo === 'banda') {
    const base = pos.startsWith('T') ? 2.8 : 4.7;
    const prof = { interior: base, centro: +(base + 0.3).toFixed(1), exterior: +(base - 0.1).toFixed(1) };
    const minima = Math.min(prof.interior, prof.centro, prof.exterior);
    return { nivel: 3, id: `neum_${pos}`, profundidad_mm: prof, minima_mm: minima, estado: estadoSemaforo(minima),
             confianza: 'media', metodo: 'mock', errores: [] };
  }
  if (tipo === 'neumatico') return { ok: true, ...body };
  if (/\/matricula$/.test(path)) return { matricula: body.matricula };
  if (tipo === 'video360') return {
    nivel: 5, id: 'mock', vehiculo: { matricula: state.matricula, modelo: 'Toyota Corolla TS', color: 'Blanco' },
    recorrido: ['frontal', 'lateral_izquierdo', 'trasera', 'lateral_derecho'],
    danos: [
      { n: 1, pieza: 'paragolpes_trasero', posicion: 'esquina_derecha', tipo: 'golpe', descripcion: 'Paragolpes hundido bajo el piloto', confianza: 'alta', estado: 'Confirmado', t_inicio: 22, t_fin: 26, grupo: 1 },
      { n: 2, pieza: 'aleta_trasera_dcha', posicion: null, tipo: 'abolladura', descripcion: 'La deformación sigue por el lateral', confianza: 'media', estado: 'Confirmado', t_inicio: 25, t_fin: 27, grupo: 1 },
      { n: 3, pieza: 'llanta_DD', posicion: 'borde', tipo: 'rozadura', descripcion: 'Posibles rascadas en la llanta', confianza: 'baja', estado: 'Pendiente de verificar', t_inicio: 44, t_fin: 52, grupo: null },
    ],
    sin_danos: ['frontal', 'capo', 'lateral_izquierdo', 'techo', 'lunas'], notas: ['Datos de prueba'], ficha_url: null, errores: [],
  };
  if (tipo === 'informe') return generarInformeLocal();
  throw new Error('mock: ruta desconocida ' + path);
}

/* ---------------- Utilidades ---------------- */

function estadoSemaforo(mm) {
  if (mm == null || isNaN(mm)) return null;
  if (mm < 1.6) return 'ilegal';
  if (mm < 3) return 'cambiar';
  if (mm < 4) return 'planificar';
  return 'correcto';
}

function chip(estado) {
  if (!estado) return '<span class="muted">—</span>';
  const clase = estado.startsWith('Pendiente') ? 'Pendiente' : estado;
  return `<span class="chip ${clase}">${estado}</span>`;
}

function medidaDe(n2) {
  if (!n2 || n2.ancho_mm == null) return '';
  const carga = n2.indice_carga != null && n2.indice_carga_2 != null
    ? `${n2.indice_carga}/${n2.indice_carga_2}` : (n2.indice_carga ?? '');
  return `${n2.ancho_mm}/${n2.perfil_pct ?? '?'} ${n2.construccion ?? ''}${n2.llanta_pulgadas ?? '?'} ${carga}${n2.codigo_velocidad ?? ''}`.trim();
}

function mmss(seg) {
  seg = Math.max(0, Math.floor(seg));
  return `${Math.floor(seg / 60)}:${String(seg % 60).padStart(2, '0')}`;
}

function setEstado(card, texto, clase = '') {
  const s = $('.state', card);
  s.textContent = texto;
  s.className = 'state ' + (clase || 'muted');
}

/* ---------------- Navegación y cronómetro ---------------- */

function ir(n) {
  $$('.screen').forEach(s => (s.hidden = s.id !== `screen-${n}`));
  $$('#steps span').forEach(s => {
    const k = +s.dataset.step;
    s.classList.toggle('active', k === n);
    s.classList.toggle('done', k < n);
  });
  if (n === 3) {
    const sig = POSICIONES.map(p => ({ pos: p, zona: ZONAS.find(z => !FOTOS_BANDA[p]?.[z]) })).find(x => x.zona);
    reproducirCola(sig ? [...GUIA_VOZ.bandasEntrada, AUDIO_RUEDA[sig.pos], AUDIO_ZONA[sig.zona]] : GUIA_VOZ.bandasEntrada);
  }
<<<<<<< HEAD
=======
  if (n === 5) cargarInforme();
>>>>>>> origin/develop
  if (n === 5) pintarChecklist();
  window.scrollTo(0, 0);
}

function tickTimer() {
  if (!state.t0) return;
  const seg = (Date.now() - state.t0) / 1000;
  const el = $('#hdr-timer');
  el.textContent = mmss(seg);
  el.classList.toggle('warn', seg > LIMITE_SEG * 0.8 && seg <= LIMITE_SEG);
  el.classList.toggle('over', seg > LIMITE_SEG);
}
setInterval(tickTimer, 500);

$$('[data-goto]').forEach(b => b.addEventListener('click', () => ir(+b.dataset.goto)));

// Los pasos de arriba se pueden tocar para saltar a cualquiera (menos a la matrícula, para no
// crear otra inspección sin querer). Lo hecho en cada pantalla se conserva.
$$('#steps span').forEach(s => s.addEventListener('click', () => {
  const n = +s.dataset.step;
  if (state.id && n >= 2) ir(n);
}));

/* ---------------- 1 · Matrícula ---------------- */

$('#btn-empezar').addEventListener('click', async () => {
  const mat = $('#in-matricula').value.trim().toUpperCase();
  if (!mat) { $('#in-matricula').focus(); return; }
  $('#btn-empezar').disabled = true;
  try {
    const r = await api('POST', '/inspeccion', { matricula: mat });
    state.id = r.id_inspeccion;
    state.matricula = mat;
    state.t0 = Date.now();
    $('#hdr-matricula').textContent = mat; $('#hdr-matricula').hidden = false;
    $('#hdr-timer').hidden = false;
    $('#steps').classList.add('activa');
    ir(2);
  } catch (e) {
    alert('No se pudo crear la inspección: ' + e.message);
  } finally {
    $('#btn-empezar').disabled = false;
  }
});

<<<<<<< HEAD
=======
$('#in-matricula').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); $('#btn-empezar').click(); }
});
/* ---------------- 2 · Cámara con plantilla circular (flancos) ---------------- */
// Misma cámara en la página que la vuelta 360, con un círculo para encajar la rueda.
// El vídeo se analiza en directo: se busca el borde llanta (clara) / goma (negra) en 64
// direcciones y se le ajusta un círculo. Solo se deja hacer la foto si ese círculo está
// centrado, tiene el tamaño de la guía y es redondo (de lado se vería ovalado).
// La foto se recorta al cuadrado del círculo para que el N2 solo vea el neumático.
// ?libre en la URL desactiva el bloqueo (llantas negras, pruebas).

const RATIO_LLANTA = 0.62;       // llanta / neumático en la guía (16" en un 205/55 R16 ≈ 0,64)
const LLANTA_MIN = 0.50, LLANTA_MAX = 0.80;  // tamaños de llanta aceptados (relativos al círculo)
const MAX_DESCENTRADO = 0.08;    // centro de la llanta respecto al de la guía
const MAX_OVALADO = 0.03;        // error del ajuste a círculo / radio: más = foto de lado
const MARGEN_RECORTE = 1.12;     // un poco de margen alrededor del círculo
const MAX_INCLINACION = 8;       // grados: eje de la cámara casi horizontal
const ANALISIS = 160;            // lado (px) de la imagen que se analiza
const RAYOS = 64;
const FOTOGRAMAS_OK = 4;         // fotogramas seguidos bien colocada antes de dejar disparar
const BLOQUEO = !params.has('libre');

const RATIO_MONEDA = 0.2;        // bandas: radio del círculo de la moneda / ancho de pantalla (N3 pide ≥ 1/5 del ancho)
const BORDE_BANDA = 0.45;        // bandas: la goma tapa la moneda a 0,45 radios bajo su centro (≈ 6 mm de dibujo)
const INSTR = {
  flanco: 'De frente a la rueda: el neumático en el círculo amarillo y la llanta en el blanco.',
  banda: 'Moneda de 1 € de canto en la ranura. La moneda en el círculo amarillo y el borde del neumático en la línea blanca, de frente.',
};

// modo: 'flanco' (círculo de la rueda, con bloqueo) o 'banda' (círculo de la moneda, foto de lo que se ve)
const cam = { stream: null, circ: null, resolver: null, pos: null, modo: 'flanco', nombre: '', bucle: null, seguidos: 0, listo: false, incl: null, ctx: null };

function colocarGuia() {
  const el = $('#cam');
  const w = el.clientWidth, h = el.clientHeight;
  const arriba = 70, abajo = 190;  // hueco de las barras superior e inferior
  const r = cam.modo === 'banda'
    ? Math.max(40, Math.min(w * RATIO_MONEDA, (h - arriba - abajo) / 2 - 6))
    : Math.max(60, Math.min(w / 2 - 14, (h - arriba - abajo) / 2 - 6));
  // En bandas la moneda va algo más arriba para dejar sitio al neumático debajo
  const cx = w / 2, cy = arriba + (h - arriba - abajo) * (cam.modo === 'banda' ? 0.4 : 0.5);
  cam.circ = { cx, cy, r };
  const pon = (id, a) => Object.entries(a).forEach(([k, v]) => $(id).setAttribute(k, v));
  pon('#cam-hueco', { cx, cy, r });
  pon('#cam-neumatico', { cx, cy, r });
  pon('#cam-llanta', { cx, cy, r: r * RATIO_LLANTA });
  const c = 14;
  $('#cam-cruz').setAttribute('d', `M${cx - c} ${cy}H${cx + c}M${cx} ${cy - c}V${cy + c}`);
  if (cam.modo === 'banda') {
    // Neumático visto de lado: un círculo muy grande cuya parte de arriba (la banda) corta la
    // moneda por debajo del centro; lo que queda debajo de esa línea está hundido en la ranura.
    const R = Math.max(w, h) * 1.6, borde = cy + r * BORDE_BANDA;
    pon('#cam-banda-rueda', { cx, cy: borde + R, r: R });
    pon('#cam-txt-moneda', { x: cx, y: cy - r - 10 });
    pon('#cam-txt-rueda', { x: cx, y: Math.min(h - abajo - 10, borde + (h - abajo - borde) / 2) });
  }
}

function alMoverse(e) {
  const g = e.accelerationIncludingGravity;
  if (!g || g.z == null) return;
  const norma = Math.hypot(g.x, g.y, g.z);
  if (!norma) return;
  // z = gravedad perpendicular a la pantalla: 0 cuando el móvil está vertical (cámara horizontal)
  cam.incl = Math.asin(Math.min(1, Math.abs(g.z) / norma)) * 180 / Math.PI;
  const ok = cam.incl <= MAX_INCLINACION;
  const n = $('#cam-nivel');
  n.hidden = false;
  n.textContent = ok ? 'Móvil recto ✓' : `Endereza el móvil · ${Math.round(cam.incl)}°`;
  n.classList.toggle('ok', ok);
}

// Cuadrado del vídeo (en sus píxeles) que corresponde al círculo de la pantalla (object-fit: cover)
function zonaVideo() {
  const v = $('#cam-video'), el = $('#cam');
  const vw = v.videoWidth, vh = v.videoHeight;
  if (!vw || !vh || !cam.circ) return null;
  const w = el.clientWidth, h = el.clientHeight;
  const s = Math.max(w / vw, h / vh);
  const ox = (w - vw * s) / 2, oy = (h - vh * s) / 2;
  const cx = (cam.circ.cx - ox) / s, cy = (cam.circ.cy - oy) / s;
  const lado = Math.round(2 * cam.circ.r * MARGEN_RECORTE / s);
  return { v, vw, vh, lado, x0: Math.round(cx - lado / 2), y0: Math.round(cy - lado / 2) };
}

// Dibuja esa zona en un lienzo de tamaño `tam` (lo que cae fuera del vídeo queda negro)
function dibujarZona(ctx, z, tam) {
  const k = tam / z.lado;
  const sx = Math.max(0, z.x0), sy = Math.max(0, z.y0);
  const sw = Math.min(z.vw, z.x0 + z.lado) - sx, sh = Math.min(z.vh, z.y0 + z.lado) - sy;
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, tam, tam);
  if (sw > 0 && sh > 0) ctx.drawImage(z.v, sx, sy, sw, sh, (sx - z.x0) * k, (sy - z.y0) * k, sw * k, sh * k);
}

// Círculo por mínimos cuadrados (Kåsa): x² + y² + Dx + Ey + F = 0
function ajustarCirculo(pts) {
  let sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0, sz = 0, sxz = 0, syz = 0;
  for (const [x, y] of pts) {
    const z = x * x + y * y;
    sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y; sz += z; sxz += x * z; syz += y * z;
  }
  const n = pts.length;
  // [sxx sxy sx; sxy syy sy; sx sy n] · [D E F] = -[sxz syz sz]
  const A = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]], b = [-sxz, -syz, -sz];
  const det = m => m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
  const d = det(A);
  if (Math.abs(d) < 1e-9) return null;
  const sol = [0, 1, 2].map(i => det(A.map((fila, j) => fila.map((v, k) => (k === i ? b[j] : v)))) / d);
  const xc = -sol[0] / 2, yc = -sol[1] / 2, r2 = xc * xc + yc * yc - sol[2];
  if (r2 <= 0) return null;
  const r = Math.sqrt(r2);
  const res = pts.map(([x, y]) => Math.abs(Math.hypot(x - xc, y - yc) - r));
  return { xc, yc, r, res, rms: Math.sqrt(res.reduce((a, e) => a + e * e, 0) / n) };
}

// Analiza un fotograma: ¿está la rueda bien colocada? -> { ok, msg, circulo }
function analizarRueda() {
  const z = zonaVideo();
  if (!z) return { ok: false, msg: 'Esperando a la cámara…' };
  if (!cam.ctx) {
    const c = document.createElement('canvas'); c.width = c.height = ANALISIS;
    cam.ctx = c.getContext('2d', { willReadFrequently: true });
  }
  dibujarZona(cam.ctx, z, ANALISIS);
  const px = cam.ctx.getImageData(0, 0, ANALISIS, ANALISIS).data;
  const L = new Float32Array(ANALISIS * ANALISIS);
  for (let i = 0; i < L.length; i++) L[i] = 0.299 * px[4 * i] + 0.587 * px[4 * i + 1] + 0.114 * px[4 * i + 2];
  const lum = (x, y) => {
    const xi = Math.round(x), yi = Math.round(y);
    return xi < 0 || yi < 0 || xi >= ANALISIS || yi >= ANALISIS ? 0 : L[yi * ANALISIS + xi];
  };
  const C = ANALISIS / 2, R = ANALISIS / (2 * MARGEN_RECORTE);  // centro y radio de la guía en el lienzo

  const media = L.reduce((a, v) => a + v, 0) / L.length;
  if (media < 25) return { ok: false, msg: 'Hay muy poca luz' };

  // Por cada rayo, el borde claro (dentro) -> oscuro (fuera) más exterior: llanta -> goma
  const pts = [];
  for (let k = 0; k < RAYOS; k++) {
    const a = (2 * Math.PI * k) / RAYOS, ca = Math.cos(a), sa = Math.sin(a);
    const at = p => lum(C + p * ca, C + p * sa);
    const grad = [];
    for (let p = Math.round(0.38 * R); p <= Math.round(0.92 * R); p++)
      grad.push([p, (at(p - 1) + at(p - 2) + at(p - 3) - at(p + 1) - at(p + 2) - at(p + 3)) / 3]);
    const max = Math.max(...grad.map(g => g[1]));
    if (max < 20) continue;
    let mejor = null;
    for (let i = 1; i < grad.length - 1; i++)
      if (grad[i][1] >= 0.7 * max && grad[i][1] >= grad[i - 1][1] && grad[i][1] >= grad[i + 1][1]) mejor = grad[i][0];
    if (mejor != null) pts.push([C + mejor * ca, C + mejor * sa]);
  }
  if (pts.length < RAYOS * 0.6) return { ok: false, msg: 'Encaja la llanta en el círculo blanco' };

  // Ajuste, quitar puntos sueltos (radios, tornillos, reflejos) y volver a ajustar
  let f = ajustarCirculo(pts);
  if (!f) return { ok: false, msg: 'Encaja la llanta en el círculo blanco' };
  const buenos = pts.filter((_, i) => f.res[i] < 0.06 * R);
  if (buenos.length < RAYOS * 0.55) return { ok: false, msg: 'Encaja la llanta en el círculo blanco', circulo: f };
  f = ajustarCirculo(buenos);
  if (!f) return { ok: false, msg: 'Encaja la llanta en el círculo blanco' };
  // Que los puntos rodeen toda la llanta, no solo un trozo
  const cuadrantes = [0, 0, 0, 0];
  buenos.forEach(([x, y]) => cuadrantes[(x >= f.xc ? 0 : 1) + (y >= f.yc ? 0 : 2)]++);
  if (Math.min(...cuadrantes) < 5) return { ok: false, msg: 'Que se vea la llanta entera', circulo: f };

  const ratio = f.r / R, descentrado = Math.hypot(f.xc - C, f.yc - C) / R;
  if (f.rms / f.r > MAX_OVALADO) return { ok: false, msg: 'Ponte de frente: la rueda se ve ovalada', circulo: f };
  if (ratio < LLANTA_MIN) return { ok: false, msg: 'Acércate a la rueda', circulo: f };
  if (ratio > LLANTA_MAX) return { ok: false, msg: 'Aléjate un poco', circulo: f };
  if (descentrado > MAX_DESCENTRADO) return { ok: false, msg: 'Centra la rueda en el círculo', circulo: f };

  // La goma (entre la llanta y el círculo amarillo) tiene que ser más oscura que el borde de la llanta
  const anillo = (r0, r1) => {
    let s = 0, n = 0;
    for (let k = 0; k < RAYOS; k++) {
      const a = (2 * Math.PI * k) / RAYOS;
      for (let p = r0; p <= r1; p += 1) { s += lum(f.xc + p * Math.cos(a), f.yc + p * Math.sin(a)); n++; }
    }
    return s / n;
  };
  const goma = anillo(f.r * 1.08, Math.max(f.r * 1.1, R * 0.95)), llanta = anillo(f.r * 0.8, f.r * 0.95);
  if (llanta - goma < 15) return { ok: false, msg: 'Encaja la llanta en el círculo blanco', circulo: f };

  if (cam.incl != null && cam.incl > MAX_INCLINACION) return { ok: false, msg: 'Pon el móvil recto, de frente a la rueda', circulo: f };
  return { ok: true, msg: 'Rueda bien colocada: haz la foto', circulo: f };
}

function pintarDeteccion(r) {
  const d = $('#cam-detectado');
  if (r.circulo && cam.circ) {
    const C = ANALISIS / 2, k = cam.circ.r / (ANALISIS / (2 * MARGEN_RECORTE));  // px pantalla / px lienzo
    d.setAttribute('cx', cam.circ.cx + (r.circulo.xc - C) * k);
    d.setAttribute('cy', cam.circ.cy + (r.circulo.yc - C) * k);
    d.setAttribute('r', r.circulo.r * k);
    d.style.display = '';
  } else d.style.display = 'none';
  cam.seguidos = r.ok ? cam.seguidos + 1 : 0;
  cam.listo = !BLOQUEO || cam.seguidos >= FOTOGRAMAS_OK;
  const listo = r.ok && cam.listo;
  d.classList.toggle('ok', listo);
  $('#cam').classList.toggle('nivelado', listo);
  $('#cam-disparo').disabled = !cam.listo;
  $('#cam-estado').textContent = r.ok && !listo ? 'Quieto…' : r.msg;
  $('#cam-estado').classList.toggle('ok', listo);
}

function cerrarCamaraFlanco(fichero = null) {
  clearInterval(cam.bucle); cam.bucle = null;
  cam.stream?.getTracks().forEach(t => t.stop());
  cam.stream = null;
  window.removeEventListener('devicemotion', alMoverse);
  window.removeEventListener('resize', colocarGuia);
  $('#cam').hidden = true;
  $('#cam').classList.remove('nivelado', 'banda');
  $('#cam-nivel').hidden = true;
  document.body.style.overflow = '';
  const r = cam.resolver; cam.resolver = null;
  r?.(fichero);
}

const abrirCamaraFlanco = pos => abrirCamaraFoto({ pos, modo: 'flanco', titulo: `${pos} · ${NOMBRE_POS[pos]}`, nombre: `flanco_${pos}.jpg` });

async function abrirCamaraFoto({ pos, modo, titulo, nombre }) {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert(avisoSinHttps());
    return null;
  }
  // iOS pide permiso para el sensor dentro del gesto del usuario. Sin await: en algunos
  // navegadores la promesa no se resuelve nunca y bloquearía la cámara.
  try { if (typeof DeviceMotionEvent?.requestPermission === 'function') DeviceMotionEvent.requestPermission().catch(() => {}); } catch {}
  try {
    cam.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 3840 }, height: { ideal: 2160 } }, audio: false,
    });
  } catch (e) {
    alert('No se pudo abrir la cámara (¿HTTPS y permisos?): ' + e.message);
    return null;
  }
  const bloquear = modo === 'flanco' && BLOQUEO;
  Object.assign(cam, { pos, modo, nombre, seguidos: 0, listo: !bloquear, incl: null });
  $('#cam-titulo').textContent = titulo;
  $('#cam-instr').textContent = INSTR[modo];
  $('#cam-video').srcObject = cam.stream;
  $('#cam-disparo').disabled = bloquear;
  $('#cam-detectado').style.display = 'none';
  $('#cam-estado').textContent = 'Esperando a la cámara…';
  $('#cam-estado').hidden = modo !== 'flanco';
  $('#cam').classList.toggle('banda', modo === 'banda');
  $('#cam').hidden = false;
  document.body.style.overflow = 'hidden';
  colocarGuia();
  window.addEventListener('resize', colocarGuia);
  window.addEventListener('devicemotion', alMoverse);
  if (modo === 'flanco')
    cam.bucle = setInterval(() => { try { pintarDeteccion(analizarRueda()); } catch (e) { console.warn(e); } }, 120);
  return new Promise(resolve => { cam.resolver = resolve; });
}

const aFichero = (c, nombre) =>
  new Promise(resolve => c.toBlob(b => resolve(b && new File([b], nombre, { type: 'image/jpeg' })), 'image/jpeg', 0.92));

// Flanco: el cuadrado del círculo
function recortarCirculo() {
  const z = zonaVideo();
  if (!z) return Promise.resolve(null);
  const c = document.createElement('canvas');
  c.width = c.height = z.lado;
  dibujarZona(c.getContext('2d'), z, z.lado);
  return aFichero(c, cam.nombre);
}

// Banda: exactamente lo que se ve en la pantalla (el vídeo va en object-fit: cover)
function capturarPantalla() {
  const v = $('#cam-video'), el = $('#cam');
  const vw = v.videoWidth, vh = v.videoHeight;
  if (!vw || !vh) return Promise.resolve(null);
  const w = el.clientWidth, h = el.clientHeight;
  const s = Math.max(w / vw, h / vh);
  const sw = Math.round(w / s), sh = Math.round(h / s);
  const sx = Math.round((vw - sw) / 2), sy = Math.round((vh - sh) / 2);
  const c = document.createElement('canvas');
  c.width = sw; c.height = sh;
  c.getContext('2d').drawImage(v, sx, sy, sw, sh, 0, 0, sw, sh);
  return aFichero(c, cam.nombre);
}

$('#cam-disparo').addEventListener('click', async () => {
  if (!cam.listo) return;
  const f = await (cam.modo === 'banda' ? capturarPantalla() : recortarCirculo());
  if (navigator.vibrate) navigator.vibrate(40);
  cerrarCamaraFlanco(f);
});
$('#cam-cerrar').addEventListener('click', () => cerrarCamaraFlanco(null));

>>>>>>> origin/develop
/* ---------------- Selección de fotos con vista previa ---------------- */

function abrirVisor(src) {
  $('#visor img').src = src;
  $('#visor').hidden = false;
}
$('#visor').addEventListener('click', () => { $('#visor').hidden = true; });

// Convierte un .slot en un selector de foto: miniatura, ampliar al tocar y quitar con la ✕.
// onCambio(fichero | null) se llama cada vez que se elige o se quita la foto.
// hacerFoto() (opcional) abre la cámara con plantilla y devuelve el fichero o null;
// trasFoto() se llama después de poner una foto hecha con esa cámara.
function crearSlot(slot, onCambio, hacerFoto, trasFoto) {
  const input = $('input[type=file]', slot), elegir = $('.elegir', slot), preview = $('.preview', slot), img = $('img', preview);
  // Recuadro para cuando el navegador no sabe mostrar la foto (p. ej. HEIC del iPhone en Chrome)
  const sinVista = document.createElement('div');
  sinVista.className = 'sin-vista';
  sinVista.hidden = true;
  preview.insertBefore(sinVista, img.nextSibling);
  let url = null, visible = false;
  const quitar = () => {
    if (url) URL.revokeObjectURL(url);
    url = null; visible = false; input.value = ''; img.removeAttribute('src');
    img.hidden = false; sinVista.hidden = true;
    preview.hidden = true; elegir.hidden = false;
    onCambio(null);
  };
  img.addEventListener('load', () => { visible = true; img.hidden = false; sinVista.hidden = true; });
  img.addEventListener('error', () => {
    if (!url) return;
    visible = false; img.hidden = true; sinVista.hidden = false;
  });
  const poner = f => {
    if (url) URL.revokeObjectURL(url);
    url = URL.createObjectURL(f);
    const heic = /\.(heic|heif)$/i.test(f.name) || /hei[cf]/i.test(f.type);
    sinVista.innerHTML = `<span class="ico-foto">📷</span><span><b>${f.name}</b><br>`
      + `${heic ? 'Foto HEIC: este navegador no puede mostrarla' : 'Este navegador no puede mostrar la foto'}, pero se analizará igual.</span>`;
    img.hidden = false; sinVista.hidden = true; visible = false;
    img.src = url;
    preview.hidden = false; elegir.hidden = true;
    onCambio(f);
  };
<<<<<<< HEAD
  input.addEventListener('change', () => { if (input.files[0]) poner(input.files[0]); });
=======
  input.addEventListener('change', () => { const f = input.files[0]; if (f) poner(f); });
  const boton = $('.foto', slot);
  if (boton && hacerFoto) boton.addEventListener('click', async () => {
    const f = await hacerFoto();
    if (!f) return;
    poner(f);
    trasFoto?.();
  });
>>>>>>> origin/develop
  img.addEventListener('click', () => url && visible && abrirVisor(url));
  $('.quitar', preview).addEventListener('click', e => { e.preventDefault(); quitar(); });
  return { quitar, poner };
}
<<<<<<< HEAD

$('#in-matricula').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); $('#btn-empezar').click(); }
});
=======
>>>>>>> origin/develop

/* ---------------- 2 · Flancos (N2) ---------------- */

/* Cámara con guía: el recepcionista encaja la rueda en el círculo y se envía solo ese recorte */

const cam = { stream: null, resolver: null };

async function fotoConGuia(texto) {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert('Este navegador no permite abrir la cámara desde la página. Usa «Subir foto».');
    return null;
  }
  try {
    cam.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 3840 }, height: { ideal: 2160 } }, audio: false,
    });
  } catch (e) {
    alert('No se pudo abrir la cámara (¿HTTPS y permisos?): ' + e.message);
    return null;
  }
  const v = $('#cam-video');
  v.srcObject = cam.stream;
  $('#cam-texto').textContent = texto;
  $('#cam-modal').hidden = false;
  await v.play().catch(() => {});
  return new Promise(res => { cam.resolver = res; });
}

function cerrarCam(blob) {
  cam.stream?.getTracks().forEach(t => t.stop());
  cam.stream = null;
  $('#cam-modal').hidden = true;
  const res = cam.resolver; cam.resolver = null;
  if (res) res(blob);
}

async function capturarCirculo() {
  const v = $('#cam-video');
  const vw = v.videoWidth, vh = v.videoHeight;
  const caja = v.getBoundingClientRect();
  const escala = Math.max(caja.width / vw, caja.height / vh); // object-fit: cover
  const rVideo = ($('.cam-circulo').getBoundingClientRect().width / 2) / escala * 1.04;
  let fuente = v, W = vw, H = vh;
  try { // foto a resolución completa si el navegador lo permite (Chrome Android)
    if (window.ImageCapture) {
      const bmp = await createImageBitmap(await new ImageCapture(cam.stream.getVideoTracks()[0]).takePhoto());
      if (Math.abs(bmp.width / bmp.height - vw / vh) < 0.02) { fuente = bmp; W = bmp.width; H = bmp.height; }
    }
  } catch (e) {}
  const r = Math.min(rVideo * W / vw, W / 2, H / 2);
  const lado = Math.round(2 * r);
  const c = document.createElement('canvas');
  c.width = c.height = lado;
  c.getContext('2d').drawImage(fuente, W / 2 - r, H / 2 - r, 2 * r, 2 * r, 0, 0, lado, lado);
  return c;
}

function brillo(canvas) {
  const m = document.createElement('canvas'); m.width = m.height = 64;
  const ctx = m.getContext('2d'); ctx.drawImage(canvas, 0, 0, 64, 64);
  const d = ctx.getImageData(0, 0, 64, 64).data;
  let t = 0; for (let i = 0; i < d.length; i += 4) t += (d[i] + d[i + 1] + d[i + 2]) / 3;
  return t / (d.length / 4);
}

$('#cam-cancelar').addEventListener('click', () => cerrarCam(null));
$('#cam-disparar').addEventListener('click', async () => {
  const c = await capturarCirculo();
  if (brillo(c) < 20 && confirm('La foto ha salido muy oscura. ¿Quieres repetirla?')) return;
  c.toBlob(b => cerrarCam(b), 'image/jpeg', 0.95);
});


function montarFlancos() {
  const cont = $('#flancos');
  POSICIONES.forEach(pos => {
    const card = $('#tpl-flanco').content.firstElementChild.cloneNode(true);
    $('.pos', card).textContent = `${pos} · ${NOMBRE_POS[pos]}`;
<<<<<<< HEAD
    let foto = null, guia = null;
    const accion = $('.accion', card);
    const slot = crearSlot($('.slot', card), f => {
      foto = f;
      if (!f) guia = null;
      accion.hidden = !f;
      setEstado(card, f ? 'Foto lista: revísala y pulsa «Leer flanco»' : 'Sin foto', f ? 'busy' : '');
      if (!f && state.neumaticos[pos].n2) {
        api('DELETE', `/inspeccion/${state.id}/flanco/${pos}`).catch(() => {});
        state.neumaticos[pos].n2 = null;
        if (state.neumaticos[pos].manual) { delete state.neumaticos[pos].manual.medida; delete state.neumaticos[pos].manual.dot; }
        $('[name=medida]', card).value = '';
        $('[name=dot]', card).value = '';
        $('.data', card).hidden = true;
        accion.textContent = 'Leer flanco';
      }
    });
    $('.guia', card).addEventListener('click', async () => {
      reproducirCola(GUIA_VOZ.flancoCamara);
      const blob = await fotoConGuia(`${pos} · Flanco exterior (el del DOT): rueda dentro del círculo amarillo, llanta en el discontinuo`);
      if (!blob) return;
      slot.poner(new File([blob], `flanco_${pos}_guia.jpg`, { type: 'image/jpeg' }));
      guia = 'circulo';
    });
    $('input[type=file]', card).addEventListener('change', () => { guia = null; });
    accion.addEventListener('click', async () => {
      if (!foto) return;
      accion.disabled = true;
      setEstado(card, 'Leyendo…', 'busy');
      const fd = new FormData(); fd.append('foto', foto);
      if (guia) fd.append('guia', guia);
=======
    const input = $('input[type=file]', card);
    const enviarFlanco = async (fichero, guia) => {
      setEstado(card, 'Leyendo…', 'busy');
      const fd = new FormData();
      fd.append('foto', fichero, fichero.name || 'flanco.jpg');
      if (guia) fd.append('guia', guia);
    let foto = null;
    const accion = $('.accion', card);
    crearSlot($('.slot', card), f => {
      foto = f;
      accion.hidden = !f;
      setEstado(card, f ? 'Foto lista: revísala y pulsa «Leer flanco»' : 'Sin foto', f ? 'busy' : '');
    }, () => abrirCamaraFlanco(pos), () => accion.click());  // con la cámara se lee al momento, como antes
    accion.addEventListener('click', async () => {
      if (!foto) return;
      accion.disabled = true;
      setEstado(card, 'Leyendo…', 'busy');
      const fd = new FormData(); fd.append('foto', foto);
>>>>>>> origin/develop
      try {
        const n2 = await api('POST', `/inspeccion/${state.id}/flanco/${pos}`, fd);
        state.neumaticos[pos].n2 = n2;
        $('[name=medida]', card).value = medidaDe(n2);
        $('[name=dot]', card).value = typeof n2.dot === 'string' ? n2.dot : (n2.dot?.codigo ?? '');
        if (n2.errores?.length) setEstado(card, n2.errores[0], 'busy');
        else setEstado(card, `Leído (confianza ${n2.confianza ?? '?'})`, 'ok');
      } catch (e) {
        setEstado(card, 'Error: rellena a mano', 'err');
      }
      accion.disabled = false;
      accion.textContent = 'Volver a leer';
      $('.data', card).hidden = false;
    });
    $('.save', card).addEventListener('click', async () => {
      const body = { medida: $('[name=medida]', card).value.trim(), dot: $('[name=dot]', card).value.trim() };
      try {
        await api('PUT', `/inspeccion/${state.id}/neumatico/${pos}`, body);
        state.neumaticos[pos].manual = { ...(state.neumaticos[pos].manual || {}), ...body };
        setEstado(card, 'Corregido a mano', 'ok');
      } catch (e) { setEstado(card, 'Error al guardar', 'err'); }
    });
    cont.appendChild(card);
  });
}

/* ---------------- 3 · Bandas (N3) ---------------- */

function pintarSemaforo(card) {
  const vals = ['interior', 'centro', 'exterior'].map(z => parseFloat($(`[name=${z}]`, card).value.replace(',', '.'))).filter(v => !isNaN(v));
  const min = vals.length ? Math.min(...vals) : null;
  $('.semaforo', card).innerHTML = min == null ? '' : `Mínima ${min.toFixed(1)} mm · ${chip(estadoSemaforo(min))}`;
}

function montarBandas() {
  const cont = $('#bandas');
  POSICIONES.forEach(pos => {
    const card = $('#tpl-banda').content.firstElementChild.cloneNode(true);
    $('.pos', card).textContent = `${pos} · ${NOMBRE_POS[pos]}`;
    const fotos = {};  // zona -> fichero
    FOTOS_BANDA[pos] = fotos;
    const medir = async () => {
      const orden = ['interior', 'centro', 'exterior'].filter(z => fotos[z]);
      if (!orden.length) return;
      setEstado(card, `Midiendo (${orden.length}/3 fotos)…`, 'busy');
      const fd = new FormData(); orden.forEach(z => fd.append('fotos', fotos[z], `${z}_${fotos[z].name}`));
      try {
        const n3 = await api('POST', `/inspeccion/${state.id}/banda/${pos}`, fd);
        state.neumaticos[pos].n3 = n3;
        ['interior', 'centro', 'exterior'].forEach(z => { $(`[name=${z}]`, card).value = n3.profundidad_mm?.[z] ?? ''; });
        if (n3.errores?.length) { setEstado(card, n3.errores[0], 'busy'); reproducirCola(['14_repetir']); }
        else setEstado(card, `Medido (confianza ${n3.confianza ?? '?'})`, 'ok');
      } catch (e) {
        setEstado(card, 'Error: mide a mano', 'err');
      }
      $('.data', card).hidden = false;
      pintarSemaforo(card);
    };
<<<<<<< HEAD
    const accion = $('.accion', card);
=======
>>>>>>> origin/develop
    $$('.zonas-foto label', card).forEach(label => label.addEventListener('click', e => {
      if (explicacionMonedaDada) return;
      explicacionMonedaDada = true;
      e.preventDefault();
      reproducirCola(GUIA_VOZ.bandasPrimeraFoto);
      setEstado(card, 'Escucha cómo hacer la foto y vuelve a pulsar la zona', 'busy');
    }));
<<<<<<< HEAD
    $$('.slot', card).forEach(slot => crearSlot(slot, f => {
      if (f) fotos[slot.dataset.zona] = f; else delete fotos[slot.dataset.zona];
      const n = Object.keys(fotos).length;
      if (f) guiarSiguienteBanda(pos);
      if (!n && state.neumaticos[pos].n3) {
        api('DELETE', `/inspeccion/${state.id}/banda/${pos}`).catch(() => {});
        state.neumaticos[pos].n3 = null;
        if (state.neumaticos[pos].manual) delete state.neumaticos[pos].manual.profundidad_mm;
        ['interior', 'centro', 'exterior'].forEach(z => { $(`[name=${z}]`, card).value = ''; });
        $('.semaforo', card).innerHTML = '';
        $('.data', card).hidden = true;
      }
      accion.hidden = n === 0;
      accion.textContent = n === 3 ? 'Medir profundidad' : `Medir con ${n} de 3 fotos`;
      setEstado(card, n ? `${n}/3 fotos: revísalas y pulsa «Medir»` : 'Sin fotos', n ? 'busy' : '');
=======
    $$('input[type=file]', card).forEach(input => input.addEventListener('change', () => {
      if (!input.files[0]) return;
      fotos[input.dataset.zona] = input.files[0];
      input.parentElement.classList.add('hecha');
      guiarSiguienteBanda(pos);
      // Se mide en cuanto están las 3 zonas (o al sacar cada una si ya se había medido antes)
      if (Object.keys(fotos).length === 3 || state.neumaticos[pos].n3) medir();
      else setEstado(card, `${Object.keys(fotos).length}/3 fotos`, 'busy');
>>>>>>> origin/develop
    }));
    const accion = $('.accion', card);
    $$('.slot', card).forEach(slot => crearSlot(slot, f => {
      if (f) fotos[slot.dataset.zona] = f; else delete fotos[slot.dataset.zona];
      const n = Object.keys(fotos).length;
      accion.hidden = n === 0;
      accion.textContent = n === 3 ? 'Medir profundidad' : `Medir con ${n} de 3 fotos`;
      setEstado(card, n ? `${n}/3 fotos: revísalas y pulsa «Medir»` : 'Sin fotos', n ? 'busy' : '');
    }, () => abrirCamaraFoto({ pos, modo: 'banda', titulo: `${pos} · banda ${slot.dataset.zona}`, nombre: `${pos}.jpg` }),  // se envía como «zona_POS.jpg»
    // Como antes: se mide en cuanto están las 3 zonas (o al sacar cada una si ya se había medido)
    () => { if ((Object.keys(fotos).length === 3 || state.neumaticos[pos].n3) && !accion.disabled) accion.click(); }));
    accion.addEventListener('click', async () => {
      accion.disabled = true;
      await medir();
      accion.disabled = false;
      accion.textContent = 'Volver a medir';
    });
    $$('.zones input', card).forEach(i => i.addEventListener('input', () => pintarSemaforo(card)));
    $('.save', card).addEventListener('click', async () => {
      const num = z => { const v = parseFloat($(`[name=${z}]`, card).value.replace(',', '.')); return isNaN(v) ? null : v; };
      const body = { profundidad_mm: { interior: num('interior'), centro: num('centro'), exterior: num('exterior') } };
      try {
        await api('PUT', `/inspeccion/${state.id}/neumatico/${pos}`, body);
        state.neumaticos[pos].manual = { ...(state.neumaticos[pos].manual || {}), ...body };
        setEstado(card, 'Corregido a mano', 'ok');
      } catch (e) { setEstado(card, 'Error al guardar', 'err'); }
    });
    cont.appendChild(card);
  });
}

/* ---------------- 4 · Vuelta 360 guiada (N5) ---------------- */

const rec = { stream: null, recorder: null, chunks: [], t0: 0, idx: -1, tramos: [], timer: null, tick: null, blob: null };

function pintarProgreso() {
  $('#rec-progress').innerHTML = TRAMOS.map((_, i) =>
    `<i class="${i < rec.idx ? 'done' : i === rec.idx ? 'now' : ''}"></i>`).join('');
}

function mimeSoportado() {
  const opciones = ['video/mp4', 'video/webm;codecs=vp8', 'video/webm'];
  return opciones.find(t => window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || '';
}

async function abrirCamara() {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    alert(avisoSinHttps());
    return;
  }
  try {
    rec.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false,
    });
    $('#rec-video').srcObject = rec.stream;
    $('#btn-rec').disabled = false;
    $('#rec-instr').textContent = 'Colócate delante del coche y pulsa «Grabar»';
  } catch (e) {
    alert('No se pudo abrir la cámara (¿HTTPS y permisos?): ' + e.message);
  }
}

function irATramo(i) {
  clearTimeout(rec.timer);
  if (i >= TRAMOS.length) { pararGrabacion(); return; }
  rec.idx = i;
  const t = TRAMOS[i];
  rec.tramos.push({ tramo: t.id, t_inicio: +((performance.now() - rec.t0) / 1000).toFixed(1) });
  $('#rec-instr').textContent = t.txt;
  decir(t.id, t.txt);
  $('#rec-dot').setAttribute('cx', t.x);
  $('#rec-dot').setAttribute('cy', t.y);
  pintarProgreso();
  if (navigator.vibrate) navigator.vibrate(60);
  rec.timer = setTimeout(() => irATramo(i + 1), t.seg * 1000);
}

function empezarGrabacion() {
  rec.chunks = []; rec.tramos = []; rec.blob = null;
  const mime = mimeSoportado();
  // ~2,5 Mbps: calidad de sobra para ver daños y un vídeo de 45 s pesa unos 15 MB (sube mucho más rápido)
  const opciones = { videoBitsPerSecond: 2_500_000, ...(mime ? { mimeType: mime } : {}) };
  rec.recorder = new MediaRecorder(rec.stream, opciones);
  rec.recorder.ondataavailable = e => e.data.size && rec.chunks.push(e.data);
  rec.recorder.onstop = () => {
    $('#btn-repetir').textContent = 'Repetir';
    rec.blob = new Blob(rec.chunks, { type: rec.recorder.mimeType || 'video/webm' });
    $('#rec-preview').src = URL.createObjectURL(rec.blob);
    $('#rec-result').hidden = false;
  };
  rec.recorder.start(1000);
  rec.t0 = performance.now();
  $('#rec-time').classList.add('on');
  rec.tick = setInterval(() => { $('#rec-time').textContent = mmss((performance.now() - rec.t0) / 1000); }, 250);
  $('#btn-rec').textContent = 'Parar';
  $('#btn-next').disabled = false;
  irATramo(0);
}

function pararGrabacion() {
  clearTimeout(rec.timer); clearInterval(rec.tick);
  if (rec.recorder && rec.recorder.state !== 'inactive') rec.recorder.stop();
  rec.idx = TRAMOS.length; pintarProgreso();
  $('#rec-time').classList.remove('on');
  $('#rec-instr').textContent = 'Vuelta completa. Revisa el vídeo y pulsa «Analizar».';
  decir('fin', 'Vuelta completa. Revisa el vídeo y pulsa analizar.');
  $('#btn-rec').textContent = 'Grabar';
  $('#btn-next').disabled = true;
}

async function enviarVideo(fichero, tramos) {
  const fd = new FormData();
  fd.append('video', fichero, fichero.name || `vuelta360.${(fichero.type || '').includes('mp4') ? 'mp4' : 'webm'}`);
  if (tramos?.length) fd.append('tramos', JSON.stringify(tramos));
  const t0 = Date.now();
  const pinta = () => { $('#danos').innerHTML = `<article class="card"><span class="state busy">Analizando el vídeo con IA y preparando la ficha… ${mmss((Date.now() - t0) / 1000)}</span><p class="muted">Suele tardar 1–2 minutos. Mientras, puedes revisar los neumáticos.</p></article>`; };
  pinta(); const reloj = setInterval(pinta, 1000);
  try {
    state.ficha = await api('POST', `/inspeccion/${state.id}/video360`, fd);
    clearInterval(reloj);
    pintarDanos();
  } catch (e) {
    clearInterval(reloj);
    $('#danos').innerHTML = `<article class="card"><span class="state err">Error al analizar: ${e.message}</span></article>`;
  }
}

const normMatricula = m => (m || '').toUpperCase().replace(/[^A-Z0-9]/g, '');

function comprobarMatricula() {
  const aviso = $('#aviso-matricula');
  const leida = state.ficha?.vehiculo?.matricula;
  if (!leida || normMatricula(leida) === normMatricula(state.matricula)) { aviso.hidden = true; return; }
  aviso.innerHTML = `
    <b>¿La matrícula es correcta?</b>
    <p class="muted">En el vídeo se lee <b>${leida}</b>, pero se introdujo <b>${state.matricula}</b>.</p>
    <div class="row">
      <button class="btn small" data-m="${leida}">Usar ${leida}</button>
      <button class="btn small" data-m="${state.matricula}">Mantener ${state.matricula}</button>
    </div>`;
  aviso.hidden = false;
  $$('button', aviso).forEach(b => b.addEventListener('click', async () => {
    const m = b.dataset.m;
    try {
      const r = await api('PUT', `/inspeccion/${state.id}/matricula`, { matricula: m });
      state.matricula = r.matricula || m;
      if (state.ficha) state.ficha.vehiculo.matricula = state.matricula;
      $('#hdr-matricula').textContent = state.matricula;
      aviso.hidden = true;
    } catch (e) { alert('No se pudo cambiar la matrícula: ' + e.message); }
  }));
}

function pintarDanos() {
  const f = state.ficha;
  if (!f) return;
  comprobarMatricula();
  const filas = f.danos.map(d => `
    <tr><td>${d.n}</td><td>${d.pieza.replaceAll('_', ' ')}${d.posicion ? ' · ' + d.posicion.replaceAll('_', ' ') : ''}<br>
      <span class="muted">${d.descripcion}</span></td><td>${chip(d.estado)}</td></tr>`).join('');
  $('#danos').innerHTML = `
    <article class="card">
      <header class="card-h"><b>${f.danos.length} desperfecto(s)</b><span class="muted">${f.vehiculo?.modelo ?? ''} ${f.vehiculo?.color ?? ''}</span></header>
      <table class="tabla"><tr><th>Nº</th><th>Zona</th><th>Estado</th></tr>${filas}</table>
      ${f.sin_danos?.length ? `<p class="muted">Sin daños apreciables en: ${f.sin_danos.join(', ')}.</p>` : ''}
      ${f.errores?.length ? `<p class="state err">${f.errores.join(' · ')}</p>` : ''}
      ${f.ficha_url ? `<a class="btn small" href="${API + f.ficha_url}" target="_blank">Ver ficha de entrada</a>` : ''}
    </article>`;
}

$('#btn-cam').addEventListener('click', abrirCamara);
$('#btn-rec').addEventListener('click', () => (rec.recorder?.state === 'recording' ? pararGrabacion() : empezarGrabacion()));
$('#btn-next').addEventListener('click', () => irATramo(rec.idx + 1));
$('#btn-repetir').addEventListener('click', () => {
  $('#rec-result').hidden = true; rec.idx = -1; rec.blob = null; $('#in-video').value = ''; pintarProgreso();
});
$('#btn-enviar').addEventListener('click', () => rec.blob && enviarVideo(rec.blob, rec.tramos));
$('#in-video').addEventListener('change', e => {
  const f = e.target.files[0];
  if (!f) return;
  // Vídeo ya grabado: se enseña antes de analizar (sin tramos de la guía)
  rec.blob = f; rec.tramos = null;
  $('#rec-preview').src = URL.createObjectURL(f);
  $('#btn-repetir').textContent = 'Quitar vídeo';
  $('#rec-result').hidden = false;
  $('#rec-result').scrollIntoView({ behavior: 'smooth', block: 'center' });
});

/* ---------------- 5 · Informe (N4) ---------------- */

function generarInformeLocal() {
  // Solo para datos de prueba: el informe real lo genera core/n4_informe.py.
  const neumaticos = POSICIONES.map(pos => {
    const n = state.neumaticos[pos];
    const prof = n.manual?.profundidad_mm || n.n3?.profundidad_mm || {};
    const vals = Object.values(prof).filter(v => v != null);
    const minima = vals.length ? Math.min(...vals) : null;
    return { posicion: pos, medida: n.manual?.medida || medidaDe(n.n2) || null,
             antiguedad_anios: null, minima_mm: minima, estado: estadoSemaforo(minima), avisos: [] };
  });
  const malos = neumaticos.filter(n => n.estado === 'cambiar' || n.estado === 'ilegal').map(n => n.posicion);
  const ejes = [];
  if (malos.some(p => p.startsWith('D'))) ejes.push('delantero');
  if (malos.some(p => p.startsWith('T'))) ejes.push('trasero');
  return { nivel: 4, matricula: state.matricula, neumaticos,
           recomendacion: ejes.length ? `Cambiar el eje ${ejes.join(' y el ')}` : 'Neumáticos en buen estado', informe_url: null, errores: [] };
}

// ¿Qué falta antes de poder generar el informe? Cuenta lo leído y lo corregido a mano.
function tieneMedida(pos) {
  const n = state.neumaticos[pos];
  return Boolean(n.manual?.medida || (n.n2 && n.n2.ancho_mm != null));
}
function tieneProfundidad(pos) {
  const n = state.neumaticos[pos];
  const valores = Object.values(n.manual?.profundidad_mm || n.n3?.profundidad_mm || {});
  return valores.some(v => v != null && !isNaN(v));
}

function pintarChecklist() {
  const faltanFlancos = POSICIONES.filter(p => !tieneMedida(p));
  const faltanBandas = POSICIONES.filter(p => !tieneProfundidad(p));
  const items = [
    { ok: !faltanFlancos.length, paso: 2, titulo: `Flancos ${4 - faltanFlancos.length}/4`,
      detalle: faltanFlancos.length ? `Falta la medida de: ${faltanFlancos.join(', ')}` : 'Medida de los 4 neumáticos' },
    { ok: !faltanBandas.length, paso: 3, titulo: `Bandas ${4 - faltanBandas.length}/4`,
      detalle: faltanBandas.length ? `Falta la profundidad de: ${faltanBandas.join(', ')}` : 'Profundidad de los 4 neumáticos' },
    { ok: Boolean(state.ficha), paso: 4, titulo: 'Vuelta de 360°',
      detalle: state.ficha ? `${state.ficha.danos?.length ?? 0} desperfecto(s) en la ficha` : 'Falta grabar o subir el vídeo y analizarlo' },
  ];
  const completo = items.every(i => i.ok);
  $('#checklist').innerHTML = `
    <b>${completo ? 'Todo listo para generar el informe' : 'Antes de generar el informe, completa:'}</b>
    <ul>${items.map(i => `
      <li class="${i.ok ? 'ok' : 'falta'}">
        <span class="ico">${i.ok ? '✓' : '!'}</span>
        <span class="txt">${i.titulo}<small>${i.detalle}</small></span>
        ${i.ok ? '' : `<button class="btn small ir" data-paso="${i.paso}">Ir</button>`}
      </li>`).join('')}
    </ul>
    ${completo ? '' : '<p class="muted">Si un nivel no lee bien la foto, puedes escribir el dato a mano y pulsar «Guardar corrección».</p>'}`;
  $$('#checklist .ir').forEach(b => b.addEventListener('click', () => ir(+b.dataset.paso)));
  const boton = $('#btn-generar');
  boton.disabled = !completo;
  boton.textContent = $('#informe').innerHTML.trim() ? 'Volver a generar el informe' : 'Generar informe';
}

$('#btn-generar').addEventListener('click', async () => {
  const boton = $('#btn-generar');
  boton.disabled = true;
  await cargarInforme();
  boton.disabled = false;
  boton.textContent = 'Volver a generar el informe';
});

async function cargarInforme() {
  const cont = $('#informe');
  cont.innerHTML = '<p class="muted">Generando informe…</p>';
  try {
    const inf = await api('GET', `/inspeccion/${state.id}/informe`);
    const seg = state.t0 ? (Date.now() - state.t0) / 1000 : null;
    cont.innerHTML = `
      <table class="tabla">
        <tr><th>Neumático</th><th>Medida</th><th>Mín.</th><th>Estado</th></tr>
        ${inf.neumaticos.map(n => `<tr><td>${NOMBRE_POS[n.posicion] ?? n.posicion}</td><td>${n.medida ?? '—'}</td>
          <td>${n.minima_mm != null ? n.minima_mm.toFixed(1) + ' mm' : '—'}</td><td>${chip(n.estado)}</td></tr>`).join('')}
      </table>
      <div class="recomendacion">Recomendación: ${inf.recomendacion ?? '—'}</div>
      ${inf.informe_url ? `<a class="btn primary" href="${API + inf.informe_url}" target="_blank">Ver informe PDF</a>
        <form id="form-correo" class="envio-correo">
          <input type="email" id="email-cliente" placeholder="correo@cliente.com" required>
          <button class="btn" type="submit">Enviar por correo</button>
          <p id="estado-correo" class="muted"></p>
        </form>` : ''}
      ${state.ficha ? `<p class="muted">Ficha de carrocería: ${state.ficha.danos.length} desperfecto(s) registrados.</p>` : ''}
      ${seg != null ? `<p class="tiempo">Tiempo de inspección: <b>${mmss(seg)}</b> ${seg <= LIMITE_SEG ? '✓ menos de 3 min' : '· más de 3 min'}</p>` : ''}`;
    $('#form-correo')?.addEventListener('submit', enviarCorreo);
  } catch (e) {
    cont.innerHTML = `<p class="state err">No se pudo generar el informe: ${e.message}</p>`;
  }
}

async function enviarCorreo(ev) {
  ev.preventDefault();
  const email = $('#email-cliente').value.trim();
  const estado = $('#estado-correo');
  const boton = ev.target.querySelector('button');
  boton.disabled = true;
  estado.className = 'muted';
  estado.textContent = 'Enviando… (puede tardar unos segundos)';
  try {
    const r = await api('POST', `/inspeccion/${state.id}/informe/enviar`, { email });
    if (r.estado === 'enviado') {
      estado.className = 'state ok';
      estado.textContent = `Informe enviado a ${r.email} (${r.adjunto})`;
    } else {
      estado.className = 'state warn';
      estado.textContent = `En cola, aún no ha salido: ${r.aviso ?? 'Outlook lo enviará al sincronizar'}`;
    }
  } catch (e) {
    estado.className = 'state err';
    estado.textContent = `No se pudo enviar: ${e.message}`;
  } finally {
    boton.disabled = false;
  }
}

$('#btn-nueva').addEventListener('click', () => location.reload());

/* ---------------- Arranque ---------------- */

montarFlancos();
montarBandas();
pintarProgreso();
if (MOCK) { $('#banner').textContent = 'Modo prueba: datos falsos.'; $('#banner').hidden = false; }
if (!window.isSecureContext) { $('#banner').textContent = avisoSinHttps(); $('#banner').hidden = false; }
