// Reader progress, stored only in this browser (localStorage): a "Sudah dibaca"
// button per day, a ✓ on read days in the day bar, and a streak of consecutive
// reading days. Nothing is sent to the server.
(function () {
  "use strict";
  var KEY = "readDays1";
  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save(m) { try { localStorage.setItem(KEY, JSON.stringify(m)); } catch (e) {} }
  function dayKey(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function streak(m) {
    var d = new Date(), n = 0;
    if (!m[dayKey(d)]) d.setDate(d.getDate() - 1);          // today not read yet: count up to yesterday
    while (m[dayKey(d)]) { n++; d.setDate(d.getDate() - 1); }
    return n;
  }
  var slugEl = document.getElementById("daynav");
  if (!slugEl) return;
  var slug = location.pathname;
  var days = document.querySelectorAll(".day");
  var chips = slugEl.querySelectorAll("button");
  var info = document.createElement("p");
  info.className = "streak";
  info.style.cssText = "text-align:center;margin:6px 0;font-size:.9rem;opacity:.8";
  slugEl.parentNode.insertBefore(info, slugEl);

  function readSet(m) { return m["d:" + slug] || {}; }
  function paint() {
    var m = load(), set = readSet(m), n = streak(m);
    info.textContent = n ? "🔥 " + n + " hari berturut-turut membaca" : "";
    chips.forEach(function (c) {
      var done = !!set[c.dataset.day];
      c.textContent = c.textContent.replace(/\s*✓$/, "") + (done ? " ✓" : "");
    });
    days.forEach(function (day) {
      var b = day.querySelector(".readbtn");
      if (b) b.textContent = set[day.dataset.day] ? "✓ Sudah dibaca (ketuk untuk batal)" : "Tandai sudah dibaca";
    });
  }
  days.forEach(function (day) {
    var card = day.querySelector(".card") || day;
    var b = document.createElement("button");
    b.type = "button"; b.className = "readbtn iconbtn";
    b.style.cssText = "display:block;margin:18px auto 4px";
    b.addEventListener("click", function () {
      var m = load(), set = m["d:" + slug] || {}, i = day.dataset.day;
      if (set[i]) { delete set[i]; delete m[dayKey(new Date())]; }
      else { set[i] = 1; m[dayKey(new Date())] = 1; }
      m["d:" + slug] = set; save(m); paint();
    });
    card.appendChild(b);
  });
  paint();
})();
