// Админка: загрузка видео/PDF с прогрессом, зелёное сообщение после сохранения, меню разделов.
(function () {
  var csrf = (document.querySelector('meta[name="csrf"]') || {}).content || "";

  // зелёное сообщение: показать, затем плавно скрыть; убрать ?ok= из адреса, чтобы не повторялось
  var toast = document.querySelector(".toast");
  if (toast) {
    setTimeout(function () { toast.classList.add("hide"); }, toast.classList.contains("ok") ? 5000 : 9000);
    toast.addEventListener("click", function () { toast.classList.add("hide"); });
    if (history.replaceState) history.replaceState(null, "", location.pathname + location.hash);
  }

  // переход к разделу текстов из меню слева: раскрыть его
  function openFromHash() {
    var id = location.hash.slice(1);
    var el = id && document.getElementById(id);
    if (el && el.tagName === "DETAILS") { el.open = true; }
  }
  window.addEventListener("hashchange", openFromHash);

  // после сохранения снова раскрыть те разделы текстов, что были открыты
  var KEY = "admin-open-groups";
  try {
    var saved = JSON.parse(sessionStorage.getItem(KEY) || "[]");
    saved.forEach(function (id) { var d = document.getElementById(id); if (d) d.open = true; });
    sessionStorage.removeItem(KEY);
  } catch (e) {}
  openFromHash();
  var tf = document.querySelector('form[action="/admin/texts"]');
  if (tf) tf.addEventListener("submit", function () {
    var ids = [].map.call(document.querySelectorAll("details.group[open]"), function (d) { return d.id; });
    try { sessionStorage.setItem(KEY, JSON.stringify(ids)); } catch (e) {}
  });

  // подсветка пункта меню слева по тому, что сейчас на экране
  var items = { materials: document.querySelector('.side a.item[href$="#materials"]'), letters: document.querySelector('.side a.item[href$="#letters"]'), texts: document.querySelector('.side a.item[href$="#texts"]'), codes: document.querySelector('.side a.item[href$="#codes"]'), links: document.querySelector('.side a.item[href$="#links"]') };
  function setActive(key) {
    if (!items[key]) return;
    document.querySelectorAll(".side a.item").forEach(function (a) { a.classList.remove("active"); });
    items[key].classList.add("active");
  }
  if ("IntersectionObserver" in window && document.getElementById("texts")) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) setActive(en.target.id); });
    }, { rootMargin: "-40% 0px -55% 0px" });
    ["materials", "letters", "codes", "texts", "links"].forEach(function (id) { var el = document.getElementById(id); if (el) io.observe(el); });
  }

  // имя выбранного файла в кнопке выбора
  document.querySelectorAll(".drop input[type=file]").forEach(function (inp) {
    inp.addEventListener("change", function () {
      var span = inp.parentNode.querySelector("span");
      if (inp.files.length) span.textContent = inp.files[0].name + " (" + (inp.files[0].size / 1048576).toFixed(1) + " МБ)";
    });
  });

  document.querySelectorAll("form.upload").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var input = form.querySelector('input[type="file"]');
      if (!input.files.length) return;
      var kind = form.getAttribute("data-kind") || "video";
      var bar = form.querySelector("progress"), status = form.querySelector(".status"), btn = form.querySelector("button");
      var fd = new FormData();
      fd.append(input.name, input.files[0]);
      var xhr = new XMLHttpRequest();
      xhr.open("POST", form.getAttribute("action"));
      xhr.setRequestHeader("X-CSRF", csrf);
      xhr.setRequestHeader("X-Requested-With", "fetch");
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable) { bar.value = Math.round(e.loaded / e.total * 100); status.textContent = bar.value + "%"; }
      };
      function done() { btn.disabled = false; window.onbeforeunload = null; }
      xhr.onload = function () {
        var r = {}; try { r = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status === 200 && r.ok) { window.onbeforeunload = null; location.href = "/admin?ok=" + kind + "#m" + (form.closest(".mat") || {id: "m"}).id.slice(1); return; }
        status.textContent = r.text || ("Ошибка " + xhr.status + (xhr.status === 413 ? ": файл слишком большой для сервера" : ""));
        done();
      };
      xhr.onerror = function () { status.textContent = "Связь прервалась. Попробуйте ещё раз."; done(); };
      btn.disabled = true; bar.hidden = false; status.textContent = "Загрузка…";
      window.onbeforeunload = function () { return "Файл ещё загружается"; };
      xhr.send(fd);
    });
  });

  // письма: живой предпросмотр, копирование, письмо в почте
  var URL_PLATFORM = "https://platform.pavelkorchagin.com";
  document.querySelectorAll(".letter-card").forEach(function (card) {
    var code = card.querySelector("[data-code]"), subj = card.querySelector("[data-subject]"), body = card.querySelector("[data-body]");
    var pre = card.querySelector("[data-preview]"), view = card.querySelector("[data-code-view]");
    var email = card.querySelector("[data-email]"), mail = card.querySelector("[data-mail]"), copy = card.querySelector("[data-copy]");
    var tariff = card.getAttribute("data-tariff");
    function text() { return body.value.split("{КОД}").join(code.value.trim()).split("{ССЫЛКА}").join(URL_PLATFORM).split("{ТАРИФ}").join(tariff); }
    function update() {
      pre.textContent = text(); view.textContent = code.value.trim();
      mail.href = "mailto:" + email.value.trim().replace(/[\s?&#,;]/g, "") + "?subject=" + encodeURIComponent(subj.value) + "&body=" + encodeURIComponent(text());
    }
    [code, subj, body, email].forEach(function (el) { el.addEventListener("input", update); });
    update();
    copy.addEventListener("click", function () {
      var t = text();
      function ok() { copy.textContent = "✓ Скопировано"; copy.classList.add("copied"); setTimeout(function () { copy.textContent = "Скопировать текст"; copy.classList.remove("copied"); }, 2000); }
      if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(t).then(ok, fallback); } else { fallback(); }
      function fallback() { var ta = document.createElement("textarea"); ta.value = t; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); ok(); } catch (e) {} ta.remove(); }
    });
  });

  // «Мои ссылки»: копирование адреса
  document.querySelectorAll("[data-copy-text]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var t = btn.getAttribute("data-copy-text");
      function ok() { var o = btn.textContent; btn.textContent = "✓ Скопировано"; btn.classList.add("copied"); setTimeout(function () { btn.textContent = o; btn.classList.remove("copied"); }, 1800); }
      if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(t).then(ok); }
      else { var ta = document.createElement("textarea"); ta.value = t; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); ok(); } catch (e) {} ta.remove(); }
    });
  });

  // «+ Добавить ссылку»: показать форму
  var addBtn = document.querySelector("[data-add-link]");
  if (addBtn) {
    var addForm = document.querySelector(".add-form");
    addBtn.addEventListener("click", function () { addForm.hidden = false; addBtn.hidden = true; addForm.querySelector("input[name=name]").focus(); });
    document.querySelector("[data-add-cancel]").addEventListener("click", function () { addForm.hidden = true; addBtn.hidden = false; });
  }

  document.querySelectorAll('button[value="revoke"]').forEach(function (b) {
    b.addEventListener("click", function (e) { if (!confirm("Заблокировать этот код? Человек больше не сможет войти.")) e.preventDefault(); });
  });
  document.querySelectorAll('button[value="delete"]').forEach(function (b) {
    b.addEventListener("click", function (e) { if (!confirm("Удалить код навсегда? По нему больше нельзя будет войти, восстановить его нельзя.")) e.preventDefault(); });
  });
  // «Изменить» в списке кодов
  document.querySelectorAll("[data-edit]").forEach(function (b) {
    b.addEventListener("click", function () { var r = document.getElementById("edit-" + b.getAttribute("data-edit")); r.hidden = !r.hidden; });
  });
  document.querySelectorAll("[data-edit-cancel]").forEach(function (b) {
    b.addEventListener("click", function () { document.getElementById("edit-" + b.getAttribute("data-edit-cancel")).hidden = true; });
  });
  document.querySelectorAll(".edit-form").forEach(function (f) {
    var forever = f.querySelector("input[name=forever]"), date = f.querySelector("input[name=expires]");
    function sync() { date.disabled = forever.checked; }
    forever.addEventListener("change", sync); sync();
  });

  var texts = document.querySelector('form[action="/admin/texts"], form[action="/admin/raw"]');
  var lf = document.getElementById("letters-form");
  if (texts) {
    var dirty = false;
    texts.addEventListener("input", function () { dirty = true; });
    texts.addEventListener("submit", function () { dirty = false; });
    window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
  }
})();
