"use strict";
/* SPA bez knižníc a bez inline štýlov (CSP style-src 'self'); výšky stĺpcov nastavuje CSSOM. */
const $ = (s, r = document) => r.querySelector(s);
function h(tag, a, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(a || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v; else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else if (k === "style") Object.assign(e.style, v); else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const nf = new Intl.NumberFormat("sk-SK");
const fmt = (n) => (n == null ? "N/A" : nf.format(n));
const S = { me: null, period: "today", system: "ALL", compare: false, q: "", ov: null, route: "overview", inst: null, dir: "", day: "" };

async function api(path, opt = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opt, headers: { "X-Requested-With": "telerad", "Content-Type": "application/json" } });
  if (r.status === 401 && S.me) { S.me = null; render(); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

const PERIODS = [["today", "Dnes"], ["yesterday", "Včera"], ["7d", "7 dní"], ["30d", "30 dní"], ["month", "Tento mesiac"], ["year", "Tento rok"]];
const SYSTEMS = [["ALL", "Všetky"], ["EPACS", "ePACS"], ["T3C", "T3C / Redimed"]];

function logo() {
  const ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 30 30"); s.setAttribute("width", 30); s.setAttribute("height", 30);
  const c = (cx, cy, r, extra) => { const e = document.createElementNS(ns, "circle"); e.setAttribute("cx", cx); e.setAttribute("cy", cy); e.setAttribute("r", r); for (const k in extra) e.setAttribute(k, extra[k]); return e; };
  s.append(c(15, 15, 9, { fill: "none", stroke: "#fff", "stroke-width": 4 }), c(15, 15, 5, { fill: "#0a9bb0" }), c(23.5, 6.5, 3, { fill: "#e6007e" }));
  return s;
}

function login() {
  const err = h("div", { class: "err" }), u = h("input", { class: "inp", autocomplete: "username" }), p = h("input", { class: "inp", type: "password", autocomplete: "current-password" });
  const go = async () => { try { S.me = await api("/api/login", { method: "POST", body: JSON.stringify({ username: u.value, password: p.value }) }); await loadOv(); render(); } catch (e) { err.textContent = e.message; } };
  p.addEventListener("keydown", (e) => e.key === "Enter" && go());
  return h("div", { class: "login-wrap" },
    h("div", { class: "login-head" }, h("div", { class: "login-ico" }, logo()), h("h1", {}, "Telerádiológia Monitor")),
    h("div", { class: "card login" }, h("label", {}, "Meno", u), h("label", {}, "Heslo", p), err, h("button", { class: "btn pri", on: { click: go } }, "Prihlásiť sa")));
}

async function loadOv() {
  const q = new URLSearchParams({ period: S.period, system: S.system, compare: S.compare ? "1" : "0" });
  S.ov = await api("/api/overview?" + q);
}
const reload = async () => { try { await loadOv(); } catch (e) { alert(e.message); } render(); };

function toolbar(items, cur, set) { return items.map(([k, l]) => h("button", { class: "tool" + (cur === k ? " on" : ""), "aria-pressed": cur === k, on: { click: () => set(k) } }, l)); }
const delta = (d) => d == null ? null : h("div", { class: d >= 0 ? "up" : "down" }, (d >= 0 ? "▲ +" : "▼ −") + Math.abs(d) + " %", h("span", { class: "muted", style: { fontWeight: 400 } }, " oproti minulému roku"));

function overview() {
  const o = S.ov, k = o.kpi, rows = o.rows.filter((r) => !S.q || r.name.toLowerCase().includes(S.q.toLowerCase()));
  const kp = (t, v, sub, d) => h("div", { class: "card kpi" }, h("div", { class: "lab" }, t), h("div", { class: "v" }, v), h("div", { class: "s" }, sub, S.compare ? delta(d) : null));
  const max = Math.max(10, ...o.trend.map((t) => Math.max(t.sent, t.recv)));
  const wd = ["Ne", "Po", "Ut", "St", "Št", "Pi", "So"];
  const trend = h("div", { class: "trend" }, o.trend.map((t) => { const d = new Date(t.day + "T12:00:00");
    return h("div", { class: "tcol" }, h("div", { class: "tbars" },
      h("div", { class: "tb" }, t.sent, h("div", { class: "bar-s", style: { height: Math.max(4, Math.round(t.sent / max * 120)) + "px" } })),
      h("div", { class: "tb" }, t.recv, h("div", { class: "bar-r", style: { height: Math.max(4, Math.round(t.recv / max * 120)) + "px" } }))),
      h("span", { class: "muted", style: { fontSize: "12px" } }, wd[d.getDay()] + " " + d.getDate() + ". " + (d.getMonth() + 1) + ".")); }));
  const mm = Math.max(1, ...o.modalities.map((m) => m[1]));
  const bad = o.rows.filter((r) => !r.healthy);
  return h("div", {},
    h("div", { class: "bar" }, h("span", { class: "lab" }, "Obdobie"), toolbar(PERIODS, S.period, (v) => { S.period = v; reload(); }), h("span", { class: "sep" }),
      h("span", { class: "lab" }, "Systém"), toolbar(SYSTEMS, S.system, (v) => { S.system = v; reload(); })),
    h("div", { class: "content" },
      bad.map((r) => h("div", { class: "note n-warn" }, h("b", {}, r.name + ":"), " schránku sa nepodarilo prihlásiť – ", r.poll_error)),
      h("label", { style: { display: "flex", gap: "10px", alignItems: "center" } }, h("input", { type: "checkbox", checked: S.compare || null, on: { change: (e) => { S.compare = e.target.checked; reload(); } } }), "Porovnať s rovnakým obdobím minulého roka"),
      h("div", { class: "kpis" },
        kp("Odoslané štúdie", fmt(k.sent.total), `ePACS: ${fmt(k.sent.epacs)}  |  T3C: ${fmt(k.sent.t3c)}`, k.sent.delta_pct),
        kp("Prijaté / Stiahnuté", fmt(k.recv.total), `ePACS: ${fmt(k.recv.epacs)}  |  T3C: ${fmt(k.recv.t3c)}`, k.recv.delta_pct),
        kp("Série / Snímky", fmt(k.series) + " / " + fmt(k.images), "Len ePACS", k.series_delta_pct),
        kp("Chybové prenosy", fmt(k.errors), `Len ePACS · ${String(k.error_pct).replace(".", ",")} % prenosov`, null)),
      h("div", { class: "grid3" },
        h("div", { class: "card span2" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Trend prenosov za posledných 7 dní"), h("div", { class: "cs" }, "Podľa zvoleného systému")),
          h("div", { class: "legend" }, h("span", {}, h("i", { class: "sw bar-s" }), "Odoslané"), h("span", {}, h("i", { class: "sw bar-r" }), "Prijaté"))), trend),
        h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Zastúpenie modalít"), h("div", { class: "cs" }, "Za zvolené obdobie"))),
          h("div", { style: { paddingTop: "12px" } }, o.modalities.length ? o.modalities.map(([n, v]) => h("div", { class: "mrow" }, h("div", { class: "t" }, h("span", {}, n), h("b", {}, fmt(v))), h("div", { class: "mtrack" }, h("div", { class: "mfill", style: { width: Math.round(v / mm * 100) + "%" } })))) : h("div", { class: "empty" }, "Žiadne údaje.")))),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Súhrn podľa pracovísk"), h("div", { class: "cs" }, "Kliknutím na riadok otvoríte detail.")),
        h("input", { class: "inp", placeholder: "Hľadať pracovisko…", value: S.q, on: { input: (e) => { S.q = e.target.value; render(true); } } })),
        h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Pracovisko", "Systém", "Hlavné modality"].map((x) => h("th", {}, x)), ["Odoslané", "Prijaté", "Spolu", "Série / Snímky", "Chyby"].map((x) => h("th", { class: "r" }, x)), S.compare ? h("th", { class: "r" }, "Medziročne") : null)),
          h("tbody", {}, rows.length ? rows.map((r) => h("tr", { class: "link", on: { click: () => { S.route = "detail"; S.inst = r; S.dir = ""; S.day = ""; render(); } } },
            h("td", {}, h("b", {}, r.name), r.own ? null : h("span", { class: "badge b-yellow", style: { marginLeft: "8px" } }, "cudzie")),
            h("td", {}, h("span", { class: "badge " + (r.type === "EPACS" ? "b-info" : "b-neutral") }, r.type === "EPACS" ? "ePACS" : "T3C")),
            h("td", {}, r.modalities.map(([n, v]) => h("span", { class: "chip" }, n + ": ", h("b", {}, v)))),
            h("td", { class: "r" }, fmt(r.sent)), h("td", { class: "r" }, fmt(r.recv)), h("td", { class: "r" }, h("b", {}, fmt(r.total))),
            h("td", { class: "r" }, r.series == null ? "N/A" : fmt(r.series) + " / " + fmt(r.images)), h("td", { class: "r" }, r.errors == null ? "N/A" : fmt(r.errors)),
            S.compare ? h("td", { class: "r" }, r.is_new ? "nové pracovisko" : r.delta_pct == null ? "–" : (r.delta_pct >= 0 ? "▲ +" : "▼ −") + Math.abs(r.delta_pct) + " %") : null)) : h("tr", {}, h("td", { colspan: 9, class: "empty" }, "Žiadne pracoviská."))))))));
}

