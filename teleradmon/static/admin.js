"use strict";
/* Admin obrazovky: pracoviská + aliasy, používatelia. Používa globálne h(), api(), S z app.js.
   Každá obrazovka sa po akcii prekreslí sama (nie celá aplikácia), aby sa nestratili rozpísané polia. */

const ROLE_LABEL = { admin: "Admin", marketing: "Marketing", ekonom: "Ekonóm", recepcia: "Recepcia" };
const TLS_LABEL = { strict: "Certifikát: prísne (odporúčané)", relaxed: "Certifikát: zmierne (staršie interné CA)", insecure: "Certifikát: bez overovania (nebezpečné)" };
const tlsSel = (v) => h("select", { class: "inp", title: "Zmierne rieši chybu „Missing Authority Key Identifier“. Bez overovania nechráni pred podvrhnutým serverom." }, Object.entries(TLS_LABEL).map(([k, l]) => h("option", { value: k, selected: k === (v || "strict") || null }, l)));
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
    const impMsg = h("div", { class: "err" }), impOk = h("div", { class: "okc" });
    const doImport = async (text) => {
      impMsg.textContent = impOk.textContent = "";
      let data; try { data = JSON.parse(text); } catch (e) { impMsg.textContent = "Súbor nie je platný JSON: " + e.message; return; }
      try {
        const r = await api("/api/admin/catalog/import", { method: "POST", body: JSON.stringify({ data }) });
        const re = r.reprocessed || {}; ADMIN_FLASH.wp = `Importované: ${r.workplaces} nových pracovísk, ${r.aliases} nových aliasov. Nezaradené e-maily: zaradených ${re.event || 0}, ostáva ${re.unmatched || 0}.`;
        await reload();
      } catch (e) { impMsg.textContent = e.message; }
    };
    const file = h("input", { type: "file", accept: ".json,application/json", on: { change: (e) => { const f = e.target.files[0]; if (f) f.text().then(doImport); } } });
    const exportJson = async () => { const d = await api("/api/admin/catalog"); const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })), download: "workplaces.json" }); document.body.append(a); a.click(); a.remove(); };
    const impCard = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Import a export zoznamu pracovísk"),
      h("div", { class: "cs" }, "Súbor JSON (EPACS a T3C: zoznam pracovísk s názvom a aliasmi). Import nič nemaže ani neduplikuje a hneď znova spracuje nezaradené e-maily. Export uloží vaše pracoviská ako zálohu."))),
      h("div", { class: "form-row" }, file, h("button", { class: "btn", on: { click: exportJson } }, "Stiahnuť zoznam (export)")), h("div", { class: "form-row col" }, impMsg, impOk));
    impOk.textContent = ADMIN_FLASH.wp || ""; ADMIN_FLASH.wp = "";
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
    return [impCard, addCard, tableFor("EPACS"), tableFor("T3C")];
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
      const ldap = u.source === "ldap"; if (ldap) { role.disabled = true; role.title = "Rolu určuje skupina v adresári"; }
      const svc = svcBox(u.services, u.role === "recepcia"); role.addEventListener("change", () => syncSvc(role, svc)); syncSvc(role, svc);
      const save = (active) => act("/api/admin/user/save", { id: u.id, display: disp.value, role: role.value, active, password: pw.value, services: picked(svc) }, rm, reload);
      return h("tr", {},
        h("td", {}, h("b", {}, u.username), h("div", { class: "muted small" }, u.source === "local" ? "lokálny účet" : ldap ? [h("span", { class: "badge b-info" }, "LDAP"), " rola podľa skupiny v adresári"] : u.source)),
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
    const refreshBadge = async () => { };
    const done = (res) => { info.textContent = "Spracované: " + res.event + " nových udalostí, " + res.unmatched + " zostáva nezaradených."; };
    const run = async (path, body) => {
      try { const r = await api(path, { method: "POST", body: JSON.stringify(body) }); await reload(); await refreshBadge(); return r; }
      catch (e) { msg.textContent = e.message; }
    };

    const rowsOf = (cat) => rows.filter((u) => u.category === cat);
    const detailRow = (u, cols) => {
      const tr = h("tr", { class: "hide" }, h("td", { colspan: cols }, "Načítavam…"));
      let loaded = false;
      const toggle = async () => {
        tr.classList.toggle("hide");
        if (loaded || tr.classList.contains("hide")) return;
        loaded = true;
        try {
          const d = await api("/api/admin/unmatched/detail?id=" + u.id);
          tr.firstChild.replaceChildren(
            h("div", { class: "mailhead" }, h("div", {}, h("b", {}, "Od: "), d.from || "(neuložené – staršia správa)"), h("div", {}, h("b", {}, "Predmet: "), d.subject || "(bez predmetu)"),
              h("div", {}, h("b", {}, "Prijaté: "), d.received_at.slice(0, 16).replace("T", " ")), h("div", {}, h("b", {}, "Dôvod: "), d.reason || "")),
            h("pre", { class: "mailbody" }, d.body || "(prázdne telo správy)"), d.truncated ? h("div", { class: "muted small" }, "Text je skrátený na 20 000 znakov.") : null);
        } catch (e) { tr.firstChild.textContent = e.message; loaded = false; }
      };
      return { tr, toggle };
    };
    const tools = (u, toggle) => h("td", { class: "nowrap" }, h("button", { class: "btn", on: { click: toggle } }, "Zobraziť e-mail"), " ",
      h("button", { class: "btn", title: "Zahodiť bez zaradenia", on: { click: () => run("/api/admin/unmatched/dismiss", { id: u.id }) } }, "Zahodiť"));
    const head = (u) => [h("td", { class: "mono" }, u.received_at.slice(0, 16).replace("T", " ")), h("td", { class: "small" }, u.from || h("span", { class: "muted" }, "–")),
      h("td", {}, h("span", { class: "badge b-info" }, u.type), " ", u.subject || h("span", { class: "muted" }, "(bez predmetu)"))];

    const junkRow = (u) => { const d = detailRow(u, 5); return [h("tr", {}, ...head(u), h("td", {}, h("span", { class: "badge b-yellow" }, u.reason)), tools(u, d.toggle)), d.tr]; };

    const wsRow = (u) => {
      const hasOwn = own.some((i) => i.type === u.type);
      const side = (label, text) => {
        if (!text) return h("div", { class: "form-row tight" }, h("span", { class: "badge b-neutral" }, label), h("span", { class: "muted" }, "(v e-maile nenájdené)"));
        const alias = h("input", { class: "inp", value: text, title: "Text, ktorý sa hľadá v e-maile – môže byť aj len doména, napr. pdg-liben.cz" });
        const ws = h("select", { class: "inp" }, own.filter((i) => i.type === u.type).map((i) => h("option", { value: i.id }, i.name)));
        const go = () => run("/api/admin/unmatched/assign", { instance_id: Number(ws.value), alias: alias.value });
        return h("div", { class: "sidebox" }, h("div", { class: "form-row tight" }, h("span", { class: "badge b-info" }, label), h("b", { class: "mono" }, text)),
          hasOwn ? h("div", { class: "form-row tight" }, "Naše pracovisko: ", ws, " alias: ", alias, h("button", { class: "btn pri", on: { click: go } }, "Priradiť")) : h("span", { class: "muted" }, "najprv pridajte pracovisko"));
      };
      const sides = u.type === "T3C" ? [side("INŠTITÚCIA", u.institution)] : [side("ODOSIELATEĽ", u.sender), side("PRÍJEMCA", u.receiver)];
      const d = detailRow(u, 5);
      return [h("tr", {}, ...head(u), h("td", {}, sides), tools(u, d.toggle)), d.tr];
    };

    const table = (heads, body, empty) => h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((x) => h("th", {}, x)))),
      h("tbody", {}, body.length ? body : h("tr", {}, h("td", { colspan: heads.length, class: "empty" }, empty)))));
    const again = h("button", { class: "btn", on: { click: async () => { const r = await run("/api/admin/unmatched/reprocess", {}); if (r) done(r); } } }, "Znova spracovať všetky");
    const junk = rowsOf("junk"), ws = rowsOf("workplace");
    const killJunk = h("button", { class: "btn", on: { click: () => confirm("Zahodiť " + junk.length + " e-mailov, ktoré nie sú notifikácie?") && run("/api/admin/unmatched/dismiss-junk", {}) } }, "Zahodiť všetky (" + junk.length + ")");
    return [
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Čaká na zaradenie pracoviska (" + ws.length + ")"),
        h("div", { class: "cs" }, "E-mail je notifikácia, ale ani odosielateľ, ani príjemca nie je v zozname našich pracovísk. Pri každej strane vyberte pracovisko a alias (môže byť aj len doména, napr. pdg-liben.cz). Ak sú obe strany naše, vznikne odoslaná aj prijatá udalosť. Cudzie pracoviská sa pridávať nemusia."), info), again),
        msg, table(["Prijaté", "Od", "Predmet", "Odosielateľ / príjemca → naše pracovisko", ""], ws.flatMap(wsRow), "Nič na zaradenie.")),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nie sú notifikácie (" + junk.length + ")"),
        h("div", { class: "cs" }, "Správy, v ktorých sa nenašiel odosielateľ ani príjemca (testy, uvítacie správy, odpovede). Cez „Zobraziť e-mail“ si ich môžete pozrieť. Automatické odpovede sa ignorujú samé.")), junk.length ? killJunk : null),
        table(["Prijaté", "Od", "Predmet", "Dôvod", ""], junk.flatMap(junkRow), "Nič."))];
  });
}

