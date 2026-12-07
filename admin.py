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
HIDDEN_KEYS = {"video", "video_file"}  # управляются в разделе «Видео»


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
    def __init__(self, C, here: Path, secret: bytes, client_ip):
        self.C, self.here, self.secret, self.client_ip = C, here, secret, client_ip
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
{csrf}<title>{E(title)}</title><style>{CSS}</style></head><body>{body}
<script src="/static/admin.js"></script></body></html>"""
        return web.Response(text=doc, status=status, content_type="text/html", headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'unsafe-inline'; "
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

    async def dashboard(self, request):
        tok = self.require(request)
        msg = {"saved": "Тексты сохранены. Платформа уже показывает новую версию.",
               "video": "Видео загружено и подключено к практике.",
               "yt": "Источник видео обновлён.",
               "raw": "Файл content.yaml сохранён."}.get(request.query.get("ok", ""), "")
        err = request.query.get("err", "")
        csrf = self.csrf(tok)
        body = [f'<header><b>Целостность · админка</b><nav><a href="#texts">Тексты</a><a href="#videos">Видео</a>'
                f'<a href="/admin/raw">Файл целиком</a><a href="https://{E(request.host)}/" target="_blank">Платформа ↗</a>'
                f'<a href="/admin/logout">Выйти</a></nav></header><main>']
        if msg:
            body.append(f'<p class="flash ok">{E(msg)}</p>')
        if err:
            body.append(f'<p class="flash bad">{E(err)}</p>')
        body.append(self.videos_html(csrf))
        body.append(f'<section id="texts"><h2>Тексты</h2><form method="post" action="/admin/texts">'
                    f'<input type="hidden" name="_csrf" value="{csrf}">{texts_html(self.C)}'
                    f'<div class="savebar"><button class="btn">Сохранить тексты</button>'
                    f'<span>Перед каждым сохранением делается резервная копия.</span></div></form></section></main>')
        return self.page("Админка", "".join(body), tok)

    def videos_html(self, csrf):
        out = ['<section id="videos"><h2>Видео практик</h2><p class="muted">Лучше всего MP4 (H.264). '
               'Файлы .mov открываются не во всех браузерах. Загрузка большого файла может занять несколько минут — не закрывайте страницу.</p>']
        for p in self.C.get("practices", []):
            n = p.get("number")
            vf = p.get("video_file")
            if vf and (self.files / vf).exists():
                size = (self.files / vf).stat().st_size / 1024 ** 2
                now = f'Сейчас: файл <b>{E(vf)}</b> ({size:.0f} МБ)'
            elif p.get("video"):
                now = f'Сейчас: YouTube <b>{E(str(p["video"]))}</b>'
            else:
                now = "Сейчас: видео нет (показывается «Видео появится скоро»)"
            out.append(f"""<div class="card"><h3>{n}. {E(str(p.get("title", "")))}</h3><p class="muted">{now}</p>
