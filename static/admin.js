// Clear "in progress" cue for admin actions. When a form is submitted we show a
// blocking overlay (so the admin knows it started and can't double-submit). The
// "completed" cue is the flash message rendered on the page we redirect to.
(function () {
// Image shrinking (client side): longest edge <= MAX_EDGE, PNG kept when it ends
// up small enough, otherwise JPEG on a white background.
var SHRINK_OVER = 1.2 * 1024 * 1024, MAX_EDGE = 2400, TARGET = 1.5 * 1024 * 1024;
function loadImage(file) {
  return new Promise(function (res, rej) {
    var url = URL.createObjectURL(file), img = new Image();
    img.onload = function () { URL.revokeObjectURL(url); res(img); };
    img.onerror = function () { URL.revokeObjectURL(url); rej(new Error("decode")); };
    img.src = url;
  });
}
function toBlob(canvas, type, q) {
  return new Promise(function (res) { canvas.toBlob(res, type, q); });
}
function shrinkInput(input) {
  var file = input.files[0];
  return loadImage(file).then(function (img) {
    var k = Math.min(1, MAX_EDGE / Math.max(img.naturalWidth, img.naturalHeight));
    var c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * k); c.height = Math.round(img.naturalHeight * k);
    var ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0, c.width, c.height);
    return (file.type === "image/png" ? toBlob(c, "image/png") : Promise.resolve(null)).then(function (png) {
      if (png && png.size <= TARGET) return [png, file.name];
      // flatten on white and use JPEG
      var f = document.createElement("canvas"); f.width = c.width; f.height = c.height;
      var fx = f.getContext("2d"); fx.fillStyle = "#fff"; fx.fillRect(0, 0, f.width, f.height);
      fx.drawImage(c, 0, 0);
      return toBlob(f, "image/jpeg", 0.85).then(function (b) {
        return [b, file.name.replace(/\.[^.]+$/, "") + ".jpg"];
      });
    });
  }).then(function (r) {
    if (!r[0] || r[0].size >= file.size) return;
    var dt = new DataTransfer();
    dt.items.add(new File([r[0]], r[1], { type: r[0].type }));
    input.files = dt.files;
  });
}

  var overlay = document.createElement("div");
  overlay.className = "busy-overlay";
  overlay.hidden = true;
  overlay.innerHTML =
    '<div class="busy-box"><span class="spinner"></span>' +
    '<span class="busy-msg">Memproses…</span></div>';
  document.body.appendChild(overlay);

  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (e.defaultPrevented) return;  // a cancelled confirm() etc.
      var btn = e.submitter;
      if (btn && btn.dataset.busy) {
        overlay.querySelector(".busy-msg").textContent = btn.dataset.busy;
      }
      overlay.hidden = false;
      // Shrink big images in the browser first: the host rejects requests over
      // ~4.5 MB. Re-submit once they have been replaced.
      if (!form.dataset.shrunk) {
        var inputs = Array.prototype.filter.call(
          form.querySelectorAll('input[type=file]'),
          function (i) { return i.files && i.files[0] && /^image\//.test(i.files[0].type) && i.files[0].size > SHRINK_OVER; });
        if (inputs.length) {
          e.preventDefault();
          Promise.all(inputs.map(shrinkInput)).then(function () {
            form.dataset.shrunk = "1";
            overlay.hidden = true;
            if (form.requestSubmit) form.requestSubmit(btn || undefined); else form.submit();
          }, function () {
            form.dataset.shrunk = "1";  // fall back to the original files
            overlay.hidden = true;
            if (form.requestSubmit) form.requestSubmit(btn || undefined); else form.submit();
          });
        }
      }
    });
  });
})();


// "Copy WA": fetch the announcement text and put it on the clipboard.
document.addEventListener("click", function (ev) {
  var b = ev.target.closest("[data-copy-url]");
  if (!b) return;
  var old = b.textContent;
  fetch(b.dataset.copyUrl, { credentials: "same-origin" })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
    .then(function (t) {
      return (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).catch(function () {
        window.prompt("Copy this announcement:", t);
      });
    })
    .then(function () { b.textContent = "Copied ✓"; setTimeout(function () { b.textContent = old; }, 1600); })
    .catch(function () { b.textContent = "Failed"; setTimeout(function () { b.textContent = old; }, 1600); });
});
