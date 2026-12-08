"""Админка платформы «Целостность»: правка текстов (content.yaml) и загрузка видео практик.

Адрес: /admin. Пароль хранится в .env как ADMIN_PASSWORD_HASH (только хэш).
Новый пароль: venv/bin/python3 admin.py setpass
"""
import copy
import hashlib
import hmac
import html
import os
import re
import secrets
import sys
import time
from pathlib import Path

import yaml
from aiohttp import web

E = html.escape
COOKIE = "celostnost_admin"
SESSION_HOURS = 12
VIDEO_EXT = {".mp4", ".m4v", ".webm", ".mov"}
MAX_VIDEO = 4 * 1024 ** 3
MAX_PDF = 200 * 1024 ** 2
OK_MESSAGES = {"saved": "Тексты сохранены. Платформа уже показывает новую версию.",
               "letters": "Шаблоны писем сохранены.",
               "links": "Ссылки сохранены.",
               "link_added": "Ссылка добавлена.",
               "issued": "Личный код создан и действует 1 год. Письмо готово — скопируйте или отправьте его.",
               "extended": "Срок кода продлён.",
               "edited": "Изменения сохранены.",
               "deleted": "Код удалён.",
               "revoked": "Код заблокирован.",
               "restored": "Код снова работает.",
               "code": "Код добавлен в базу и уже работает.",
               "video": "Видео загружено и подключено к практике.",
               "pdf": "PDF загружен и подключён к практике.",
               "yt": "Источник видео сохранён.",
               "raw": "Файл content.yaml сохранён."}
GROUP_ORDER_HINT = ("site", "home", "practices", "footer", "login", "tariffs", "extra_actions")
KEEP_BACKUPS = 40

LABELS = {
    "site": "Общее", "title": "Название", "author": "Автор", "author_role": "Подпись автора",
    "telegram": "Telegram (без @)", "instagram": "Instagram в подвале (без @)", "tariffs": "Названия тарифов", "tarif1": "Тариф 1", "tarif2": "Тариф 2",
    "tarif3": "Тариф 3", "extra_actions": "Доп. кнопки", "diagnostics": "Диагностика (Премиум и VIP)",
    "question": "Вопрос в Telegram (VIP)", "text": "Текст кнопки", "url": "Ссылка", "note": "Пояснение",
    "login": "Страница входа", "heading": "Заголовок", "hint": "Подсказка", "placeholder": "Текст в поле",
    "button": "Кнопка", "error": "Ошибка: неверный код", "too_many": "Ошибка: много попыток",
    "no_code": "Ссылка «нет кода»", "home": "Страница практик", "intro": "Вступление", "intro_note": "Примечание",
    "tips_title": "Заголовок советов", "tips": "Советы (каждый с новой строки)", "video_soon": "Если видео нет",
    "more_button": "Кнопка «подробнее»", "when_label": "Подпись «когда»", "gives_label": "Подпись «что даёт»",
    "close": "Закрыть", "save_pdf": "Кнопка PDF", "back_to_list": "Кнопка «к списку»",
    "intro_button": "Кнопка «начать»", "intro_next": "Кнопка «далее»", "intro_title": "Заголовок окна-подсказки",
    "intro_sections": "Окно-подсказка: шаги", "footer": "Подвал: текст помощи", "practices": "Практики", "number": "Номер",
    "subtitle": "Подзаголовок", "lead": "Вводная строка", "tag": "Метка (например, «Вечерняя практика»)",
    "when": "Когда выполнять", "gives": "Что даёт", "pdf": "Файл PDF", "how": "Как выполнять: разделы",
    "h": "Заголовок раздела", "p": "Текст", "steps": "Шаги (каждый с новой строки)",
    "items": "Пункты (каждый с новой строки)", "footer_block": "Подвал",
    "tagline": "Строка под названием", "contacts_title": "Заголовок «связаться»", "help_title": "Заголовок «помощь»",
    "site_title": "Подпись ссылки на сайт", "site_label": "Текст ссылки на сайт", "site_url": "Адрес сайта",
    "copyright": "Имя после ©",
}
HIDDEN_KEYS = {"video", "video_file", "letters", "my_links"}  # видео и письма — в своих разделах

PLATFORM_URL = "https://platform.pavelkorchagin.com"
LETTER_TARIFFS = ("tarif1", "tarif2", "tarif3")
_LETTER_HEAD = """Здравствуй! 🌿

Оплата получена, спасибо! Добро пожаловать в программу «Целостность» ✨

Твой тариф: {ТАРИФ}

━━━━━━━━━━━━━━━
🔑 ТВОЙ КОД ДОСТУПА:

        {КОД}

━━━━━━━━━━━━━━━

👉 Вход на платформу:
{ССЫЛКА}

Как войти:
1. Открой ссылку выше
2. Введи код в поле «Код доступа»
3. Нажми «Войти»

Код можно вводить в любой раскладке и без дефиса.

"""
_LETTER_TAIL = """
Пожалуйста, не передавай код другим людям — он личный.

{ПОМОЩЬ}: @pavelkorchagin_master1

Павел Корчагин"""
DEFAULT_LETTERS = {
    "tarif1": {"code": "343433", "subject": "Доступ к программе «Целостность»",
               "body": _LETTER_HEAD + "Что тебя ждёт: 5 практик в видео с подробным описанием и PDF к каждой. "
                       "Проходи их по кругу, примерно два раза в неделю.\n"
                       + _LETTER_TAIL.replace("{ПОМОЩЬ}", "Если что-то не открывается, напиши мне")},
    "tarif2": {"code": "575789", "subject": "Доступ к программе «Целостность» — тариф Премиум",
               "body": _LETTER_HEAD + "Что тебя ждёт:\n• 5 практик в видео с подробным описанием и PDF к каждой\n"
                       "• Диагностика со мной: запишись через кнопку «Записаться на диагностику» на странице практик\n"
                       + _LETTER_TAIL.replace("{ПОМОЩЬ}", "Если что-то не открывается, напиши мне")},
    "tarif3": {"code": "339955", "subject": "Доступ к программе «Целостность» — тариф VIP",
               "body": _LETTER_HEAD + "Что тебя ждёт:\n• 5 практик в видео с подробным описанием и PDF к каждой\n"
                       "• Диагностика со мной: запишись через кнопку «Записаться на диагностику» на странице практик\n"
                       "• Личное сопровождение: задавай вопросы по практикам в Telegram, я отвечаю в течение 24 часов. "
                       "Доступно 14 дней с момента покупки\n"
                       + _LETTER_TAIL.replace("{ПОМОЩЬ}", "Вопросы и помощь")},
}


DEFAULT_LINKS = [
    {"name": "Диагностика", "url": "https://pavelkorchagin.com/freesession"},
    {"name": "Оставить отзыв", "url": "https://pavelkorchagin.com/feedback"},
    {"name": "Платформа «Целостность»", "url": "https://platform.pavelkorchagin.com"},
    {"name": "Админка", "url": "https://platform.pavelkorchagin.com/admin"},
    {"name": "Волшебный мир — группа в Telegram", "url": "https://t.me/+3FciN4Oxzzw2M2Q6"},
]


def render_letter(text, code, tariff_name):
    return text.replace("{КОД}", code).replace("{ССЫЛКА}", PLATFORM_URL).replace("{ТАРИФ}", tariff_name)


# ---------- пароль ----------
def hash_password(pw: str, salt: str = "") -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 300_000).hex()
    return f"pbkdf2${salt}${dk}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, _dk = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(pw, salt), stored)


def set_env(env: Path, key: str, value: str):
    lines = env.read_text().splitlines() if env.exists() else []
    lines = [l for l in lines if not l.startswith(key + "=")] + [f"{key}={value}"]
    env.write_text("\n".join(lines) + "\n")
    os.chmod(env, 0o600)


