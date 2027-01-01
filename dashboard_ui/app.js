"use strict";
/* Dashboard AutoApply. Semua teks dari lowongan dimasukkan lewat textContent, bukan innerHTML. */
const TOKEN = document.querySelector("meta[name=dash-token]").content;
const $ = (id) => document.getElementById(id);
const main = $("main");
let overview = null, run = { state: { running: false, steps: [] }, lines: [], last: 0 }, view = 0;

// ------------------------------------------------------------ helper
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked" || k === "disabled" || k === "selected") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(9).filter((x) => x !== null && x !== undefined && x !== false));
  return el;
}
function s(tag, attrs, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
async function api(path, body, raw) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "X-Dash-Token": TOKEN },
    body: raw ? body : JSON.stringify(body),
  };
  let res;
  try { res = await fetch(path, opt); } catch { throw new Error("Dashboard tidak merespons. Buka lagi aplikasi AutoApply."); }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.error || `Gagal (${res.status})`);
  }
  return raw === "blob" ? res.blob() : res.json();
}
function toast(msg, bad) {
  const el = h("div", { class: bad ? "toast bad" : "toast" }, msg);
  $("toasts").append(el);
  setTimeout(() => el.remove(), bad ? 9000 : 4500);
}
/* Jalankan aksi tombol: kunci tombol selama proses, tampilkan hasil/galat. */
const act = (fn) => async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  try { await fn(ev); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
};
const PORTAL = { jobstreet: "JobStreet", linkedin: "LinkedIn", glints: "Glints", dealls: "Dealls", kalibrr: "Kalibrr", karirhub: "Karirhub", himalayas: "Himalayas" };
const portal = (p) => PORTAL[p] || p;
const score = (n) => (n === null || n === undefined ? "" : Math.round(n));
const empty = (...t) => h("div", { class: "empty" }, ...t);
const TONE = { submitted: "good", queued: "info", needs_review: "warning", external_site: "warning", submit_unconfirmed: "serious", skipped: "" };
const JOB = { new: ["Belum dinilai", ""], scored: ["Lolos filter", "info"], skipped: ["Tidak lolos filter", ""], applied: ["Sudah dilamar", "good"], archived: ["Dilewati", ""] };
const jobChip = (st) => h("span", { class: "chip " + (JOB[st] || ["", ""])[1] }, (JOB[st] || [st])[0]);

function dialog(cls, ...content) {
  const d = $("modal");
  if (d.open) d.close();
  d.className = cls;
  d.replaceChildren(h("div", { class: "dlg" }, ...content));
  d.showModal();
  return d;
}
const closeBtn = (label = "Tutup") => h("button", { onclick: () => $("modal").close() }, label);
$("modal").addEventListener("click", (e) => { if (e.target === $("modal")) $("modal").close(); });
function confirmBox(title, text, yes) {
  return new Promise((resolve) => {
    let ok = false;
    const d = dialog("narrow", h("h2", {}, title), ...[text].flat().filter(Boolean).map((t) => (t instanceof Node ? t : h("p", {}, t))),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: () => { ok = true; d.close(); } }, yes), closeBtn("Batal")));
    d.addEventListener("close", () => resolve(ok), { once: true });
  });
}
function showShot(id) {
  dialog("photo", h("div", { class: "card-head" }, h("h2", {}, "Screenshot bukti"), closeBtn()),
    h("img", { src: "/api/shot?id=" + id, alt: "Screenshot halaman lamaran" }));
}

// ------------------------------------------------------------ proses
async function start(action, extra) {
  const r = await api("/api/run", { action, ...extra });
  toast(r.message);
  await pollRun();
}
async function startFull() {
  if (overview.problems.length) throw new Error("Pengaturan belum lengkap. Isi dulu di menu Pengaturan.");
  const q = overview.quota;
  const ok = await confirmBox("Mulai cari dan lamar?", [
    `Bot akan mencari lowongan, lalu mengirim lamaran JobStreet otomatis atas namamu. Maksimal ${q.remaining} lamaran lagi untuk 24 jam ini.`,
    "Lamaran LinkedIn hanya disiapkan. Kamu yang mengirimnya satu per satu.",
  ], "Mulai");
  if (ok) await start("full");
}
async function sendAll(list) {
  await loadOverview();
  const left = overview.quota.remaining, picked = list.slice(0, left);
  if (!picked.length) throw new Error("Kuota 24 jam sudah habis. Coba lagi nanti.");
  const ok = await confirmBox(`Kirim ${picked.length} lamaran?`, [
    h("ul", { class: "picked" }, picked.map((a) => h("li", {}, a.title, h("span", { class: "muted" }, a.company ? `, ${a.company}` : "")))),
    picked.length < list.length ? `Sisa kuota ${left}, jadi ${list.length - picked.length} lamaran lain tetap di antrean.` : null,
    "Dikirim satu per satu atas namamu dengan jeda 1 sampai 2,5 menit, dan tidak bisa ditarik dari sini. Pastikan screenshot-nya sudah kamu cek.",
  ], `Kirim ${picked.length} lamaran`);
  if (ok) await start("approve_many", { job_ids: picked.map((a) => a.job_id) });
}
const stopRun = act(async () => { toast((await api("/api/stop", {})).message); await pollRun(); });

let runTimer;
async function pollRun() {
  clearTimeout(runTimer);
  if (closed) return;
  try {
    const was = run.state.running, startedWas = run.state.started;
    const r = await api("/api/run?since=" + run.last);
    if (r.state.started !== startedWas) run.lines = [];
    run.state = r.state;
    run.last = r.log.last;
    run.lines.push(...r.log.lines);
    if (run.lines.length > 5000) run.lines = run.lines.slice(-5000);
    drawRun(r.log.lines, r.state.started !== startedWas);
    if (was && !r.state.running) finished();
  } catch { /* server ditutup: status Chrome/overview yang memberi tahu */ }
  if (!closed) runTimer = setTimeout(pollRun, run.state.running ? 1500 : 6000);
}
async function finished() {
  const res = run.state.result;
  toast({ ok: `${run.state.title}: selesai`, stopped: `${run.state.title}: dihentikan`,
    partial: `${run.state.title}: selesai, tapi ada langkah yang gagal. Lihat log di Ringkasan` }[res]
    || `${run.state.title}: gagal. Lihat log di Ringkasan`, res === "failed" || res === "partial");
  await loadOverview();
  // jangan timpa isian yang sedang diketik
  if (!["pengaturan", "pertanyaan"].includes(route()[0])) render();
  else if (route()[1] === "cv") render();
}
const MARK = { ok: "✓", failed: "!", stopped: "■", skipped: "", pending: "", running: "" };
const STEP = { ok: "Selesai", failed: "Gagal", stopped: "Dihentikan", skipped: "Tidak dijalankan", pending: "Menunggu", running: "Berjalan" };
function drawRun(fresh, reset) {
  const st = run.state, bar = $("runbar");
  bar.hidden = !st.running;
  if (st.running) {
    const i = st.steps.findIndex((x) => x.status === "running");
    const cur = st.steps[Math.max(0, i)];
    bar.replaceChildren(h("span", { class: "mark running" }),
      h("div", { class: "grow" }, h("b", {}, st.title), h("div", { class: "small muted" },
        st.stopping ? "Menunggu titik aman untuk berhenti. Lamaran yang sedang diisi diselesaikan dulu."
          : `Langkah ${Math.max(0, i) + 1} dari ${st.steps.length}: ${cur ? cur.label : ""}`
            + (cur && cur.progress ? ` (${[cur.progress, cur.eta].filter(Boolean).join(", ")})` : ""))),
      h("button", { class: "sm", disabled: st.stopping, onclick: stopRun }, "Hentikan"));
  }
  document.querySelectorAll("[data-run]").forEach((b) => { b.disabled = st.running; });
  const box = $("run-steps");
  if (box) box.replaceChildren(...st.steps.map((x) => h("li", {},
    h("span", { class: "mark " + x.status, "aria-hidden": "true" }, MARK[x.status]),
    h("span", {}, x.label), h("span", { class: "small muted" }, x.status === "running" && x.progress ? x.progress : STEP[x.status]))));
  const log = $("run-log");
  if (log) {
    $("run-empty").hidden = !!st.started;
    $("run-detail").hidden = !st.started;
    const end = log.scrollTop + log.clientHeight > log.scrollHeight - 40;
    if (reset) log.textContent = run.lines.join("\n");
    else if (fresh.length) log.append((log.textContent ? "\n" : "") + fresh.join("\n"));
    if (end || reset) log.scrollTop = log.scrollHeight;
  }
}

// ------------------------------------------------------------ rangka
const NAV = [["ringkasan", "Ringkasan"], ["lamaran", "Lamaran", "actions"], ["lowongan", "Lowongan"],
  ["pertanyaan", "Pertanyaan", "questions"], ["pengaturan", "Pengaturan"]];