/* ---------------------------------------------------------------- Nastavenia */
const STAGE_LABEL = { CREATED: "vytvorená", AVAILABLE: "dostupná", SENT: "odoslaná", STORED: "uložená", DOWNLOADED: "stiahnutá" };
const DIR_LABEL = { "": "nepočítať", SENT: "odoslané (od nás preč)", RECV: "prijaté (k nám)" };
const fmtTime = (v) => (v ? v.slice(0, 16).replace("T", " ") : "–");

function adminSettings() {
  return selfRefreshing(async (reload) => {
    const [mbs, st] = await Promise.all([api("/api/admin/mailboxes"), api("/api/admin/settings")]);
    const msg = h("div", { class: "err" }), ok = h("div", { class: "cs" });

    /* --- schránky */
    const mailboxMsg = h("div", { class: "err" });
    const sysSel = (v) => h("select", { class: "inp" }, Object.entries(SYS_LABEL).map(([k, l]) => h("option", { value: k, selected: k === v || null }, l)));
    const form = (m) => {
      const f = {
        name: h("input", { class: "inp", placeholder: "Názov (napr. ePACS notifikácie)", value: m ? m.name : "" }),
        system: sysSel(m ? m.system : "EPACS"),
        host: h("input", { class: "inp", placeholder: "IMAP server", value: m ? m.host : "" }),
        port: h("input", { class: "inp narrow", type: "number", value: m ? m.port : 993 }),
        username: h("input", { class: "inp", placeholder: "Používateľ", autocomplete: "off", value: m ? m.username : "" }),
        password: h("input", { class: "inp", type: "password", autocomplete: "new-password", placeholder: m && m.has_password ? "Heslo je nastavené (nechať prázdne)" : "Heslo" }),
        folder: h("input", { class: "inp", placeholder: "Priečinok", value: m ? m.folder : "INBOX" }),
        security: h("select", { class: "inp" }, [["ssl", "SSL/TLS (port 993)"], ["starttls", "STARTTLS (port 143)"]].map(([k, v]) => h("option", { value: k, selected: k === (m ? m.security : "ssl") || null }, v))),
        mode: h("select", { class: "inp", title: "Čítať = e-maily v schránke zostanú nedotknuté. Presúvať = spracované sa presunú do archívneho priečinka." }, [["readonly", "Len čítať (nič nemazať ani presúvať)"], ["archive", "Presúvať spracované do archívu"]].map(([k, v]) => h("option", { value: k, selected: k === (m ? m.mode : "readonly") || null }, v))),
        since: h("input", { class: "inp", type: "date", title: "Čítať len e-maily od tohto dátumu (prázdne = všetky)", value: m ? m.since : "" }),
        tls_mode: tlsSel(m && m.tls_mode),
        ca_file: h("input", { class: "inp", placeholder: "CA súbor (voliteľné), napr. C:\\certs\\firma-ca.pem", value: m ? m.ca_file : "" }),
      };
      const get = (active) => ({ id: m ? m.id : undefined, name: f.name.value, system: f.system.value, host: f.host.value, port: f.port.value,
        username: f.username.value, password: f.password.value, folder: f.folder.value, security: f.security.value, mode: f.mode.value, since: f.since.value, tls_mode: f.tls_mode.value, ca_file: f.ca_file.value, active });
      f.security.addEventListener("change", () => { const p = Number(f.port.value); if (f.security.value === "starttls" && p === 993) f.port.value = 143; else if (f.security.value === "ssl" && p === 143) f.port.value = 993; });
      return { f, get };
    };
    const nb = form(null);
    const addCard = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Pridať poštovú schránku"),
      h("div", { class: "cs" }, "Jedna schránka na systém (ePACS, T3C). Pracovisko sa rozpozná z obsahu e-mailu. Predvolene sa schránka len číta (e-maily sa nemažú ani nepresúvajú) a načítajú sa len novšie správy, voliteľne od zadaného dátumu. Pripojenie je vždy šifrované: SSL/TLS (993) alebo STARTTLS (143)."))),
      h("div", { class: "form-row" }, ...Object.values(nb.f), h("button", { class: "btn pri", on: { click: () => act("/api/admin/mailbox/save", nb.get(true), mailboxMsg, reload) } }, "Pridať")), mailboxMsg);

    const rowFor = (m) => {
      const e = form(m), rm = h("div", { class: "err" }), res = h("div", { class: "cs" });
      const run = async (path, label) => {
        res.textContent = label + "…";
        try {
          const r = await api(path, { method: "POST", body: JSON.stringify({ id: m.id }) });
          res.textContent = r.ok ? (r.messages !== undefined ? "Spojenie v poriadku, v schránke je " + r.messages + " správ." : "Spracovaných e-mailov: " + r.processed) : "Chyba: " + r.error;
          res.className = "cs " + (r.ok ? "okc" : "errc");
          if (path.endsWith("/poll")) { setTimeout(reload, 1500); }
        } catch (x) { res.textContent = x.message; res.className = "cs errc"; }
      };
      return h("tr", {},
        h("td", {}, e.f.name, h("div", { class: "form-row tight" }, e.f.system)),
        h("td", {}, e.f.host, h("div", { class: "form-row tight" }, h("label", { class: "inl" }, "Port ", e.f.port))),
        h("td", {}, e.f.username, h("div", { class: "form-row tight" }, e.f.password)),
        h("td", {}, e.f.folder, h("div", { class: "form-row tight" }, e.f.mode), h("div", { class: "form-row tight" }, h("label", { class: "inl" }, "Čítať od ", e.f.since)), h("div", { class: "form-row tight" }, e.f.security), h("div", { class: "form-row tight" }, e.f.tls_mode), h("div", { class: "form-row tight" }, e.f.ca_file)),
        h("td", {}, h("span", { class: "badge " + (!m.active ? "b-neutral" : m.last_error ? "b-err" : m.last_ok ? "b-ok" : "b-yellow") }, !m.active ? "vypnutá" : m.last_error ? "chyba" : m.last_ok ? "beží" : "ešte nebežala"),
          h("div", { class: "muted small" }, "Posledne: " + fmtTime(m.last_ok), m.last_count !== null ? " (" + m.last_count + " e-mailov)" : ""),
          m.last_error ? h("div", { class: "errc small" }, m.last_error) : null, !m.has_password ? h("div", { class: "errc small" }, "Chýba heslo") : null),
        h("td", { class: "nowrap" }, h("button", { class: "btn", on: { click: () => act("/api/admin/mailbox/save", e.get(m.active), rm, reload) } }, "Uložiť"), " ",
          h("button", { class: "btn", on: { click: () => run("/api/admin/mailbox/test", "Skúšam spojenie") } }, "Test spojenia"), " ",
          h("button", { class: "btn", on: { click: () => run("/api/admin/mailbox/poll", "Sťahujem poštu") } }, "Spracovať teraz"), " ",
          h("button", { class: "btn", on: { click: () => act("/api/admin/mailbox/save", e.get(!m.active), rm, reload) } }, m.active ? "Vypnúť" : "Zapnúť"), " ",
          h("button", { class: "btn", on: { click: () => confirm("Zmazať schránku „" + m.name + "“ aj s uloženým heslom?") && act("/api/admin/mailbox/delete", { id: m.id }, rm, reload) } }, "Zmazať"), rm, res));
    };
    const listCard = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Poštové schránky"), h("div", { class: "cs" }, mbs.length + " schránok"))),
      h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Názov a systém", "Server", "Používateľ a heslo", "Priečinok a certifikát", "Stav", "Akcie"].map((x) => h("th", {}, x)))),
        h("tbody", {}, mbs.length ? mbs.map(rowFor) : h("tr", {}, h("td", { colspan: 6, class: "empty" }, "Zatiaľ žiadna schránka. Pridajte ju vyššie."))))));

    /* --- všeobecné + T3C */
    const g = st.general;
    const tz = h("input", { class: "inp", value: g.timezone }), poll = h("input", { class: "inp narrow", type: "number", value: g.imap_poll_seconds });
    const arch = h("input", { class: "inp", value: g.imap_archive_folder }), ret = h("input", { class: "inp narrow", type: "number", value: g.retention_days });
    const exm = h("input", { class: "inp wide", value: st.excluded_modalities.join(", ") }), snd = h("input", { class: "inp wide", value: st.t3c_senders.join(", ") });
    const maps = {};
    const mapRows = st.stages.map((s) => { maps[s] = h("select", { class: "inp" }, Object.entries(DIR_LABEL).map(([k, l]) => h("option", { value: k, selected: k === st.t3c_map[s] || null }, l))); return h("div", { class: "form-row tight" }, h("span", { class: "stage" }, "T3C: " + STAGE_LABEL[s]), maps[s]); });
    const saveAll = async () => {
      const body = { general: { timezone: tz.value, imap_poll_seconds: Number(poll.value), imap_archive_folder: arch.value, retention_days: Number(ret.value) }, t3c_map: Object.fromEntries(Object.entries(maps).map(([k, v]) => [k, v.value])), excluded_modalities: exm.value, t3c_senders: snd.value };
      if (await act("/api/admin/settings/save", body, msg, reload)) { ok.textContent = "Uložené " + new Date().toLocaleTimeString("sk-SK"); }
    };
    const setCard = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Všeobecné nastavenia"), ok)),
      h("div", { class: "form-row" }, h("label", { class: "inl" }, "Časová zóna ", tz), h("label", { class: "inl" }, "Kontrola schránky každých ", poll, " s"), h("label", { class: "inl" }, "Archívny priečinok ", arch)),
      h("div", { class: "form-row" }, h("label", { class: "inl" }, "Mazať osobné údaje po ", ret, " dňoch (0 = nemazať; min. 30)"),
        h("span", { class: "muted small" }, "Zmaže meno, rodné číslo a text e-mailu. Štatistika, rok narodenia a pohlavie ostávajú.")),
      h("div", { class: "form-row col" }, h("label", { class: "inl" }, "Modality vynechané zo štatistík (oddelené čiarkou) ", exm), h("span", { class: "muted small" }, "Nie sú zobrazovacie vyšetrenia. Zmena platí aj spätne, údaje sa nemažú.")),
      h("div", { class: "form-row col" }, h("label", { class: "inl" }, "Odosielatelia T3C notifikácií (časť adresy, oddelené čiarkou) ", snd), h("span", { class: "muted small" }, "E-mail od takého odosielateľa sa berie ako T3C. Ostatné ako ePACS, ak ich nezaradí predmet.")),
      h("div", { class: "cs pad" }, "Ktoré fázy štúdie z T3C sa počítajú. Zmena platí pre nové e-maily."), ...mapRows,
      h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: saveAll } }, "Uložiť nastavenia")), msg);
    return [listCard, addCard, setCard];
  });
}