function detail() {
  const r = S.inst, box = h("div", { class: "empty" }, "Načítavam…");
  const q = new URLSearchParams({ direction: S.dir, day: S.day });
  api(`/api/instances/${r.id}/events?` + q).then((ev) => {
    box.replaceWith(h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Čas notifikácie", "Smer", "Modality", "Pacient", "Protistrana (komu / od koho)", "Popis / Čas štúdie", "Série / Snímky", "Stav"].map((x) => h("th", {}, x)))),
      h("tbody", {}, ev.length ? ev.map((e) => h("tr", {}, h("td", { class: "mono" }, e.notified_at.slice(0, 16).replace("T", " ")), h("td", {}, h("span", { class: "badge " + (e.direction === "SENT" ? "b-info" : "b-neutral") }, e.direction)),
        h("td", {}, e.modalities.join(", ")), h("td", {}, e.patient_name || "–", e.patient_rc ? h("div", { class: "mono muted" }, e.patient_rc) : null), h("td", {}, e.counterpart || "–"), h("td", {}, e.description || "–", h("div", { class: "muted", style: { fontSize: "12px" } }, e.study_time || "")),
        h("td", { class: "r" }, e.series == null ? "N/A" : e.series + " / " + e.images), h("td", {}, e.error == null ? "N/A" : h("span", { class: "badge " + (e.error ? "b-err" : "b-ok") }, e.error ? "Chyba" : "OK")))) : h("tr", {}, h("td", { colspan: 8, class: "empty" }, "Žiadne záznamy."))))));
  }).catch((e) => { box.textContent = e.message; });
  return h("div", { class: "content" }, h("div", {}, h("button", { class: "btn", on: { click: () => { S.route = "overview"; render(); } } }, "← Späť na prehľad")),
    h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, r.name), h("div", { class: "cs" }, "Spracované e-maily · rodné číslo: " + (S.me.caps.rc === "full" ? "v plnom znení" : "maskované"))),
      h("div", {}, toolbar([["", "Všetky"], ["SENT", "Odoslané"], ["RECV", "Prijaté"]], S.dir, (v) => { S.dir = v; render(); }))), box));
}