const route = () => { const [p, sub] = location.hash.slice(1).split("/"); return [NAV.some((n) => n[0] === p) ? p : "ringkasan", sub || ""]; };
function drawNav() {
  $("nav").replaceChildren(...NAV.map(([id, label, cnt]) => {
    const n = cnt && overview ? overview[cnt] : 0;
    return h("a", { href: "#" + id, "aria-current": route()[0] === id ? "page" : null }, label, n ? h("span", { class: "count" }, n) : null);
  }));
  if (!overview) return;
  $("chrome-status").replaceChildren(
    h("span", { class: "chip " + (overview.chrome ? "good" : "critical") }, overview.chrome ? "Chrome bot terhubung" : "Chrome bot tertutup"),
    ...(overview.chrome ? [] : [chromeBtn("sm")]),
    ...(overview.background ? [h("button", { class: "sm", onclick: act(quitApp) }, "Tutup AutoApply")] : []));
}
let closed = false;
async function quitApp() {
  if (!(await confirmBox("Tutup AutoApply?", run.state.running
    ? "Proses yang berjalan dihentikan di titik yang aman. Lamaran yang sedang diisi diselesaikan dulu."
    : "Bot berhenti sampai kamu membuka AutoApply lagi.", "Tutup AutoApply"))) return;
  await api("/api/quit", {});
  closed = true;
  document.body.replaceChildren(h("main", {}, h("h1", {}, "AutoApply ditutup"), h("p", {}, "Tab ini boleh ditutup. Untuk memakainya lagi, buka aplikasi AutoApply.")));
}
const chromeBtn = (cls) => h("button", { class: cls, onclick: act(async () => {
  toast((await api("/api/chrome", {})).message);
  setTimeout(loadOverview, 6000);
}) }, "Buka Chrome bot");
async function loadOverview() {
  const old = overview;
  overview = await api("/api/overview");
  drawNav();
  // perbarui angka ringkasan tanpa menggambar ulang saat tidak ada yang berubah
  if (old && route()[0] === "ringkasan" && JSON.stringify(old) !== JSON.stringify(overview)) render();
}
async function render() {
  const id = ++view, [page, sub] = route();
  drawNav();
  try {
    if (!overview) await loadOverview();
    const nodes = await PAGES[page](sub);
    if (id !== view) return;
    main.replaceChildren(...nodes.filter(Boolean));
    document.title = `${NAV.find((n) => n[0] === page)[1]} · AutoApply`;
    drawRun([], true);
  } catch (e) {
    if (id === view) main.replaceChildren(h("div", { class: "notice bad" }, e.message, " ", h("button", { class: "sm", onclick: render }, "Coba lagi")));
  }
}
const head = (title, sub, ...right) => h("div", { class: "head" }, h("div", {}, h("h1", {}, title), sub ? h("p", { class: "muted" }, sub) : null), h("div", { class: "row" }, ...right));
function tabs(page, items, cur) {
  return h("div", { class: "tabs", role: "tablist" }, items.map(([id, label]) =>
    h("button", { role: "tab", "aria-selected": String(id === cur), onclick: () => { location.hash = `${page}/${id}`; } }, label)));
}

// ------------------------------------------------------------ ringkasan
function setupCard() {
  const o = overview;
  const steps = [
    [!o.problems.length, "Isi profil dan jawaban lamaran", o.problems.length ? `${o.problems.length} hal belum lengkap` : "Lengkap",
      h("a", { class: "btn sm", href: "#pengaturan/profil" }, o.problems.length ? "Isi sekarang" : "Ubah")],
    [o.cv_indexed > 0, "Unggah CV", o.cv_indexed ? `${o.cv_indexed} CV siap dipakai` : "Belum ada CV yang terbaca",
      h("a", { class: "btn sm", href: "#pengaturan/cv" }, o.cv_indexed ? "Kelola" : "Unggah")],
    [o.chrome, "Buka Chrome bot dan login", o.chrome ? "Terhubung. Pastikan sudah login JobStreet dan LinkedIn" : "Setelah login, jendelanya boleh di-minimize tapi jangan ditutup",
      o.chrome ? h("span") : chromeBtn("sm")],
  ];
  if (steps.every((x) => x[0])) return null;
  return h("section", { class: "card" }, h("h2", {}, "Siapkan dulu"),
    h("div", { class: "notice" }, h("b", {}, "Bot hanya bekerja selama komputer ini menyala."), h("ul", {},
      h("li", {}, h("b", {}, "Manual: "), "cukup laptop atau PC pribadi. Klik Cari dan lamar saat mau melamar, lalu biarkan menyala dan tidak sleep sampai prosesnya selesai."),
      h("li", {}, h("b", {}, "Otomatis setiap hari: "), "butuh komputer yang menyala terus atau VPS Windows. Nyalakan jadwalnya di ", h("a", { href: "#pengaturan/jadwal" }, "Pengaturan > Jadwal"), " dan biarkan AutoApply terbuka."))),
    h("ol", { class: "steps" }, steps.map(([ok, title, note, btn], i) => h("li", {},
      h("span", { class: "mark" + (ok ? " ok" : "") }, ok ? "✓" : i + 1),
      h("div", {}, title, h("div", { class: "small muted" }, note)), btn))));
}
function chart(daily) {
  const W = Math.max(280, Math.min(1000, main.clientWidth - 106)), H = 190, L = 34, B = 26, T = 18, max = Math.max(4, ...daily.map((d) => d.n));
  const step = Math.max(1, Math.ceil(max / 4)), top = step * Math.ceil(max / step);
  const y = (n) => T + (H - T - B) * (1 - n / top), band = (W - L) / daily.length, w = Math.min(24, band - 4), every = Math.ceil(56 / band);
  const date = (d) => new Date(d + "T12:00:00").toLocaleDateString("id-ID", { day: "numeric", month: "short" });
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": "Lamaran terkirim per hari" });
  for (let n = 0; n <= top; n += step) {
    svg.append(s("line", { class: n ? "grid" : "base", x1: L, x2: W, y1: y(n), y2: y(n) }), s("text", { x: L - 10, y: y(n) + 4, "text-anchor": "end" }, String(n)));
  }
  const peak = Math.max(...daily.map((d) => d.n));
  daily.forEach((d, i) => {
    const cx = L + band * (i + 0.5), x = cx - w / 2, yy = y(d.n), y0 = y(0), r = Math.min(4, y0 - yy);
    const g = s("g", { tabindex: 0, role: "img", "aria-label": `${date(d.day)}: ${d.n} lamaran` },
      s("rect", { class: "hit", x: cx - band / 2, y: T, width: band, height: y0 - T }));
    if (d.n) g.append(s("path", { class: "bar", d: `M${x} ${y0}V${yy + r}Q${x} ${yy} ${x + r} ${yy}H${x + w - r}Q${x + w} ${yy} ${x + w} ${yy + r}V${y0}Z` }));
    if (d.n && d.n === peak) g.append(s("text", { x: cx, y: yy - 6, "text-anchor": "middle" }, String(d.n)));
    const tip = $("tip"), show = () => {
      const b = g.getBoundingClientRect();
      tip.replaceChildren(h("b", {}, `${d.n} lamaran`), " ", h("span", { class: "muted" }, date(d.day)));
      tip.hidden = false;
      tip.style.left = Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, b.left + b.width / 2 - tip.offsetWidth / 2)) + "px";
      tip.style.top = Math.max(8, b.top - tip.offsetHeight - 4) + "px";
    };
    const hide = () => { tip.hidden = true; };
    for (const e of ["pointerenter", "focus"]) g.addEventListener(e, show);
    for (const e of ["pointerleave", "blur"]) g.addEventListener(e, hide);
    svg.append(g);
    if ((daily.length - 1 - i) % every === 0) svg.append(s("text", { x: cx, y: H - 6, "text-anchor": "middle" }, date(d.day)));
  });
  return svg;
}
const lastRun = (x) => (x ? h("span", { class: "chip " + (x.ok ? "good" : "warning") }, `Terakhir ${x.at}: ${x.note}`) : null);
function scheduleLine(sc) {
  return h("div", { class: "row" }, h("span", {}, sc.enabled ? `Jadwal aktif. Berikutnya ${sc.next || "belum ada, pilih harinya dulu"}.` : "Jadwal otomatis mati."),
    sc.enabled ? lastRun(sc.last) : null, h("a", { class: "btn sm", href: "#pengaturan/jadwal" }, sc.enabled ? "Ubah jadwal" : "Atur jadwal"));
}
function ringkasan() {
  const o = overview, q = o.quota, sum = o.daily.reduce((a, d) => a + d.n, 0);
  $("tip").hidden = true;
  const tile = (label, value, note, href, extra) => h(href ? "a" : "div", { class: "tile", href }, h("span", { class: "muted small" }, label), h("b", {}, value), h("span", { class: "muted small" }, note), extra);
  const fill = h("i"); fill.style.width = `${q.cap ? Math.min(100, (q.used / q.cap) * 100) : 0}%`;
  const blocked = o.problems.length ? "Lengkapi pengaturan dulu" : !o.chrome ? "Buka Chrome bot dulu" : "";
  return [
    head("Ringkasan", ""),
    setupCard(),
    h("div", { class: "tiles" },
      tile("Terkirim 24 jam terakhir", `${q.used} / ${q.cap}`, `Sisa kuota ${q.remaining}`, null, h("div", { class: "meter" }, fill)),
      tile("Perlu tindakanmu", o.actions, "Kirim, tinjau, atau lamar manual", "#lamaran/tindakan"),
      tile("Siap dilamar bot", o.ready, `JobStreet, skor ${o.min_score} ke atas`, "#lowongan"),
      tile("Total terkirim", o.submitted, `Dari ${o.jobs_matched} lowongan cocok`, "#lamaran/terkirim")),
    h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h2", {}, "Jalankan bot"), blocked ? h("span", { class: "chip warning" }, blocked) : null),
      h("div", { class: "row" },
        h("button", { class: "primary", "data-run": true, onclick: act(startFull) }, "Cari dan lamar"),
        h("button", { "data-run": true, onclick: act(() => start("search")) }, "Cari saja"),
        h("button", { "data-run": true, onclick: act(() => start("dry_run")) }, "Uji coba 1 formulir")),
      h("p", { class: "small muted" }, "Cari saja dan Uji coba tidak mengirim lamaran apa pun."),
      scheduleLine(o.schedule),
      h("details", {}, h("summary", {}, "Jalankan satu langkah"), h("div", { class: "row steps-one" },
        [["jobstreet_search", "Cari JobStreet"], ["discover", "Cari portal lain"], ["enrich", "Deskripsi LinkedIn"], ["jobstreet_detail", "Deskripsi JobStreet"], ["rescore", "Nilai ulang"], ["coverletter", "Buat surat"], ["linkedin_probe", "Cek Easy Apply"], ["linkedin_queue", "Siapkan LinkedIn"], ["email_sync", "Pindai Email"], ["housekeeping", "Pemeliharaan"]]
          .map(([a, l]) => h("button", { class: "sm", "data-run": true, onclick: act(() => start(a)) }, l)),
        ["glints", "dealls", "kalibrr"].map((p) => h("button", { class: "sm", "data-run": true, onclick: act(() => start("portal_queue", { job_id: p })) }, `Siapkan ${portal(p)}`)))),
      h("p", { id: "run-empty", class: "muted small" }, "Belum ada proses sejak dashboard dibuka. Langkah dan log akan muncul di sini."),
      h("div", { id: "run-detail", class: "card-head" }, h("ul", { class: "steps wide", id: "run-steps" }), h("pre", { class: "log", id: "run-log", tabindex: 0, "aria-label": "Log proses" }))),
    h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h2", {}, "Lamaran terkirim, 14 hari terakhir"), h("span", { class: "muted small" }, `${sum} lamaran`)),
      sum ? chart(o.daily) : empty("Belum ada lamaran terkirim dalam 14 hari terakhir."),
      sum ? h("details", {}, h("summary", {}, "Lihat sebagai tabel"), h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Tanggal"), h("th", { class: "num" }, "Terkirim"))),
        h("tbody", {}, [...o.daily].reverse().map((d) => h("tr", {}, h("td", {}, d.day), h("td", { class: "num" }, d.n)))))) : null),
  ];
}