/* ---------------------------------------------------------------- Testovací parser */
const RESULT_LABEL = {
  event: ["b-ok", "Započíta sa ako udalosť"], duplicate: ["b-neutral", "Duplicita – nezapočíta sa"], ignored: ["b-neutral", "Ignorované (fáza sa nepočíta)"],
  unmatched: ["b-yellow", "Skončí v Nezaradených"], parse_error: ["b-red", "Nerozpoznané – skončí v Nezaradených"],
};
const FIELD_LABEL = { stage: "Fáza", institution: "Inštitúcia", sender: "Odosielateľ", receiver: "Príjemca", patient_name: "Pacient", patient_rc: "Rodné číslo",
  patient_birth_year: "Rok narodenia", patient_sex: "Pohlavie", study_time: "Čas štúdie", study_uid: "UID štúdie", modalities: "Modality",
  description: "Popis", series: "Počet sérií", images: "Počet snímok", error: "Chyba prenosu", transfer_start: "Začiatok prenosu", transfer_end: "Koniec prenosu" };

function adminParser() {
  const subject = h("input", { class: "inp wide", placeholder: "Predmet (voliteľné – ak vkladáte celý e-mail aj s hlavičkami, nechajte prázdne)" });
  const text = h("textarea", { class: "inp wide mono", rows: 14, placeholder: "Vložte telo e-mailu alebo celý e-mail so zdrojom (Subject: …)" });
  const out = h("div", {}), msg = h("div", { class: "err" });
  const run = async () => {
    msg.textContent = ""; out.replaceChildren();
    try {
      const r = await api("/api/admin/parser/test", { method: "POST", body: JSON.stringify({ subject: subject.value, text: text.value }) });
      const [cls, lbl] = RESULT_LABEL[r.result] || ["b-neutral", r.result];
      const rows = r.parsed ? Object.entries(r.parsed).filter(([k, v]) => k !== "kind" && v !== null && v !== "" && !(Array.isArray(v) && !v.length))
        .map(([k, v]) => h("tr", {}, h("td", { class: "muted" }, FIELD_LABEL[k] || k), h("td", {}, Array.isArray(v) ? v.join(", ") : String(v)))) : [];
      out.replaceChildren(
        h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Výsledok"),
          h("div", { class: "cs" }, "Nič sa nezapísalo do databázy – ide len o skúšku."))),
          h("div", { class: "form-row" }, h("span", { class: "badge b-info" }, r.kind === "T3C" ? "T3C" : "ePACS"), h("span", { class: "badge " + cls }, lbl), r.reason ? h("span", { class: "muted" }, r.reason) : null),
          r.events.length ? h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Pracovisko", "Smer", "Protistrana"].map((x) => h("th", {}, x)))),
            h("tbody", {}, r.events.map((e) => h("tr", {}, h("td", {}, e.workplace), h("td", {}, DIR_LABEL[e.direction] || e.direction), h("td", {}, e.counterpart || "–")))))) : null),
        rows.length ? h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Rozpoznané údaje"))),
          h("div", { class: "tw" }, h("table", {}, h("tbody", {}, rows)))) : null);
    } catch (e) { msg.textContent = e.message; }
  };
  return h("div", { class: "content" }, h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Testovací parser"),
    h("div", { class: "cs" }, "Vložte e-mail a uvidíte, ako ho aplikácia rozpozná a ku ktorému pracovisku by ho priradila. Obsahuje osobné údaje, preto je stránka len pre administrátora."))),
    h("div", { class: "form-row" }, subject), h("div", { class: "form-row" }, text), h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: run } }, "Vyskúšať")), msg), out);
}

