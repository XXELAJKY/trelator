"use strict";
/* Admin obrazovky: pracoviská + aliasy, používatelia. Používa globálne h(), api(), S z app.js.
   Každá obrazovka sa po akcii prekreslí sama (nie celá aplikácia), aby sa nestratili rozpísané polia. */

const ROLE_LABEL = { admin: "Admin", marketing: "Marketing", ekonom: "Ekonóm", recepcia: "Recepcia" };
const SYS_LABEL = { EPACS: "ePACS", T3C: "T3C / Redimed" };

function selfRefreshing(build) {
  const box = h("div", { class: "content" }, h("div", { class: "card empty" }, "Načítavam…"));
  const reload = async () => {
    try { box.replaceChildren(...(await build(reload))); }
    catch (e) { box.replaceChildren(h("div", { class: "card empty" }, e.message)); }
  };
  reload();
  return box;
}

async function act(path, body, msgEl, reload) {
  try { await api(path, { method: "POST", body: JSON.stringify(body) }); msgEl.textContent = ""; await reload(); return true; }
  catch (e) { msgEl.textContent = e.message; return false; }
}

/* ---------------------------------------------------------------- Pracoviská & aliasy */
function adminWorkplaces() {
  return selfRefreshing(async (reload) => {
    const list = await api("/api/admin/instances");
    const msg = h("div", { class: "err" });

    const nSys = h("select", { class: "inp" }, Object.entries(SYS_LABEL).map(([k, v]) => h("option", { value: k }, v)));
    const nName = h("input", { class: "inp", placeholder: "Názov pracoviska" });
    const nSince = h("input", { class: "inp", type: "date", title: "Pracovisko sa počíta od tohto dňa (príznak „nové“)" });
    const create = () => act("/api/admin/instance/save", { type: nSys.value, name: nName.value, since: nSince.value || undefined }, msg, reload);
    const addCard = h("div", { class: "card" },
      h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nové naše pracovisko"),
        h("div", { class: "cs" }, "Všetko, čo nie je v zozname našich pracovísk, sa počíta ako „cudzie“. Pracovisko sa rozpoznáva podľa aliasov v texte e-mailu."))),
      h("div", { class: "form-row" }, nSys, nName, h("label", { class: "inl" }, "Od ", nSince), h("button", { class: "btn pri", on: { click: create } }, "Pridať")), msg);

    const rowFor = (i) => {
      const rowMsg = h("div", { class: "err" });
      if (!i.own) {
        return h("tr", {}, h("td", {}, h("b", {}, i.name), h("div", { class: "muted small" }, "Spoločné pracovisko pre všetko cudzie – nemení sa")),
          h("td", {}, h("span", { class: "badge b-neutral" }, "cudzie")), h("td", { class: "r" }, i.events), h("td", {}, "–"), h("td", {}, "–"));
      }
      const name = h("input", { class: "inp wide", value: i.name }), since = h("input", { class: "inp", type: "date", value: i.since });
      const save = (active) => act("/api/admin/instance/save", { id: i.id, name: name.value, since: since.value, active }, rowMsg, reload);
      const aliasIn = h("input", { class: "inp", placeholder: "Nový alias (text z e-mailu)" });
      const addAlias = async () => { if (aliasIn.value.trim()) await act("/api/admin/alias/add", { instance_id: i.id, alias: aliasIn.value }, rowMsg, reload); };
      aliasIn.addEventListener("keydown", (e) => e.key === "Enter" && addAlias());
      return h("tr", {},
        h("td", {}, name, h("div", { class: "form-row tight" }, h("label", { class: "inl" }, "Od ", since)), rowMsg),
        h("td", {}, h("span", { class: "badge " + (i.active ? "b-ok" : "b-neutral") }, i.active ? "aktívne" : "vypnuté")),
        h("td", { class: "r" }, i.events),
        h("td", {}, i.aliases.length ? i.aliases.map((a) => h("span", { class: "chip" }, a.alias, " ",
          h("a", { class: "x", title: "Odstrániť alias", on: { click: () => act("/api/admin/alias/remove", { id: a.id }, rowMsg, reload) } }, "×"))) : h("span", { class: "muted" }, "žiadny alias – nič sa nezaradí"),
          h("div", { class: "form-row tight" }, aliasIn, h("button", { class: "btn", on: { click: addAlias } }, "Pridať alias"))),
        h("td", { class: "nowrap" },
          h("button", { class: "btn", on: { click: () => save(i.active) } }, "Uložiť"), " ",
          h("button", { class: "btn", on: { click: () => save(!i.active) } }, i.active ? "Vypnúť" : "Zapnúť"), " ",
          i.events === 0 ? h("button", { class: "btn", on: { click: () => confirm("Zmazať pracovisko „" + i.name + "“?") && act("/api/admin/instance/delete", { id: i.id }, rowMsg, reload) } }, "Zmazať") : null));
    };

    const tableFor = (typ) => {
      const rows = list.filter((i) => i.type === typ);
      return h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, SYS_LABEL[typ]),
        h("div", { class: "cs" }, rows.filter((r) => r.own).length + " našich pracovísk"))),
        h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Pracovisko", "Stav", "Udalosti", "Aliasy", "Akcie"].map((x) => h("th", {}, x)))), h("tbody", {}, rows.map(rowFor)))));
    };
    return [addCard, tableFor("EPACS"), tableFor("T3C")];
  });
}