// ------------------------------------------------------------ lowongan
const filter = { q: "", status: "", portal: "", page: 0 };
async function lowongan() {
  const box = h("div");
  let seq = 0, timer;
  const load = async () => {
    const id = ++seq;
    const r = await api("/api/jobs?" + new URLSearchParams(filter));
    if (id !== seq) return;
    if (sel.options.length === 1) sel.append(...r.portals.map((p) => h("option", { value: p, selected: p === filter.portal }, portal(p))));
    const pages = Math.max(1, Math.ceil(r.total / r.page_size));
    const go = (d) => act(async () => { filter.page += d; await load(); scrollTo(0, 0); });
    box.replaceChildren(!r.rows.length
      ? empty(filter.q || filter.status || filter.portal ? "Tidak ada lowongan yang cocok dengan filter ini." : "Belum ada lowongan. Klik Cari saja di Ringkasan untuk mulai.")
      : h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", { class: "num" }, "Skor"), h("th", {}, "Lowongan"), h("th", {}, "Portal"), h("th", {}, "Status"), h("th", {}, "Terakhir terlihat"))),
        h("tbody", {}, r.rows.map((j) => h("tr", {}, h("td", { class: "num" }, score(j.score)),
          h("td", { class: "title" }, h("button", { class: "link", onclick: act(() => openJob(j.portal, j.job_id, load)) }, j.title || "(tanpa judul)"),
            h("div", { class: "small muted" }, [j.company, j.location, j.salary].filter(Boolean).join(" · "))),
          h("td", { class: "nowrap" }, portal(j.portal)), h("td", {}, jobChip(j.status)), h("td", { class: "nowrap muted" }, j.seen)))))),
      h("div", { class: "card-head" }, h("span", { class: "muted small" }, `${r.total} lowongan`),
        pages > 1 ? h("div", { class: "row" }, h("button", { class: "sm", disabled: r.page === 0, onclick: go(-1) }, "Sebelumnya"),
          h("span", { class: "small muted" }, `Halaman ${r.page + 1} dari ${pages}`), h("button", { class: "sm", disabled: r.page + 1 >= pages, onclick: go(1) }, "Berikutnya")) : null));
  };
  const set = (k) => (e) => { filter[k] = e.target.value; filter.page = 0; clearTimeout(timer); timer = setTimeout(() => load().catch((x) => toast(x.message, true)), k === "q" ? 250 : 0); };
  const sel = h("select", { "aria-label": "Portal", onchange: set("portal") }, h("option", { value: "" }, "Semua portal"));
  await load();
  return [head("Lowongan", "Diurutkan dari yang paling cocok dengan profilmu."),
    h("section", { class: "card" }, h("div", { class: "filters" },
      h("input", { type: "search", placeholder: "Cari judul atau perusahaan", "aria-label": "Cari judul atau perusahaan", value: filter.q, oninput: set("q") }),
      h("select", { "aria-label": "Status", onchange: set("status") }, h("option", { value: "" }, "Semua kecuali dilewati"),
        Object.entries(JOB).map(([k, v]) => h("option", { value: k, selected: k === filter.status }, v[0]))), sel), box)];
}
const chips = (list) => h("div", { class: "row" }, list.map((t) => h("span", { class: "tag plain" }, t)));
function skillBox(k) {
  if (!k || !(k.matched.length + k.unwritten.length + k.missing.length)) return null;
  const part = (title, list) => (list.length ? h("div", {}, h("p", { class: "small muted" }, title), chips(list)) : null);
  return h("div", { class: "skills" }, h("h2", {}, "Skill di iklan dan CV-mu"),
    part("Ada di CV", k.matched), part("Ada di profil, belum tertulis di CV", k.unwritten), part("Tidak ada di CV maupun profil", k.missing));
}
function showTextDialog(title, subtitle, text) {
  dialog("", h("div", { class: "card-head" }, h("div", {}, h("h2", {}, title), subtitle ? h("p", { class: "small muted" }, subtitle) : null), closeBtn()),
    h("div", { class: "prose" }, text),
    h("div", { class: "row" }, h("button", { class: "sm primary", onclick: act(async () => { await navigator.clipboard.writeText(text); toast("Teks disalin"); }) }, "Salin teks"), closeBtn()));
}
async function openTailor(p, id) {
  const r = await api("/api/cv/tailor", { portal: p, job_id: id });
  toast(r.message);
  showTextDialog("CV Tailored (Anti-Halusinasi)", r.docx_path ? `Tersimpan di: ${r.docx_path}` : `Tersimpan di: ${r.md_path}`, r.markdown);
}
async function openPrep(p, id) {
  const r = await api("/api/prep", { portal: p, job_id: id, use_ai: false });
  toast(r.message);
  showTextDialog("Lembar Persiapan Wawancara", `Tersimpan di: ${r.path}`, r.markdown);
}
async function openJob(p, id, refresh) {
  const j = await api("/api/job?" + new URLSearchParams({ portal: p, id }));
  const doAct = (action) => act(async () => {
    toast((await api("/api/job", { portal: p, job_id: id, action })).message);
    $("modal").close();
    await Promise.all([refresh(), loadOverview()]);
  });
  dialog("", h("div", {}, h("h2", {}, j.title || "(tanpa judul)"), h("p", { class: "muted" }, [j.company, j.location, j.salary, portal(p)].filter(Boolean).join(" · "))),
    h("div", { class: "row" }, jobChip(j.status), j.score === null ? null : h("span", { class: "small" }, `Skor ${score(j.score)}`), j.cv ? h("span", { class: "small muted" }, `CV: ${j.cv}`) : null),
    j.reason ? h("p", { class: "small muted" }, j.reason) : null,
    h("div", { class: "row" }, j.url ? h("a", { class: "btn", href: j.url, target: "_blank", rel: "noopener noreferrer" }, "Buka lowongan") : null,
      j.cv ? h("button", { onclick: act(() => openTailor(p, id)) }, "Buat CV Tailored") : null,
      h("button", { onclick: act(() => openPrep(p, id)) }, "Prep Wawancara"),
      j.status === "applied" ? null : h("button", { onclick: doAct("applied") }, "Sudah saya lamar"),
      j.status === "archived" ? h("button", { onclick: doAct("restore") }, "Kembalikan") : j.status === "applied" ? null : h("button", { onclick: doAct("archive") }, "Lewati"), closeBtn()),
    j.history.length ? h("div", {}, h("h2", {}, "Riwayat"), h("ul", { class: "steps" }, j.history.map((x) => h("li", {}, h("span"), h("span", {}, x.label, h("span", { class: "small muted" }, "  " + x.time)),
      x.shot ? h("button", { class: "sm", onclick: () => showShot(x.id) }, "Screenshot") : h("span"))))) : null,
    skillBox(j.skills),
    j.letter ? h("div", {}, h("h2", {}, "Surat lamaran"), h("div", { class: "prose" }, j.letter)) : null,
    j.description ? h("div", {}, h("h2", {}, "Deskripsi"), h("div", { class: "prose" }, j.description)) : null);
}