/* ---------------------------------------------------------------- API & RSS */
const KIND_LABEL = { api: "REST API", rss: "RSS" };

function adminApi() {
  return selfRefreshing(async (reload) => {
    const base = location.origin;
    const isAdmin = S.me && S.me.caps.api;
    const code = (t) => h("pre", { class: "code mono" }, t);
    const docs = h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Použitie"),
      h("div", { class: "cs" }, "API je len na čítanie. Token sa posiela v hlavičke Authorization, údaje zodpovedajú roli tokenu (rodné čísla bez maskovania iba pri roli admin/marketing)."))),
      h("div", { class: "form-row col" },
        h("b", {}, "Prehľad štatistík"), code(`curl -H "Authorization: Bearer <token>" "${base}/api/v1/overview?period=7d&compare=1"`),
        h("div", { class: "muted small" }, "period: today, yesterday, 7d, 30d, month, year alebo custom (+ from, to); system: ALL, EPACS, T3C"),
        h("b", {}, "Zoznam pracovísk"), code(`curl -H "Authorization: Bearer <token>" "${base}/api/v1/instances"`),
        h("b", {}, "Udalosti pracoviska"), code(`curl -H "Authorization: Bearer <token>" "${base}/api/v1/instances/<id>/events?day=2026-11-27&direction=SENT"`),
        h("b", {}, "RSS kanál (súhrn za včera, nezaradené e-maily, chyby prenosu – bez osobných údajov)"), code(`${base}/rss/feed.xml?token=<rss token>`)));
    if (!isAdmin) return [h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "API & RSS"),
      h("div", { class: "cs" }, "Tokeny vytvára a spravuje administrátor. Požiadajte o token pre svoju aplikáciu alebo čítačku RSS.")))), docs];

    const msg = h("div", { class: "err" }), shown = h("div", {});
    const name = h("input", { class: "inp", placeholder: "Názov (napr. Grafana, Outlook RSS)" });
    const kind = h("select", { class: "inp" }, Object.entries(KIND_LABEL).map(([k, v]) => h("option", { value: k }, v)));
    const role = h("select", { class: "inp" }, [["marketing", "Marketing (čítanie)"], ["admin", "Admin (čítanie)"]].map(([k, v]) => h("option", { value: k }, v)));
    const days = h("input", { class: "inp", type: "number", min: 1, max: 3650, placeholder: "Platnosť (dni)", title: "Prázdne = bez expirácie" });
    const create = async () => {
      try {
        const r = await api("/api/admin/token/create", { method: "POST", body: JSON.stringify({ name: name.value, kind: kind.value, role: role.value, days: days.value || null }) });
        await reload();
        const box = h("div", { class: "card tokenbox" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nový token – zobrazí sa iba teraz"),
          h("div", { class: "cs" }, "Skopírujte ho a uložte na bezpečné miesto. Po zatvorení stránky už nebude viditeľný."))),
          h("div", { class: "form-row" }, h("input", { class: "inp wide mono", readonly: true, value: r.token }),
            h("button", { class: "btn pri", on: { click: async (e) => { try { await navigator.clipboard.writeText(r.token); e.target.textContent = "Skopírované"; } catch (x) { e.target.textContent = "Označte a skopírujte ručne"; } } } }, "Kopírovať")));
        document.querySelector(".content").prepend(box);
      } catch (e) { msg.textContent = e.message; }
    };
    const list = await api("/api/admin/tokens");
    const fmt = (t) => (t ? t.slice(0, 16).replace("T", " ") : "–");
    const rows = list.map((t) => h("tr", {}, h("td", {}, h("b", {}, t.name)), h("td", {}, KIND_LABEL[t.kind]), h("td", {}, ROLE_LABEL[t.role]),
      h("td", { class: "mono" }, t.prefix + "…"), h("td", { class: "mono" }, fmt(t.created_at)),
      h("td", {}, t.expires ? h("span", { class: "badge " + (t.expired ? "b-red" : "b-ok") }, t.expired ? "expiroval " + fmt(t.expires) : "do " + fmt(t.expires)) : h("span", { class: "muted" }, "bez expirácie")),
      h("td", { class: "mono" }, fmt(t.last_used)),
      h("td", {}, h("button", { class: "btn", on: { click: async () => { if (confirm("Zrušiť token „" + t.name + "“? Aplikácie, ktoré ho používajú, prestanú fungovať.")) { try { await api("/api/admin/token/revoke", { method: "POST", body: JSON.stringify({ id: t.id }) }); await reload(); } catch (e) { msg.textContent = e.message; } } } } }, "Zrušiť"))));
    return [
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Nový token"),
        h("div", { class: "cs" }, "Token umožňuje len čítanie. Rola určuje, čo uvidí. Pre RSS používajte samostatný token."))),
        h("div", { class: "form-row" }, name, kind, role, days, h("button", { class: "btn pri", on: { click: create } }, "Vytvoriť")), msg),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Tokeny"), h("div", { class: "cs" }, list.length + " aktívnych záznamov"))),
        h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, ["Názov", "Typ", "Rola", "Začiatok", "Vytvorený", "Platnosť", "Naposledy použitý", ""].map((x) => h("th", {}, x)))),
          h("tbody", {}, rows.length ? rows : h("tr", {}, h("td", { colspan: 8, class: "empty" }, "Zatiaľ žiadny token."))))))
      , docs];
  });
}