# ---------- работа с content.yaml ----------
def is_str_list(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def walk_fields(node, path=()):
    """Даёт (path, value, kind) для всех редактируемых значений."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in HIDDEN_KEYS:
                continue
            yield from walk_fields(v, path + (k,))
    elif is_str_list(node):
        yield path, node, "list"
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_fields(v, path + (i,))
    elif isinstance(node, (str, int, float)) and not isinstance(node, bool):
        yield path, node, "scalar"


def get_in(node, path):
    for p in path:
        node = node[p]
    return node


def set_in(node, path, value):
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value


def enc_path(path):
    return "|".join(str(p) for p in path)


def dec_path(s, data):
    out, node = [], data
    for part in s.split("|"):
        key = int(part) if isinstance(node, list) else part
        node = node[key]
        out.append(key)
    return tuple(out)


class Admin:
    def __init__(self, C, here: Path, secret: bytes, client_ip, db=None, code_hash=None):
        self.C, self.here, self.secret, self.client_ip = C, here, secret, client_ip
        self.db, self.code_hash = db, code_hash
        if db is not None:
            for col in ("code_view TEXT", "email TEXT"):
                try:  # личные коды: зашифрованный код (чтобы отправить письмо ещё раз) и email клиента
                    db.execute(f"ALTER TABLE codes ADD COLUMN {col}")
                except Exception:
                    pass
            db.commit()
        self.content = here / "content.yaml"
        self.files = here / "files"
        self.backups = here / "data" / "content-backups"
        self.fails = {}

    # --- сессия ---
    def _sig(self, payload):
        return hmac.new(self.secret, b"admin|" + payload.encode(), hashlib.sha256).hexdigest()

    def make_token(self):
        payload = f"{int(time.time())}.{secrets.token_hex(8)}"
        return f"{payload}.{self._sig(payload)}"

    def session(self, request):
        tok = request.cookies.get(COOKIE, "")
        try:
            ts, nonce, sig = tok.split(".")
        except ValueError:
            return None
        if not hmac.compare_digest(sig, self._sig(f"{ts}.{nonce}")):
            return None
        if time.time() - int(ts) > SESSION_HOURS * 3600:
            return None
        return tok

    def csrf(self, tok):
        return hmac.new(self.secret, b"csrf|" + tok.encode(), hashlib.sha256).hexdigest()[:32]

    def require(self, request, token=None):
        tok = self.session(request)
        if not tok:
            raise web.HTTPFound("/admin/login")
        if request.method == "POST":
            origin = request.headers.get("Origin")
            # «null» шлёт браузер при Referrer-Policy: no-referrer; защита — CSRF-токен и SameSite=Strict
            if origin and origin != "null" and origin.split("://", 1)[-1] != request.host:
                raise web.HTTPForbidden(text="bad origin")
            if not token or not hmac.compare_digest(token, self.csrf(tok)):
                raise web.HTTPForbidden(text="Сессия устарела. Обновите страницу.")
        return tok

    # --- сохранение ---
    def backup(self):
        self.backups.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (self.backups / f"content-{stamp}.yaml").write_bytes(self.content.read_bytes())
        old = sorted(self.backups.glob("content-*.yaml"))
        for f in old[:-KEEP_BACKUPS]:
            f.unlink()

    def write_raw(self, text: str):
        data = yaml.safe_load(text)
        for key in ("site", "login", "home", "practices"):
            if not isinstance(data, dict) or key not in data:
                raise ValueError(f"В файле нет раздела «{key}»")
        self.backup()
        tmp = self.content.with_suffix(".yaml.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.content)
        self.C.clear()
        self.C.update(data)

    def write_data(self, data):
        self.write_raw(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100000))

    # --- страницы ---
    def page(self, title, body, tok=None, status=200):
        csrf = f'<meta name="csrf" content="{self.csrf(tok)}">' if tok else ""
        doc = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">
{csrf}<title>{E(title)}</title><link rel="stylesheet" href="/static/fonts.css"><style>{CSS}</style></head><body>{body}
<script src="/static/admin.js?v=7"></script></body></html>"""
        return web.Response(text=doc, status=status, content_type="text/html", headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "img-src 'self' data:; media-src 'self'; frame-ancestors 'none'"})

    async def login_get(self, request):
        if self.session(request):
            raise web.HTTPFound("/admin")
        return self.page("Вход в админку", login_html())

    async def login_post(self, request):
        ip = self.client_ip(request)
        now = time.time()
        recent = [t for t in self.fails.get(ip, []) if now - t < 900]
        self.fails[ip] = recent
        if len(recent) >= 6:
            return self.page("Вход", login_html("Слишком много попыток. Подождите 15 минут."), status=429)
        data = await request.post()
        stored = os.environ.get("ADMIN_PASSWORD_HASH", "")
        if not stored or not check_password(str(data.get("password", "")), stored):
            recent.append(now)
            return self.page("Вход", login_html("Неверный пароль."), status=401)
        self.fails.pop(ip, None)
        resp = web.HTTPFound("/admin")
        resp.set_cookie(COOKIE, self.make_token(), max_age=SESSION_HOURS * 3600, httponly=True,
                        samesite="Strict", secure=os.environ.get("COOKIE_SECURE", "0") == "1", path="/admin")
        raise resp

    async def logout(self, request):
        resp = web.HTTPFound("/admin/login")
        resp.del_cookie(COOKIE, path="/admin")
        raise resp

    def shell(self, request, tok, active, content, title="Админка"):
        """Общий каркас: меню слева (на компьютере), сверху (на телефоне), зелёное сообщение после сохранения."""
        ok = OK_MESSAGES.get(request.query.get("ok", ""), "")
        err = request.query.get("err", "")
        toast = ""
        if ok:
            toast = f'<div class="toast ok" role="status"><span class="tick">✓</span>{E(ok)}</div>'
        elif err:
            toast = f'<div class="toast bad" role="alert">{E(err)}</div>'
        groups = [g for g in GROUP_ORDER_HINT if g in self.C] + [g for g in self.C if g not in GROUP_ORDER_HINT]
        on_dash = active != "raw"
        pre = "" if on_dash else "/admin"
        sub = "".join(f'<a class="sub" href="{pre}#g-{E(g)}">{E(group_title(g))}</a>' for g in groups)
        def item(key, href, text, extra=""):
            cls = "item active" if key == active else "item"
            return f'<a class="{cls}" href="{href}"{extra}>{text}</a>'
        side = (f'<aside class="side cosmic"><div class="logo">Целостность<span>админка</span></div><nav>'
                + item("materials", f"{pre}#materials", "Видео и PDF")
                + item("letters", f"{pre}#letters", "Письма и коды")
                + item("codes", f"{pre}#codes", "Выданные коды")
                + item("texts", f"{pre}#texts", "Тексты") + f'<div class="subs">{sub}</div>'
                + item("links", f"{pre}#links", "Мои ссылки")
                + item("raw", "/admin/raw", "Файл целиком")
                + '<div class="sep"></div>'
                + f'<a class="item" href="https://{E(request.host)}/" target="_blank" rel="noopener">Открыть платформу ↗</a>'
                + '<a class="item" href="/admin/logout">Выйти</a></nav></aside>')
        return self.page(title, f'<div class="layout">{side}<main class="content">{toast}{content}</main></div>', tok)

    async def dashboard(self, request):
        tok = self.require(request)
        csrf = self.csrf(tok)
        content = (self.materials_html(csrf) + self.letters_html(csrf, request.query.get("letter", ""))
                   + self.codes_html(csrf)
                   + f'<section id="texts"><div class="sec-head"><h2>Тексты</h2><p class="muted">Нажмите на раздел, чтобы открыть его. '
                     f'Изменения появятся на платформе сразу после сохранения.</p></div>'
                     f'<form method="post" action="/admin/texts"><input type="hidden" name="_csrf" value="{csrf}">{texts_html(self.C)}'
                     f'<div class="savebar"><button class="btn">Сохранить тексты</button>'
                     f'<span>Перед каждым сохранением делается резервная копия.</span></div></form></section>'
                   + self.links_html(csrf))
        return self.shell(request, tok, "materials", content)

    # --- мои ссылки ---
    def my_links(self):
        saved = self.C.get("my_links")
        if isinstance(saved, list):
            return [l for l in saved if isinstance(l, dict) and l.get("url")]
        return [dict(l) for l in DEFAULT_LINKS]

    def links_html(self, csrf):
        rows = []
        for l in self.my_links():
            url = str(l["url"])
            rows.append(f'<div class="link-row"><div class="link-text"><b>{E(str(l.get("name") or url))}</b>'
                        f'<span class="muted">{E(url)}</span></div>'
                        f'<a class="btn" href="{E(url)}" target="_blank" rel="noopener">Открыть ↗</a>'
                        f'<button class="btn ghost" type="button" data-copy-text="{E(url)}">Копировать</button></div>')
        edit = []
        for i, l in enumerate(self.my_links() + [{"name": "", "url": ""}] * 2):
            edit.append(f'<div class="link-edit"><input name="name_{i}" value="{E(str(l.get("name", "")))}" placeholder="Название">'
                        f'<input name="url_{i}" value="{E(str(l.get("url", "")))}" placeholder="https://…"></div>')
        return (f'<section id="links"><div class="sec-head"><h2>Мои ссылки</h2><p class="muted">Быстрый доступ к нужным страницам.</p></div>'
                f'<div class="card links">{"".join(rows) or "<p class=muted>Ссылок пока нет.</p>"}'
                f'<div class="add-link"><button class="btn" type="button" data-add-link>+ Добавить ссылку</button>'
                f'<form class="add-form" method="post" action="/admin/links/add" hidden><input type="hidden" name="_csrf" value="{csrf}">'
                f'<input name="name" placeholder="Название, например «Запись на консультацию»" required>'
                f'<input name="url" placeholder="Адрес ссылки, https://…" required>'
                f'<button class="btn">Сохранить</button><button class="btn ghost" type="button" data-add-cancel>Отмена</button></form></div></div>'
                f'<details class="group"><summary>Изменить список ссылок</summary><div class="fields">'
                f'<form method="post" action="/admin/links"><input type="hidden" name="_csrf" value="{csrf}">'
                f'<p class="muted">Чтобы удалить ссылку, очистите оба поля. Пустые строки внизу — для новых ссылок.</p>{"".join(edit)}'
                f'<div class="savebar"><button class="btn">Сохранить ссылки</button></div></form></div></details></section>')

    async def add_link(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        url = str(data.get("url", "")).strip()
        name = str(data.get("name", "")).strip()
        if not url:
            raise web.HTTPFound("/admin?err=" + _q("Укажите адрес ссылки") + "#links")
        if not re.match(r"^(https?://|mailto:|tel:)", url):
            url = "https://" + url
        new = copy.deepcopy(dict(self.C))
        new["my_links"] = self.my_links() + [{"name": name or url, "url": url}]
        self.write_data(new)
        raise web.HTTPFound("/admin?ok=link_added#links")

    async def save_links(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        links, i = [], 0
        while f"url_{i}" in data or f"name_{i}" in data:
            url = str(data.get(f"url_{i}", "")).strip()
            name = str(data.get(f"name_{i}", "")).strip()
            if url:
                if not re.match(r"^(https?://|mailto:|tel:)", url):
                    url = "https://" + url
                links.append({"name": name or url, "url": url})
            i += 1
        new = copy.deepcopy(dict(self.C))
        new["my_links"] = links
        self.write_data(new)
        raise web.HTTPFound("/admin?ok=links#links")

    def _file_info(self, name):
        path = self.files / name
        if not name or not path.exists():
            return None
        return f'{path.stat().st_size / 1024 ** 2:.1f} МБ'

    def materials_html(self, csrf):
        out = ['<section id="materials"><div class="sec-head"><h2>Видео и PDF</h2><p class="muted">Видео: лучше всего MP4 (H.264), '
               'файлы .mov открываются не во всех браузерах. Большой файл грузится несколько минут — не закрывайте страницу. '
               'PDF до 200 МБ.</p></div><div class="mat-list">']
        out.append(self._intro_mat_html(csrf))
        for p in self.C.get("practices", []):
            n = p.get("number")
            vf = p.get("video_file") or ""
            vsize = self._file_info(vf)
            if vsize:
                vnow = (f'<span class="pill file">Файл</span><a href="/admin/file/{E(vf)}" target="_blank">{E(vf)}</a> '
                        f'<span class="muted">{vsize}</span>')
            elif p.get("video"):
                vnow = f'<span class="pill yt">YouTube</span><b>{E(str(p["video"]))}</b>'
            else:
                vnow = '<span class="pill none">Нет видео</span><span class="muted">показывается «Видео появится скоро»</span>'
            pf = p.get("pdf") or ""
            psize = self._file_info(pf)
            pnow = (f'<span class="pill file">PDF</span><a href="/admin/file/{E(pf)}" target="_blank">{E(pf)}</a> '
                    f'<span class="muted">{psize}</span>') if psize else '<span class="pill none">Нет PDF</span>'
            out.append(f"""<article class="mat" id="m{n}">
<header class="mat-head"><span class="num">{n}</span><h3>{E(str(p.get("title", "")))}</h3></header>
<div class="mat-cols">
 <div class="col"><h4>Видео</h4><p class="now">{vnow}</p>
  <form class="upload" method="post" action="/admin/video?n={n}&amp;kind=video" enctype="multipart/form-data" data-kind="video">
   <input type="hidden" name="_csrf" value="{csrf}">
   <label class="drop"><input type="file" name="video" accept="video/*" required><span>Выбрать видео…</span></label>
   <button class="btn">Загрузить видео</button><progress max="100" value="0" hidden></progress><span class="status"></span></form>
  <form class="yt" method="post" action="/admin/youtube"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="n" value="{n}">
   <label>или YouTube (id или ссылка)<input name="video" value="{E(str(p.get("video") or ""))}" placeholder="например JM2nmKn72y4"></label>
   <button class="btn ghost">Показывать YouTube</button></form>
 </div>
 <div class="col"><h4>PDF</h4><p class="now">{pnow}</p>
  <form class="upload" method="post" action="/admin/video?n={n}&amp;kind=pdf" enctype="multipart/form-data" data-kind="pdf">
   <input type="hidden" name="_csrf" value="{csrf}">
   <label class="drop"><input type="file" name="pdf" accept="application/pdf,.pdf" required><span>Выбрать PDF…</span></label>
   <button class="btn">Загрузить PDF</button><progress max="100" value="0" hidden></progress><span class="status"></span></form>
 </div>
</div></article>""")
        out.append("</div></section>")
        return "".join(out)

    def _video_now(self, d):
        vf = d.get("video_file") or ""
        vsize = self._file_info(vf)
        if vsize:
            return (f'<span class="pill file">Файл</span><a href="/admin/file/{E(vf)}" target="_blank">{E(vf)}</a> '
                    f'<span class="muted">{vsize}</span>')
        if d.get("video"):
            return f'<span class="pill yt">YouTube</span><b>{E(str(d["video"]))}</b>'
        return None

    def _intro_mat_html(self, csrf):
        iv = self.C.get("intro_video") or {}
        vnow = self._video_now(iv) or '<span class="pill none">Нет видео</span><span class="muted">блок на платформе пока скрыт</span>'
        return f"""<article class="mat" id="m0">
<header class="mat-head"><span class="num">★</span><h3>Вступительное видео · для всех 3 тарифов</h3></header>
<p class="muted">Показывается на платформе над 5 практиками. Заголовок и подпись меняются в разделе «Тексты» → intro_video.</p>
<div class="mat-cols">
 <div class="col"><h4>Видео</h4><p class="now">{vnow}</p>
  <form class="upload" method="post" action="/admin/video?n=0&amp;kind=video" enctype="multipart/form-data" data-kind="video">
   <input type="hidden" name="_csrf" value="{csrf}">
   <label class="drop"><input type="file" name="video" accept="video/*" required><span>Выбрать видео…</span></label>
   <button class="btn">Загрузить видео</button><progress max="100" value="0" hidden></progress><span class="status"></span></form>
  <form class="yt" method="post" action="/admin/youtube"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="n" value="0">
   <label>или YouTube (id или ссылка)<input name="video" value="{E(str(iv.get("video") or ""))}" placeholder="например JM2nmKn72y4"></label>
   <button class="btn ghost">Показывать YouTube</button></form>
 </div>
</div></article>"""

    # --- письма и коды ---
    def letters(self):
        saved = self.C.get("letters") or {}
        out = {}
        for t in LETTER_TARIFFS:
            d = dict(DEFAULT_LETTERS[t])
            d.update({k: v for k, v in (saved.get(t) or {}).items() if isinstance(v, str)})
            out[t] = d
        return out

    def code_status(self, code):
        if not self.db or not self.code_hash:
            return "unknown", "", None
        row = self.db.execute("SELECT * FROM codes WHERE code_hash=?", (self.code_hash(code),)).fetchone()
        tariffs = self.C.get("tariffs", {})
        if not row:
            return "missing", "Кода нет в базе — по нему пока нельзя войти", None
        tname = tariffs.get(row["tariff"] or "tarif1", row["tariff"] or "")
        if row["revoked"]:
            return "bad", f"Код отозван (тариф {tname})", row
        if row["expires"] and row["expires"] < time.time():
            return "bad", f"Срок кода истёк (тариф {tname})", row
        until = time.strftime("%d.%m.%Y", time.localtime(row["expires"])) if row["expires"] else "бессрочно"
        return "ok", f"Код работает · тариф {tname} · до {until} · входов: {row['uses']}", row

    # --- личные коды ---
    def _keystream(self, n, salt):
        out, i = b"", 0
        while len(out) < n:
            out += hashlib.sha256(self.secret + b"|codeview|" + salt + str(i).encode()).digest()
            i += 1
        return out[:n]

    def enc_code(self, code):
        salt = secrets.token_bytes(8)
        raw = code.encode()
        return salt.hex() + ":" + bytes(a ^ b for a, b in zip(raw, self._keystream(len(raw), salt))).hex()

    def dec_code(self, val):
        try:
            salt_h, data_h = val.split(":")
            salt, data = bytes.fromhex(salt_h), bytes.fromhex(data_h)
            return bytes(a ^ b for a, b in zip(data, self._keystream(len(data), salt))).decode()
        except Exception:
            return ""

    @staticmethod
    def new_code():
        alphabet = "ABEKMHPCTX23456789"  # как в app.py: одинаково выглядят в латинице и кириллице
        raw = "".join(secrets.choice(alphabet) for _ in range(8))
        return f"{raw[:4]}-{raw[4:]}"

    def issued_html(self, csrf, code_id):
        if not self.db or not code_id.isdigit():
            return ""
        row = self.db.execute("SELECT * FROM codes WHERE id=?", (int(code_id),)).fetchone()
        if not row or not row["code_view"]:
            return ""
        code = self.dec_code(row["code_view"])
        t = row["tariff"] or "tarif1"
        tname = self.C.get("tariffs", {}).get(t, t)
        tpl = self.letters().get(t) or self.letters()["tarif1"]
        until = time.strftime("%d.%m.%Y", time.localtime(row["expires"])) if row["expires"] else "бессрочно"
        return f"""<article class="mat letter-card issued" data-tariff="{E(tname)}">
<header class="mat-head"><span class="num">✉</span><h3>Письмо для: {E(row["note"] or "клиента")}</h3><span class="code-big" data-code-view>{E(code)}</span></header>
<p class="now"><span class="pill file">{E(tname)}</span>личный код действует до {until}</p>
<input type="hidden" data-code value="{E(code)}"><input type="hidden" data-subject value="{E(tpl["subject"])}">
<textarea hidden data-body>{E(tpl["body"])}</textarea>
<pre class="letter" data-preview>{E(render_letter(tpl["body"], code, tname))}</pre>
<div class="letter-actions">
 <button class="btn" type="button" data-copy>Скопировать текст</button>
 <label class="mail">Email клиента<input type="email" data-email value="{E(row["email"] or "")}" placeholder="client@mail.ru"></label>
 <a class="btn ghost" data-mail href="#">Отправить письмо</a>
</div>
<form method="post" action="/admin/codes/act" class="issued-del"><input type="hidden" name="_csrf" value="{csrf}">
 <input type="hidden" name="id" value="{row["id"]}"><input type="hidden" name="back" value="letters">
 <button class="btn ghost small danger" name="do" value="delete">Удалить этот код и письмо</button>
 <span class="muted">если создали по ошибке — код перестанет работать</span></form></article>"""

    def new_client_html(self, csrf):
        tariffs = self.C.get("tariffs", {})
        opts = "".join(f'<option value="{t}">{E(tariffs.get(t, t))}</option>' for t in LETTER_TARIFFS)
        return (f'<article class="mat new-client"><header class="mat-head"><span class="num">+</span><h3>Новый клиент: личный код на 1 год</h3></header>'
                f'<form method="post" action="/admin/codes/new" class="client-form"><input type="hidden" name="_csrf" value="{csrf}">'
                f'<label>Имя клиента<input name="name" required placeholder="Анна Иванова"></label>'
                f'<label>Email<input type="email" name="email" placeholder="anna@mail.ru"></label>'
                f'<label>Тариф<select name="tariff">{opts}</select></label>'
                f'<button class="btn">Создать код и письмо</button></form>'
                f'<p class="muted">Создаётся новый код только для этого человека. Он действует 365 дней с этой минуты. '
                f'Письмо с кодом появится здесь же — останется скопировать или отправить.</p></article>')

    def letters_html(self, csrf, issued_id=""):
        tariffs = self.C.get("tariffs", {})
        L = self.letters()
        cards = [self.new_client_html(csrf)]
        issued = self.issued_html(csrf, issued_id)
        if issued:
            cards.insert(0, issued)
        for t in LETTER_TARIFFS:
            d = L[t]
            name = tariffs.get(t, t)
            st, text, row = self.code_status(d["code"])
            badge = {"ok": "file", "missing": "none", "bad": "yt"}.get(st, "none")
            mismatch = ""
            if row is not None and (row["tariff"] or "tarif1") != t:
                mismatch = f'<p class="flash bad">Внимание: этот код в базе привязан к другому тарифу ({E(tariffs.get(row["tariff"] or "tarif1", ""))}).</p>'
            add = ""
            if st == "missing":
                add = (f'<form class="inline" method="post" action="/admin/codes/add"><input type="hidden" name="_csrf" value="{csrf}">'
                       f'<input type="hidden" name="tariff" value="{t}"><input type="hidden" name="code" value="{E(d["code"])}">'
                       f'<button class="btn ghost small">Добавить код в базу (на год)</button></form>')
            preview = render_letter(d["body"], d["code"], name)
            cards.append(f"""<article class="mat letter-card" data-tariff="{E(name)}">
<header class="mat-head"><span class="num">{LETTER_TARIFFS.index(t) + 1}</span><h3>{E(name)}</h3>
 <span class="code-big" data-code-view>{E(d["code"])}</span></header>
<p class="now"><span class="pill {badge}">{"Активен" if st == "ok" else ("Нет в базе" if st == "missing" else "Проблема")}</span>{E(text)}</p>
{mismatch}{add}
<div class="mat-cols">
 <div class="col">
  <h4>Шаблон</h4>
  <label>Код доступа<input name="code_{t}" form="letters-form" value="{E(d["code"])}" data-code></label>
  <label>Тема письма<input name="subject_{t}" form="letters-form" value="{E(d["subject"])}" data-subject></label>
  <label>Текст <span class="muted">({{КОД}}, {{ССЫЛКА}} и {{ТАРИФ}} подставляются сами)</span>
   <textarea name="body_{t}" form="letters-form" rows="14" data-body>{E(d["body"])}</textarea></label>
 </div>
 <div class="col">
  <h4>Готовое письмо</h4>
  <pre class="letter" data-preview>{E(preview)}</pre>
  <div class="letter-actions">
   <button class="btn" type="button" data-copy>Скопировать текст</button>
   <label class="mail">Email клиента (необязательно)<input type="email" data-email placeholder="client@mail.ru"></label>
   <a class="btn ghost" data-mail href="#">Отправить письмо</a>
  </div>
 </div>
</div></article>""")
        return (f'<section id="letters"><div class="sec-head"><h2>Письма и коды</h2><p class="muted">Письмо клиенту после оплаты: '
                f'скопируйте текст (для Telegram/WhatsApp) или нажмите «Отправить письмо» — откроется ваша почта с готовым письмом. '
                f'Адрес платформы: <a href="{PLATFORM_URL}" target="_blank">{PLATFORM_URL}</a></p></div>'
                f'<form id="letters-form" method="post" action="/admin/letters"><input type="hidden" name="_csrf" value="{csrf}"></form>'
                f'<div class="mat-list">{cards[0]}{cards[1] if issued else ""}</div>'
                f'<h3 class="sub-h">Шаблоны писем и общие коды тарифов</h3>'
                f'<p class="muted">Тексты шаблонов используются и для личных кодов. Общие коды ниже действуют для всех, у кого они есть, до одной даты.</p>'
                f'<div class="mat-list">{"".join(cards[2 if issued else 1:])}</div>'
                f'<div class="savebar"><button class="btn" form="letters-form">Сохранить шаблоны</button>'
                f'<span>Сохраняются код, тема и текст для всех трёх тарифов.</span></div></section>')

    async def save_letters(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        new = copy.deepcopy(dict(self.C))
        letters = {}
        for t in LETTER_TARIFFS:
            d = {}
            for k in ("code", "subject", "body"):
                v = str(data.get(f"{k}_{t}", "")).replace("\r\n", "\n")
                d[k] = v.strip() if k != "body" else v.rstrip()
            if not d["code"]:
                d["code"] = DEFAULT_LETTERS[t]["code"]
            letters[t] = d
        new["letters"] = letters
        self.write_data(new)
        raise web.HTTPFound("/admin?ok=letters#letters")

    async def add_code(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        code, tariff = str(data.get("code", "")).strip(), str(data.get("tariff", ""))
        if tariff not in LETTER_TARIFFS or not self.db or not self.code_hash:
            raise web.HTTPFound("/admin?err=" + _q("Не удалось добавить код") + "#letters")
        if len(re.sub(r"[^A-Za-z0-9А-Яа-я]", "", code)) < 6:
            raise web.HTTPFound("/admin?err=" + _q("Код слишком короткий: нужно минимум 6 знаков") + "#letters")
        import sqlite3
        try:
            self.db.execute("INSERT INTO codes (code_hash, note, created, expires, tariff) VALUES (?,?,?,?,?)",
                            (self.code_hash(code), "из админки: шаблон письма", time.time(), time.time() + 365 * 86400, tariff))
            self.db.commit()
        except sqlite3.IntegrityError:
            raise web.HTTPFound("/admin?err=" + _q("Такой код уже есть в базе") + "#letters")
        raise web.HTTPFound("/admin?ok=code#letters")

    def codes_html(self, csrf):
        if not self.db:
            return ""
        tariffs = self.C.get("tariffs", {})
        rows = self.db.execute("SELECT * FROM codes ORDER BY id DESC").fetchall()
        now = time.time()
        trs = []
        for r in rows:
            if r["revoked"]:
                st, cls = "Заблокирован", "yt"
            elif r["expires"] and r["expires"] < now:
                st, cls = "Истёк", "yt"
            else:
                st, cls = "Активен", "file"
            until = time.strftime("%d.%m.%Y", time.localtime(r["expires"])) if r["expires"] else "бессрочно"
            left = ""
            if r["expires"] and not r["revoked"] and r["expires"] > now:
                left = f'<span class="muted">ещё {int((r["expires"] - now) // 86400)} дн.</span>'
            created = time.strftime("%d.%m.%Y", time.localtime(r["created"])) if r["created"] else ""
            last = time.strftime("%d.%m.%Y %H:%M", time.localtime(r["last_used"])) if r["last_used"] else "не входил"
            code = self.dec_code(r["code_view"]) if r["code_view"] else ""
            code_html = f'<code>{E(code)}</code>' if code else '<span class="muted">общий / старый</span>'
            exp_val = time.strftime("%Y-%m-%d", time.localtime(r["expires"])) if r["expires"] else ""
            act = (f'<form method="post" action="/admin/codes/act" class="acts"><input type="hidden" name="_csrf" value="{csrf}">'
                   f'<input type="hidden" name="id" value="{r["id"]}">'
                   f'<button class="btn ghost small" type="button" data-edit="{r["id"]}">Изменить</button>'
                   + (f'<a class="btn small" href="/admin?letter={r["id"]}#letters">Письмо</a>' if code else "")
                   + (f'<button class="btn ghost small" name="do" value="restore">Вернуть</button>' if r["revoked"]
                      else f'<button class="btn ghost small danger" name="do" value="revoke">Заблокировать</button>')
                   + f'<button class="btn ghost small danger" name="do" value="delete">Удалить</button></form>')
            edit_row = (f'<tr class="edit-row" id="edit-{r["id"]}" hidden><td></td><td colspan="6">'
                        f'<form method="post" action="/admin/codes/edit" class="edit-form"><input type="hidden" name="_csrf" value="{csrf}">'
                        f'<input type="hidden" name="id" value="{r["id"]}">'
                        f'<label>Клиент<input name="note" value="{E(r["note"] or "")}"></label>'
                        f'<label>Email<input type="email" name="email" value="{E(r["email"] or "")}"></label>'
                        f'<label>Действует до (включительно)<input type="date" name="expires" value="{exp_val}"></label>'
                        f'<label class="check"><input type="checkbox" name="forever" value="1"{" checked" if not r["expires"] else ""}> бессрочно</label>'
                        f'<button class="btn small">Сохранить</button><button class="btn ghost small" type="button" data-edit-cancel="{r["id"]}">Отмена</button>'
                        f'</form></td></tr>')
            trs.append(f'<tr><td>{r["id"]}</td><td><b>{E(r["note"] or "без имени")}</b><br><span class="muted">{E(r["email"] or "")}</span></td>'
                       f'<td>{E(tariffs.get(r["tariff"] or "tarif1", r["tariff"] or ""))}</td><td>{code_html}</td>'
                       f'<td><span class="pill {cls}">{st}</span><br>до {until} {left}</td>'
                       f'<td class="muted">выдан {created}<br>входов: {r["uses"]}, {last}</td><td>{act}</td></tr>' + edit_row)
        table = ("<div class=\"table-wrap\"><table class=\"codes\"><thead><tr><th>№</th><th>Клиент</th><th>Тариф</th><th>Код</th>"
                 "<th>Срок</th><th>Вход</th><th></th></tr></thead><tbody>" + "".join(trs) + "</tbody></table></div>") if trs \
            else '<p class="muted">Кодов пока нет.</p>'
        return (f'<section id="codes"><div class="sec-head"><h2>Выданные коды</h2><p class="muted">Все коды доступа: срок, входы, продление и блокировка. '
                f'«Изменить» — имя, email и дата окончания доступа.</p></div><div class="card">{table}</div></section>')

    async def new_client_code(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        name = str(data.get("name", "")).strip()[:120]
        email = str(data.get("email", "")).strip()[:200]
        tariff = str(data.get("tariff", ""))
        if tariff not in LETTER_TARIFFS or not name or not self.db or not self.code_hash:
            raise web.HTTPFound("/admin?err=" + _q("Укажите имя клиента и тариф") + "#letters")
        import sqlite3
        for _ in range(20):
            code = self.new_code()
            try:
                cur = self.db.execute(
                    "INSERT INTO codes (code_hash, note, created, expires, tariff, code_view, email) VALUES (?,?,?,?,?,?,?)",
                    (self.code_hash(code), name, time.time(), time.time() + 365 * 86400, tariff, self.enc_code(code), email))
                self.db.commit()
                break
            except sqlite3.IntegrityError:
                continue
        else:
            raise web.HTTPFound("/admin?err=" + _q("Не получилось создать код, попробуйте ещё раз") + "#letters")
        raise web.HTTPFound(f"/admin?ok=issued&letter={cur.lastrowid}#letters")

    async def code_action(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        i, do = str(data.get("id", "")), str(data.get("do", ""))
        if not i.isdigit() or not self.db:
            raise web.HTTPFound("/admin#codes")
        row = self.db.execute("SELECT * FROM codes WHERE id=?", (int(i),)).fetchone()
        if not row:
            raise web.HTTPFound("/admin#codes")
        back = "#letters" if data.get("back") == "letters" else "#codes"
        if do == "delete":
            self.db.execute("DELETE FROM codes WHERE id=?", (int(i),))
            self.db.commit()
            raise web.HTTPFound(f"/admin?ok=deleted{back}")
        elif do == "revoke":
            self.db.execute("UPDATE codes SET revoked=1 WHERE id=?", (int(i),))
            msg = "revoked"
        elif do == "restore":
            self.db.execute("UPDATE codes SET revoked=0 WHERE id=?", (int(i),))
            msg = "restored"
        else:
            raise web.HTTPFound("/admin#codes")
        self.db.commit()
        raise web.HTTPFound(f"/admin?ok={msg}#codes")

    async def code_edit(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        i = str(data.get("id", ""))
        if not i.isdigit() or not self.db:
            raise web.HTTPFound("/admin#codes")
        if data.get("forever"):
            expires = None
        else:
            try:
                d = time.strptime(str(data.get("expires", "")), "%Y-%m-%d")
                expires = time.mktime(d) + 86399  # до конца выбранного дня
            except ValueError:
                raise web.HTTPFound("/admin?err=" + _q("Укажите дату окончания или отметьте «бессрочно»") + "#codes")
        self.db.execute("UPDATE codes SET note=?, email=?, expires=? WHERE id=?",
                        (str(data.get("note", "")).strip()[:120], str(data.get("email", "")).strip()[:200], expires, int(i)))
        self.db.commit()
        raise web.HTTPFound("/admin?ok=edited#codes")

    async def file_preview(self, request):
        self.require(request)
        name = request.match_info["name"]
        allowed = {p.get(k) for p in self.C.get("practices", []) for k in ("pdf", "video_file") if p.get(k)}
        if (self.C.get("intro_video") or {}).get("video_file"):
            allowed.add(self.C["intro_video"]["video_file"])
        path = self.files / name
        if name not in allowed or not path.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    async def save_texts(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        new = copy.deepcopy(dict(self.C))
        for name, val in data.items():
            if name == "_csrf" or name[:2] not in ("s|", "l|"):
                continue
            try:
                path = dec_path(name[2:], new)
            except (KeyError, IndexError, ValueError):
                continue
            val = str(val).replace("\r\n", "\n")
            if name.startswith("l|"):
                set_in(new, path, [x.strip() for x in val.split("\n") if x.strip()])
            else:
                old = get_in(new, path)
                if isinstance(old, int):
                    try:
                        val = int(val)
                    except ValueError:
                        val = old
                elif "\n" not in old:
                    val = val.strip()
                set_in(new, path, val)
        try:
            self.write_data(new)
        except Exception as e:
            raise web.HTTPFound("/admin?err=" + _q(f"Не сохранено: {e}"))
        raise web.HTTPFound("/admin?ok=saved#texts")

    async def raw_get(self, request):
        tok = self.require(request)
        backups = sorted(self.backups.glob("content-*.yaml"), reverse=True)[:10] if self.backups.exists() else []
        bl = "".join(f"<li>{E(b.name)}</li>" for b in backups) or "<li>пока нет</li>"
        content = (f'<section><div class="sec-head"><h2>content.yaml целиком</h2><p class="muted">Для тех, кто хочет добавить или убрать пункты. '
                   f'Меняйте только текст после двоеточия, отступы пробелами. Если в файле ошибка, он не сохранится.</p></div>'
                   f'<form method="post" action="/admin/raw"><input type="hidden" name="_csrf" value="{self.csrf(tok)}">'
                   f'<textarea name="raw" class="raw" spellcheck="false">{E(self.content.read_text(encoding="utf-8"))}</textarea>'
                   f'<div class="savebar"><button class="btn">Сохранить файл</button></div></form>'
                   f'<div class="card"><h3>Последние резервные копии</h3><ul class="muted">{bl}</ul>'
                   f'<p class="muted">Копии лежат на сервере в data/content-backups/.</p></div></section>')
        return self.shell(request, tok, "raw", content, "content.yaml")

    async def raw_post(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        try:
            self.write_raw(str(data.get("raw", "")).replace("\r\n", "\n"))
        except Exception as e:
            raise web.HTTPFound("/admin/raw?err=" + _q(f"Не сохранено, ошибка в файле: {e}"))
        raise web.HTTPFound("/admin?ok=raw")

    def _target(self, data, n):
        """Словарь, куда пишем видео: n=0 — вступительное видео, иначе практика."""
        if str(n) == "0":
            iv = data.get("intro_video")
            if not isinstance(iv, dict):
                iv = {"title": "Вступление к программе",
                      "subtitle": "Посмотрите это видео перед тем, как начать 5 практик"}
                data["intro_video"] = iv
            return iv
        return data["practices"][self._practice(data, n)]

    def _practice(self, data, n):
        for i, p in enumerate(data.get("practices", [])):
            if str(p.get("number")) == str(n):
                return i
        raise web.HTTPFound("/admin?err=" + _q("Практика не найдена"))

    async def youtube(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        new = copy.deepcopy(dict(self.C))
        t = self._target(new, data.get("n"))
        raw = str(data.get("video", "")).strip()
        m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([\w-]{6,20})", raw)
        vid = m.group(1) if m else raw
        if vid and not re.fullmatch(r"[\w-]{6,20}", vid):
            raise web.HTTPFound("/admin?err=" + _q("Не похоже на ссылку или id YouTube") + "#materials")
        t["video"] = vid
        old = t.pop("video_file", None)
        self.write_data(new)
        if old and old.startswith("video-") and (self.files / old).exists():
            (self.files / old).unlink()  # загруженный ранее файл больше не нужен
        raise web.HTTPFound("/admin?ok=yt#materials")

    async def upload(self, request):
        tok = self.require(request, request.headers.get("X-CSRF") or request.query.get("_csrf"))
        n = request.query.get("n", "")
        kind = "pdf" if request.query.get("kind") == "pdf" else "video"
        if str(n) == "0" and kind == "pdf":
            return _upload_reply(request, False, "Для вступления можно загрузить только видео", kind)
        new = copy.deepcopy(dict(self.C))
        t = self._target(new, n)
        reader = await request.multipart()
        part = await reader.next()
        while part is not None and part.name != kind:
            if part.name == "_csrf" and not request.headers.get("X-CSRF"):
                if not hmac.compare_digest((await part.text()).strip(), self.csrf(tok)):
                    raise web.HTTPForbidden(text="Сессия устарела")
            part = await reader.next()
        if part is None or not part.filename:
            return _upload_reply(request, False, "Файл не выбран", kind)
        ext = Path(part.filename).suffix.lower()
        if kind == "video" and ext not in VIDEO_EXT:
            return _upload_reply(request, False, "Нужен видеофайл: mp4, mov, m4v или webm", kind)
        if kind == "pdf" and ext != ".pdf":
            return _upload_reply(request, False, "Нужен файл .pdf", kind)
        limit = MAX_PDF if kind == "pdf" else MAX_VIDEO
        self.files.mkdir(exist_ok=True)
        name = f"{kind}-{int(n)}-{time.strftime('%Y%m%d-%H%M%S')}{ext}"
        tmp = self.files / f".upload-{secrets.token_hex(6)}"
        size = 0
        try:
            with open(tmp, "wb") as f:
                while True:
                    chunk = await part.read_chunk(1024 * 1024)
                    if not chunk:
                        break
                    if size == 0 and kind == "pdf" and not chunk.startswith(b"%PDF"):
                        raise ValueError("это не PDF-файл")
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("файл слишком большой (PDF до 200 МБ, видео до 4 ГБ)")
                    f.write(chunk)
            if size == 0:
                raise ValueError("пустой файл")
            os.replace(tmp, self.files / name)
        except Exception as e:
            tmp.unlink(missing_ok=True)
            return _upload_reply(request, False, f"Не загружено: {e}", kind)
        key = "pdf" if kind == "pdf" else "video_file"
        old = t.get(key)
        t[key] = name
        self.write_data(new)
        # удаляем только файлы, загруженные через админку (исходные technika-*.pdf не трогаем)
        if old and old != name and old.startswith(kind + "-") and (self.files / old).exists():
            (self.files / old).unlink()
        return _upload_reply(request, True, f"Готово: {size / 1024 ** 2:.1f} МБ", kind)


def _q(s):
    from urllib.parse import quote
    return quote(s)


def _upload_reply(request, ok, text, kind="video"):
    if request.headers.get("X-Requested-With") == "fetch":
        return web.json_response({"ok": ok, "text": text}, status=200 if ok else 400)
    raise web.HTTPFound(f"/admin?ok={kind}#materials" if ok else "/admin?err=" + _q(text) + "#materials")


def login_html(err=""):
    e = f'<p class="flash bad">{E(err)}</p>' if err else ""
    return (f'<main class="login cosmic"><div class="login-card"><div class="logo">Целостность<span>админка</span></div>{e}'
            f'<form method="post" action="/admin/login">'
            f'<label>Пароль<input type="password" name="password" autocomplete="current-password" required autofocus></label>'
            f'<button class="btn wide">Войти</button></form></div></main>')


def texts_html(C):
    groups, order = {}, []
    for path, val, kind in walk_fields(C):
        g = path[0]
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append((path, val, kind))
    out = []
    order = [g for g in GROUP_ORDER_HINT if g in order] + [g for g in order if g not in GROUP_ORDER_HINT]
    for g in order:
        out.append(f'<details class="group" id="g-{E(g)}"><summary>{E(group_title(g))}</summary><div class="fields">')
        last_ctx = None
        for path, val, kind in groups[g]:
            ctx = ctx_title(C, path)
            if ctx != last_ctx:
                if ctx or last_ctx:
                    out.append(f'<h4>{E(ctx or "Остальное")}</h4>')
                last_ctx = ctx
            label = LABELS.get(path[-1], str(path[-1])) if not isinstance(path[-1], int) else f"Пункт {path[-1] + 1}"
            name = ("l|" if kind == "list" else "s|") + enc_path(path)
            if kind == "list":
                out.append(f'<label>{E(label)}<textarea name="{E(name)}" rows="{max(3, len(val) + 1)}">'
                           f'{E(chr(10).join(val))}</textarea></label>')
            elif isinstance(val, (int, float)):
                out.append(f'<label>{E(label)}<input name="{E(name)}" value="{val}" inputmode="numeric"></label>')
            elif len(val) > 90 or "\n" in val:
                out.append(f'<label>{E(label)}<textarea name="{E(name)}" rows="{min(12, len(val) // 90 + 2)}">'
                           f'{E(val)}</textarea></label>')
            else:
                out.append(f'<label>{E(label)}<input name="{E(name)}" value="{E(val)}"></label>')
        out.append("</div></details>")
    return "".join(out)


def group_title(g):
    return LABELS.get("footer_block") if g == "footer" else LABELS.get(g, g)


def ctx_title(C, path):
    """Подзаголовок для вложенных блоков: «Практика 2 · Временная шкала › раздел 3»."""
    parts = []
    node = C
    for i, p in enumerate(path[:-1]):
        node = node[p]
        if isinstance(p, int) and isinstance(node, dict):
            if path[0] == "practices" and i == 1:
                parts.append(f'Практика {node.get("number", p + 1)} · {node.get("title", "")}')
            else:
                parts.append(f'раздел {p + 1}' + (f' «{node["h"]}»' if node.get("h") else ""))
        elif isinstance(p, str) and i > 0 and isinstance(node, dict):
            parts.append(LABELS.get(p, p))
    return " › ".join(parts)


def setup(app, C, here, secret, client_ip, db=None, code_hash=None):
    a = Admin(C, Path(here), secret, client_ip, db, code_hash)
    app.add_routes([
        web.get("/admin", a.dashboard), web.get("/admin/login", a.login_get), web.post("/admin/login", a.login_post),
        web.get("/admin/logout", a.logout), web.post("/admin/texts", a.save_texts), web.get("/admin/raw", a.raw_get),
        web.post("/admin/raw", a.raw_post), web.post("/admin/youtube", a.youtube), web.post("/admin/video", a.upload),
        web.get("/admin/file/{name}", a.file_preview),
        web.post("/admin/letters", a.save_letters), web.post("/admin/codes/add", a.add_code),
        web.post("/admin/links", a.save_links), web.post("/admin/links/add", a.add_link),
        web.post("/admin/codes/new", a.new_client_code), web.post("/admin/codes/act", a.code_action),
        web.post("/admin/codes/edit", a.code_edit),
    ])
    return a


CSS = """
:root{--p:#5b3d9b;--pd:#3f2a73;--pl:#f0ebfa;--ink:#2a2240;--muted:#6b6485;--line:#e6e0f3;--bg:#fbfaff;--card:#fff;--ok:#1f8a4c;--okbg:#e3f6ea;--bad:#b3364a;--badbg:#fde8ea;--gold:#f6c978}
*{box-sizing:border-box}[hidden]{display:none!important}html{scroll-behavior:smooth;scroll-padding-top:16px}
body{margin:0;font:15px/1.6 "Mulish",-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
h2,h3,.logo{font-family:"Tenor Sans","Mulish",sans-serif;font-weight:400}
.cosmic{position:relative;color:#fff;background:radial-gradient(60% 30% at 80% 85%,rgba(255,186,104,.30),transparent 70%),radial-gradient(70% 30% at 10% 15%,rgba(88,116,255,.28),transparent 70%),radial-gradient(80% 40% at 50% 0%,rgba(140,90,230,.30),transparent 70%),linear-gradient(180deg,#2b1b5e 0%,#14102f 60%,#0a0818 100%)}
.cosmic::before{content:"";position:absolute;inset:0;pointer-events:none;background-repeat:no-repeat;background-image:radial-gradient(1.2px 1.2px at 62% 82%,rgba(255,255,255,.85),transparent),radial-gradient(1px 1px at 20% 27%,rgba(255,255,255,.85),transparent),radial-gradient(1px 1px at 67% 43%,rgba(255,255,255,.85),transparent),radial-gradient(1.5px 1.5px at 24% 94%,#fff,transparent),radial-gradient(1px 1px at 85% 12%,#fff,transparent),radial-gradient(1px 1px at 40% 66%,rgba(255,255,255,.7),transparent),radial-gradient(1.2px 1.2px at 78% 30%,rgba(255,255,255,.8),transparent),radial-gradient(1px 1px at 12% 58%,#fff,transparent)}
.cosmic>*{position:relative;z-index:1}
a{color:var(--p)}h2{margin:0 0 4px;font-size:24px}h3{margin:0;font-size:17px}h4{margin:0 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.muted{color:var(--muted);font-size:13px}
.layout{display:flex;min-height:100vh}
.side{position:sticky;top:0;height:100vh;width:260px;flex:none;overflow-y:auto;color:#d9d0f0;padding:26px 14px}
.logo{font-size:24px;color:#fff;letter-spacing:.03em;margin:0 10px 22px}.logo span{display:block;font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--gold)}
.side nav{display:flex;flex-direction:column;gap:2px}
.side .item{display:block;padding:9px 12px;border-radius:10px;color:#e9e3fa;text-decoration:none;font-weight:500}
.side .item:hover{background:rgba(255,255,255,.08)}.side .item.active{background:rgba(255,255,255,.14);color:#fff}
.side .subs{display:flex;flex-direction:column;margin:2px 0 6px 12px;border-left:1px solid rgba(255,255,255,.14)}
.side .sub{padding:5px 12px;color:#b6a9dc;text-decoration:none;font-size:13px}.side .sub:hover{color:#fff}
.side .sep{height:1px;background:rgba(255,255,255,.12);margin:14px 6px}
.content{flex:1;min-width:0;max-width:980px;padding:28px 36px 60px}
section{margin-bottom:40px}.sec-head{margin-bottom:16px}
.mat-list{display:grid;gap:16px}
.mat,.card{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:20px 22px;box-shadow:0 10px 30px rgba(63,42,115,.08)}
.mat-head{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.num{display:inline-grid;place-items:center;width:32px;height:32px;border-radius:50%;background:var(--pl);color:var(--p);font-weight:700}
.mat-cols{display:grid;grid-template-columns:1.4fr 1fr;gap:20px}.col{min-width:0}.col+.col{border-left:1px solid var(--line);padding-left:20px}
.now{margin:0 0 10px;display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:14px;word-break:break-all}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600}
.pill.file{background:var(--okbg);color:var(--ok)}.pill.yt{background:#fdeee0;color:#a1520f}.pill.none{background:#eee;color:#777}
.upload,.yt{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px}.yt label{flex:1;min-width:200px;margin:0}
.drop{position:relative;flex:1;min-width:180px;margin:0;padding:9px 12px;border:1.5px dashed #cbbfe6;border-radius:10px;background:#faf8ff;color:var(--p);cursor:pointer;font-size:14px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.drop:hover{border-color:var(--p)}.drop input{position:absolute;inset:0;opacity:0;cursor:pointer}
label{display:block;margin:10px 0;font-size:13px;font-weight:500;color:#4a4260}
input,textarea{display:block;width:100%;margin-top:4px;padding:9px 11px;font:inherit;font-weight:400;color:var(--ink);border:1px solid #d6cdea;border-radius:10px;background:#fff}
input:focus,textarea:focus{outline:2px solid rgba(91,61,155,.25);border-color:var(--p)}
textarea{resize:vertical}.raw{min-height:65vh;font:13px/1.45 ui-monospace,Menlo,monospace}
.btn{display:inline-block;padding:10px 18px;border:0;border-radius:14px;background:linear-gradient(135deg,#6a49b0 0%,#3f2a73 100%);color:#fff;font:inherit;font-weight:700;cursor:pointer;white-space:nowrap;box-shadow:0 8px 20px rgba(91,61,155,.28);transition:transform .1s}
.btn:hover{transform:translateY(-1px)}.btn.ghost{background:#fff;color:var(--p);border:1px solid var(--p)}.btn:disabled{opacity:.5}.btn.wide{width:100%;padding:12px}
progress{width:100%;height:8px;accent-color:var(--p)}.status{font-size:13px;color:var(--muted)}
.group{background:var(--card);border:1px solid var(--line);border-radius:20px;box-shadow:0 10px 30px rgba(63,42,115,.06);margin:10px 0;overflow:hidden}
.group summary{padding:16px 20px;font-family:"Tenor Sans","Mulish",sans-serif;font-size:18px;cursor:pointer;list-style:none;display:flex;justify-content:space-between}
.group summary::-webkit-details-marker{display:none}.group summary::after{content:"+";color:var(--p);font-size:20px;line-height:1}
.group[open] summary::after{content:"–"}.group[open] summary{border-bottom:1px solid var(--line)}
.fields{padding:4px 18px 16px}.fields h4{margin:20px 0 4px;color:var(--p);text-transform:none;letter-spacing:0;font-size:14px}
.savebar{position:sticky;bottom:0;display:flex;gap:14px;align-items:center;padding:14px 0;background:linear-gradient(transparent,var(--bg) 30%);font-size:13px;color:var(--muted)}
.toast{position:fixed;top:18px;right:18px;z-index:50;max-width:420px;display:flex;gap:10px;align-items:center;padding:14px 18px;border-radius:12px;font-weight:600;box-shadow:0 10px 30px rgba(0,0,0,.15);transition:opacity .4s,transform .4s}
.toast.ok{background:var(--ok);color:#fff}.toast.bad{background:var(--bad);color:#fff}.toast.hide{opacity:0;transform:translateY(-10px);pointer-events:none}
.tick{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:50%;background:rgba(255,255,255,.25)}
.flash{padding:10px 14px;border-radius:10px}.bad.flash{background:var(--badbg);color:var(--bad)}
.login{min-height:100vh;display:grid;place-items:center;padding:20px}
.login-card{width:100%;max-width:400px;background:#fff;color:var(--ink);border-radius:30px;padding:32px;box-shadow:0 24px 60px rgba(30,20,80,.35)}.login-card .logo{color:var(--pd);margin:0 0 18px}
.code-big{margin-left:auto;padding:6px 14px;border-radius:12px;background:var(--pd);color:var(--gold);font:700 20px/1.2 ui-monospace,Menlo,monospace;letter-spacing:.12em}
.letter{margin:0 0 12px;padding:14px 16px;max-height:420px;overflow:auto;white-space:pre-wrap;word-break:break-word;background:#faf8ff;border:1px solid var(--line);border-radius:14px;font:14px/1.5 "Mulish",sans-serif}
.letter-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:end}.letter-actions .mail{flex:1;min-width:200px;margin:0}
a.btn{text-decoration:none}.btn.small{padding:7px 12px;font-size:13px}.btn.copied{background:linear-gradient(135deg,#2aa260,#1f8a4c);color:#fff;border-color:#1f8a4c}
form.inline{margin:0 0 12px}
.sub-h{margin:26px 0 4px;font-size:19px}.client-form{display:grid;grid-template-columns:1.2fr 1.2fr .8fr auto;gap:10px;align-items:end}
.client-form label{margin:0}select{display:block;width:100%;margin-top:4px;padding:9px 11px;font:inherit;border:1px solid #d6cdea;border-radius:10px;background:#fff;color:var(--ink)}
.issued{border:2px solid var(--ok);box-shadow:0 12px 34px rgba(31,138,76,.15)}
.table-wrap{overflow-x:auto}table.codes{width:100%;border-collapse:collapse;font-size:14px}
.codes th{text-align:left;font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);padding:8px 8px;border-bottom:1px solid var(--line)}
.codes td{padding:12px 8px;border-bottom:1px solid var(--line);vertical-align:top}.codes tr:last-child td{border-bottom:0}
.codes code{font:600 14px ui-monospace,Menlo,monospace;color:var(--pd);background:var(--pl);padding:2px 6px;border-radius:6px;white-space:nowrap}
.acts{display:flex;flex-wrap:wrap;gap:6px}
.edit-row td{background:var(--pl)}.edit-form{display:grid;grid-template-columns:1fr 1fr 1fr auto auto auto;gap:8px;align-items:end}
.edit-form label{margin:0}.edit-form .check{display:flex;gap:6px;align-items:center;padding-bottom:10px;white-space:nowrap}.check input{width:auto;margin:0}
.issued-del{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
@media (max-width:1100px){.edit-form{grid-template-columns:1fr 1fr}}.btn.danger{color:var(--bad);border-color:var(--bad)}
@media (max-width:900px){.client-form{grid-template-columns:1fr}}
.links{padding:6px 20px}.link-row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:14px 0;border-bottom:1px solid var(--line)}
.link-row:last-child{border-bottom:0}.link-text{flex:1;min-width:220px;display:flex;flex-direction:column}.link-text .muted{word-break:break-all}
.add-link{padding:14px 0 6px}.add-form{display:grid;grid-template-columns:1fr 1.4fr auto auto;gap:8px;align-items:center}.add-form input{margin:0}
@media (max-width:700px){.add-form{grid-template-columns:1fr}}
.link-edit{display:grid;grid-template-columns:1fr 1.6fr;gap:8px;margin:8px 0}.link-edit input{margin:0}
@media (max-width:900px){
.layout{display:block}.side{position:sticky;z-index:20;height:auto;width:auto;padding:10px 12px;display:flex;align-items:center;gap:10px;overflow-x:auto}
.side .logo{margin:0;font-size:16px;white-space:nowrap}.side nav{flex-direction:row;gap:4px}.side .subs,.side .sep{display:none}.side .item{white-space:nowrap;padding:7px 10px;font-size:14px}
.content{padding:18px 14px 50px}.mat-cols{grid-template-columns:1fr}.col+.col{border-left:0;padding-left:0;border-top:1px solid var(--line);padding-top:14px}
.toast{left:12px;right:12px;top:auto;bottom:16px;max-width:none}}
@media (prefers-color-scheme:dark){:root{--ink:#ece8f5;--muted:#b2a9c8;--line:#352c47;--bg:#17131f;--card:#211b2d;--pl:#352a4f}
input,textarea{background:#17131f;color:#ece8f5;border-color:#433859}.drop{background:#1d1729;color:#c8b6f5}label{color:#cfc6e4}a{color:#c8b6f5}
.login-card{background:#211b2d}select{background:#17131f;color:#ece8f5;border-color:#433859}.letter{background:#1d1729}.login-card .logo{color:#fff}.pill.none{background:#333;color:#bbb}}
"""


if __name__ == "__main__" and sys.argv[1:] == ["setpass"]:
    here = Path(__file__).parent
    pw = "-".join(secrets.token_hex(2) for _ in range(4))
    set_env(here / ".env", "ADMIN_PASSWORD_HASH", hash_password(pw))
    print("ADMIN PASSWORD:", pw)
    print("Перезапусти платформу: systemctl restart pasha-platform")