// ------------------------------------------------------------ lamaran
const APP_TABS = [["tindakan", "Perlu tindakan", "actions"], ["terkirim", "Terkirim", "submitted"], ["kanban", "Kanban", "kanban"], ["followup", "Waktunya follow up", "followup"], ["balasan", "Balasan", "outcomes"], ["gagal", "Gagal", "failed"], ["semua", "Semua", ""]];
const HINT = {
  queued: "Formulir sudah terisi. Cek screenshot, lalu kirim. Untuk Glints, Dealls, dan Kalibrr, kirim sendiri di tab Chrome-nya lalu klik Sudah saya lamar. Tab-nya sudah tertutup? Klik Siapkan ulang.",
  needs_review: "Ada pertanyaan tanpa jawaban, atau tab-nya tertutup. Jawab di menu Pertanyaan, coba ulang, atau isi sendiri.",
  submit_unconfirmed: "Bot sudah menekan kirim tetapi tidak bisa memastikan hasilnya. Cek di situsnya atau pindai email.",
  external_site: "Lamaran di situs perusahaan / portal lain. Bisa dibantu Isi otomatis ATS di Chrome, lalu kamu cek & Submit.",
};
const OUTCOME = [
  ["no_reply", "Belum ada kabar"], ["replied", "Dibalas"], ["test", "Psikotes / Tes"],
  ["hr_interview", "Wawancara HR"], ["user_interview", "Wawancara User"], ["interview", "Wawancara"],
  ["offer", "Offering"], ["accepted", "Diterima"], ["rejected", "Ditolak"], ["ghosted", "Ghosted"],
];
function openCrm(a, onDone) {
  const stageSel = h("select", { name: "stage" }, OUTCOME.map(([v, l]) => h("option", { value: v === "no_reply" ? "" : v, selected: (v === "no_reply" ? "" : v) === (a.outcome || "") }, l)));
  const rec = h("input", { name: "recruiter", value: a.recruiter || "", placeholder: "Nama HR, email, atau link meeting" });
  const sched = h("input", { name: "interview_at_sched", type: "datetime-local", value: (a.interview_at_sched || "").slice(0, 16) });
  const sal = h("input", { name: "salary_offered", value: a.salary_offered || "", placeholder: "Contoh: Rp 12.000.000" });
  const notes = h("textarea", { name: "notes", value: a.notes || "", placeholder: "Catatan wawancara, pertanyaan, feedback..." });
  const save = act(async () => {
    const r = await api("/api/crm", { portal: a.portal, job_id: a.job_id, stage: stageSel.value, recruiter: rec.value, interview_at_sched: sched.value, salary_offered: sal.value, notes: notes.value });
    toast(r.message);
    $("modal").close();
    if (onDone) await onDone();
  });
  const icsHref = `/api/ics?${new URLSearchParams({ portal: a.portal, id: a.job_id })}`;
  dialog("", h("div", { class: "card-head" }, h("div", {}, h("h2", {}, `CRM: ${a.title}`), h("p", { class: "small muted" }, `${a.company} · ${portal(a.portal)}`)), closeBtn()),
    h("div", { class: "grid2" },
      field("Tahap lamaran", stageSel), field("Kontak rekruter / link", rec),
      field("Jadwal wawancara (WIB)", sched, "Isi lalu simpan untuk mengunduh file kalender (.ics)."), field("Tawaran gaji", sal),
      field("Catatan", notes, "", true)),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: save }, "Simpan CRM"),
      a.interview_at_sched ? h("a", { class: "btn sm", href: icsHref }, "Unduh Kalender (.ics)") : null,
      h("button", { class: "sm", onclick: act(() => openPrep(a.portal, a.job_id)) }, "Prep Wawancara"),
      closeBtn()));
}
async function lamaran(sub) {
  const tab = APP_TABS.find((t) => t[0] === sub) || APP_TABS[0];
  const { rows } = ["outcomes", "kanban"].includes(tab[2]) ? { rows: [] } : await api("/api/applications?kind=" + tab[2]);
  const suggestions = tab[2] === "actions" ? (await api("/api/email/suggestions")).rows : [];
  const xls = h("button", { onclick: act(async () => {
    const url = URL.createObjectURL(await api("/api/export", new Blob(["{}"]), "blob"));
    h("a", { href: url, download: "lamaran-autoapply.xlsx" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }) }, "Unduh Excel");
  const scanBtn = h("button", { onclick: act(async () => { toast((await api("/api/email/scan", {})).message); await reload(); }) }, "Pindai Email");
  let body;
  if (tab[2] === "outcomes") body = outcomeStats(await api("/api/outcomes"));
  else if (tab[2] === "kanban") body = kanbanView(await api("/api/kanban"));
  else if (tab[2] === "actions") body = (!rows.length && !suggestions.length) ? empty("Tidak ada yang perlu ditindaklanjuti.") : actionList(rows, suggestions);
  else if (!rows.length) body = empty({ submitted: "Belum ada lamaran terkirim.", followup: "Tidak ada lamaran yang perlu di-follow up sekarang.", failed: "Tidak ada lamaran gagal.", "": "Belum ada lamaran." }[tab[2]]);
  else body = tab[2] === "followup" ? followList(rows) : appList(rows);
  return [head("Lamaran", "", scanBtn, xls), tabs("lamaran", APP_TABS, tab[0]), h("section", { class: "card" }, body)];
}
function kanbanView(kb) {
  const total = kb.columns.reduce((s, c) => s + c.items.length, 0);
  if (!total) return empty("Belum ada lamaran terkirim untuk ditampilkan di Kanban.");
  return h("div", { class: "kanban" }, kb.columns.map((col) => h("div", { class: "kcol" },
    h("div", { class: "kcol-head" }, h("span", {}, col.label), h("span", { class: "count" }, col.items.length)),
    col.items.length ? col.items.map((a) => {
      const sel = h("select", { "aria-label": "Ubah tahap " + a.title, onchange: async () => {
        sel.disabled = true;
        try { toast((await api("/api/job", { portal: a.portal, job_id: a.job_id, action: sel.value })).message); await render(); }
        catch (e) { toast(e.message, true); sel.disabled = false; }
      } }, OUTCOME.map(([v, l]) => h("option", { value: v, selected: v === (a.outcome || "no_reply") }, l)));
      return h("div", { class: "kcard" },
        h("button", { class: "link", onclick: act(() => openJob(a.portal, a.job_id, render)) }, a.title),
        h("div", { class: "small muted" }, `${a.company} · ${portal(a.portal)}`),
        a.interview_at_sched ? h("div", { class: "small" }, `Jadwal: ${a.interview_at_sched.replace("T", " ")}`) : null,
        a.notes ? h("div", { class: "small muted" }, a.notes.slice(0, 70)) : null,
        sel,
        h("div", { class: "row" },
          h("button", { class: "sm", onclick: () => openCrm(a, render) }, "Catatan CRM"),
          h("button", { class: "sm", onclick: act(() => openPrep(a.portal, a.job_id)) }, "Prep")));
    }) : h("p", { class: "small muted" }, "Kosong"))));
}
const reload = async () => { await loadOverview(); await render(); };
const jobAct = (a, action) => act(async () => { toast((await api("/api/job", { portal: a.portal, job_id: a.job_id, action })).message); await reload(); });
const requeueBtn = (a) => (a.can_requeue ? h("button", { class: "sm", onclick: jobAct(a, "requeue") }, a.portal === "jobstreet" ? "Antrekan lagi" : "Siapkan ulang") : null);
const titleCell = (a) => h("div", {}, h("button", { class: "link", onclick: act(() => openJob(a.portal, a.job_id, render)) }, a.title),
  h("div", { class: "small muted" }, [a.company, a.location, portal(a.portal), a.score === null ? "" : `skor ${score(a.score)}`].filter(Boolean).join(" · ")));
function emailSuggestionBox(list) {
  if (!list || !list.length) return null;
  const decide = (id, accept) => act(async () => { toast((await api("/api/email/suggestion", { id, accept })).message); await reload(); });
  return h("div", { class: "actions" }, h("div", { class: "card-head" },
    h("div", {}, h("h2", {}, `Usulan kabar dari email (${list.length})`), h("p", { class: "small muted" }, "Hasil pemindaian email read-only. Periksa sebelum diterapkan."))),
    h("div", { class: "scroll" }, h("table", {}, h("tbody", {}, list.map((s) => h("tr", {},
      h("td", { class: "title" }, h("b", {}, `${s.title} — ${s.company}`), h("div", { class: "small" }, `Usulan: ${s.stage_label}`),
        h("div", { class: "small muted" }, `${s.subject} (${s.sender})`)),
      h("td", { class: "act" }, h("div", { class: "row" },
        h("button", { class: "sm primary", onclick: decide(s.id, true) }, "Terapkan"),
        h("button", { class: "sm", onclick: decide(s.id, false) }, "Abaikan")))))))));
}
function actionList(rows, suggestions) {
  const groups = Object.keys(HINT).map((k) => [k, rows.filter((r) => r.result === k)]).filter((g) => g[1].length);
  return [emailSuggestionBox(suggestions), ...groups.map(([k, list]) => h("div", { class: "actions" }, h("div", { class: "card-head" },
    h("div", {}, h("h2", {}, `${list[0].label.replace(/ \(.*/, "")} (${list.length})`), h("p", { class: "small muted" }, HINT[k])),
    k === "queued" && list.filter((a) => a.portal === "linkedin").length > 1 ? h("button", { class: "primary", "data-run": true, onclick: act(() => sendAll(list.filter((a) => a.portal === "linkedin"))) }, "Kirim semua") : null),
    h("div", { class: "scroll" }, h("table", {}, h("tbody", {}, list.map((a) => h("tr", {}, h("td", { class: "title" }, titleCell(a)), h("td", { class: "act" }, h("div", { class: "row" },
      a.shot ? h("button", { class: "sm", onclick: () => showShot(a.id) }, "Screenshot") : null,
      k === "queued" && a.portal === "linkedin" ? h("button", { class: "sm primary", "data-run": true, onclick: act(async () => {
        if (await confirmBox("Kirim lamaran ini?", [`${a.title}, ${a.company}`, "Lamaran dikirim ke perusahaan atas namamu dan tidak bisa ditarik dari sini."], "Kirim lamaran")) await start("approve", { job_id: a.job_id });
      }) }, "Kirim lamaran") : h("a", { class: "btn sm", href: a.url, target: "_blank", rel: "noopener noreferrer" }, "Buka lowongan"),
      k === "external_site" && ["glints", "dealls", "kalibrr"].includes(a.portal) ? h("button", { class: "sm", "data-run": true, onclick: act(() => start("portal_prepare", { job_id: `${a.portal}:${a.job_id}` })) }, "Siapkan di Chrome") : null,
      k === "external_site" ? h("button", { class: "sm", "data-run": true, onclick: act(() => start("ats_autofill", { job_id: `${a.portal}:${a.job_id}` })) }, "Isi otomatis ATS") : null,
      requeueBtn(a),
      k === "queued" && a.portal === "linkedin" ? null : h("button", { class: "sm", onclick: jobAct(a, "applied") }, "Sudah saya lamar"),
      h("button", { class: "sm", onclick: jobAct(a, "archive") }, "Lewati"))))))))))].filter(Boolean);
}
function outcomeCell(a) {
  if (a.result !== "submitted") return h("td");
  const sel = h("select", { class: "sm", "aria-label": "Kabar dari " + (a.company || a.title), onchange: async () => {
    const before = a.outcome || "no_reply";
    sel.disabled = true;
    try {
      toast((await api("/api/job", { portal: a.portal, job_id: a.job_id, action: sel.value })).message);
      a.outcome = sel.value === "no_reply" ? "" : sel.value;
    } catch (e) { sel.value = before; toast(e.message, true); } finally { sel.disabled = false; }
  } }, OUTCOME.map(([v, l]) => h("option", { value: v, selected: v === (a.outcome || "no_reply") }, l)));
  return h("td", {}, sel, a.followups ? h("div", { class: "small muted nowrap" }, `Follow up ${a.followups}x, ${a.followed} `,
    h("button", { class: "link small", onclick: jobAct(a, "undo_followup") }, "Batalkan")) : null);
}
function appList(rows) {
  const box = h("div"), draw = (q) => {
    const hit = rows.filter((a) => `${a.title} ${a.company}`.toLowerCase().includes(q.trim().toLowerCase()));
    box.replaceChildren(hit.length ? appTable(hit) : empty("Tidak ada lamaran yang cocok."));
  };
  draw("");
  return [h("input", { type: "search", placeholder: "Cari posisi atau perusahaan", "aria-label": "Cari posisi atau perusahaan", oninput: (e) => draw(e.target.value) }), box];
}
const FEW = 10;
function outcomeStats(st) {
  if (!st.portal.length) return empty("Belum ada lamaran terkirim.");
  const table = (title, rows, name) => h("div", {}, h("h2", {}, title), h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, title === "Per CV" ? "CV" : "Portal"), ["Terkirim", "Dijawab", "Wawancara", "Ditolak", "Tingkat jawaban"].map((t) => h("th", { class: "num" }, t)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, h("td", { class: "title" }, name(r.name)),
      [r.sent, r.answered, r.interview, r.rejected].map((n) => h("td", { class: "num" }, n)),
      h("td", { class: "num" }, r.sent < FEW ? h("span", { class: "muted" }, "Data belum cukup") : `${Math.round((r.answered / r.sent) * 100)}%`)))))));
  return [h("p", { class: "small muted" }, `Dihitung dari kabar yang kamu catat di tab Terkirim. Dijawab mencakup balasan, wawancara, dan penolakan. Persentase muncul setelah ${FEW} lamaran supaya tidak menyesatkan.`),
    table("Per CV", st.cv, (n) => n || "Tidak tercatat"), table("Per portal", st.portal, portal)];
}
const appTable = (rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Lowongan"), h("th", {}, "Status"), rows.some((a) => a.result === "submitted") ? h("th", {}, "Kabar") : null, h("th", {}, "Waktu (WIB)"), h("th", {}, "CV"), h("th", {}))),
  h("tbody", {}, rows.map((a) => h("tr", {}, h("td", { class: "title" }, titleCell(a)), h("td", {}, h("span", { class: "chip " + (TONE[a.result] ?? "critical") }, a.label)),
    rows.some((x) => x.result === "submitted") ? outcomeCell(a) : null, h("td", { class: "nowrap" }, a.time), h("td", { class: "small" }, a.cv), h("td", { class: "act" }, h("div", { class: "row" },
      a.result === "submitted" ? h("button", { class: "sm", onclick: () => openCrm(a, render) }, a.notes || a.interview_at_sched ? "CRM *" : "CRM") : null,
      a.shot ? h("button", { class: "sm", onclick: () => showShot(a.id) }, "Screenshot") : null,
      requeueBtn(a))))))));