/* ---------------------------------------------------------------- Ranný report */
let REPORT_FLASH = "";
function adminReport() {
  return selfRefreshing(async (reload) => {
    const d = await api("/api/admin/report");
    const c = d.config, sm = c.smtp, st = d.state || {};
    const msg = h("div", { class: "err" }), ok = h("div", { class: "okmsg" }, REPORT_FLASH); REPORT_FLASH = "";
    const en = h("input", { type: "checkbox", checked: c.enabled || null });
    const time = h("input", { class: "inp", type: "time", value: c.send_time });
    const days = d.days.map((n, i) => [i, h("input", { type: "checkbox", checked: c.weekdays.includes(i) || null }), n]);
    const rec = h("textarea", { class: "inp wide mono", rows: 4, placeholder: "jedna adresa na riadok" }, c.recipients.join("\n"));
    const host = h("input", { class: "inp", value: sm.host, placeholder: "smtp.priklad.sk" }), port = h("input", { class: "inp", type: "number", value: sm.port });
    const sec = h("select", { class: "inp" }, [["ssl", "SSL/TLS (465)"], ["starttls", "STARTTLS (587)"]].map(([k, v]) => h("option", { value: k, selected: k === sm.security || null }, v)));
    const user = h("input", { class: "inp", value: sm.username, placeholder: "Prihlasovacie meno (voliteľné)", autocomplete: "off" });
    const pw = h("input", { class: "inp", type: "password", placeholder: sm.has_password ? "•••••• (uložené, ponechať prázdne)" : "Heslo", autocomplete: "new-password" });
    const from = h("input", { class: "inp", value: sm.from_addr, placeholder: "report@priklad.sk" });
    const stls = tlsSel(sm.tls_mode), sca = h("input", { class: "inp wide", value: sm.ca_file || "", placeholder: "CA súbor (voliteľné), napr. C:\\certs\\firma-ca.pem" });
    const test = h("input", { class: "inp", placeholder: "adresa pre skúšobný e-mail" });
    const body = () => ({ enabled: en.checked, send_time: time.value, weekdays: days.filter((x) => x[1].checked).map((x) => x[0]), recipients: rec.value,
      smtp: { host: host.value, port: Number(port.value), security: sec.value, username: user.value, from_addr: from.value, tls_mode: stls.value, ca_file: sca.value, password: pw.value || undefined } });
    const say = (t, bad) => { msg.textContent = bad ? t : ""; ok.textContent = bad ? "" : t; };
    const save = async () => { try { await api("/api/admin/report/save", { method: "POST", body: JSON.stringify(body()) }); REPORT_FLASH = "Uložené."; await reload(); } catch (e) { say(e.message, true); } };
    const send = async (to) => {
      try { await api("/api/admin/report/save", { method: "POST", body: JSON.stringify(body()) }); const r = await api("/api/admin/report/send", { method: "POST", body: JSON.stringify({ to }) }); say("Odoslané: " + r.sent + " e-mail(ov).", false); }
      catch (e) { say(e.message, true); }
    };
    const frame = h("iframe", { class: "preview", src: "/api/admin/report/preview", title: "Náhľad reportu" });
    const stat = st.last_sent ? "Naposledy odoslaný " + st.last_sent + (st.count ? " (" + st.count + " príjemcov)" : "") : "Zatiaľ neodoslaný";
    return [
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Ranný e-mailový report"),
        h("div", { class: "cs" }, "Každý vybraný deň v zadanom čase príde súhrn za včerajšok (odoslané, prijaté, porovnanie s minulým rokom, pracoviská, upozornenia). Bez osobných údajov pacientov."))),
        h("div", { class: "form-row" }, h("label", { class: "inl" }, en, " Zapnúť odosielanie"), h("label", { class: "inl" }, "Čas ", time),
          ...days.map(([, cb, n]) => h("label", { class: "inl" }, cb, " ", n))),
        h("div", { class: "form-row" }, h("span", { class: "lab" }, "Príjemcovia"), rec),
        h("div", { class: "form-row" }, host, port, sec), h("div", { class: "form-row" }, user, pw, from), h("div", { class: "form-row" }, stls, sca),
        h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: save } }, "Uložiť"), test,
          h("button", { class: "btn", on: { click: () => test.value.trim() ? send(test.value.trim()) : say("Zadajte adresu pre skúšobný e-mail.", true) } }, "Poslať skúšobný"),
          h("button", { class: "btn", title: "Odošle report všetkým príjemcom teraz", on: { click: () => confirm("Odoslať report teraz všetkým príjemcom?") && send(null) } }, "Poslať všetkým teraz")),
        h("div", { class: "form-row col" }, msg, ok, h("div", { class: "muted small" }, stat + (st.last_error ? " · posledná chyba: " + st.last_error : ""))),
        h("div", { class: "form-row" }, h("span", { class: "muted small" }, "Heslo sa ukladá do úložiska hesiel Windows (alebo premennej TELERADMON_SMTP_PASSWORD) a nikdy sa nezobrazuje."))),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Náhľad"), h("div", { class: "cs" }, "Ako by report vyzeral teraz (podľa včerajších dát)."))), frame)];
  });
}

