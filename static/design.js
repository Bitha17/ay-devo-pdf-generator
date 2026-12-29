// PDF design editor. A template is JSON (see render.py); coordinates are PDF
// points with the origin at the top-left, which is exactly the page's CSS px here.
(function () {
  "use strict";
  var PW = 595.28, PH = 841.89;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var el_ = function (tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "html") n.innerHTML = attrs[k];
      else if (k.slice(0, 2) === "on") n.addEventListener(k.slice(2), attrs[k]);
      else if (k === "style") n.setAttribute("style", attrs[k]);
      else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  };

  var BINDS = ["title", "week", "month", "period", "day.date", "day.theme", "day.verse", "day.key_message", "day.m1", "day.m3", "day.m4",
    "day.context", "day.firman_kristus", "day.questions", "day.aplikasi", "day.note"];
  var ALIGNS = ["left", "center", "right", "justify"];

  var S = {
    division: document.body.dataset.division,
    isAdmin: document.body.dataset.admin === "1",
    tpl: null, id: null, name: "", status: "draft",
    sel: -1, pg: 0, zoom: 1, hist: [], hi: -1,
    sample: { day: {}, week: "", month: "", page: 1 },
    assets: { images: [], fonts: [], tokens: [] }, list: [], liveId: null,
    guides: [], blockOpen: {}
  };

  // ------------------------------------------------------------------ api
  function api(url, opts) {
    opts = opts || {};
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers = { "Content-Type": "application/json" };
    }
    return fetch(url, opts).then(function (r) {
      if (r.status === 401) { location.href = "/login?mode=super&next=" + encodeURIComponent(location.pathname); throw new Error("login"); }
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (j) { throw new Error(j.error || ("HTTP " + r.status)); });
      return r;
    });
  }
  function status(msg, bad) { var s = $("#status"); s.textContent = msg || ""; s.className = "status" + (bad ? " err" : ""); }

  // -------------------------------------------------------------- helpers
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function round(n) { return Math.round(n * 10) / 10; }
  function pageObj() { return S.pg === -1 ? S.tpl.cover : S.pg === 0 ? S.tpl.day : S.tpl.extra_pages[S.pg - 1]; }
  function elements() { return pageObj().elements; }
  function cur() { return S.sel >= 0 ? elements()[S.sel] : null; }
  function field(path) {
    var v = S.sample;
    path.split(".").forEach(function (p) { v = v == null ? v : v[p]; });
    return v == null ? "" : v;
  }
  function fill(t) { return String(t || "").replace(/\{([a-z_.0-9]+)\}/g, function (m, p) { var v = field(p); return v == null ? "" : v; }); }
  function textOf(e) {
    var t;
    if (e.bind) { var v = field(e.bind); t = Array.isArray(v) ? v.join("\n") : String(v || ""); }
    else t = fill(e.text || "");
    if (e.transform === "upper") t = t.toUpperCase();
    return t;
  }
  function imgUrl(ref) {
    if (ref === "bg") return "/static/bg.png";
    if (ref === "cover") return "/admin/design/cover/" + S.division;
    if (ref.indexOf("designs/") === 0) return "/admin/design/upload/" + ref.slice(8);
    if (!ref) return "";
    if (ref.indexOf("icons/") === 0) return "/assets/" + ref;
    return "/" + ref;
  }
  function uid(type) {
    var n = 1, ids = elements().map(function (e) { return e.id; });
    while (ids.indexOf(type + n) >= 0) n++;
    return type + n;
  }

  // -------------------------------------------------------------- history
  function snapshot() { return JSON.stringify(S.tpl); }
  function pushHistory() {
    var s = snapshot();
    if (S.hist[S.hi] === s) return;
    S.hist = S.hist.slice(0, S.hi + 1); S.hist.push(s);
    if (S.hist.length > 120) S.hist.shift();
    S.hi = S.hist.length - 1;
    markDirty();
  }
  function restore(i) {
    if (i < 0 || i >= S.hist.length) return;
    S.hi = i; S.tpl = JSON.parse(S.hist[i]);
    if (S.pg > (S.tpl.extra_pages || []).length || (S.pg === -1 && !S.tpl.cover)) S.pg = 0;
    if (S.sel >= elements().length) S.sel = -1;
    full(); markDirty();
  }
  var dirty = false;
  function markDirty() { dirty = true; status("Unsaved changes"); scheduleLive(); }

  // ------------------------------------------------------------ rendering
  function cssText(st, k, extra) {
    st = st || {}; k = k || 1;
    var size = (st.size || 10) * k;
    var c = "font-family:\"" + (st.font || "BodyFont") + "\";font-size:" + size + "px;line-height:" + ((st.leading || (st.size || 10) * 1.2) * k) + "px;" +
      "color:" + (st.color || "#000") + ";text-align:" + (st.align || "left") + ";";
    if (st.spaceBefore) c += "margin-top:" + st.spaceBefore * k + "px;";
    if (st.spaceAfter) c += "margin-bottom:" + st.spaceAfter * k + "px;";
    if (st.leftIndent) c += "padding-left:" + st.leftIndent * k + "px;";
    if (st.firstLineIndent) c += "text-indent:" + st.firstLineIndent * k + "px;";
    return c + (extra || "");
  }
  var VA = { top: "flex-start", middle: "center", bottom: "flex-end" };
  var HA = { left: "flex-start", center: "center", right: "flex-end" };

  function blocksHTML(e, k) {
    var out = document.createElement("div");
    (e.blocks || []).forEach(function (b) {
      if (b.show_if && !field(b.show_if) && !(Array.isArray(field(b.show_if)) && field(b.show_if).length)) return;
      var st = b.style || {}, d;
      if (b.kind === "heading") {
        var split = (b.split || 0.6) * 100;
        d = el_("div", { style: "display:flex;align-items:" + (VA[(b.valign || "top").toLowerCase()] || "flex-start") + ";height:" + ((b.h || 20) * 1) + "px;padding:" + (b.pad || [3, 2, 0, 0])[1] + "px 0 0 " + (b.pad || [3, 2, 0, 0])[0] + "px" });
        d.appendChild(el_("div", { style: "flex:0 0 " + split + "%;" + cssText(st, k), text: fill(b.text) }));
        if (b.icon) d.appendChild(el_("img", { src: imgUrl(b.icon), style: "width:" + (b.icon_w || 12) + "px;height:" + (b.icon_h || 14) + "px;margin-left:6px;flex:none" }));
      } else if (b.kind === "label") {
        d = el_("div", { style: cssText(st, k), text: fill(b.text) });
      } else if (b.kind === "paragraphs") {
        d = document.createElement("div");
        var raw = b.bind ? String(field(b.bind) || "") : fill(b.text);
        var parts = b.separate ? raw.split("\n").filter(function (x) { return x.trim(); }) : (raw ? [raw.replace(/\n/g, "\n\n")] : []);
        parts.forEach(function (p) { d.appendChild(el_("div", { style: cssText(st, k, "white-space:pre-wrap;"), text: p })); });
      } else if (b.kind === "numbered") {
        d = document.createElement("div");
        (field(b.bind) || []).forEach(function (it, i) { d.appendChild(el_("div", { style: cssText(st, k), text: (i + 1) + ". " + it })); });
      } else if (b.kind === "spacer") {
        d = el_("div", { style: "height:" + (b.h || 6) + "px" });
      } else if (b.kind === "rule") {
        d = el_("div", { style: "border-top:" + (b.thickness || 1) + "px solid " + (b.color || "#1A1A1A") });
      } else if (b.kind === "row") {
        d = el_("div", { style: "display:flex;align-items:center;" });
        (b.cells || []).forEach(function (c) {
          var w = c.colw ? c.colw + "px" : (c.frac ? c.frac * 100 + "%" : "auto");
          var cell = el_("div", { style: "flex:" + (c.colw === 0 ? "1" : "none") + ";width:" + (c.colw === 0 ? "auto" : w) + ";overflow:hidden" });
          if (c.image) cell.appendChild(el_("img", { src: imgUrl(c.image), style: "width:" + c.w + "px;height:" + c.h + "px" }));
          else { var t = fill(c.text); if (c.transform === "upper") t = t.toUpperCase(); cell.appendChild(el_("div", { style: cssText(c.style, k), text: t })); }
          d.appendChild(cell);
        });
      }
      if (d) out.appendChild(d);
    });
    return out;
  }

  function buildEl(e, i) {
    var n = el_("div", { "class": "el sel-hover" + (e.hidden ? " hidden-el" : ""), "data-i": i,
      style: "left:" + e.x + "px;top:" + e.y + "px;width:" + e.w + "px;height:" + e.h + "px;z-index:" + (i + 1) });
    var pad = e.pad || [0, 0, 0, 0];
    if (e.type === "text" || e.type === "bullets") {
      var inner = el_("div", { "class": "txt", style: "padding:" + pad[1] + "px " + pad[2] + "px " + pad[3] + "px " + pad[0] + "px;align-items:" + (VA[e.valign || "top"] || "flex-start") + ";justify-content:" + (HA[e.halign] || "flex-start") });
      var box = el_("div", { style: "" });
      if (e.type === "bullets") {
        textOf(e).split("\n").filter(function (x) { return x.trim(); }).forEach(function (ln) {
          box.appendChild(el_("div", { "class": "bul" }, [el_("i"), el_("span", { text: ln })]));
        });
      } else box.textContent = textOf(e);
      box.style.cssText += cssText(e, 1);
      if (e.type === "bullets") box.style.width = (e.w - pad[0] - pad[2]) + "px";
      inner.appendChild(box); n.appendChild(inner);
      n._fit = function () { fitBox(n, inner, box, e, function (k) { box.style.cssText += cssText(e, k); if (e.type === "bullets") box.style.width = (e.w - pad[0] - pad[2]) + "px"; }); };
    } else if (e.type === "image") {
      var u = imgUrl(e.ref);
      if (u) n.appendChild(el_("img", { src: u, style: e.keep_ratio ? "object-fit:contain" : "object-fit:fill" }));
      else n.appendChild(el_("div", { style: "width:100%;height:100%;background:#cfd3da;color:#555;display:flex;align-items:center;justify-content:center;font-size:11px", text: e.ref || "image" }));
    } else if (e.type === "rect") {
      n.style.background = e.fill || "transparent";
      if (e.stroke) n.style.border = (e.stroke_w || 1) + "px solid " + e.stroke;
    } else if (e.type === "stack") {
      var wrap = el_("div", { style: "padding:" + pad[1] + "px " + pad[2] + "px " + pad[3] + "px " + pad[0] + "px;width:100%;height:100%;overflow:hidden" });
      n.appendChild(wrap);
      n._fit = function () {
        var ks = e.fit === "steps" ? (e.steps && e.steps.length ? e.steps : [1, .93, .86, .79, .72, .65, .58, .5]) : (e.fit === "size" ? [1] : null);
        var avail = e.h - pad[1] - pad[3], k = 1, tries = 0, body;
        function put(kk) { wrap.innerHTML = ""; body = blocksHTML(e, kk); wrap.appendChild(body); }
        if (ks) { for (var j = 0; j < ks.length; j++) { k = ks[j]; put(k); if (body.scrollHeight <= avail + .5) break; } n.classList.toggle("over", body.scrollHeight > avail + .5); return; }
        put(1);
        while (body.scrollHeight > avail + .5 && k > .35 && tries++ < 40) { k -= .03; put(k); }
      };
    }
    return n;
  }
  // Shrink-to-fit for "fit area" text; "fixed size" keeps the size and flags overflow.
  function fitBox(n, inner, box, e, apply) {
    var availH = e.h - ((e.pad || [0, 0, 0, 0])[1] + (e.pad || [0, 0, 0, 0])[3]);
    if ((e.fit || "area") === "area") {
      var k = 1, tries = 0;
      while (box.scrollHeight > availH + .5 && k > .35 && tries++ < 40) { k -= .03; apply(k); }
    } else {
      n.style.outline = box.scrollHeight > availH + .5 ? "1px dashed #d33" : "";
    }
  }

  function drawPage() {
    var p = $("#page");
    p.innerHTML = "";
    var bg = pageObj().background || { type: "none" };
    if (bg.type === "image") p.style.background = "#444 url(" + imgUrl(bg.ref) + ") center/100% 100% no-repeat";
    else if (bg.type === "color") p.style.background = bg.value || "#fff";
    else p.style.background = "#fff";
    var nodes = [];
    elements().forEach(function (e, i) { var n = buildEl(e, i); p.appendChild(n); nodes.push(n); });
    nodes.forEach(function (n) { if (n._fit) n._fit(); });
    drawOverlay();
  }

  function drawOverlay() {
    var p = $("#page");
    Array.prototype.forEach.call(p.querySelectorAll(".ovl,.guide"), function (n) { n.remove(); });
    var e = cur();
    if (e) {
      var o = el_("div", { "class": "ovl", style: "left:" + e.x + "px;top:" + e.y + "px;width:" + e.w + "px;height:" + e.h + "px;z-index:9999" });
      ["nw", "n", "ne", "e", "se", "s", "sw", "w"].forEach(function (h) {
        var x = h.indexOf("w") >= 0 ? 0 : h.indexOf("e") >= 0 ? 100 : 50, y = h.indexOf("n") >= 0 ? 0 : h.indexOf("s") >= 0 ? 100 : 50;
        o.appendChild(el_("div", { "class": "h", "data-h": h, style: "left:" + x + "%;top:" + y + "%;cursor:" + h + "-resize;transform:scale(" + 1 / S.zoom + ")" }));
      });
      o.style.borderWidth = (1.5 / S.zoom) + "px";
      p.appendChild(o);
    }
    S.guides.forEach(function (g) {
      p.appendChild(el_("div", { "class": "guide " + g.t, style: (g.t === "v" ? "left:" : "top:") + g.v + "px;z-index:9998;" + (g.t === "v" ? "width:" : "height:") + (1 / S.zoom) + "px" }));
    });
  }

  function drawLayers() {
    var ul = $("#layers"); ul.innerHTML = "";
    elements().map(function (e, i) { return i; }).reverse().forEach(function (i) {
      var e = elements()[i];
      var li = el_("li", { "class": i === S.sel ? "on" : "", onclick: function () { select(i); } }, [
        el_("span", { "class": "t", text: e.id || e.type }),
        el_("span", { "class": "k", text: e.type }),
        el_("button", { title: "Show/hide", text: e.hidden ? "◌" : "●", onclick: function (ev) { ev.stopPropagation(); e.hidden = !e.hidden; pushHistory(); drawPage(); drawLayers(); } }),
        el_("button", { title: "Bring forward", text: "▲", onclick: function (ev) { ev.stopPropagation(); move(i, 1); } }),
        el_("button", { title: "Send back", text: "▼", onclick: function (ev) { ev.stopPropagation(); move(i, -1); } })
      ]);
      ul.appendChild(li);
    });
  }
  function move(i, d) {
    var a = elements(), j = i + d;
    if (j < 0 || j >= a.length) return;
    var t = a[i]; a[i] = a[j]; a[j] = t;
    if (S.sel === i) S.sel = j; else if (S.sel === j) S.sel = i;
    pushHistory(); full();
  }

  // ---- pages: every day can span several pages (page 1 + extra pages)
  function defaultCover() {
    var T = function (id, bind, y, h, size, font, color) {
      return { type: "text", id: id, bind: bind, x: 50, y: y, w: 495, h: h, font: font, size: size, color: color, align: "center", valign: "middle", fit: "area" };
    };
    return { background: { type: "image", ref: "cover" }, elements: [
      T("title", "title", 560, 90, 34, "TitleFont", "#FFFFFF"),
      T("week", "week", 660, 28, 16, "BodyFont-Bold", "#FFFFFF"),
      T("period", "period", 690, 24, 13, "BodyFont", "#FFFFFF")] };
  }
  function drawTabs() {
    var box = $("#pageTabs"); box.innerHTML = "";
    var n = 1 + (S.tpl.extra_pages || []).length;
    box.appendChild(el_("button", { "class": S.pg === -1 ? "on" : "", title: S.tpl.cover ? "Edit the cover page" : "Design the cover page (currently just the cover image)", text: "Cover" + (S.tpl.cover ? "" : " ·"), onclick: function () {
      if (!S.tpl.cover) {
        if (!confirm("Design the cover page here? It starts as the cover image with the title on top; you can move, restyle or remove anything.")) return;
        S.tpl.cover = defaultCover(); pushHistory();
      }
      S.pg = -1; S.sel = -1; full();
    } }));
    for (var i = 0; i < n; i++) (function (i) {
      box.appendChild(el_("button", { "class": i === S.pg ? "on" : "", text: "Page " + (i + 1), onclick: function () { S.pg = i; S.sel = -1; full(); } }));
    })(i);
    if (n < 6) box.appendChild(el_("button", { title: "Add a page to every day", text: "+", onclick: function () {
      S.tpl.extra_pages = S.tpl.extra_pages || [];
      S.tpl.extra_pages.push({ background: clone(S.tpl.day.background || { type: "none" }), elements: [] });
      S.pg = n; S.sel = -1; pushHistory(); full();
    } }));
    if (S.pg === -1) box.appendChild(el_("button", { "class": "danger", title: "Go back to a plain cover image", text: "Reset cover", onclick: function () {
      if (!confirm("Remove the cover design and use the plain cover image again?")) return;
      delete S.tpl.cover; S.pg = 0; S.sel = -1; pushHistory(); full();
    } }));
    if (S.pg > 0) box.appendChild(el_("button", { "class": "danger", title: "Remove this page", text: "Remove", onclick: function () {
      if (!confirm("Remove page " + (S.pg + 1) + " from every day?")) return;
      S.tpl.extra_pages.splice(S.pg - 1, 1); if (!S.tpl.extra_pages.length) delete S.tpl.extra_pages;
      S.pg = Math.max(0, S.pg - 1); S.sel = -1; pushHistory(); full();
    } }));
    if (S.pg > 0) box.appendChild(el_("button", { title: "Copy elements from page 1", text: "Copy p1", onclick: function () {
      pageObj().elements = clone(S.tpl.day.elements); S.sel = -1; pushHistory(); full();
    } }));
  }
  function full() { drawTabs(); drawPage(); drawLayers(); drawProps(); drawPageProps(); layoutZoom(); }

  function select(i) { S.sel = i; drawPage(); drawLayers(); drawProps(); }

  // ------------------------------------------------------------ properties
  function num(label, obj, key, opt) {
    opt = opt || {};
    var inp = el_("input", { type: "number", step: opt.step || "0.5", value: obj[key] == null ? "" : obj[key] });
    inp.addEventListener("input", function () {
      if (inp.value === "") { delete obj[key]; } else obj[key] = parseFloat(inp.value);
      drawPage(); drawLayers();
    });
    inp.addEventListener("change", pushHistory);
    return el_("div", { "class": "row" }, [el_("label", { text: label }), inp]);
  }
  function txt(label, obj, key, opt) {
    opt = opt || {};
    var inp = el_(opt.area ? "textarea" : "input", opt.area ? {} : { type: "text" });
    inp.value = obj[key] == null ? "" : obj[key];
    inp.addEventListener("input", function () { if (inp.value === "") delete obj[key]; else obj[key] = inp.value; drawPage(); drawLayers(); });
    inp.addEventListener("change", pushHistory);
    return el_("div", { "class": "row" }, [el_("label", { text: label }), inp]);
  }
  function sel(label, obj, key, options, def, after) {
    var s = el_("select"), val = obj[key] == null ? def : obj[key];
    options.forEach(function (o) {
      var v = Array.isArray(o) ? o[0] : o, t = Array.isArray(o) ? o[1] : o;
      var op = el_("option", { value: v, text: t }); if (String(v) === String(val)) op.selected = true; s.appendChild(op);
    });
    s.addEventListener("change", function () {
      if (s.value === "" || s.value === def) { if (def === undefined || s.value === "") delete obj[key]; else obj[key] = s.value; } else obj[key] = s.value;
      pushHistory(); drawPage(); drawLayers(); if (after) after();
    });
    return el_("div", { "class": "row" }, [el_("label", { text: label }), s]);
  }
  function color(label, obj, key, def) {
    var inp = el_("input", { type: "color", value: obj[key] || def || "#000000" });
    inp.addEventListener("input", function () { obj[key] = inp.value; drawPage(); });
    inp.addEventListener("change", pushHistory);
    var clear = el_("button", { text: "none", onclick: function () { delete obj[key]; pushHistory(); drawPage(); drawProps(); } });
    return el_("div", { "class": "row" }, [el_("label", { text: label }), el_("div", {}, [inp, clear])]);
  }
  function chk(label, obj, key) {
    var inp = el_("input", { type: "checkbox" }); inp.checked = !!obj[key];
    inp.addEventListener("change", function () { obj[key] = inp.checked; pushHistory(); drawPage(); });
    return el_("div", { "class": "row" }, [el_("label", { text: label }), inp]);
  }
  function pad4(label, obj) {
    obj.pad = obj.pad || [0, 0, 0, 0];
    var row = el_("div", { "class": "row four" }, [el_("label", { text: label })]);
    [0, 1, 2, 3].forEach(function (i) {
      var inp = el_("input", { type: "number", step: "1", value: obj.pad[i], title: ["left", "top", "right", "bottom"][i] });
      inp.addEventListener("input", function () { obj.pad[i] = parseFloat(inp.value) || 0; drawPage(); });
      inp.addEventListener("change", pushHistory);
      row.appendChild(inp);
    });
    return row;
  }
  // Upload an image for use in the design (PNG/JPG up to 4 MB).
  function uploadRow(done) {
    var inp = el_("input", { type: "file", accept: "image/png,image/jpeg" });
    inp.addEventListener("change", function () {
      var f = inp.files[0]; if (!f) return;
      if (f.size > 4 * 1024 * 1024) { status("Image is over 4 MB — shrink it first.", true); return; }
      var fd = new FormData(); fd.append("file", f); status("Uploading…");
      fetch("/admin/design/api/upload", { method: "POST", body: fd, credentials: "same-origin" })
        .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; }); })
        .then(function (j) { if (S.assets.images.indexOf(j.ref) < 0) S.assets.images.push(j.ref); status("Uploaded"); done(j.ref); })
        .catch(function (e) { status("Upload failed: " + e.message, true); });
    });
    return el_("div", { "class": "row" }, [el_("label", { text: "Upload new" }), inp]);
  }
  function group(t) { return el_("div", { "class": "grp", text: t }); }
  function fontNames() { return S.assets.fonts; }

  function textStyleFields(box, o) {
    box.appendChild(sel("Font", o, "font", fontNames(), "BodyFont"));
    box.appendChild(num("Size (pt)", o, "size", { step: "0.5" }));
    box.appendChild(num("Line height", o, "leading", { step: "0.5" }));
    box.appendChild(color("Color", o, "color", "#000000"));
    box.appendChild(sel("Text align", o, "align", ALIGNS, "left"));
  }

  function drawProps() {
    var box = $("#props"), e = cur();
    box.innerHTML = "";
    $("#propsTitle").textContent = e ? "Properties · " + (e.id || e.type) : "Properties";
    if (!e) { box.appendChild(el_("p", { "class": "hint", html: "Select an element on the page.<br>Drag to move · handles to resize · arrows to nudge · double-click text to edit." })); return; }
    box.appendChild(txt("Name", e, "id"));
    box.appendChild(group("Position & size (pt)"));
    ["x", "y", "w", "h"].forEach(function (k) { box.appendChild(num(k === "w" ? "Width" : k === "h" ? "Height" : k.toUpperCase(), e, k)); });
    box.appendChild(chk("Hidden", e, "hidden"));
    if (e.type === "text" || e.type === "bullets") {
      box.appendChild(group("Content"));
      var srcSel = el_("select"), o0 = el_("option", { value: "", text: "Static text" }); srcSel.appendChild(o0);
      BINDS.forEach(function (b) { var o = el_("option", { value: b, text: b }); if (e.bind === b) o.selected = true; srcSel.appendChild(o); });
      srcSel.addEventListener("change", function () {
        if (srcSel.value) { e.bind = srcSel.value; delete e.text; } else { delete e.bind; e.text = e.text || "Text"; }
        pushHistory(); drawPage(); drawProps();
      });
      box.appendChild(el_("div", { "class": "row" }, [el_("label", { text: "Source" }), srcSel]));
      if (!e.bind) box.appendChild(txt("Text", e, "text", { area: true }));
      if (!e.bind) box.appendChild(el_("p", { "class": "hint", text: "Use {week}, {month}, {page}, {day.theme} … to insert fields." }));
      box.appendChild(sel("Letter case", e, "transform", [["", "As written"], ["upper", "UPPERCASE"]], ""));
      box.appendChild(group("Text"));
      textStyleFields(box, e);
      box.appendChild(sel("Vertical", e, "valign", ["top", "middle", "bottom"], "top"));
      box.appendChild(sel("Box align", e, "halign", [["", "left"], "center", "right"], ""));
      box.appendChild(group("Fit"));
      box.appendChild(sel("Sizing", e, "fit", [["area", "Fixed area — shrink text to fit"], ["size", "Fixed font size — clip overflow"]], "area"));
      box.appendChild(pad4("Padding", e));
    } else if (e.type === "image") {
      box.appendChild(group("Image"));
      var opts = S.assets.tokens.concat(S.assets.images);
      box.appendChild(sel("Image", e, "ref", opts, opts[0]));
      box.appendChild(chk("Keep ratio", e, "keep_ratio"));
      box.appendChild(uploadRow(function (ref) { e.ref = ref; pushHistory(); drawPage(); drawProps(); }));
    } else if (e.type === "rect") {
      box.appendChild(group("Box"));
      box.appendChild(color("Fill", e, "fill", "#ffffff"));
      box.appendChild(color("Border", e, "stroke", "#000000"));
      box.appendChild(num("Border width", e, "stroke_w", { step: "0.5" }));
    } else if (e.type === "stack") {
      box.appendChild(group("Fit"));
      box.appendChild(sel("Sizing", e, "fit", [["area", "Fixed area — shrink to fit"], ["steps", "Largest size that fits (steps)"], ["size", "Fixed sizes — clip overflow"]], "area"));
      box.appendChild(pad4("Padding", e));
      box.appendChild(group("Blocks (top to bottom)"));
      (e.blocks = e.blocks || []).forEach(function (b, i) { box.appendChild(blockCard(e, b, i)); });
      var add = el_("select", {}, [el_("option", { value: "", text: "+ Add block…" })].concat(["heading", "label", "paragraphs", "numbered", "spacer", "rule", "row"].map(function (k) { return el_("option", { value: k, text: k }); })));
      add.addEventListener("change", function () {
        if (!add.value) return;
        var nb = { kind: add.value };
        if (nb.kind === "heading") Object.assign(nb, { text: "HEADING", split: 0.6, style: { font: "HeadingFont", size: 13, color: "#204170", align: "right" } });
        if (nb.kind === "label") Object.assign(nb, { text: "LABEL", style: { font: "BodyFont-Bold", size: 14, color: "#1A1A1A" } });
        if (nb.kind === "paragraphs") Object.assign(nb, { bind: "day.context", style: { font: "BodyFont", size: 11, color: "#1A1A1A", align: "justify", spaceAfter: 8 } });
        if (nb.kind === "numbered") Object.assign(nb, { bind: "day.questions", style: { font: "BodyFont", size: 10, color: "#1A1A1A", leftIndent: 12, firstLineIndent: -12 } });
        if (nb.kind === "spacer") nb.h = 8;
        if (nb.kind === "rule") { nb.thickness = 1; nb.color = "#1A1A1A"; }
        if (nb.kind === "row") nb.cells = [{ text: "{day.date}", frac: 1, style: { font: "BodyFont", size: 12 } }];
        e.blocks.push(nb); S.blockOpen[S.sel + ":" + (e.blocks.length - 1)] = true;
        pushHistory(); drawPage(); drawProps();
      });
      box.appendChild(add);
    }
  }

  function blockCard(e, b, i) {
    var key = S.sel + ":" + i;
    var card = el_("div", { "class": "blk" + (S.blockOpen[key] ? " open" : "") });
    var head = el_("div", { "class": "bh", onclick: function () { S.blockOpen[key] = !S.blockOpen[key]; card.classList.toggle("open"); } }, [
      el_("b", { text: b.kind + (b.text ? " · " + b.text.slice(0, 22) : b.bind ? " · " + b.bind : "") }),
      el_("button", { text: "↑", title: "Move up", onclick: function (ev) { ev.stopPropagation(); swap(e.blocks, i, i - 1); } }),
      el_("button", { text: "↓", title: "Move down", onclick: function (ev) { ev.stopPropagation(); swap(e.blocks, i, i + 1); } }),
      el_("button", { text: "×", title: "Delete block", onclick: function (ev) { ev.stopPropagation(); e.blocks.splice(i, 1); pushHistory(); drawPage(); drawProps(); } })
    ]);
    var body = el_("div", { "class": "bb" });
    if (b.kind === "heading" || b.kind === "label") body.appendChild(txt("Text", b, "text"));
    if (b.kind === "heading") {
      body.appendChild(sel("Icon", b, "icon", [["", "(none)"]].concat(S.assets.images), ""));
      body.appendChild(num("Icon width", b, "icon_w")); body.appendChild(num("Icon height", b, "icon_h"));
      body.appendChild(num("Text share", b, "split", { step: "0.05" })); body.appendChild(num("Row height", b, "h"));
    }
    if (b.kind === "paragraphs" || b.kind === "numbered") {
      body.appendChild(sel("Source", b, "bind", BINDS, BINDS[0]));
      if (b.kind === "paragraphs") body.appendChild(chk("One per line", b, "separate"));
    }
    if (b.kind === "paragraphs" || b.kind === "numbered" || b.kind === "label") body.appendChild(sel("Show if", b, "show_if", [["", "always"]].concat(BINDS), ""));
    if (b.kind === "spacer") body.appendChild(num("Height", b, "h"));
    if (b.kind === "rule") { body.appendChild(num("Thickness", b, "thickness")); body.appendChild(color("Color", b, "color", "#1A1A1A")); }
    if (b.kind === "row") {
      var ta = el_("textarea", { style: "width:100%;min-height:110px;font-family:monospace;font-size:11px" });
      ta.value = JSON.stringify(b.cells || [], null, 1);
      ta.addEventListener("change", function () {
        try { b.cells = JSON.parse(ta.value); pushHistory(); drawPage(); status("Row updated"); } catch (err) { status("Row cells: invalid JSON", true); }
      });
      body.appendChild(el_("p", { "class": "hint", text: "Cells (JSON): text/image, colw or frac, style." })); body.appendChild(ta);
    } else if (b.style) {
      body.appendChild(group("Text style")); b.style = b.style || {};
      textStyleFields(body, b.style);
      body.appendChild(num("Space before", b.style, "spaceBefore")); body.appendChild(num("Space after", b.style, "spaceAfter"));
      body.appendChild(num("Indent", b.style, "leftIndent")); body.appendChild(num("First line", b.style, "firstLineIndent"));
    }
    card.appendChild(head); card.appendChild(body);
    return card;
  }
  function swap(a, i, j) { if (j < 0 || j >= a.length) return; var t = a[i]; a[i] = a[j]; a[j] = t; pushHistory(); drawPage(); drawProps(); }

  function drawPageProps() {
    var box = $("#pageProps"); box.innerHTML = "";
    var bg = pageObj().background = pageObj().background || { type: "none" };
    box.appendChild(sel("Background", bg, "type", [["none", "None (white)"], ["color", "Colour"], ["image", "Image"]], "none", drawPageProps));
    if (bg.type === "color") box.appendChild(color("Colour", bg, "value", "#ffffff"));
    if (bg.type === "image") {
      box.appendChild(sel("Image", bg, "ref", S.assets.tokens.concat(S.assets.images), "bg"));
      box.appendChild(uploadRow(function (ref) { bg.ref = ref; pushHistory(); drawPage(); drawPageProps(); }));
    }
  }

  // ---------------------------------------------------------- interaction
  function layoutZoom() {
    var w = $("#pageWrap");
    w.style.width = PW * S.zoom + "px"; w.style.height = PH * S.zoom + "px";
    $("#page").style.transform = "scale(" + S.zoom + ")";
    $("#zoomLbl").textContent = Math.round(S.zoom * 100) + "%";
    drawOverlay();
  }
  function setZoom(z) { S.zoom = Math.max(.3, Math.min(3, z)); layoutZoom(); }
  function fitZoom() { var st = $("#stage"); setZoom(Math.min((st.clientHeight - 60) / PH, (st.clientWidth - 40) / PW)); }

  function xLines(skip) {
    var xs = [0, PW / 2, PW], ys = [0, PH / 2, PH];
    elements().forEach(function (e, i) {
      if (i === skip || e.hidden) return;
      xs.push(e.x, e.x + e.w / 2, e.x + e.w); ys.push(e.y, e.y + e.h / 2, e.y + e.h);
    });
    return { xs: xs, ys: ys };
  }
  function snapVal(vals, lines, thr) {
    var best = null;
    vals.forEach(function (v) { lines.forEach(function (l) { var d = l - v; if (Math.abs(d) <= thr && (best === null || Math.abs(d) < Math.abs(best.d))) best = { d: d, l: l }; }); });
    return best;
  }

  var drag = null;
  function pagePoint(ev) {
    var r = $("#page").getBoundingClientRect();
    return { x: (ev.clientX - r.left) / S.zoom, y: (ev.clientY - r.top) / S.zoom };
  }
  $("#page").addEventListener("mousedown", function (ev) {
    var h = ev.target.closest(".h"), n = ev.target.closest(".el");
    var p = pagePoint(ev);
    if (h && cur()) { drag = { mode: "resize", h: h.dataset.h, p: p, r: clone(cur()), moved: false }; ev.preventDefault(); return; }
    if (n) {
      var i = +n.dataset.i;
      if (i !== S.sel) select(i);
      drag = { mode: "move", p: p, r: clone(cur()), moved: false };
      ev.preventDefault();
    } else { S.sel = -1; drawPage(); drawLayers(); drawProps(); }
  });
  window.addEventListener("mousemove", function (ev) {
    if (!drag) return;
    var e = cur(); if (!e) return;
    var p = pagePoint(ev), dx = p.x - drag.p.x, dy = p.y - drag.p.y, r = drag.r;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 2 / S.zoom) return;
    drag.moved = true; S.guides = [];
    var snapOn = $("#snapOn").checked && !ev.altKey, thr = 6 / S.zoom, L = xLines(S.sel);
    if (drag.mode === "move") {
      if (ev.shiftKey) { if (Math.abs(dx) > Math.abs(dy)) dy = 0; else dx = 0; }
      var nx = r.x + dx, ny = r.y + dy;
      if (snapOn) {
        var sx = snapVal([nx, nx + r.w / 2, nx + r.w], L.xs, thr), sy = snapVal([ny, ny + r.h / 2, ny + r.h], L.ys, thr);
        if (sx) { nx += sx.d; S.guides.push({ t: "v", v: sx.l }); }
        if (sy) { ny += sy.d; S.guides.push({ t: "h", v: sy.l }); }
      }
      e.x = round(nx); e.y = round(ny);
    } else {
      var h = drag.h, x1 = r.x, y1 = r.y, x2 = r.x + r.w, y2 = r.y + r.h;
      if (h.indexOf("w") >= 0) x1 += dx; if (h.indexOf("e") >= 0) x2 += dx;
      if (h.indexOf("n") >= 0) y1 += dy; if (h.indexOf("s") >= 0) y2 += dy;
      if (snapOn) {
        if (h.indexOf("w") >= 0) { var a = snapVal([x1], L.xs, thr); if (a) { x1 += a.d; S.guides.push({ t: "v", v: a.l }); } }
        if (h.indexOf("e") >= 0) { var b = snapVal([x2], L.xs, thr); if (b) { x2 += b.d; S.guides.push({ t: "v", v: b.l }); } }
        if (h.indexOf("n") >= 0) { var c = snapVal([y1], L.ys, thr); if (c) { y1 += c.d; S.guides.push({ t: "h", v: c.l }); } }
        if (h.indexOf("s") >= 0) { var d = snapVal([y2], L.ys, thr); if (d) { y2 += d.d; S.guides.push({ t: "h", v: d.l }); } }
      }
      if (x2 - x1 < 8) { if (h.indexOf("w") >= 0) x1 = x2 - 8; else x2 = x1 + 8; }
      if (y2 - y1 < 8) { if (h.indexOf("n") >= 0) y1 = y2 - 8; else y2 = y1 + 8; }
      e.x = round(x1); e.y = round(y1); e.w = round(x2 - x1); e.h = round(y2 - y1);
    }
    drawPage();
  });
  window.addEventListener("mouseup", function () {
    if (!drag) return;
    var moved = drag.moved; drag = null; S.guides = [];
    if (moved) { pushHistory(); drawPage(); drawProps(); }
  });
  $("#page").addEventListener("dblclick", function (ev) {
    var n = ev.target.closest(".el"); if (!n) return;
    select(+n.dataset.i);
    var f = $("#props textarea") || $("#props input[type=number]"); if (f) f.focus();
  });
  window.addEventListener("keydown", function (ev) {
    var tag = (ev.target.tagName || "").toLowerCase(), typing = tag === "input" || tag === "textarea" || tag === "select";
    var mod = ev.metaKey || ev.ctrlKey;
    if (mod && ev.key.toLowerCase() === "z") { ev.preventDefault(); if (ev.shiftKey) restore(S.hi + 1); else restore(S.hi - 1); return; }
    if (mod && ev.key.toLowerCase() === "s") { ev.preventDefault(); save(); return; }
    if (typing) return;
    var e = cur();
    if (mod && ev.key.toLowerCase() === "d" && e) { ev.preventDefault(); var c = clone(e); c.id = uid(c.type); c.x += 12; c.y += 12; elements().push(c); S.sel = elements().length - 1; pushHistory(); full(); return; }
    if (!e) return;
    if (ev.key === "Delete" || ev.key === "Backspace") { ev.preventDefault(); elements().splice(S.sel, 1); S.sel = -1; pushHistory(); full(); }
    else if (ev.key === "Escape") { S.sel = -1; full(); }
    else if (ev.key.indexOf("Arrow") === 0) {
      ev.preventDefault(); var st = ev.shiftKey ? 10 : 1;
      if (ev.key === "ArrowLeft") e.x -= st; if (ev.key === "ArrowRight") e.x += st;
      if (ev.key === "ArrowUp") e.y -= st; if (ev.key === "ArrowDown") e.y += st;
      e.x = round(e.x); e.y = round(e.y); drawPage(); drawProps(); clearTimeout(window.__nudge); window.__nudge = setTimeout(pushHistory, 300);
    }
  });

  // ---------------------------------------------------------- add elements
  document.querySelectorAll("[data-add]").forEach(function (b) {
    b.addEventListener("click", function () {
      var t = b.dataset.add, e;
      var base = { x: 120, y: 120, w: 220, h: 40 };
      if (t === "text") e = Object.assign({ type: "text", id: uid("text"), text: "New text", font: "BodyFont", size: 16, color: "#000000", align: "left", fit: "area" }, base);
      if (t === "bound") e = Object.assign({ type: "text", id: uid("field"), bind: "day.theme", font: "BodyFont", size: 16, color: "#000000", align: "left", fit: "area" }, base);
      if (t === "image") e = { type: "image", id: uid("image"), ref: S.assets.images[0] || "icons/PP.png", x: 120, y: 120, w: 48, h: 48 };
      if (t === "rect") e = { type: "rect", id: uid("box"), x: 120, y: 120, w: 160, h: 80, fill: "#ffffff" };
      if (t === "bullets") e = Object.assign({ type: "bullets", id: uid("bullets"), bind: "day.m4", font: "Body2Font", size: 10, leading: 12, color: "#FFFFFF", fit: "area" }, { x: 120, y: 120, w: 200, h: 120 });
      if (t === "stack") e = { type: "stack", id: uid("stack"), x: 60, y: 120, w: 470, h: 300, fit: "area", pad: [0, 0, 0, 0],
        blocks: [{ kind: "label", text: "KONTEKS", style: { font: "BodyFont-Bold", size: 14, color: "#1A1A1A", spaceAfter: 6 } },
                 { kind: "paragraphs", bind: "day.context", style: { font: "BodyFont", size: 11, color: "#1A1A1A", align: "justify", spaceAfter: 8 } }] };
      elements().push(e); S.sel = elements().length - 1; pushHistory(); full();
    });
  });

  // -------------------------------------------------------- toolbar / io
  function refreshList(keepId) {
    return api("/admin/design/api/templates?division=" + S.division).then(function (r) { return r.json(); }).then(function (j) {
      S.list = j.templates; S.liveId = j.live_id;
      var s = $("#tplSelect"); s.innerHTML = "";
      s.appendChild(el_("option", { value: "default", text: "Built-in design" }));
      j.templates.forEach(function (t) {
        s.appendChild(el_("option", { value: t.id, text: (t.status === "live" ? "★ " : t.status === "draft" ? "✎ " : "· ") + t.name + " (" + t.status + ")" }));
      });
      s.value = S.id ? String(S.id) : "default";
    });
  }
  function setTemplate(tpl, id, name, st) {
    S.tpl = tpl; S.id = id; S.name = name; S.status = st; S.sel = -1; S.pg = 0;
    S.hist = [snapshot()]; S.hi = 0; dirty = false;
    $("#tplName").value = name; status("");
    $("#deleteBtn").disabled = !(id && st === "draft");
    full();
  }
  function loadDefault() {
    return api("/admin/design/api/default/" + S.division).then(function (r) { return r.json(); }).then(function (j) { setTemplate(j.template, null, "Built-in design", "default"); });
  }
  function loadId(id) {
    return api("/admin/design/api/template/" + id).then(function (r) { return r.json(); }).then(function (j) { setTemplate(j.template, j.id, j.name, j.status); });
  }
  function save() {
    var name = $("#tplName").value.trim() || "Untitled design";
    status("Saving…");
    return api("/admin/design/api/template", { method: "POST", body: { id: S.id, division: S.division, name: name, template: S.tpl } })
      .then(function (r) { return r.json(); }).then(function (j) {
        S.id = j.id; S.status = "draft"; S.name = name; dirty = false; status("Saved as draft");
        $("#deleteBtn").disabled = false; return refreshList();
      }).catch(function (e) { status(e.message, true); throw e; });
  }
  $("#saveBtn").addEventListener("click", function () { save().catch(function () {}); });
  var pubBtn = $("#publishBtn");
  if (pubBtn) pubBtn.addEventListener("click", function () {
    if (!confirm("Publish this design? New and regenerated PDFs will use it.")) return;
    save().then(function () { return api("/admin/design/api/publish/" + S.id, { method: "POST" }); })
      .then(function () { S.status = "live"; status("Published — new PDFs use this design"); return refreshList(); })
      .catch(function (e) { status(e.message, true); });
  });
  var other = S.division === "ay" ? "umum" : "ay";
  $("#copyOtherBtn").textContent = "Copy to " + (other === "ay" ? "AY" : "Umum");
  function copyTo(to) {
    var name = $("#tplName").value.trim() || "Untitled design";
    status("Copying…");
    return api("/admin/design/api/copy", { method: "POST", body: { to: to, name: name, from: S.division, template: S.tpl } })
      .then(function (r) { return r.json(); }).then(function (j) {
        if (to === S.division) { return refreshList().then(function () { return loadId(j.id); }).then(function () { status("Saved as copy"); }); }
        status("Copied to " + (to === "ay" ? "AY" : "Umum") + " as a draft — open that division to edit it");
      }).catch(function (e) { status(e.message, true); });
  }
  $("#copyBtn").addEventListener("click", function () { copyTo(S.division); });
  $("#copyOtherBtn").addEventListener("click", function () { copyTo(other); });
  $("#deleteBtn").addEventListener("click", function () {
    if (!S.id || !confirm("Delete this draft?")) return;
    api("/admin/design/api/template/" + S.id, { method: "DELETE" }).then(function () { S.id = null; return refreshList().then(loadDefault); })
      .catch(function (e) { status(e.message, true); });
  });
  $("#tplSelect").addEventListener("change", function () {
    if (dirty && !confirm("Discard unsaved changes?")) { $("#tplSelect").value = S.id ? String(S.id) : "default"; return; }
    var v = $("#tplSelect").value; (v === "default" ? loadDefault() : loadId(v)).catch(function (e) { status(e.message, true); });
  });
  $("#resetDefault").addEventListener("click", function () {
    if (!confirm("Replace the canvas with the built-in design? (Nothing is saved until you press Save.)")) return;
    api("/admin/design/api/default/" + S.division).then(function (r) { return r.json(); }).then(function (j) { S.tpl = j.template; S.sel = -1; S.pg = 0; pushHistory(); full(); });
  });
  $("#tplName").addEventListener("input", markDirty);
  $("#undo").addEventListener("click", function () { restore(S.hi - 1); });
  $("#redo").addEventListener("click", function () { restore(S.hi + 1); });
  $("#zoomIn").addEventListener("click", function () { setZoom(S.zoom * 1.15); });
  $("#zoomOut").addEventListener("click", function () { setZoom(S.zoom / 1.15); });
  $("#zoomFit").addEventListener("click", fitZoom);
  window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

  // preview (renders the real PDF on the server)
  var liveTimer = null, previewBusy = false, lastUrl = null;
  function preview() {
    if (previewBusy) return; previewBusy = true;
    $("#previewPane").hidden = false; status("Rendering preview…");
    api("/admin/design/api/preview", { method: "POST", body: { division: S.division, template: S.tpl } })
      .then(function (r) { return r.blob(); })
      .then(function (b) {
        if (lastUrl) URL.revokeObjectURL(lastUrl);
        lastUrl = URL.createObjectURL(b); $("#previewFrame").src = lastUrl + "#page=2&view=FitH&toolbar=0";
        status(dirty ? "Unsaved changes" : "");
      }).catch(function (e) { status("Preview: " + e.message, true); })
      .then(function () { previewBusy = false; });
  }
  function scheduleLive() { if (!$("#liveOn") || !$("#liveOn").checked) return; clearTimeout(liveTimer); liveTimer = setTimeout(preview, 1400); }
  $("#previewBtn").addEventListener("click", preview);
  $("#closePreview").addEventListener("click", function () { $("#previewPane").hidden = true; });
  $("#liveOn").addEventListener("change", function () { if ($("#liveOn").checked) preview(); });

  // -------------------------------------------------------------- startup
  Promise.all([
    api("/admin/design/api/assets").then(function (r) { return r.json(); }),
    api("/admin/design/api/sample/" + S.division).then(function (r) { return r.json(); })
  ]).then(function (res) {
    S.assets = res[0]; S.sample = res[1];
    return refreshList();
  }).then(function () {
    return S.liveId ? loadId(S.liveId) : loadDefault();
  }).then(function () { return refreshList(); }).then(function () { fitZoom(); })
    .catch(function (e) { status("Could not load: " + e.message, true); });
})();