const followList = (rows) => [h("p", { class: "small muted" }, "Salin pesannya lalu kirim sendiri lewat email atau LinkedIn. Cukup sekali, maksimal dua kali dengan jeda seminggu. Kalau sudah dibalas, catat kabarnya supaya lamarannya tidak muncul lagi di sini."),
  h("div", {}, rows.map((r) => h("details", {}, h("summary", {}, `${r.title}, ${r.company} (${r.days} hari lalu${r.followups ? ", sudah di-follow up 1x" : ""})`),
    h("div", { class: "dlg" }, h("div", { class: "prose" }, r.text), h("div", {}, h("button", { class: "sm", onclick: act(async () => { await navigator.clipboard.writeText(r.text); toast("Pesan disalin"); }) }, "Salin pesan"), " ",
      h("button", { class: "sm", onclick: jobAct(r, "followed_up") }, "Sudah saya follow up"), " ",
      OUTCOME.slice(1, 4).map(([v, l]) => [h("button", { class: "sm", onclick: jobAct(r, v) }, l), " "]))))))];

// ------------------------------------------------------------ pertanyaan
function ruleTesterCard() {
  const input = h("input", { placeholder: "Tempel contoh pertanyaan, mis. Berapa ekspektasi gaji kamu?", "aria-label": "Uji teks pertanyaan" });
  const out = h("div", { class: "small" });
  const runTest = act(async () => {
    const r = await api("/api/screening/test", { question: input.value });
    out.replaceChildren(h("div", { class: "notice" + (r.status === "blocked" ? " bad" : "") },
      h("b", {}, r.status === "matched" ? `Terjawab: "${r.answer}"` : r.status === "blocked" ? "Diblokir (wajib manual)" : "Tidak terjawab (bot berhenti)"),
      h("p", { class: "small muted" }, r.note + (r.pattern ? ` Pola: ${r.pattern}` : ""))));
  });
  return h("section", { class: "card" }, h("h2", {}, "Uji aturan screening"),
    h("p", { class: "small muted" }, "Cek apakah pertanyaan tertentu akan dijawab bot atau dihentikan oleh screening.yaml."),
    h("div", { class: "qa" }, input, h("button", { class: "sm", onclick: runTest }, "Uji")), out);
}
async function pertanyaan() {
  const { rows, ai } = await api("/api/questions");
  const open = rows.filter((r) => !r.blocked), manual = rows.filter((r) => r.blocked);
  const item = (r) => {
    const input = h("input", { placeholder: "Jawabanmu, misalnya Yes, No, atau 2 years", "aria-label": "Jawaban untuk: " + r.q });
    const pat = h("input", { value: r.pattern, "aria-label": "Pola pencocokan" });
    const hint = h("p", { class: "small muted", "aria-live": "polite", hidden: true });
    const suggest = act(async () => {
      hint.hidden = false;
      hint.textContent = "Mencari jawabannya di CV dan profilmu";
      try {
        const s = await api("/api/ai/suggest", { question: r.q });
        if (s.answer) input.value = s.answer;
        hint.textContent = s.answer ? `Saran AI, dari: "${s.basis}". Periksa dulu sebelum disimpan.` : "AI tidak menemukan jawabannya di CV atau profilmu. Jawab sendiri.";
      } catch (x) { hint.hidden = true; throw x; }
    });
    const row = h("form", { class: "card", onsubmit: async (e) => {
      e.preventDefault();
      try { toast((await api("/api/rule", { question: r.q, value: input.value, pattern: pat.value })).message); row.remove(); loadOverview(); } catch (x) { toast(x.message, true); }
    } }, h("div", {}, h("b", {}, r.q), h("div", { class: "small muted" }, `Muncul ${r.n} kali, terakhir ${r.time}`)),
    r.tried ? h("p", { class: "small" }, `Jawaban "${r.tried}" tidak ada di pilihan formulir. Tulis jawaban yang sesuai dengan pilihannya.`) : null,
    r.options.length ? h("p", { class: "small muted" }, "Pilihan di formulir: " + r.options.join(" / ")) : null,
    h("div", { class: "qa" }, input, h("div", { class: "row" }, ai ? h("button", { type: "button", onclick: suggest }, "Sarankan") : null, h("button", { class: "primary" }, "Simpan jawaban"))), hint,
    h("details", {}, h("summary", {}, "Pola pencocokan (lanjutan)"), h("p", { class: "small muted" }, "Regex. Persingkat supaya jawaban ini juga dipakai untuk pertanyaan yang mirip."), pat));
    return row;
  };
  return [head("Pertanyaan", "Bot berhenti di pertanyaan yang belum punya jawaban. Jawab sekali, dipakai seterusnya."),
    ruleTesterCard(),
    open.length ? open.map(item) : h("section", { class: "card" }, empty("Tidak ada pertanyaan yang menunggu jawaban.")),
    open.length ? h("p", { class: "small muted" }, "Setelah dijawab, lowongan yang tertahan dicoba lagi otomatis di proses lamar berikutnya.") : null,
    manual.length ? h("section", { class: "card" }, h("h2", {}, "Selalu dijawab manual"), h("p", { class: "small muted" }, "Data pribadi atau topik legal. Bot sengaja tidak menjawabnya."), h("ul", {}, manual.map((r) => h("li", {}, r.q)))) : null,
  ].flat();
}

// ------------------------------------------------------------ pengaturan
const SET_TABS = [["profil", "Profil"], ["jawaban", "Jawaban lamaran"], ["cv", "CV"], ["pencarian", "Pencarian dan batas"], ["jadwal", "Jadwal"], ["ai", "AI"], ["alat", "Notifikasi & Pemeliharaan"], ["aturan", "Semua aturan jawaban"]];
let uid = 0;
function field(label, control, hint, wide) {
  const id = "f" + ++uid;
  control.id = id;
  return h("div", { class: "field" + (wide ? " wide" : "") }, h("label", { for: id }, label), control, hint ? h("span", { class: "small muted" }, hint) : null);
}
function tagField(label, name, values, hint) {
  const id = "f" + ++uid, list = [...values];
  const input = h("input", { id, placeholder: "Ketik lalu Enter" });
  const box = h("div", { class: "tags" });
  const draw = () => box.replaceChildren(...list.map((v, i) => h("span", { class: "tag" }, v, h("button", { type: "button", "aria-label": "Hapus " + v, onclick: () => { list.splice(i, 1); draw(); input.focus(); } }, "×"))), input);
  const add = () => {
    for (const v of input.value.split(/[,\n]/).map((x) => x.trim())) if (v && !list.some((x) => x.toLowerCase() === v.toLowerCase())) list.push(v);
    input.value = "";
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); draw(); input.focus(); }
    else if (e.key === "Backspace" && !input.value && list.length) { list.pop(); draw(); input.focus(); }
  });
  draw();
  const el = h("div", { class: "field wide" }, h("label", { for: id }, label), box, hint ? h("span", { class: "small muted" }, hint) : null);
  el.dataset.tags = name;
  el.read = () => { add(); draw(); return [...list]; };
  return el;
}
function settingsForm(url, fields, extra, after, sure) {
  const note = h("span", { class: "small muted" });
  const form = h("form", { novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    const btn = e.submitter, body = {};
    form.querySelectorAll("[name]").forEach((el) => { if (el.type !== "checkbox") body[el.name] = el.value; });
    form.querySelectorAll("[data-tags]").forEach((el) => { body[el.dataset.tags] = el.read(); });
    if (extra) Object.assign(body, extra(form));
    if (sure && !(await sure(body))) return;
    if (btn) btn.disabled = true;
    try {
      const r = await api(url, body);
      toast(r.message);
      await loadOverview();
      $("problems").replaceChildren(problemBox(r.problems) || "");
      if (after) return void await after();
      note.textContent = r.problems.length ? `Masih ada ${r.problems.length} hal yang belum lengkap` : "Semua pengaturan lengkap";
    } catch (x) { toast(x.message, true); } finally { if (btn) btn.disabled = false; }
  } }, h("div", { class: "grid2" }, fields.filter(Boolean)), h("div", { class: "saverow" }, h("button", { class: "primary" }, "Simpan"), note));
  return form;
}
const problemBox = (list) => (list.length ? h("details", { class: "notice" }, h("summary", {}, `${list.length} hal belum lengkap. Bot belum bisa melamar.`), h("ul", {}, list.map((p) => h("li", { class: "small" }, p)))) : null);
const select = (name, value, opts) => h("select", { name }, opts.map(([v, l]) => h("option", { value: v, selected: v === value }, l)));
const num = (name, value) => h("input", { name, inputmode: "numeric", value: value ?? "" });
const txt = (name, value, type = "text") => h("input", { name, type, value: value ?? "" });