/* ---------------------------------------------------------------- LDAP */
const ADMIN_FLASH = {};
let LDAP_FLASH = "";
function adminLdap() {
  return selfRefreshing(async (reload) => {
    const d = await api("/api/admin/ldap");
    const c = d.config;
    const msg = h("div", { class: "err" }), ok = h("div", { class: "okmsg" }, LDAP_FLASH); LDAP_FLASH = "";
    const en = h("input", { type: "checkbox", checked: c.enabled || null });
    const url = h("input", { class: "inp wide", value: c.url, placeholder: "ldaps://dc.priklad.local:636" });
    const stls = h("input", { type: "checkbox", checked: c.starttls || null }), ver = h("input", { type: "checkbox", checked: c.verify_cert || null });
    const ca = h("input", { class: "inp wide", value: c.ca_file, placeholder: "Cesta k CA certifikátu (voliteľné, napr. C:\\certs\\firma-ca.pem)" });
    const bind = h("input", { class: "inp wide", value: c.bind_dn, placeholder: "CN=svc-telerad,OU=Servisne,DC=priklad,DC=local", autocomplete: "off" });
    const pw = h("input", { class: "inp", type: "password", placeholder: c.has_password ? "•••••• (uložené, ponechať prázdne)" : "Heslo servisného účtu", autocomplete: "new-password" });
    const base = h("input", { class: "inp wide", value: c.base_dn, placeholder: "DC=priklad,DC=local" });
    const flt = h("input", { class: "inp wide mono", value: c.user_filter }), disp = h("input", { class: "inp", value: c.display_attr }), grp = h("input", { class: "inp", value: c.group_attr });
    const tmo = h("input", { class: "inp", type: "number", min: 3, max: 60, value: c.timeout });
    const rows = h("div", {});
    const addRow = (g = "", r = "marketing") => {
      const gi = h("input", { class: "inp wide mono", value: g, placeholder: "CN=Telerad-Admin,OU=Skupiny,DC=priklad,DC=local" });
      const rs = h("select", { class: "inp" }, d.roles.map((x) => h("option", { value: x, selected: x === r || null }, ROLE_LABEL[x])));
      const row = h("div", { class: "form-row tight" }, gi, rs, h("button", { class: "btn", on: { click: () => row.remove() } }, "Odstrániť"));
      row._get = () => ({ group: gi.value, role: rs.value }); rows.append(row);
    };
    c.group_roles.forEach((m) => addRow(m.group, m.role)); if (!c.group_roles.length) addRow("", "admin");
    const body = () => ({ enabled: en.checked, url: url.value, starttls: stls.checked, verify_cert: ver.checked, ca_file: ca.value, bind_dn: bind.value, base_dn: base.value,
      user_filter: flt.value, display_attr: disp.value, group_attr: grp.value, timeout: Number(tmo.value), password: pw.value || undefined,
      group_roles: [...rows.children].map((r) => r._get()).filter((g) => g.group.trim()) });
    const say = (t, bad) => { msg.textContent = bad ? t : ""; ok.textContent = bad ? "" : t; };
    const save = async () => { try { await api("/api/admin/ldap/save", { method: "POST", body: JSON.stringify(body()) }); LDAP_FLASH = "Uložené."; await reload(); } catch (e) { say(e.message, true); } };
    const tu = h("input", { class: "inp", placeholder: "Používateľ na skúšku", autocomplete: "off" }), tp = h("input", { class: "inp", type: "password", placeholder: "Heslo (voliteľné)", autocomplete: "new-password" });
    const res = h("div", { class: "muted small" });
    const test = async () => {
      res.textContent = "Skúšam…";
      try {
        await api("/api/admin/ldap/save", { method: "POST", body: JSON.stringify({ ...body(), enabled: c.enabled }) });
        const r = await api("/api/admin/ldap/test", { method: "POST", body: JSON.stringify({ username: tu.value, password: tp.value || undefined }) });
        res.textContent = [r.message, r.dn && "DN: " + r.dn, r.display && "Meno: " + r.display, r.groups != null && "Skupín: " + r.groups, r.role !== undefined && "Rola: " + (r.role ? ROLE_LABEL[r.role] : "žiadna"), r.password].filter(Boolean).join(" · ");
        res.className = r.ok ? "okmsg" : "err";
      } catch (e) { res.textContent = e.message; res.className = "err"; }
    };
    return [h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Prihlásenie cez LDAP / Active Directory"),
      h("div", { class: "cs" }, "Voliteľné. Lokálne účty fungujú vždy a nikdy sa neoverujú cez LDAP, takže pri výpadku adresára sa administrátor dostane dnu. Účet sa v aplikácii založí pri prvom úspešnom prihlásení, rola sa berie zo skupiny."))),
      h("div", { class: "form-row" }, h("label", { class: "inl" }, en, " Zapnúť LDAP prihlásenie")),
      h("div", { class: "form-row" }, url), h("div", { class: "form-row" }, h("label", { class: "inl" }, stls, " STARTTLS (pri ldap://)"), h("label", { class: "inl" }, ver, " Overovať certifikát servera"), h("label", { class: "inl" }, "Limit (s) ", tmo)), h("div", { class: "form-row" }, ca),
      h("div", { class: "form-row" }, h("span", { class: "lab" }, "Servisný účet"), bind, pw), h("div", { class: "form-row" }, h("span", { class: "lab" }, "Základ hľadania"), base),
      h("div", { class: "form-row" }, h("span", { class: "lab" }, "Filter"), flt), h("div", { class: "form-row" }, h("span", { class: "lab" }, "Atribúty"), disp, grp),
      h("div", { class: "form-row" }, h("span", { class: "lab" }, "Skupina → rola"), h("span", { class: "muted small" }, "Pri viacerých skupinách platí najsilnejšia rola (Admin > Marketing > Ekonóm > Recepcia). Bez zhody sa prihlásenie odmietne.")),
      h("div", { class: "form-row col" }, rows, h("div", {}, h("button", { class: "btn", on: { click: () => addRow() } }, "Pridať skupinu"))),
      h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: save } }, "Uložiť")), h("div", { class: "form-row col" }, msg, ok)),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Test spojenia a používateľa"),
        h("div", { class: "cs" }, "Bez mena overí servisný účet. S menom nájde používateľa, ukáže skupiny a rolu; s heslom overí aj heslo. Nič sa nezapisuje. Pred testom sa uložia vyššie zadané nastavenia."))),
        h("div", { class: "form-row" }, tu, tp, h("button", { class: "btn", on: { click: test } }, "Vyskúšať")), h("div", { class: "form-row" }, res))];
  });
}