function unmatched() {
  const box = h("div", { class: "empty" }, "Načítavam…");
  api("/api/unmatched").then((rows) => box.replaceWith(h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Prijaté", "Predmet", "Dôvod"].map((x) => h("th", {}, x)))),
    h("tbody", {}, rows.length ? rows.map((u) => h("tr", {}, h("td", { class: "mono" }, u.received_at.slice(0, 16).replace("T", " ")), h("td", {}, u.subject), h("td", {}, h("span", { class: "badge b-yellow" }, u.reason)))) : h("tr", {}, h("td", { colspan: 3, class: "empty" }, "Nič na zaradenie."))))))).catch((e) => { box.textContent = e.message; });
  return h("div", { class: "content" }, h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nezaradené e-maily"), h("div", { class: "cs" }, "Priraďovanie aliasov v UI bude doplnené v ďalšej etape."))), box));
}

const NAV = [["overview", "Prehľad & Štatistiky", () => true], ["unmatched", "Nezaradené", (m) => m.caps.settings], ["workplaces", "Pracoviská & Aliasy", (m) => m.caps.settings],
  ["parser", "Testovací parser", () => true], ["users", "Používatelia & Roly", (m) => m.caps.users], ["api", "API & RSS", (m) => m.caps.api || m.caps.rss], ["settings", "Nastavenia", (m) => m.caps.settings]];
const TITLES = Object.fromEntries(NAV.map((n) => [n[0], n[1]])); TITLES.detail = "Prehľad & Štatistiky";

function render(keepFocus) {
  const root = $("#root"), active = document.activeElement, pos = active && active.selectionStart;
  root.replaceChildren();
  if (!S.me) { root.append(login()); return; }
  const cur = S.route === "detail" ? "overview" : S.route;
  let view;
  if (S.route === "overview") view = overview(); else if (S.route === "detail") view = detail(); else if (S.route === "unmatched") view = unmatched();
  else if (S.route === "workplaces") view = adminWorkplaces(); else if (S.route === "users") view = adminUsers();
  else view = h("div", { class: "content" }, h("div", { class: "card empty" }, "Táto obrazovka sa pripravuje v ďalšej etape."));
  root.append(h("div", { class: "app" },
    h("header", { class: "hdr" }, h("div", { class: "brand" }, logo(), h("div", {}, h("b", {}, "Via.Imagia"), h("span", {}, "Teleradiológia Monitor"))),
      h("div", { class: "who" }, h("span", {}, S.me.display + " · " + S.me.role), h("button", { class: "btn", on: { click: async () => { await api("/api/logout", { method: "POST", body: "{}" }); S.me = null; render(); } } }, "Odhlásiť"))),
    h("div", { class: "body" },
      h("nav", { class: "nav" }, NAV.filter((n) => n[2](S.me)).map(([k, l]) => h("a", { class: k === cur ? "on" : "", on: { click: () => { S.route = k; render(); } } }, h("span", { class: "grow" }, l),
        k === "unmatched" && S.me.unmatched ? h("span", { class: "badge b-yellow" }, S.me.unmatched) : null)),
        h("div", { class: "grow" }), h("div", { class: "ver" }, "Verzia " + S.me.version + " · © 2026 VIAIMAGIA.COM & Claude")),
      h("div", { class: "main" }, h("div", { class: "crumb" }, TITLES[S.route]), view)),
    h("footer", { class: "foot" }, h("span", {}, "Teleradiológia Monitor"), h("span", {}, S.me.display + " · Verzia " + S.me.version))));
  if (keepFocus) { const i = $(".inp[placeholder]"); if (i) { i.focus(); try { i.setSelectionRange(pos, pos); } catch (e) {} } }
}

(async () => { try { S.me = await api("/api/me"); await loadOv(); } catch (e) { S.me = null; } render(); })();