function gapBox(rows) {
  const used = rows.filter((r) => r.jobs);
  if (!rows.length) return null;
  const list = (title, hint, items, n) => (items.length ? h("div", {}, h("b", {}, title), h("p", { class: "small muted" }, hint),
    h("ul", {}, items.map((x) => h("li", {}, x.term, h("span", { class: "muted small" }, `, diminta ${x.n} dari ${n} lowongan`))))) : null);
  return h("div", { class: "skills" }, h("h2", {}, "Saran perbaikan CV"),
    h("p", { class: "small muted" }, "Skill yang paling sering diminta lowongan yang cocok dengan tiap CV. Tulis hanya yang benar-benar kamu kuasai. Yang dikenali: skill di profilmu dan kamus bawaan, yang isinya kebanyakan bidang digital, data, dan kantor."),
    used.length ? used.map((r) => h("details", { open: used.length === 1 }, h("summary", {}, `${r.cv} (${r.jobs} lowongan)`), h("div", { class: "skills pad" },
      list("Tambahkan ke CV", "Ada di profilmu, tapi belum tertulis di CV ini.", r.unwritten, r.jobs),
      list("Belum ada di CV maupun profil", "Kalau kamu memang bisa, tambahkan ke keduanya. Kalau belum, ini bahan belajar.", r.missing, r.jobs),
      list("Sudah ada di CV", "Pertahankan.", r.matched, r.jobs),
      r.unwritten.length + r.missing.length + r.matched.length ? null : h("p", { class: "muted" }, "Tidak ada skill yang dikenali di iklan-iklannya. Lengkapi skill di tab Profil supaya perbandingannya lebih berguna."))))
      : h("p", { class: "muted" }, "Muncul setelah ada lowongan yang cocok dengan CV-mu. Klik Cari saja di Ringkasan."));
}
const SETTINGS = {
  profil({ profile: p }) {
    const modes = [["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "Onsite / WFO"]];
    const etypes = [["full-time", "Full-time"], ["contract", "Contract"], ["part-time", "Part-time"], ["internship", "Internship"], ["freelance", "Freelance"]];
    const checkGroup = (lbl, attr, opts, chosen, hint) => h("div", { class: "field wide" }, h("span", { class: "lbl" }, lbl),
      h("div", { class: "row" }, opts.map(([v, t]) => h("label", { class: "check" }, h("input", { type: "checkbox", [attr]: true, value: v, checked: (chosen || []).includes(v) }), t))),
      hint ? h("span", { class: "small muted" }, hint) : null);
    return settingsForm("/api/settings/profile", [
      field("Nama lengkap", txt("nama", p.nama)), field("Email", txt("email", p.email, "email")), field("Nomor telepon", txt("telepon", p.telepon, "tel"), "Contoh: +62 812 3456 7890"),
      field("Tahun pengalaman kerja", num("tahun_pengalaman", p.tahun_pengalaman), "Isi 0 kalau belum pernah kerja."),
      field("Level", select("level", p.level, [["", "Pilih"], ["junior", "Junior"], ["mid", "Menengah"], ["senior", "Senior"]])),
      field("Bahasa surat lamaran", select("cover_letter_language", p.cover_letter_language || "id", [["id", "Indonesia"], ["en", "Inggris"]])),
      field("Gaji minimum per bulan (Rp)", num("gaji_minimum", p.gaji_minimum), "Lowongan yang jelas di bawah angka ini dilewati. Isi 0 kalau tidak mau disaring."),
      tagField("Posisi yang dicari", "target_roles", p.target_roles, "Contoh: perawat, staf akuntansi, seo specialist. Dipakai juga sebagai kata kunci pencarian."), tagField("Skill", "skills", p.skills, "Tulis hanya yang benar-benar kamu kuasai dan ada di CV. Bot menjawab Ya untuk pertanyaan tentang skill di daftar ini."),
      tagField("Lokasi yang diterima", "lokasi_diterima", p.lokasi_diterima, "Lowongan di luar kota ini dilewati, kecuali remote. Kosongkan untuk semua lokasi."), tagField("Lewati kalau judul memuat", "dealbreaker", p.dealbreaker, "Contoh: magang, freelance"),
      tagField("Perusahaan yang diblokir (blacklist)", "exclude_companies", p.exclude_companies || [], "Misal kantor sekarang atau agensi tertentu. Lowongan dari perusahaan ini otomatis dilewati."),
      checkGroup("Mode kerja yang diterima", "data-wmode", modes, p.work_modes, "Kosongkan semua kalau menerima semua mode kerja."),
      checkGroup("Tipe kerja yang diterima", "data-etype", etypes, p.employment_types, "Kosongkan semua kalau menerima semua tipe kerja.")],
    (form) => ({
      work_modes: [...form.querySelectorAll("[data-wmode]:checked")].map((x) => x.value),
      employment_types: [...form.querySelectorAll("[data-etype]:checked")].map((x) => x.value),
    }));
  },
  jawaban({ screening: { form: f, positive_fallback } }) {
    const F = (k, label, make, hint, wide) => (f[k] === null || f[k] === undefined ? null : field(label, make(k, f[k]), hint, wide));
    const pick = (opts) => (k, v) => select(k, v, [["", "Pilih"], ...opts.map((o) => (Array.isArray(o) ? o : [o, o])), ...(v && !opts.some((o) => (Array.isArray(o) ? o[0] : o) === v) ? [[v, v]] : [])]);
    const yes = pick([["Yes", "Ya"], ["No", "Tidak"]]);
    const level = pick([["Basic", "Dasar"], ["Intermediate", "Menengah"], ["Advanced", "Mahir"], ["Fluent", "Lancar"], ["Native", "Bahasa ibu"]]);
    const area = (k, v) => h("textarea", { name: k, value: v });
    const group = (t) => h("h2", { class: "wide group" }, t);
    return [positive_fallback ? h("div", { class: "notice bad" }, "positive_fallback aktif di screening.yaml: pertanyaan Ya/Tidak yang tidak dikenal dijawab Ya. Ini bisa mengklaim pengalaman yang tidak kamu punya.") : null,
      h("p", { class: "small muted" }, "Dipakai untuk mengisi formulir lamaran, jadi isi yang sebenarnya. Tulis N/A kalau tidak ada."),
      settingsForm("/api/settings/screening", [
        group("Gaji dan ketersediaan"),
        F("expected_salary", "Ekspektasi gaji per bulan (Rp)", num, "Angka penuh, contoh 6000000"), F("current_salary", "Gaji saat ini per bulan (Rp)", num, "Boleh kosong. Bot berhenti kalau ditanya."),
        F("notice_period", "Kapan bisa mulai kerja", pick([["Immediately", "Secepatnya"], ["2 weeks", "2 minggu"], ["1 month", "1 bulan"], ["2 months", "2 bulan"], ["3 months", "3 bulan"]])),
        F("willing_onsite", "Bersedia kerja di kantor", yes), F("willing_relocate", "Bersedia pindah kota", yes), F("willing_overtime", "Bersedia lembur atau shift", yes), F("willing_travel", "Bersedia dinas luar kota", yes),
        group("Pendidikan dan pekerjaan"),
        F("qualification_text", "Pendidikan terakhir", pick([["High School (SMA/SMK)", "SMA / SMK"], ["Diploma (D3)", "D3"], ["Bachelor Degree (S1)", "S1 / D4"], ["Master Degree (S2)", "S2"], ["Doctoral Degree (S3)", "S3"]])),
        F("university", "Nama sekolah atau universitas", txt), F("study_field", "Jurusan", txt), F("current_company", "Perusahaan saat ini atau terakhir", txt), F("current_title", "Jabatan saat ini atau terakhir", txt),
        group("Domisili dan bahasa"),
        F("current_location", "Kota domisili", txt, "Contoh: Bandung, Indonesia"), F("nationality", "Kewarganegaraan", txt, "Contoh: Indonesian citizen"), F("work_permit", "Boleh bekerja di Indonesia", yes),
        F("english_level", "Bahasa Inggris", level), F("indonesian_level", "Bahasa Indonesia", level),
        group("Profil online"),
        F("linkedin_url", "URL LinkedIn", txt), F("github_url", "URL GitHub", txt), F("portfolio_url", "URL portofolio", txt),
        F("headline", "Headline profil", txt, "Contoh: Perawat dengan pengalaman ruang rawat inap", true), F("summary", "Ringkasan profil", area, "2 sampai 3 kalimat", true), F("relevant_experience", "Pengalaman paling relevan", area, "Satu kalimat", true)])];
  },
  pencarian({ config: c }) {
    const portals = h("div", { class: "field wide" }, h("span", { class: "lbl" }, "Portal selain JobStreet"), h("div", { class: "row" }, c.portal_options.map((p) => h("label", { class: "check" }, h("input", { type: "checkbox", value: p, "data-portal": true, checked: c.portals.includes(p) }), portal(p)))),
      h("span", { class: "small muted" }, "JobStreet selalu dicari. Glints, Dealls, dan Kalibrr mendukung mode Siapkan di Chrome (berhenti sebelum Submit)."));
    return settingsForm("/api/settings/config", [
      field("Batas lamaran per 24 jam", num("daily_apply_limit", c.daily_apply_limit), "Gabungan semua portal. Mulai dari 15 sampai 20 supaya akun aman."),
      field("Skor minimum untuk dilamar", num("min_apply_score", c.min_apply_score), "0 sampai 100. Makin tinggi, makin sedikit lamaran tapi makin cocok. Bawaan 45."),
      field("Lamaran LinkedIn yang disiapkan per proses", num("linkedin_queue_limit", c.linkedin_queue_limit), "0 sampai 15. Tiap lamaran membuka satu tab Chrome sampai kamu kirim. Bawaan 3."),
      field("Jeda permintaan LinkedIn (detik)", num("linkedin_request_delay", c.linkedin_request_delay), "Disarankan 20 atau lebih. Terlalu cepat membuat LinkedIn memblokir."),
      field("Umur lowongan paling lama (hari)", num("search_max_age_days", c.search_max_age_days), "Untuk LinkedIn dan JobStreet. Angka kecil membuat hasil harian lebih segar. 0 untuk semua umur."),
      field("Lokasi pencarian LinkedIn", txt("location", c.location)),
      field("Cooldown perusahaan yang sama (hari)", num("company_cooldown_days", c.company_cooldown_days || 0), "0 = mati. Misal 30 untuk cegah melamar lagi ke perusahaan sama dalam 30 hari."),
      field("Maks lamaran per perusahaan (selama cooldown)", num("max_per_company", c.max_per_company || 0), "0 = maksimal 1 lamaran per perusahaan selama masa cooldown."),
      h("label", { class: "check wide" }, h("input", { type: "checkbox", "data-dedup": true, checked: c.dedup_cross_portal !== false }), "Deduplikasi lintas portal (cegah melamar lowongan identik di JobStreet & LinkedIn/portal lain)"),
      h("label", { class: "check wide" }, h("input", { type: "checkbox", "data-easy": true, checked: c.linkedin_easy_apply_only }), "Utamakan lowongan LinkedIn yang bisa Easy Apply"), portals,
      tagField("Kata kunci", "keywords", c.keywords, "Kosongkan untuk memakai Posisi yang dicari di tab Profil. Makin banyak, makin lama pencariannya."), tagField("Buang kalau judul memuat", "exclude_title", c.exclude_title)],
    (form) => ({ portals: [...form.querySelectorAll("[data-portal]:checked")].map((x) => x.value),
      linkedin_easy_apply_only: form.querySelector("[data-easy]").checked,
      dedup_cross_portal: form.querySelector("[data-dedup]").checked }));
  },
  jadwal({ schedule: sc }) {
    const tick = (attr, v, on, label) => h("label", { class: "check" }, h("input", { type: "checkbox", [attr]: true, value: v, checked: on }), label);
    return [h("p", { class: "muted" }, "Bot berjalan sendiri di jam pilihanmu, paling banyak sekali sehari."),
      sc.enabled ? h("div", { class: "row" }, h("span", { class: "chip good" }, `Aktif. Berikutnya ${sc.next || "belum ada, pilih harinya dulu"}`), lastRun(sc.last)) : null,
      settingsForm("/api/settings/schedule", [
        h("div", { class: "field wide" }, tick("data-on", "1", sc.enabled, "Jalankan otomatis sesuai jadwal")),
        field("Jam", h("input", { name: "schedule_time", type: "time", value: sc.time }), "Mengikuti jam komputer ini."),
        field("Yang dijalankan", select("schedule_action", sc.action, [["full", "Cari dan lamar"], ["search", "Cari saja, tanpa melamar"]])),
        h("div", { class: "field wide" }, h("span", { class: "lbl" }, "Hari"), h("div", { class: "row" },
          ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"].map((d) => tick("data-day", d.toLowerCase(), sc.days.includes(d.toLowerCase()), d)))),
      ], (form) => ({ schedule_enabled: form.querySelector("[data-on]").checked, schedule_days: [...form.querySelectorAll("[data-day]:checked")].map((x) => x.value) }),
      render,
      (b) => !b.schedule_enabled || b.schedule_action !== "full" || confirmBox("Aktifkan lamar otomatis?", [
        `Setiap jadwal berjalan, bot mengirim lamaran JobStreet atas namamu tanpa bertanya dulu, sampai batas ${overview.quota.cap} lamaran per 24 jam dan skor minimum ${overview.min_score}.`,
        "Lamaran LinkedIn tetap hanya disiapkan. Kamu yang mengirimnya.",
      ], "Aktifkan jadwal")),
      h("div", { class: "notice" }, h("b", {}, "Supaya jadwalnya jalan"), h("ul", {},
        h("li", {}, "Komputer menyala dan tidak sleep di jam itu. Selama bot bekerja, AutoApply mencegah komputer sleep sendiri, tapi layar laptop jangan ditutup."),
        h("li", {}, "AutoApply tetap terbuka. Browser dashboard ini boleh ditutup."),
        h("li", {}, "JobStreet dan LinkedIn masih login di Chrome bot. Kalau Chrome-nya tertutup, AutoApply membukanya sendiri."),
        h("li", {}, "Kalau jamnya terlewat, bot jalan begitu AutoApply aktif lagi di hari yang sama.")))];
  },
  ai({ ai: a }) {
    const usd = (n) => (n ? `$${n.toFixed(n < 0.1 ? 3 : 2)}` : "$0");
    const used = (u) => `${u.calls} permintaan, ${u.tokens.toLocaleString("id-ID")} token` + (u.cost ? `, sekitar ${usd(u.cost)}` : "");
    const key = (slot) => h("input", { name: "key_" + slot, type: "password", autocomplete: "off", placeholder: a.keys[slot] ? `Tersimpan, berakhiran ${a.keys[slot]}` : "Tempel API key (kosongkan untuk Ollama lokal)" });
    const models = a.models.map((m) => [m.id, m.label + (m.local ? ", lokal gratis" : m.cost === null ? ", langganan / custom" : `, sekitar ${usd(m.cost)} per lowongan`)]);
    const check = (k, on, label, hint) => h("div", { class: "field wide" }, h("label", { class: "check" }, h("input", { type: "checkbox", "data-ai": k, checked: on }), label), h("span", { class: "small muted" }, hint));
    return [h("div", { class: "notice" }, "Opsional. Mendukung OpenCode, Anthropic, OpenAI, Gemini, Groq, OpenRouter, serta Ollama. Dengan Ollama di komputer ini, data tidak keluar dari laptopmu. Dengan penyedia lain, yang dikirim: isi CV (nama, email, dan nomor telepon dibuang dulu), profil, dan iklan lowongan. Untuk saran jawaban, jawaban lamaranmu ikut dikirim, termasuk gaji. DeepSeek di OpenCode butuh region Global, jadi datanya bisa diproses di luar Eropa dan AS, kemungkinan di China."),
      settingsForm("/api/settings/ai", [
        field("Model utama", select("ai_model", a.model, models)), field("API key model utama", key("utama"), "Disimpan di laptop ini saja. Tidak diperlukan untuk Ollama. OpenCode: buat di Console, menu API keys; DeepSeek juga perlu Settings > Privacy > Regions: Global."),
        field("Model cadangan", select("ai_fallback", a.fallback, [["", "Tidak ada"], ...models])), field("API key model cadangan", key("cadangan"), "Dipakai kalau model utama gagal atau jatahnya habis. Harus dari penyedia yang berbeda."),
        field("URL Ollama (jika pakai Ollama Lokal)", txt("ai_ollama_url", a.ollama_url || "http://127.0.0.1:11434")),
        field("Nama model Ollama", txt("ai_ollama_model", a.ollama_model || "llama3.1"), "Contoh: llama3.1, qwen2.5, mistral"),
        field("URL Custom OpenAI-compatible", txt("ai_custom_url", a.custom_url || ""), "Opsional, mis. LM Studio http://127.0.0.1:1234/v1. Servernya tidak memakai API key? Isi key dengan teks bebas."),
        field("Nama model Custom", txt("ai_custom_model", a.custom_model || "")),
        check("ai_review", a.review, "Nilai kecocokan lowongan", "AI membaca iklan dan CV, lalu nilainya menggantikan skor kata kunci. Saringan lokasi, gaji, dan judul tetap berlaku."),
        check("ai_letters", a.letters, "Tulis surat lamaran", "Surat ini ikut terkirim otomatis di JobStreet. Setiap angka dan kutipan dicocokkan dengan CV; yang tidak cocok memakai surat template. Hasilnya bisa dibaca di menu Lowongan."),
        field("Batas lowongan per hari", num("ai_daily_limit", a.daily_limit), "Lowongan yang dinilai dan surat yang ditulis dalam 24 jam."),
      ], (form) => Object.fromEntries([...form.querySelectorAll("[data-ai]")].map((x) => [x.dataset.ai, x.checked])), render),
      h("p", { class: "small muted" }, `Pemakaian 24 jam terakhir: ${used(a.usage.day)}. 30 hari: ${used(a.usage.month)}.`),
      a.keys.utama || a.keys.cadangan ? h("div", {}, h("button", { onclick: act(async () => { toast((await api("/api/ai/forget", {})).message); await render(); }) }, "Hapus API key")) : null];
  },
  alat({ tools: t }) {
    const chk = (k, on, label) => h("label", { class: "check wide" }, h("input", { type: "checkbox", "data-tool": k, checked: on }), label);
    const pwd = (name, has, ph) => h("input", { name, type: "password", autocomplete: "off", placeholder: has ? "Tersimpan (isi untuk mengganti)" : ph });
    const grp = (title) => h("h2", { class: "wide group" }, title);
    const restoreInput = h("input", { type: "file", accept: ".zip", "aria-label": "Pilih file backup ZIP" });
    const doBackup = act(async () => {
      const url = URL.createObjectURL(await api("/api/backup", new Blob(["{}"]), "blob"));
      h("a", { href: url, download: "autoapply-backup.zip" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast("Backup diunduh");
    });
    const doRestore = act(async () => {
      if (!restoreInput.files.length) throw new Error("Pilih file .zip backup dulu");
      if (!(await confirmBox("Pulihkan backup?", "File pengaturan, CV, dan database saat ini akan dicadangkan lalu diganti dengan isi ZIP.", "Pulihkan"))) return;
      const r = await fetch("/api/restore", { method: "POST", headers: { "X-Dash-Token": TOKEN }, body: restoreInput.files[0] });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error);
      toast(j.message);
      await reload();
    });
    return [
      settingsForm("/api/settings/tools", [
        grp("Notifikasi (Telegram, Discord, Email)"),
        chk("notify_telegram_enabled", t.notify_telegram_enabled, "Aktifkan notifikasi Telegram"),
        chk("telegram_bot_enabled", t.telegram_bot_enabled, "Aktifkan Bot Telegram 2-Arah (approve LinkedIn & jawab pertanyaan lewat /queue dan /questions)"),
        chk("notify_alerts", t.notify_alerts, "Kirim alert real-time saat kena captcha, sesi login habis, atau ada pertanyaan baru"),
        field("Bot Token Telegram", pwd("telegram_bot_token", t.has_telegram_token, "Dari @BotFather"), t.telegram_token_tail ? `Tersimpan, berakhiran ${t.telegram_token_tail}` : "Disimpan terpisah di secrets/."),
        field("Chat ID Telegram", txt("telegram_chat_id", t.telegram_chat_id), "Pakai Chat ID pribadimu. Kalau diisi ID grup, grupnya hanya menerima notifikasi dan tidak bisa memberi perintah."),
        chk("notify_discord_enabled", t.notify_discord_enabled, "Aktifkan notifikasi Discord Webhook"),
        field("URL Discord Webhook", pwd("discord_webhook_url", t.has_discord_webhook, "https://discord.com/api/webhooks/..."), "", true),
        chk("notify_email_enabled", t.notify_email_enabled, "Aktifkan ringkasan & alert ke Email (SMTP)"),
        field("SMTP Host", txt("smtp_host", t.smtp_host), "Contoh: smtp.gmail.com"),
        field("SMTP Port", num("smtp_port", t.smtp_port || 587), "587 (TLS) atau 465 (SSL)"),
        field("SMTP Email / User", txt("smtp_user", t.smtp_user)),
        field("SMTP App Password", pwd("smtp_password", t.has_smtp_password, "App password SMTP")),
        field("Email Tujuan Alert", txt("smtp_to", t.smtp_to), "Kosong = sama dengan SMTP User", true),
        grp("Sinkronisasi Kabar Lamaran dari Email (Read-Only)"),
        chk("email_sync_enabled", t.email_sync_enabled, "Pindai email otomatis di akhir setiap proses Cari (hanya membaca, hasil masuk sebagai usulan untuk kamu setujui)"),
        field("Mode Sync Email", select("email_sync_mode", t.email_sync_mode || "imap", [["imap", "IMAP (Gmail App Password / lainnya)"], ["gmail", "Gmail API (hanya dari kode sumber)"]])),
        field("Host IMAP", txt("email_imap_host", t.email_imap_host), "Gmail: imap.gmail.com"),
        field("Port IMAP", num("email_imap_port", t.email_imap_port || 993)),
        field("Email IMAP", txt("email_imap_user", t.email_imap_user)),
        field("App Password IMAP", pwd("email_imap_password", t.has_imap_password, "App password (bukan password utama)")),
        grp("Pemeliharaan (Housekeeping)"),
        field("Arsipkan lowongan basi setelah (hari)", num("housekeeping_archive_days", t.housekeeping_archive_days || 0), "Dijalankan di akhir setiap proses Cari. 0 = mati. Contoh: 30 hari."),
        field("Hapus screenshot lama setelah (hari)", num("housekeeping_prune_days", t.housekeeping_prune_days || 0), "0 = mati. Contoh: 14 hari."),
      ], (form) => Object.fromEntries([...form.querySelectorAll("[data-tool]")].map((x) => [x.dataset.tool, x.checked])), render),
      h("hr", { class: "divider" }),
      h("div", { class: "row" },
        h("button", { onclick: act(async () => { toast((await api("/api/notify/test", {})).message); }) }, "Tes kirim notifikasi"),
        h("button", { onclick: act(async () => { toast((await api("/api/email/scan", {})).message); }) }, "Pindai email sekarang"),
        h("button", { onclick: act(async () => { toast((await api("/api/housekeeping/run", { archive_days: t.housekeeping_archive_days || 30, prune_days: t.housekeeping_prune_days || 14 })).message); await loadOverview(); }) }, "Jalankan pemeliharaan")),
      h("hr", { class: "divider" }),
      h("h2", {}, "Backup & Pulihkan Data (1-Klik)"),
      h("p", { class: "small muted" }, "Mencadangkan profile.yaml, screening.yaml, config.yaml, folder CV, dan database jobs.db (tanpa file API key/secrets)."),
      h("div", { class: "row" }, h("button", { onclick: doBackup }, "Unduh Backup (.zip)")),
      h("div", { class: "qa" }, restoreInput, h("button", { onclick: doRestore }, "Pulihkan dari ZIP")),
    ];
  },
  cv({ cvs }, gaps) {
    const file = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md", multiple: true, "aria-label": "Pilih file CV" });
    const upload = act(async () => {
      if (!file.files.length) throw new Error("Pilih file CV dulu");
      for (const f of file.files) {
        if (f.size > 20e6) throw new Error(`${f.name} terlalu besar (maksimal 20 MB)`);
        const has = cvs.some((c) => c.name.toLowerCase() === f.name.toLowerCase());
        if (has && !(await confirmBox("Ganti CV?", `${f.name} sudah ada dan akan diganti dengan file baru.`, "Ganti"))) continue;
        const r = await fetch("/api/cv?" + new URLSearchParams({ name: f.name, overwrite: has ? "1" : "0" }), { method: "POST", headers: { "X-Dash-Token": TOKEN }, body: f });
        const j = await r.json();
        if (!r.ok) throw new Error(j.error);
        toast(j.message);
      }
      await pollRun();
      await render();
    });
    return [h("div", { class: "qa" }, file, h("button", { class: "primary", onclick: upload }, "Unggah")),
      h("p", { class: "small muted" }, "Boleh lebih dari satu. Bot memilih CV yang paling cocok untuk tiap lowongan. PDF hasil scan gambar tidak bisa dibaca."),
      cvs.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "File"), h("th", {}, "Status"), h("th", {}, "Skill terdeteksi"))),
        h("tbody", {}, cvs.map((c) => h("tr", {}, h("td", { class: "title" }, c.name, h("div", { class: "small muted" }, c.label)), h("td", {}, h("span", { class: "chip " + (c.indexed ? "good" : "warning") }, c.indexed ? "Terbaca" : "Belum terbaca")), h("td", { class: "small" }, c.skills.join(", "))))))) : empty("Belum ada CV."),
      cvs.length ? h("div", {}, h("button", { "data-run": true, onclick: act(() => start("cv_scan")) }, "Baca ulang CV")) : null, gapBox(gaps)];
  },
  aturan({ screening: { rules } }) {
    const body = h("tbody");
    const row = (r) => {
      const input = h("input", { value: r.placeholder ? "" : r.value, placeholder: r.placeholder ? "Belum diisi" : "", "aria-label": "Jawaban untuk " + r.match });
      const save = h("button", { class: "sm", hidden: true, onclick: act(async () => {
        toast((await api("/api/rule", { index: r.index, match: r.match, value: input.value })).message);
        r.value = input.value; r.placeholder = false; save.hidden = true; loadOverview();
      }) }, "Simpan");
      input.addEventListener("input", () => { save.hidden = input.value === r.value; });
      return h("tr", {}, h("td", { class: "title small" }, r.match), h("td", { class: "title" }, input), h("td", {}, save));
    };
    const draw = (q) => { const list = rules.filter((r) => (r.match + " " + r.value).toLowerCase().includes(q.toLowerCase())); body.replaceChildren(...list.map(row)); };
    draw("");
    return [h("div", { class: "notice" }, "Jawaban di sini dikirim atas namamu. Kalau ada yang tidak sesuai, ganti di kolom Jawab."),
      h("p", { class: "small muted" }, "Aturan paling atas yang cocok dengan pertanyaan yang dipakai. Nilai salary, current_salary, experience, qualification, bachelor, dan skill diambil otomatis dari isian Profil dan Jawaban lamaran."),
      h("input", { type: "search", placeholder: "Cari aturan", "aria-label": "Cari aturan", oninput: (e) => draw(e.target.value) }),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Kalau pertanyaan memuat"), h("th", {}, "Jawab"), h("th", {}))), body))];
  },
};
async function pengaturan(sub) {
  const tab = SET_TABS.some((t) => t[0] === sub) ? sub : "profil";
  const st = await api("/api/settings");
  const need = { profil: "profile", jawaban: "screening", aturan: "screening", pencarian: "config", jadwal: "config", ai: "config", alat: "config" }[tab];
  const gaps = tab === "cv" && st.cvs.length ? (await api("/api/cv/gaps")).rows : [];
  const body = need && !st[need] ? h("div", { class: "notice bad" }, st.errors.join(" ")) : SETTINGS[tab](st, gaps);
  return [head("Pengaturan", "Tersimpan di file YAML di laptopmu. File lama dicadangkan otomatis."),
    h("div", { id: "problems" }, problemBox(st.problems)), tabs("pengaturan", SET_TABS, tab), h("section", { class: "card" }, body)];
}

// ------------------------------------------------------------ mulai
const PAGES = { ringkasan, lowongan, lamaran, pertanyaan, pengaturan };
addEventListener("hashchange", () => { $("tip").hidden = true; render().then(() => main.focus({ preventScroll: true })); scrollTo(0, 0); });
setInterval(() => closed || loadOverview().catch(() => {
  $("chrome-status").replaceChildren(h("span", { class: "chip critical" }, "Dashboard terputus"));
}), 10000);
render().then(pollRun);
