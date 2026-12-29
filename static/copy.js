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