/* ---------------------------------------------------------------- Používatelia & roly */
function adminUsers() {
  return selfRefreshing(async (reload) => {
    const [users, inst] = await Promise.all([api("/api/admin/users"), api("/api/admin/instances")]);
    const own = inst.filter((i) => i.own);
    const msg = h("div", { class: "err" });

    const svcBox = (selected, enabled) => h("div", { class: "svc" }, own.map((i) => {
      const cb = h("input", { type: "checkbox", value: i.id, checked: selected.includes(i.id) || null, disabled: enabled ? null : true });
      return h("label", { class: "inl" }, cb, " ", i.name);
    }));
    const picked = (box) => [...box.querySelectorAll("input:checked")].map((x) => Number(x.value));
    const roleSel = (v) => h("select", { class: "inp" }, Object.entries(ROLE_LABEL).map(([k, l]) => h("option", { value: k, selected: k === v || null }, l)));
    const syncSvc = (sel, box) => { const on = sel.value === "recepcia"; box.querySelectorAll("input").forEach((c) => { c.disabled = !on; }); box.classList.toggle("off", !on); };
    const svcCell = (sel, box) => { const all = h("span", { class: "muted" }, "všetky pracoviská"); const upd = () => { const on = sel.value === "recepcia"; all.hidden = on; box.hidden = !on; }; sel.addEventListener("change", upd); upd(); return [all, box]; };

    const nUser = h("input", { class: "inp", placeholder: "Meno (prihlasovacie)", autocomplete: "off" }), nDisp = h("input", { class: "inp", placeholder: "Zobrazované meno" });
    const nPw = h("input", { class: "inp", type: "password", placeholder: "Heslo (min. 8 znakov)", autocomplete: "new-password" }), nRole = roleSel("recepcia"), nSvc = svcBox([], true);
    nRole.addEventListener("change", () => syncSvc(nRole, nSvc));
    const addCard = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nový používateľ"),
      h("div", { class: "cs" }, "Recepcia vidí len pracoviská, ktoré jej priradíte. Ostatné roly vidia všetky. Ekonóm vidí rodné čísla maskované."))),
      h("div", { class: "form-row" }, nUser, nDisp, nPw, nRole),
      h("div", { class: "form-row" }, h("span", { class: "lab" }, "Pracoviská (len recepcia)"), ...svcCell(nRole, nSvc)),
      h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: () => act("/api/admin/user/save", { username: nUser.value, display: nDisp.value, password: nPw.value, role: nRole.value, services: picked(nSvc) }, msg, reload) } }, "Vytvoriť")), msg);
    syncSvc(nRole, nSvc);

    const rowFor = (u) => {
      const rm = h("div", { class: "err" }), disp = h("input", { class: "inp", value: u.display }), role = roleSel(u.role);
      const pw = h("input", { class: "inp", type: "password", placeholder: u.source === "local" ? "Nové heslo (voliteľné)" : "externý účet", autocomplete: "new-password", disabled: u.source === "local" ? null : true });
      const svc = svcBox(u.services, u.role === "recepcia"); role.addEventListener("change", () => syncSvc(role, svc)); syncSvc(role, svc);
      const save = (active) => act("/api/admin/user/save", { id: u.id, display: disp.value, role: role.value, active, password: pw.value, services: picked(svc) }, rm, reload);
      return h("tr", {},
        h("td", {}, h("b", {}, u.username), h("div", { class: "muted small" }, u.source === "local" ? "lokálny účet" : u.source)),
        h("td", {}, disp), h("td", {}, role), h("td", { class: "svcell" }, svcCell(role, svc)), h("td", {}, pw),
        h("td", {}, h("span", { class: "badge " + (u.active ? "b-ok" : "b-neutral") }, u.active ? "aktívny" : "vypnutý")),
        h("td", { class: "nowrap" }, h("button", { class: "btn", on: { click: () => save(u.active) } }, "Uložiť"), " ",
          h("button", { class: "btn", on: { click: () => save(!u.active) } }, u.active ? "Vypnúť" : "Zapnúť"), rm));
    };
    return [addCard, h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Používatelia"), h("div", { class: "cs" }, users.length + " účtov · zmena hesla alebo vypnutie účtu odhlási aktívne relácie"))),
      h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Meno", "Zobrazované meno", "Rola", "Pracoviská", "Heslo", "Stav", "Akcie"].map((x) => h("th", {}, x)))), h("tbody", {}, users.map(rowFor)))))];
  });
}