/* ------------------------------------------------------- Zálohy & TLS */
let BACKUP_FLASH = "";
function adminBackup() {
  return selfRefreshing(async (reload) => {
    const d = await api("/api/admin/backup");
    const c = d.config, st = d.state, t = d.tls;
    const msg = h("div", { class: "err" }), ok = h("div", { class: "okmsg" }, BACKUP_FLASH); BACKUP_FLASH = "";
    const en = h("input", { type: "checkbox", checked: c.enabled || null });
    const tm = h("input", { class: "inp", type: "time", value: c.time }), keep = h("input", { class: "inp", type: "number", min: 1, max: 365, value: c.keep });
    const dir = h("input", { class: "inp wide", value: c.dir, placeholder: "Predvolene priečinok backups v dátovom priečinku. Odporúča sa iný disk alebo sieťová cesta." });
    const say = (m, bad) => { msg.textContent = bad ? m : ""; ok.textContent = bad ? "" : m; };
    const save = async () => { try { await api("/api/admin/backup/save", { method: "POST", body: JSON.stringify({ enabled: en.checked, time: tm.value, keep: Number(keep.value), dir: dir.value }) }); BACKUP_FLASH = "Uložené."; await reload(); } catch (e) { say(e.message, true); } };
    const now = async () => { say("Zálohujem…"); try { const r = await api("/api/admin/backup/run", { method: "POST", body: "{}" }); BACKUP_FLASH = "Záloha vytvorená: " + r.name; await reload(); } catch (e) { say(e.message, true); } };
    const fmt = (iso) => iso ? new Date(iso).toLocaleString("sk-SK") : "";
    const kb = (n) => (n / 1048576 >= 1 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " kB");
    const last = !st ? "Zatiaľ žiadna záloha." : st.ok === false ? "Posledná záloha zlyhala: " + st.error : "Posledná záloha: " + st.name + " (" + fmt(st.at) + ")";
    const rows = d.backups.map((b) => h("tr", {}, h("td", { class: "mono" }, b.name), h("td", {}, fmt(b.mtime)), h("td", {}, kb(b.size))));
    let tls;
    if (!t.enabled) tls = h("div", { class: "err" }, "TLS nie je zapnuté, aplikácia beží cez nešifrované HTTP. Na serveri spusti: TeleradMonitor.exe make-cert --name <meno servera> a reštartuj službu.");
    else if (t.error) tls = h("div", { class: "err" }, "Certifikát sa nedá prečítať: " + t.error);
    else tls = h("div", {}, h("div", {}, "Subjekt: ", h("b", {}, t.subject)), h("div", { class: "muted small" }, "Mená: " + (t.names.join(", ") || "-") + " · platí do " + fmt(t.expires) + " (zostáva " + t.days_left + " dní)" + (t.self_signed ? " · samopodpísaný" : "")),
      t.days_left < 30 ? h("div", { class: "err" }, "Certifikát čoskoro vyprší.") : "");
    return [h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Zálohy databázy"),
      h("div", { class: "cs" }, "Konzistentná záloha počas prevádzky, po zápise sa overí integrita. Staršie zálohy nad limit sa mažú. Priečinok: " + d.folder))),
      h("div", { class: "form-row" }, h("label", { class: "inl" }, en, " Denná záloha"), h("label", { class: "inl" }, "o ", tm), h("label", { class: "inl" }, "uchovať ", keep, " záloh")),
      h("div", { class: "form-row" }, dir), h("div", { class: "form-row" }, h("button", { class: "btn pri", on: { click: save } }, "Uložiť"), h("button", { class: "btn", on: { click: now } }, "Zálohovať teraz")),
      h("div", { class: "form-row col" }, msg, ok, h("div", { class: "muted small" }, last)),
      rows.length ? h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, h("th", {}, "Súbor"), h("th", {}, "Vytvorená"), h("th", {}, "Veľkosť"))), h("tbody", {}, rows)) : "",
      h("div", { class: "form-row" }, h("span", { class: "muted small" }, "Obnova: " + d.restore))),
      h("div", { class: "card" }, h("div", { class: "chead" }, h("div", {}, h("div", { class: "ct" }, "Šifrovanie (TLS) na porte 8445"),
        h("div", { class: "cs" }, "Certifikát vlastnej CA nastav v config.json (tls_cert, tls_key). Bez toho sa použije certifikát z príkazu make-cert."))), h("div", { class: "form-row col" }, tls))];
  });
}
