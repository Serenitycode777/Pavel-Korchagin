// Админка: загрузка видео с прогрессом и предупреждение о несохранённых текстах.
(function () {
  var csrf = (document.querySelector('meta[name="csrf"]') || {}).content || "";
  document.querySelectorAll("form.upload").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var input = form.querySelector('input[type="file"]');
      if (!input.files.length) return;
      var bar = form.querySelector("progress"), status = form.querySelector(".status"), btn = form.querySelector("button");
      var fd = new FormData();
      fd.append("video", input.files[0]);
      var xhr = new XMLHttpRequest();
      xhr.open("POST", form.getAttribute("action"));
      xhr.setRequestHeader("X-CSRF", csrf);
      xhr.setRequestHeader("X-Requested-With", "fetch");
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable) { bar.value = Math.round(e.loaded / e.total * 100); status.textContent = bar.value + "%"; }
      };
      xhr.onload = function () {
        var r = {}; try { r = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status === 200 && r.ok) { status.textContent = r.text; location.href = "/admin?ok=video#videos"; return; }
        status.textContent = r.text || ("Ошибка " + xhr.status + (xhr.status === 413 ? ": файл слишком большой для сервера" : ""));
        btn.disabled = false; window.onbeforeunload = null;
      };
      xhr.onerror = function () { status.textContent = "Связь прервалась. Попробуйте ещё раз."; btn.disabled = false; window.onbeforeunload = null; };
      btn.disabled = true; bar.hidden = false; status.textContent = "Загрузка…";
      window.onbeforeunload = function () { return "Видео ещё загружается"; };
      xhr.send(fd);
    });
  });
  var texts = document.querySelector('form[action="/admin/texts"], form[action="/admin/raw"]');
  if (texts) {
    var dirty = false;
    texts.addEventListener("input", function () { dirty = true; });
    texts.addEventListener("submit", function () { dirty = false; });
    window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
  }
})();