/* ---------------------------------------------------------------- Nezaradené e-maily */
function adminUnmatched() {
  return selfRefreshing(async (reload) => {
    const [rows, inst] = await Promise.all([api("/api/unmatched"), api("/api/admin/instances")]);
    const own = inst.filter((i) => i.own && i.active);
    const msg = h("div", { class: "err" }), info = h("div", { class: "cs" });
    const refreshBadge = async () => { try { S.me = await api("/api/me"); render(); } catch (e) { /* ignorovať */ } };
    const done = (res) => { info.textContent = "Spracované: " + res.event + " nových udalostí, " + res.unmatched + " zostáva nezaradených."; };
    const run = async (path, body) => {
      try { const r = await api(path, { method: "POST", body: JSON.stringify(body) }); await reload(); await refreshBadge(); return r; }
      catch (e) { msg.textContent = e.message; }
    };

    const rowFor = (u) => {
      const alias = h("input", { class: "inp", placeholder: "Alias (text z e-mailu)", value: u.suggest[0] || "" });
      const pick = u.suggest.length > 1 ? h("select", { class: "inp", on: { change: (e) => { alias.value = e.target.value; } } }, u.suggest.map((x) => h("option", { value: x }, x))) : null;
      const ws = h("select", { class: "inp" }, own.filter((i) => i.type === u.type).map((i) => h("option", { value: i.id }, i.name)));
      const go = async () => { const r = await run("/api/admin/unmatched/assign", { instance_id: Number(ws.value), alias: alias.value }); if (r) { /* tabuľka sa prekreslila */ } };
      return h("tr", {},
        h("td", { class: "mono" }, u.received_at.slice(0, 16).replace("T", " ")),
        h("td", {}, h("span", { class: "badge b-info" }, u.type), " ", u.subject),
        h("td", {}, h("span", { class: "badge b-yellow" }, u.reason)),
        h("td", {}, !u.suggest.length ? h("span", { class: "muted" }, "Z e-mailu sa nedá vyčítať pracovisko ani protistrana – priradiť sa nedá (zahoďte, alebo upravte parser).") : own.some((i) => i.type === u.type) ? h("div", { class: "form-row tight" }, pick, alias, ws, h("button", { class: "btn pri", on: { click: go } }, "Priradiť")) : h("span", { class: "muted" }, "najprv pridajte pracovisko")),
        h("td", {}, h("button", { class: "btn", title: "Zahodiť bez zaradenia", on: { click: () => run("/api/admin/unmatched/dismiss", { id: u.id }) } }, "Zahodiť")));
    };
    const again = h("button", { class: "btn", on: { click: async () => { const r = await run("/api/admin/unmatched/reprocess", {}); if (r) done(r); } } }, "Znova spracovať všetky");
    return [h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nezaradené e-maily"),
      h("div", { class: "cs" }, "Vyberte pracovisko a alias (text, ktorý sa v e-maile nachádza). Po priradení sa všetky čakajúce e-maily spracujú znova."), info), again),
      msg, h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Prijaté", "Predmet", "Dôvod", "Priradiť k pracovisku", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.length ? rows.map(rowFor) : h("tr", {}, h("td", { colspan: 5, class: "empty" }, "Nič na zaradenie."))))))];
  });
}
