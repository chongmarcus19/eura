// Mart review page. Served by the API at /marts/admin; talks to /marts/admin/api/*.
//
// SAFETY: everything shown here was typed by strangers on a public form. Text goes in via
// text nodes only (the h() helper never parses markup), links are http(s) only, and the
// CSP allows only this file as script. Keep it that way: the admin key lives in this tab.
"use strict";

(() => {
  const API = "/marts/admin/api";
  const KEY_STORE = "marts_admin_key";
  const $ = (id) => document.getElementById(id);
  const photoUrls = new Map(); // ref id -> blob URL, survives re-renders
  const emailDrafts = new Map(); // per-Mart notes survive redraws in this tab
  let key = null;
  let reasons = [];
  let subsById = new Map();

  // ------------------------------------------------------------ helpers

  function store(get, value) {
    try {
      if (get) return sessionStorage.getItem(KEY_STORE);
      if (value === null) sessionStorage.removeItem(KEY_STORE);
      else sessionStorage.setItem(KEY_STORE, value);
    } catch (_) { /* private mode: key lives in memory only */ }
    return null;
  }

  function safeUrl(u) {
    try {
      const url = new URL(u);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
    } catch (_) { return null; }
  }

  // h("div", {className: "x", onclick: fn}, "text", childNode, [more])
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "href" || k === "src") {
        const url = v.startsWith("blob:") ? v : safeUrl(v);
        if (url) el.setAttribute(k, url);
      } else if (k in el && k !== "list") el[k] = v;
      else el.setAttribute(k, v === true ? "" : String(v));
    }
    const add = (c) => {
      if (c === null || c === undefined || c === false) return;
      if (Array.isArray(c)) c.forEach(add);
      else el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    };
    children.forEach(add);
    return el;
  }

  function say(msg, isError) {
    const s = $("status");
    s.textContent = msg || "";
    s.classList.toggle("error", !!isError);
  }

  async function api(path, opts = {}) {
    const res = await fetch(API + path, {
      method: opts.method || "GET",
      headers: Object.assign({ "X-Admin-Key": key }, opts.body ? { "Content-Type": "application/json" } : {}),
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401) { signOut("That key didn't work."); throw new Error("unauthorized"); }
    if (opts.raw) {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res;
    }
    let json = null;
    try { json = await res.json(); } catch (_) { /* non-JSON error */ }
    if (!res.ok) {
      const detail = json && (json.error || json.detail);
      throw new Error(typeof detail === "string" ? detail : `HTTP ${res.status}`);
    }
    return json.data;
  }

  const money = (v) => (v === null || v === undefined ? "" : `$${Number(v).toFixed(v % 1 ? 2 : 0)}`);
  const when = (iso) => (iso ? new Date(iso).toLocaleString() : "");

  function dueLabel(iso) {
    if (!iso) return h("span");
    const ms = new Date(iso) - Date.now();
    const hrs = Math.round(Math.abs(ms) / 36e5);
    const cls = ms < 0 ? "due late" : ms < 12 * 36e5 ? "due soon" : "due";
    return h("span", { className: cls }, ms < 0 ? `overdue by ${hrs}h` : `due in ${hrs}h`);
  }

  // ------------------------------------------------------------ actions

  async function act(subId, fn, okMsg) {
    try {
      say("Saving…");
      const out = await fn();
      await reload(subId);
      say(okMsg || "Saved.");
      return out;
    } catch (e) {
      if (e.message !== "unauthorized") say(e.message, true);
      return null;
    }
  }

  // Re-fetch the queue but redraw only the card that changed, so a half-filled form in
  // another card isn't wiped.
  async function reload(subId) {
    const data = await api(`/queue?status=${encodeURIComponent($("filter").value)}`);
    reasons = data.reject_reasons || [];
    const fresh = new Map(data.submissions.map((s) => [s.id, s]));
    if (!subId) { subsById = fresh; renderAll(); return; }
    const card = document.querySelector(`[data-sub="${CSS.escape(subId)}"]`);
    subsById = fresh;
    if (!card) { renderAll(); return; }
    const s = fresh.get(subId);
    if (s) card.replaceWith(renderSub(s));
    else card.remove(); // e.g. archived its last open mart
  }

  // ------------------------------------------------------------ render

  function renderAll() {
    const q = $("queue");
    q.replaceChildren();
    if (!subsById.size) { q.append(h("p", { className: "meta" }, "Nothing here.")); return; }
    for (const s of subsById.values()) q.append(renderSub(s));
  }

  function renderSub(s) {
    const marts = s.marts;
    const utm = Object.entries(s.utm || {}).map(([k, v]) => `${k}=${v}`).join(" ");
    return h("section", { className: "sub", "data-sub": s.id },
      h("div", { className: "sub-head" },
        h("h2", {}, s.email),
        h("span", { className: "meta" }, when(s.created_at)),
        marts.some((m) => m.status === "received" || m.status === "in_review") ? dueLabel(s.due_at) : null,
        s.hook ? h("span", { className: "badge" }, `ad: ${s.hook}`) : null,
        s.placement ? h("span", { className: "badge" }, s.placement) : null,
      ),
      marts.some(m => m.updates_enabled || m.feedback?.length)
        ? h("nav", { className: "follow-up-links", "aria-label": "Shopper activity" },
          marts.filter(m => m.updates_enabled || m.feedback?.length).map(m => {
            const signals = [];
            if (m.feedback?.length) signals.push(`Feedback (${m.feedback.length})`);
            if (m.updates_enabled) signals.push("Updates requested");
            return h("a", { href: new URL(`#follow-up-${m.id}`, location.href).href },
              `${m.name} · ${signals.join(" · ")}`);
          })) : null,
      h("pre", { className: "brief" }, s.brief),
      s.sizes ? h("div", {}, h("strong", {}, "Sizes: "), s.sizes) : null,
      utm ? h("div", { className: "meta" }, utm) : null,
      s.parsed ? h("details", {}, h("summary", {}, "Parse result (a hint, not a decision)"),
        h("pre", { className: "json" }, JSON.stringify(s.parsed, null, 2))) : null,
      s.references.length ? renderRefs(s) : null,
      marts.map((m) => renderMart(s, m)),
    );
  }

  function renderRefs(s) {
    const options = (ref) => [
      h("option", { value: "", selected: !ref.mart_id }, "Unassigned — customer said match it"),
      ...s.marts.map((m) => h("option", { value: m.id, selected: ref.mart_id === m.id }, m.name)),
    ];
    const picker = (ref) => h("select", {
      onchange: (e) => act(s.id, () => api(`/references/${ref.id}`, {
        method: "PATCH", body: { mart_id: e.target.value || null },
      }), "Reference moved."),
    }, options(ref));

    // One mart = nothing to choose; the picker only shows when it can move something
    // (or when a reference somehow has no mart).
    const needsPicker = (ref) => s.marts.length > 1 || !ref.mart_id;
    const boards = s.references.filter((ref) => ref.kind === "board");
    const photos = s.references.filter((ref) => ref.kind !== "board");
    const boardLabel = (url) => url.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");

    return h("div", {},
      h("h3", {}, "References"),
      boards.length ? h("div", { className: "ref-group" },
        h("p", { className: "ref-label" }, `Pinterest boards (${boards.length})`),
        h("ul", { className: "boards" }, boards.map((ref) => {
          // Connected boards (picked via "Connect Pinterest") carry their name and pins.
          const meta = ref.meta || {};
          const connected = meta.source === "connected";
          const pins = Array.isArray(meta.pins) ? meta.pins.filter((p) => /^https:\/\//.test(p.image_url || "")) : [];
          return h("li", { className: `board-row${ref.mart_id ? "" : " unassigned"}${connected ? " connected" : ""}` },
            h("a", { href: ref.url, target: "_blank", rel: "noopener noreferrer", title: ref.url },
              connected ? `${meta.name || "Pinterest board"} (connected)` : boardLabel(ref.url)),
            needsPicker(ref) ? picker(ref) : null,
            connected ? h("p", { className: "board-note" },
              meta.error ? meta.error : meta.pins ? `${meta.pins.length} pins read` : "Reading pins…") : null,
            pins.length ? h("div", { className: "pin-strip" }, pins.slice(0, 24).map((p) => {
              const img = h("img", { src: p.image_url, alt: "Pin", loading: "lazy", referrerPolicy: "no-referrer" });
              img.addEventListener("click", () => zoom(p.image_url));
              return img;
            })) : null);
        }))) : null,
      photos.length ? h("div", { className: "ref-group" },
        h("p", { className: "ref-label" }, `Photos (${photos.length}) — click to enlarge`),
        h("div", { className: "refs" }, photos.map((ref) => {
          const img = h("img", { alt: "Reference photo" });
          loadPhoto(ref.id, img);
          img.addEventListener("click", () => zoom(img.src));
          return h("div", { className: `ref${ref.mart_id ? "" : " unassigned"}` }, img, needsPicker(ref) ? picker(ref) : null);
        }))) : null,
    );
  }

  async function loadPhoto(refId, img) {
    if (!photoUrls.has(refId)) {
      try {
        const res = await api(`/references/${refId}/photo`, { raw: true });
        photoUrls.set(refId, URL.createObjectURL(await res.blob()));
      } catch (_) { img.alt = "Photo failed to load"; return; }
    }
    img.src = photoUrls.get(refId);
  }

  function zoom(src) {
    if (!src) return;
    const d = h("dialog", { className: "zoom", onclick: () => d.close(), onclose: () => d.remove() },
      h("img", { src, alt: "Reference photo, full size" }));
    document.body.append(d);
    d.showModal();
  }

  function renderMart(s, m) {
    const open = m.status === "received" || m.status === "in_review";
    const approved = m.items.filter((i) => i.status === "approved").length;
    const refreshing = m.status === "delivered";
    const newApproved = m.items.filter((i) => i.batch_no > m.published_batch && i.status === "approved").length;
    return h("article", { className: "mart" },
      h("div", { className: "mart-head" },
        h("h3", {}, m.name),
        open ? h("button", { type: "button", className: "quiet", title: "This is the Mart page title",
          onclick: () => {
            const name = (prompt("Mart name (the customer sees this):", m.name) || "").trim();
            if (name && name !== m.name) {
              act(s.id, () => api(`/marts/${m.id}`, { method: "PATCH", body: { name } }), "Renamed.");
            }
          } }, "Rename") : null,
        // Once delivered, status is fixed (badge); otherwise the dropdown is the status.
        m.delivered_at ? h("span", { className: `badge ${m.status}` }, m.status.replace("_", " ")) : null,
        m.delivered_at ? h("span", { className: "meta" }, `delivered ${when(m.delivered_at)}`) : null,
        h("span", { className: "meta" }, `${approved} approved / ${m.items.length} finds`),
        statusPicker(s, m),
      ),
      renderLines(m),
      m.delivered_at ? renderFollowUp(m) : null,
      renderEngagement(m),
      renderPrefs(s, m),
      h("div", { className: "items" }, m.items.map((it, i) => renderItem(s, m, it, i, open || (refreshing && it.batch_no > m.published_batch)))),
      (open || refreshing) ? renderAdd(s, m) : null,
      open ? renderPublish(s, m, approved) : null,
      refreshing ? h("button", { type: "button", className: "primary", disabled: !m.updates_enabled || !newApproved, onclick: async () => {
        if (!confirm(`Publish ${newApproved} new find(s) and email ${s.email}?`)) return;
        try { const data = await api(`/marts/${m.id}/refresh`, { method: "POST" }); await reload(s.id); showLink(data); }
        catch (e) { if (e.message !== "unauthorized") say(e.message, true); }
      } }, m.updates_enabled ? "Publish and email new finds" : "Updates are off") : null,
    );
  }

  function statusPicker(s, m) {
    if (m.status === "delivered") {
      return h("button", { type: "button", className: "quiet", onclick: () => {
        if (confirm("Archive this delivered mart? Its link keeps working.")) {
          act(s.id, () => api(`/marts/${m.id}`, { method: "PATCH", body: { status: "archived" } }), "Archived.");
        }
      } }, "Archive");
    }
    if (m.delivered_at) return null; // delivered-then-archived: nothing left to change
    return h("select", {
      title: "Status",
      onchange: (e) => {
        const st = e.target.value;
        if (st === "archived" && !confirm(`Archive "${m.name}"? It leaves the queue and won't be delivered.`)) {
          e.target.value = m.status;
          return;
        }
        act(s.id, () => api(`/marts/${m.id}`, { method: "PATCH", body: { status: st } }));
      },
    }, ["received", "in_review", "archived"].map((st) =>
      h("option", { value: st, selected: m.status === st }, st.replace("_", " "))));
  }

  function renderFollowUp(m) {
    const feedback = m.feedback || [];
    const dates = [m.last_refresh_at, m.updates_requested_at].filter(Boolean).map(Date.parse);
    const next = m.updates_enabled && dates.length && m.status === "delivered"
      ? when(Math.max(...dates) + 7 * 86400000) : "";
    return h("section", { className: "follow-up", id: `follow-up-${m.id}` },
      h("h4", {}, "Shopper follow-up"),
      h("p", {}, h("strong", {}, "Update preference: "), m.updates_enabled ? "On" : "Off"),
      h("p", {}, h("strong", {}, "Last update email: "), m.last_refresh_at ? when(m.last_refresh_at) : "None sent yet"),
      next ? h("p", { className: "meta" }, `Next suggested update: ${next}`) : null,
      h("p", {}, h("strong", {}, "Customer feedback"), feedback.length ? ` (${feedback.length})` : ": None yet"),
      feedback.length ? h("ul", {}, feedback.slice().reverse().map(entry =>
        h("li", {}, h("span", { className: "meta" }, when(entry.created_at)), " · ", entry.message))) : null);
  }

  function renderEngagement(m) {
    if (!m.delivered_at) return null;
    const events = m.engagement || [];
    const views = events.find(e => e.event_type === "view" && !e.is_internal);
    const internal = events.filter(e => e.is_internal).reduce((n, e) => n + Number(e.count), 0);
    const clicks = events.filter(e => e.event_type === "click" && !e.is_internal);
    return h("div", { className: "engagement" },
      h("strong", {}, "Mart engagement"),
      h("p", {}, views ? `${views.count} view(s) · First: ${when(views.first_at)} · Latest: ${when(views.last_at)}` : "No shopper views recorded yet"),
      clicks.length ? h("ul", {}, clicks.map(e => {
        const item = m.items.find(i => i.id === e.item_id);
        return h("li", {}, `${item ? item.title : "Find"}: ${e.count} click(s) · Latest: ${when(e.last_at)}`);
      })) : h("p", {}, "No shopper product clicks recorded yet"),
      h("p", { className: "meta" }, `${internal} internal event(s) excluded. Counts begin when tracking is enabled; views and clicks are not unique shoppers.`));
  }

  function renderLines(m) {
    return h("table", {},
      h("tr", {}, h("th", {}, "Line"), h("th", {}, "Shop"), h("th", {}, "Max / piece"), h("th", {}, "Asked"), h("th", {}, "Answer")),
      m.lines.map((l) => h("tr", {},
        h("td", {}, l.label),
        h("td", { className: l.clothing_category ? "shop-choice" : "meta" }, ({ women: "Women’s", men: "Men’s", both: "Both" })[l.clothing_category] || "Not specified"),
        h("td", {}, l.max_price_usd ? money(l.max_price_usd) : "any"),
        h("td", { className: "meta" }, l.question || ""),
        h("td", {}, l.answer || ""))));
  }

  function renderPrefs(s, m) {
    // Preferences are switched off, never deleted (Undo stays free). The whole list goes
    // back on every save.
    const prefs = (m.preferences || []).map((p) => Object.assign({}, p));
    const save = () => act(s.id, () => api(`/marts/${m.id}`, { method: "PATCH", body: { preferences: prefs } }),
      "Preferences saved.");
    const input = h("input", { type: "text", placeholder: "e.g. no winter clothes until December" });
    return h("details", { open: prefs.length > 0 },
      h("summary", {}, `Preferences (${prefs.filter((p) => p.active !== false).length} active)`),
      h("div", { className: "prefs" },
        prefs.map((p) => h("label", { className: `pref${p.active === false ? " off" : ""}` },
          h("input", { type: "checkbox", checked: p.active !== false,
            onchange: (e) => { p.active = e.target.checked; save(); } }),
          h("input", { type: "text", value: p.rule, readOnly: true }),
          p.since ? h("span", { className: "meta" }, p.since) : null)),
        h("div", { className: "pref" }, input,
          h("button", { type: "button", onclick: () => {
            const rule = input.value.trim();
            if (!rule) return;
            prefs.push({ rule, active: true, since: new Date().toISOString().slice(0, 10) });
            save();
          } }, "Add")),
      ));
  }

  function renderItem(s, m, it, idx, open) {
    const line = it.line_index !== null && it.line_index !== undefined ? m.lines[it.line_index] : null;
    const cap = line ? line.max_price_usd : null;
    const over = cap && it.price_usd !== null && it.price_usd > cap;
    const patch = (body, msg) => act(s.id, () => api(`/items/${it.id}`, { method: "PATCH", body }), msg);
    const move = (delta) => {
      if (!m.items[idx + delta]) return;
      // The whole order in one write, so a failed save can't leave two finds tied.
      const order = m.items.map((x) => x.id);
      [order[idx], order[idx + delta]] = [order[idx + delta], order[idx]];
      act(s.id, () => api(`/marts/${m.id}/order`, { method: "PUT", body: { item_ids: order } }), "Moved.");
    };
    const reasonSel = h("select", {}, h("option", { value: "" }, "Reject because…"),
      reasons.map((r) => h("option", { value: r }, r)), h("option", { value: "__other" }, "other…"));
    const reject = () => {
      let r = reasonSel.value;
      if (r === "__other") r = (prompt("Reason (short)") || "").trim();
      if (!r) { say("Pick a reason to reject.", true); return; }
      patch({ status: "rejected", reason_tag: r }, "Rejected.");
    };

    const actions = open ? [
      it.status !== "approved" ? h("button", { type: "button", className: "ok",
        onclick: () => patch({ status: "approved" }, "Approved.") }, "Approve") : null,
      it.status !== "rejected" ? [reasonSel, h("button", { type: "button", className: "bad", onclick: reject }, "Reject")] : null,
      it.status !== "candidate" ? h("button", { type: "button", className: "quiet",
        onclick: () => patch({ status: "candidate" }, "Reset.") }, "Undo") : null,
      m.status !== "delivered" ? h("button", { type: "button", className: "quiet", disabled: idx === 0, onclick: () => move(-1), title: "Move up" }, "↑") : null,
      m.status !== "delivered" ? h("button", { type: "button", className: "quiet", disabled: idx === m.items.length - 1, onclick: () => move(1), title: "Move down" }, "↓") : null,
    ] : [];

    return h("div", { className: `item ${it.status}` },
      it.image_url ? h("img", { src: it.image_url, alt: "", referrerPolicy: "no-referrer", loading: "lazy" })
        : h("div", { className: "noimg" }),
      h("div", {},
        h("div", { className: "item-title" }, h("a", { href: it.url, target: "_blank", rel: "noopener noreferrer" }, it.title)),
        h("div", { className: "meta" },
          [it.brand, it.source, it.batch_no > m.published_batch ? "unpublished update" : null, line ? `for: ${line.label}` : null].filter(Boolean).join(" · ")),
        h("div", {}, h("span", { className: over ? "over" : "" }, money(it.price_usd)),
          over ? h("span", { className: "over" }, ` over the ${money(cap)} max`) : null),
        it.status === "rejected" ? h("div", { className: "reason" }, `rejected: ${it.reason_tag || ""}`) : null,
        it.status === "approved" ? h("div", { className: "meta" }, "approved") : null,
      ),
      h("div", { className: "item-actions" }, actions),
    );
  }

  function renderAdd(s, m) {
    const f = {
      title: h("input", { placeholder: "Title *", required: true, maxLength: 300 }),
      brand: h("input", { placeholder: "Brand", maxLength: 120 }),
      price: h("input", { placeholder: "Price (USD)", type: "number", min: 0, step: "0.01" }),
      url: h("input", { placeholder: "Product link *", type: "url", required: true }),
      image: h("input", { placeholder: "Image link", type: "url" }),
      // Only combined marts need a line picker; a one-line mart's finds are all for line 0.
      line: m.lines.length > 1
        ? h("select", {}, h("option", { value: "" }, "For which line?"),
          m.lines.map((l, i) => h("option", { value: String(i) }, l.label)))
        : null,
    };
    const form = h("form", { className: "add", onsubmit: (e) => {
      e.preventDefault();
      act(s.id, () => api(`/marts/${m.id}/items`, { method: "POST", body: {
        title: f.title.value, brand: f.brand.value || null,
        price_usd: f.price.value === "" ? null : Number(f.price.value),
        url: f.url.value, image_url: f.image.value || null,
        line_index: !f.line ? 0 : f.line.value === "" ? null : Number(f.line.value),
      } }), "Find added.");
    } }, f.title, f.brand, f.price, f.url, f.image, f.line, h("button", { type: "submit" }, "Add find"));
    return h("details", { open: m.items.length === 0 }, h("summary", {}, "Add a find by hand"), form);
  }

  function renderPublish(s, m, approved) {
    const emailIt = h("input", { type: "checkbox", checked: true });
    const note = h("textarea", { rows: 4, maxLength: 2000, placeholder: "Optional note, e.g. ask for their shoe size" });
    note.value = emailDrafts.get(m.id) || "";
    const preview = h("pre", { className: "email-preview", hidden: true });
    const previewButton = h("button", { type: "button", onclick: async () => {
      const message = note.value;
      try {
        const data = await api("/email-preview", { method: "POST", body: { personal_message: message } });
        if (note.value !== message) return;
        preview.textContent = `Subject: ${data.subject}\n\n${data.text}`;
        preview.hidden = false;
      } catch (e) { if (e.message !== "unauthorized") say(e.message, true); }
    } }, "Preview email");
    note.addEventListener("input", () => {
      emailDrafts.set(m.id, note.value);
      preview.hidden = true;
    });
    const out = h("div", { className: "link-out" });
    const btn = h("button", { type: "button", className: "primary", disabled: approved === 0, onclick: async () => {
      const how = emailIt.checked ? `email the link to ${s.email}` : "give you the link to send yourself";
      if (!confirm(`Publish "${m.name}" with ${approved} approved find(s) and ${how}?\n\nThis can't be undone.`)) return;
      try {
        say("Publishing…");
        const data = await api(`/marts/${m.id}/publish`, { method: "POST", body: { send_email: emailIt.checked, personal_message: note.value } });
        emailDrafts.delete(m.id);
        // Show the link before the card redraws: it's the only time the token is visible.
        showLink(data);
        await reload(s.id);
        showLink(data);
      } catch (e) { if (e.message !== "unauthorized") say(e.message, true); }
    } }, "Publish");
    return h("div", { className: "publish" },
      h("label", { className: "email-note" }, "Personal note (optional)", note),
      previewButton, preview,
      h("label", {}, emailIt, " Email it to them"), btn,
      approved === 0 ? h("span", { className: "meta" }, "Approve at least one find first.") : null,
      out);
  }

  function showLink(data) {
    const box = h("div", { className: "sub" },
      h("strong", {}, data.emailed ? "Published and emailed." : "Published. Send this link yourself:"),
      h("div", { className: "link-out" },
        h("input", { value: data.link, readOnly: true, onfocus: (e) => e.target.select() }),
        h("button", { type: "button", onclick: () => navigator.clipboard.writeText(data.link).then(() => say("Link copied.")) }, "Copy")),
      h("span", { className: "meta" }, "This is the only time the link is shown. It is not stored anywhere."));
    const old = document.getElementById("published-link");
    if (old) old.remove();
    box.id = "published-link";
    $("queue").prepend(box);
    say(data.emailed ? "Published and emailed." : "Published.");
  }

  // ------------------------------------------------------------ session

  function signOut(msg) {
    key = null;
    store(false, null);
    say("");
    $("controls").hidden = true;
    $("login").hidden = false;
    $("queue").replaceChildren();
    const err = $("login-error");
    err.hidden = !msg;
    err.textContent = msg || "";
  }

  async function start() {
    $("login").hidden = true;
    $("controls").hidden = false;
    say("Loading…");
    try { await reload(); say(`${subsById.size} request(s).`); } catch (e) { if (e.message !== "unauthorized") say(e.message, true); }
  }

  $("login").addEventListener("submit", (e) => {
    e.preventDefault();
    key = $("key").value.trim();
    $("key").value = "";
    if (!key) return;
    store(false, key);
    start();
  });
  $("refresh").addEventListener("click", start);
  $("filter").addEventListener("change", start);
  $("signout").addEventListener("click", () => signOut());

  key = store(true);
  if (key) start(); else signOut();
})();