<form class="upload" method="post" action="/admin/video?n={n}" enctype="multipart/form-data">
<input type="hidden" name="_csrf" value="{csrf}">
<label class="file">Загрузить видео с компьютера<input type="file" name="video" accept="video/*" required></label>
<button class="btn">Загрузить</button><progress max="100" value="0" hidden></progress><span class="status"></span></form>
<form class="yt" method="post" action="/admin/youtube"><input type="hidden" name="_csrf" value="{csrf}">
<input type="hidden" name="n" value="{n}"><label>или YouTube (id или ссылка)
<input name="video" value="{E(str(p.get("video") or ""))}" placeholder="например JM2nmKn72y4"></label>
<button class="btn ghost">Показывать YouTube</button></form></div>""")
        out.append("</section>")
        return "".join(out)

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
        err = request.query.get("err", "")
        backups = sorted(self.backups.glob("content-*.yaml"), reverse=True)[:10] if self.backups.exists() else []
        bl = "".join(f"<li>{E(b.name)}</li>" for b in backups) or "<li>пока нет</li>"
        body = (f'<header><b>content.yaml целиком</b><nav><a href="/admin">← Назад</a></nav></header><main>'
                + (f'<p class="flash bad">{E(err)}</p>' if err else "")
                + f'<p class="muted">Для тех, кто хочет добавить или убрать пункты. Меняйте только текст после двоеточия, '
                  f'отступы пробелами. Если в файле ошибка, он не сохранится.</p>'
                  f'<form method="post" action="/admin/raw"><input type="hidden" name="_csrf" value="{self.csrf(tok)}">'
                  f'<textarea name="raw" class="raw" spellcheck="false">{E(self.content.read_text(encoding="utf-8"))}</textarea>'
                  f'<div class="savebar"><button class="btn">Сохранить файл</button></div></form>'
                  f'<h3>Последние резервные копии</h3><ul class="muted">{bl}</ul>'
                  f'<p class="muted">Копии лежат на сервере в data/content-backups/.</p></main>')
        return self.page("content.yaml", body, tok)

    async def raw_post(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        try:
            self.write_raw(str(data.get("raw", "")).replace("\r\n", "\n"))
        except Exception as e:
            raise web.HTTPFound("/admin/raw?err=" + _q(f"Не сохранено, ошибка в файле: {e}"))
        raise web.HTTPFound("/admin?ok=raw")

    def _practice(self, data, n):
        for i, p in enumerate(data.get("practices", [])):
            if str(p.get("number")) == str(n):
                return i
        raise web.HTTPFound("/admin?err=" + _q("Практика не найдена"))

    async def youtube(self, request):
        data = await request.post()
        self.require(request, data.get("_csrf"))
        new = copy.deepcopy(dict(self.C))
        i = self._practice(new, data.get("n"))
        raw = str(data.get("video", "")).strip()
        m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/)([\w-]{6,20})", raw)
        vid = m.group(1) if m else raw
        if vid and not re.fullmatch(r"[\w-]{6,20}", vid):
            raise web.HTTPFound("/admin?err=" + _q("Не похоже на ссылку или id YouTube") + "#videos")
        new["practices"][i]["video"] = vid
        old = new["practices"][i].pop("video_file", None)
        self.write_data(new)
        if old and old.startswith("video-") and (self.files / old).exists():
            (self.files / old).unlink()  # загруженный ранее файл больше не нужен
        raise web.HTTPFound("/admin?ok=yt#videos")

    async def upload(self, request):
        tok = self.require(request, request.headers.get("X-CSRF") or request.query.get("_csrf"))
        n = request.query.get("n", "")
        new = copy.deepcopy(dict(self.C))
        i = self._practice(new, n)
        reader = await request.multipart()
        part = await reader.next()
        while part is not None and part.name != "video":
            if part.name == "_csrf" and not request.headers.get("X-CSRF"):
                if not hmac.compare_digest((await part.text()).strip(), self.csrf(tok)):
                    raise web.HTTPForbidden(text="Сессия устарела")
            part = await reader.next()
        if part is None or not part.filename:
            return _upload_reply(request, False, "Файл не выбран")
        ext = Path(part.filename).suffix.lower()
        if ext not in VIDEO_EXT:
            return _upload_reply(request, False, "Нужен видеофайл: mp4, mov, m4v или webm")
        self.files.mkdir(exist_ok=True)
        name = f"video-{int(n)}-{time.strftime('%Y%m%d-%H%M%S')}{ext}"
        tmp = self.files / f".upload-{secrets.token_hex(6)}"
        size = 0
        try:
            with open(tmp, "wb") as f:
                while True:
                    chunk = await part.read_chunk(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_VIDEO:
                        raise ValueError("Файл больше 4 ГБ")
                    f.write(chunk)
            if size == 0:
                raise ValueError("Пустой файл")
            os.replace(tmp, self.files / name)
        except Exception as e:
            tmp.unlink(missing_ok=True)
            return _upload_reply(request, False, f"Не загружено: {e}")
        old = new["practices"][i].get("video_file")
        new["practices"][i]["video_file"] = name
        self.write_data(new)
        if old and old != name and old.startswith("video-") and (self.files / old).exists():
            (self.files / old).unlink()
        return _upload_reply(request, True, f"Готово: {size / 1024 ** 2:.0f} МБ")


def _q(s):
    from urllib.parse import quote
    return quote(s)


def _upload_reply(request, ok, text):
    if request.headers.get("X-Requested-With") == "fetch":
        return web.json_response({"ok": ok, "text": text}, status=200 if ok else 400)
    raise web.HTTPFound("/admin?ok=video#videos" if ok else "/admin?err=" + _q(text) + "#videos")


def login_html(err=""):
    e = f'<p class="flash bad">{E(err)}</p>' if err else ""
    return (f'<main class="login"><h1>Админка «Целостность»</h1>{e}<form method="post" action="/admin/login">'
            f'<label>Пароль<input type="password" name="password" autocomplete="current-password" required autofocus></label>'
            f'<button class="btn">Войти</button></form></main>')


def texts_html(C):
    groups, order = {}, []
    for path, val, kind in walk_fields(C):
        g = path[0]
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append((path, val, kind))
    out = []
    for g in order:
        title = LABELS.get("footer_block") if g == "footer" else LABELS.get(g, g)
        out.append(f'<details class="group"{" open" if g in ("site", "home") else ""}><summary>{E(title)}</summary>')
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
        out.append("</details>")
    return "".join(out)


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


def setup(app, C, here, secret, client_ip):
    a = Admin(C, Path(here), secret, client_ip)
    app.add_routes([
        web.get("/admin", a.dashboard), web.get("/admin/login", a.login_get), web.post("/admin/login", a.login_post),
        web.get("/admin/logout", a.logout), web.post("/admin/texts", a.save_texts), web.get("/admin/raw", a.raw_get),
        web.post("/admin/raw", a.raw_post), web.post("/admin/youtube", a.youtube), web.post("/admin/video", a.upload),
    ])
    return a


CSS = """
*{box-sizing:border-box}body{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f6f4fb;color:#231c33}
header{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;align-items:center;
padding:12px 20px;background:#5b3d9b;color:#fff}header nav{display:flex;flex-wrap:wrap;gap:16px}header a{color:#fff}
main{max-width:860px;margin:0 auto;padding:20px}h2{margin:28px 0 8px}h3{margin:0 0 6px}h4{margin:22px 0 6px;color:#5b3d9b}
.muted{color:#6b6480;font-size:14px}.card,.group{background:#fff;border:1px solid #e3ddf0;border-radius:12px;padding:16px;margin:12px 0}
.group summary{font-weight:600;font-size:18px;cursor:pointer}label{display:block;margin:10px 0;font-size:14px;color:#4a4260}
input,textarea{display:block;width:100%;margin-top:4px;padding:9px 11px;font:inherit;color:#231c33;border:1px solid #cfc6e2;border-radius:8px;background:#fff}
textarea{resize:vertical}.raw{min-height:70vh;font:13px/1.45 ui-monospace,Menlo,monospace}
.btn{display:inline-block;padding:10px 18px;border:0;border-radius:8px;background:#5b3d9b;color:#fff;font:inherit;cursor:pointer}
.btn.ghost{background:#fff;color:#5b3d9b;border:1px solid #5b3d9b}.btn:disabled{opacity:.5}
.savebar{position:sticky;bottom:0;display:flex;gap:14px;align-items:center;padding:12px 0;background:#f6f4fb;font-size:14px;color:#6b6480}
.flash{padding:10px 14px;border-radius:8px}.ok{background:#e4f6ec;color:#155c35}.bad{background:#fde8e8;color:#8a1c1c}
.upload,.yt{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin-top:10px}.upload label,.yt label{flex:1;min-width:220px;margin:0}
progress{width:100%;height:10px}.status{font-size:14px}.login{max-width:380px;margin:12vh auto}
@media (prefers-color-scheme:dark){body{background:#17131f;color:#ece8f5}.card,.group{background:#211b2d;border-color:#352c47}
input,textarea{background:#17131f;color:#ece8f5;border-color:#433859}.savebar{background:#17131f}.muted,label{color:#b2a9c8}h4{color:#b79cf0}}
"""


if __name__ == "__main__" and sys.argv[1:] == ["setpass"]:
    here = Path(__file__).parent
    pw = "-".join(secrets.token_hex(2) for _ in range(4))
    set_env(here / ".env", "ADMIN_PASSWORD_HASH", hash_password(pw))
    print("ADMIN PASSWORD:", pw)
    print("Перезапусти платформу: systemctl restart pasha-platform")
