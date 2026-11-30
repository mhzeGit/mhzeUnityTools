#!/usr/bin/env python3
"""Steam Store: agents edit a game's Steamworks pages (store page text, screenshots, tags, graphics) in a real Chrome that
stays logged in, so a person logs in once and never again.

  steamstore.py setup --app 3739690 --name "My Game"   first time: a dedicated Chrome opens on the Steam login; log in with
                                                       "Remember me" ticked (and Steam Guard) - it waits until you have
  steamstore.py status                                 browser running? logged in? which apps, which page is open
  steamstore.py open [PAGE|URL] [--app ID|NAME]        start the browser if needed and go there (pages: steamstore.py pages)
  steamstore.py snapshot [--all] [--text] [--grep RE]  the page's fields, buttons and links as numbered refs, with values
  steamstore.py read REF                               one field's full value (REF = snapshot number or Playwright selector)
  steamstore.py fill REF (--text TEXT | --file PATH)   replace a field's value (types it like a person: input events fire)
  steamstore.py paste REF (--text T | --file F) [--bbcode]  replace a rich text editor's content (About This Game) by a
                                                       paste; --bbcode turns Steam BBCode into formatting first
  steamstore.py select REF VALUE | check REF | uncheck REF
  steamstore.py click REF [--wait S] [--allow-publish] a click; Publish, Revert, release, submit need --allow-publish
  steamstore.py upload REF FILE [FILE ...]             give files to a file input (screenshots, capsules, trailers)
  steamstore.py backup [--label L]                     save every field of the open page (hidden languages too) to JSON
  steamstore.py shot [--out PNG] [--full]              screenshot of the open page, to look at
  steamstore.py eval JS                                run JavaScript in the page and print the result (last resort)
  steamstore.py page add NAME URL | page rm NAME       remember a Steamworks page ({app} is the app id)
  steamstore.py close                                  close the browser (the login is kept in the profile)

Everything lives in ~/.agentic-tools/steamstore/ (AGENTIC_TOOLS_HOME moves it): the Chrome profile with the login (never
copy or commit it), config.json (apps, pages, port), backups/ and shots/. The browser is a normal Chrome window with its own
profile, driven over the DevTools port; a person can watch it and take over at any time. Saving a draft is fine; going live
(Publish) is the person's decision. Skill: steam-store. Installed from the Agentic Tools package
(Install~/files/tools/steamstore): change it there.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("AGENTIC_TOOLS_HOME") or Path.home() / ".agentic-tools") / "steamstore"
PROFILE = HOME / "chrome-profile"
CONFIG = HOME / "config.json"
DEFAULT_PORT = 9227
PARTNER = "https://partner.steamgames.com"
LOGIN_COOKIE = "steamLoginSecure"

# Pages every Steamworks app has. {app} is the app id. Add more with `page add`; the skill's reference lists what each holds.
EDIT = PARTNER + "/admin/game/editbyappid/{app}?activetab="
BUILTIN_PAGES = {
    "home": PARTNER + "/home",
    "landing": PARTNER + "/apps/landing/{app}",
    "store": EDIT + "tab_basic",
    "description": EDIT + "tab_description",
    "tags": EDIT + "tab_basic#genre_form",
    "sysreqs": EDIT + "tab_basic#SysReqs",
    "screenshots": EDIT + "tab_graphicalassets&subtab=screenshots",
    "capsules": EDIT + "tab_graphicalassets&subtab=store",
    "library": EDIT + "tab_graphicalassets&subtab=library",
    "trailers": EDIT + "tab_movies",
    "localization": EDIT + "tab_localization",
    "publish": EDIT + "tab_publish",
    "traffic": PARTNER + "/apps/navtrafficstats/{app}",
    "store-live": "https://store.steampowered.com/app/{app}",
}

# A click on one of these goes live for every visitor: only with --allow-publish (the person asked for it in this request).
LIVE_WORDS = re.compile(r"(publish|release|revert|submit\b.*\breview|go live|make live|set live)", re.I)
GUARD_NOTE = ("goes live for everyone or throws away saved work (Publish, Revert). Only do it when the person asked for "
              "exactly that in this request, then add --allow-publish.")


class Fail(Exception):
    pass


# ------------------------------------------------------------------ config


def load_config():
    if CONFIG.exists():
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except ValueError as e:
            raise Fail("config.json is broken (%s): %s" % (e, CONFIG))
    return {"apps": {}, "default": None, "pages": {}, "port": DEFAULT_PORT}


def save_config(cfg):
    HOME.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def resolve_app(cfg, want):
    apps = cfg.get("apps", {})
    if want:
        if str(want).isdigit():
            return str(want)
        for app_id, name in apps.items():
            if name.lower() == str(want).lower():
                return app_id
        raise Fail("unknown app %r (known: %s); add it with: setup --app ID --name NAME" % (want, ", ".join(
            "%s=%s" % (k, v) for k, v in apps.items()) or "none"))
    if os.environ.get("STEAM_APP_ID"):
        return os.environ["STEAM_APP_ID"]
    if cfg.get("default"):
        return str(cfg["default"])
    if len(apps) == 1:
        return next(iter(apps))
    raise Fail("which app? pass --app ID (known: %s)" % (", ".join(apps) or "none; run setup first"))


def page_url(cfg, name_or_url, app):
    if re.match(r"https?://", name_or_url):
        return name_or_url
    pages = dict(BUILTIN_PAGES)
    pages.update(cfg.get("pages", {}))
    if name_or_url not in pages:
        raise Fail("unknown page %r (pages: %s, or a full URL)" % (name_or_url, ", ".join(sorted(pages))))
    url = pages[name_or_url]
    if "{app}" in url:
        if not app:
            raise Fail("page %r needs an app (--app)" % name_or_url)
        url = url.replace("{app}", app)
    return url


# ------------------------------------------------------------------ browser


def find_chrome():
    env = os.environ.get("STEAMSTORE_CHROME")
    if env and Path(env).exists():
        return env
    candidates = []
    if os.name == "nt":
        for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(Path(base) / "Google/Chrome/Application/chrome.exe")
        for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES")):
            if base:
                candidates.append(Path(base) / "Microsoft/Edge/Application/msedge.exe")
    elif sys.platform == "darwin":
        candidates += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                       Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    for c in candidates:
        if c.exists():
            return str(c)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    raise Fail("no Chrome or Edge found; install Chrome or set STEAMSTORE_CHROME to the browser executable")


def devtools_up(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def start_browser(cfg, url=None):
    port = int(cfg.get("port") or DEFAULT_PORT)
    if devtools_up(port):
        return port, False
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [find_chrome(), "--user-data-dir=%s" % PROFILE, "--remote-debugging-port=%d" % port,
            "--remote-allow-origins=http://127.0.0.1:%d" % port, "--no-first-run", "--no-default-browser-check",
            "--disable-features=ChromeWhatsNewUI", url or (PARTNER + "/home")]
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)
    deadline = time.time() + 30
    while time.time() < deadline:
        if devtools_up(port):
            time.sleep(1.0)
            return port, True
        time.sleep(0.4)
    raise Fail("the browser did not open its DevTools port %d within 30 s (another program on that port? set \"port\" in %s)"
               % (port, CONFIG))


class Session:
    """A connection to the running browser for one command. Leaving it never closes the browser."""

    def __init__(self, cfg, url_if_starting=None):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise Fail("Playwright for Python is missing: pip install playwright (no browser download needed)")
        self.port, self.started = start_browser(cfg, url_if_starting)
        self._pw = sync_playwright().start()
        try:
            self.browser = self._pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % self.port, timeout=20000)
        except Exception:
            self._pw.stop()
            raise
        self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()

    def page(self):
        pages = [p for p in self.context.pages if not p.url.startswith(("devtools://", "chrome-extension://"))]
        steam = [p for p in pages if re.search(r"steam(games|powered|community)\.com", p.url)]
        pick = (steam or pages or [None])[-1]
        if pick is None:
            pick = self.context.new_page()
        return pick

    def logged_in(self):
        return any(c["name"] == LOGIN_COOKIE and c.get("value") for c in self.context.cookies(PARTNER))

    def close(self):
        try:
            self._pw.stop()  # drops the connection only; the browser keeps running
        except Exception:
            pass


# ------------------------------------------------------------------ the page: refs, values

SNAPSHOT_JS = r"""
([all, maxValue]) => {
  const out = [];
  const visible = el => {
    if (el.type === 'file') return true;  // file inputs are usually hidden behind a styled button
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none') return false;
    return el.getClientRects().length > 0;
  };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const labelOf = el => {
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return l.innerText; }
    const wrap = el.closest('label'); if (wrap && wrap.innerText) return wrap.innerText;
    if (el.placeholder) return el.placeholder;
    if (el.title) return el.title;
    // nearest text before it: a heading or label-ish element in the same block
    let n = el, hops = 0;
    while (n && hops < 4) {
      let p = n.previousElementSibling;
      while (p) { const t = clean(p.innerText); if (t && t.length < 120) return t; p = p.previousElementSibling; }
      n = n.parentElement; hops++;
    }
    return '';
  };
  const sel = 'input:not([type=hidden]), textarea, select, button, a[href], [role=button], [role=tab], [contenteditable=true], [onclick]';
  let i = 0;
  document.querySelectorAll('[data-ss-ref]').forEach(e => e.removeAttribute('data-ss-ref'));
  for (const el of document.querySelectorAll(sel)) {
    const vis = visible(el);
    if (!all && !vis) continue;
    i++;
    el.setAttribute('data-ss-ref', String(i));
    const tag = el.tagName.toLowerCase();
    const type = el.type || el.getAttribute('role') || '';
    let value = null;
    if (tag === 'textarea' || (tag === 'input' && !['checkbox', 'radio', 'file', 'button', 'submit'].includes(type))) value = el.value;
    else if (tag === 'select') value = el.options[el.selectedIndex] ? el.options[el.selectedIndex].text : '';
    else if (el.isContentEditable) value = el.innerText;
    const text = ['button', 'a'].includes(tag) || ['button', 'tab', 'submit'].includes(type) ? clean(el.innerText || el.value) : '';
    out.push({
      ref: i, tag, type, vis,
      name: el.getAttribute('name') || '',
      id: el.id || '',
      label: clean(labelOf(el)).slice(0, 80),
      text: text.slice(0, 80),
      href: tag === 'a' ? el.getAttribute('href') : '',
      checked: ['checkbox', 'radio'].includes(type) ? el.checked : null,
      disabled: !!el.disabled,
      length: value === null ? null : value.length,
      value: value === null ? null : clean(value).slice(0, maxValue),
    });
  }
  return { url: location.href, title: document.title, items: out };
}
"""

BACKUP_JS = r"""
() => {
  const fields = [];
  for (const el of document.querySelectorAll('input:not([type=button]):not([type=submit]):not([type=file]), textarea, select')) {
    const key = el.name || el.id;
    if (!key) continue;
    let value = el.value;
    if (['checkbox', 'radio'].includes(el.type)) value = el.checked;
    fields.push({ key, tag: el.tagName.toLowerCase(), type: el.type || '', value });
  }
  return { url: location.href, title: document.title, fields };
}
"""


def target(page, ref):
    ref = str(ref)
    if ref.isdigit():
        loc = page.locator('[data-ss-ref="%s"]' % ref)
        if loc.count() == 0:
            raise Fail("ref %s is not on the page any more (it changed or navigated): run snapshot again" % ref)
        return loc.first
    return page.locator(ref).first


def describe(page, loc):
    return loc.evaluate("""el => {
      const f = el.closest('form');
      return [el.innerText, el.value, el.getAttribute('aria-label'), el.title, el.getAttribute('onclick'),
              el.getAttribute('href'), el.getAttribute('formaction'), el.type === 'submit' && f ? f.getAttribute('action') : '']
        .filter(Boolean).join(' | ').trim();
    }""")


def wait_settled(page, seconds=0.0):
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    if seconds:
        page.wait_for_timeout(int(seconds * 1000))


def show_login_form(page):
    """The partner site first shows a 'Sign in to Steamworks' panel; press its Sign in so the account fields show."""
    try:
        page.wait_for_timeout(1500)
        if page.locator("input[type=password]:visible").count() == 0:
            button = page.locator("#login_btn_signin")
            if button.count() and button.first.is_visible():
                button.first.click(timeout=5000)
                page.wait_for_timeout(1500)
    except Exception:
        pass  # the person can press it themselves


# ------------------------------------------------------------------ commands


def cmd_setup(args, cfg):
    if args.app:
        if not str(args.app).isdigit():
            raise Fail("--app is the numeric Steam app id")
        cfg.setdefault("apps", {})[str(args.app)] = args.name or cfg.get("apps", {}).get(str(args.app)) or str(args.app)
        if not cfg.get("default") or args.default:
            cfg["default"] = str(args.app)
    cfg.setdefault("pages", {})
    cfg.setdefault("port", DEFAULT_PORT)
    save_config(cfg)
    try:  # a copy beside the profile, so agents can run it from any folder
        if Path(__file__).resolve() != (HOME / "steamstore.py").resolve():
            shutil.copy2(__file__, HOME / "steamstore.py")
    except OSError:
        pass
    s = Session(cfg, PARTNER + "/home")
    try:
        page = s.page()
        if s.logged_in():
            print("Already logged in. Profile: %s" % PROFILE)
            return 0
        if "partner.steamgames.com" not in page.url:
            page.goto(PARTNER + "/home")
        page.bring_to_front()
        show_login_form(page)
        print("A Chrome window is open on the Steam login. Log in there, tick 'Remember me', confirm Steam Guard.")
        print("Waiting up to %d s ..." % args.wait, flush=True)
        deadline = time.time() + args.wait
        while time.time() < deadline:
            if s.logged_in():
                print("Logged in. The login is kept in %s; nobody needs to log in again until Steam ends the session." % PROFILE)
                return 0
            time.sleep(3)
        print("Not logged in yet. Run setup again when ready (the window stays open).")
        return 3
    finally:
        s.close()


def cmd_status(args, cfg):
    port = int(cfg.get("port") or DEFAULT_PORT)
    info = {"home": str(HOME), "apps": cfg.get("apps", {}), "default": cfg.get("default"),
            "browser": bool(devtools_up(port)), "port": port, "profile_exists": PROFILE.exists()}
    if info["browser"]:
        s = Session(cfg)
        try:
            info["logged_in"] = s.logged_in()
            info["tabs"] = [p.url for p in s.context.pages]
        finally:
            s.close()
    print(json.dumps(info, indent=2))
    return 0


def cmd_open(args, cfg):
    app = resolve_app(cfg, args.app) if (args.app or "{app}" in (dict(BUILTIN_PAGES, **cfg.get("pages", {})).get(args.page, ""))) else None
    url = page_url(cfg, args.page, app)
    s = Session(cfg, url)
    try:
        page = s.page()
        if not s.started or page.url.rstrip("/") != url.rstrip("/"):
            if args.new_tab:
                page = s.context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        wait_settled(page, args.wait)
        page.bring_to_front()
        if not s.logged_in() or re.search(r"/login|openid", page.url):
            show_login_form(page)
            print("NOT LOGGED IN: the window shows the Steam login. Ask the person to log in there (Remember me), then retry.")
            return 3
        print(json.dumps({"url": page.url, "title": page.title()}))
        return 0
    finally:
        s.close()


def cmd_snapshot(args, cfg):
    s = Session(cfg)
    try:
        page = s.page()
        data = page.evaluate(SNAPSHOT_JS, [args.all, args.width])
        rx = re.compile(args.grep, re.I) if args.grep else None
        print("%s\n%s" % (data["title"], data["url"]))
        for it in data["items"]:
            bits = ["[%d]" % it["ref"], it["tag"] + ("/" + it["type"] if it["type"] and it["type"] != it["tag"] else "")]
            if it["name"]:
                bits.append("name=" + it["name"])
            if it["id"] and not re.search(r"[^\w-]", it["id"]):
                bits.append("#" + it["id"])
            if it["label"]:
                bits.append('label="%s"' % it["label"])
            if it["text"]:
                bits.append('"%s"' % it["text"])
            if it["href"] and not it["text"]:
                bits.append("href=" + it["href"][:80])
            if it["checked"] is not None:
                bits.append("checked" if it["checked"] else "unchecked")
            if it["disabled"]:
                bits.append("disabled")
            if not it["vis"]:
                bits.append("hidden")
            if it["value"] is not None:
                bits.append('(%d chars) "%s%s"' % (it["length"], it["value"], "..." if it["length"] > args.width else ""))
            line = " ".join(bits)
            if rx and not rx.search(line):
                continue
            print(line)
        if args.text:
            body = page.evaluate("() => document.body.innerText")
            print("\n--- visible text ---\n" + re.sub(r"\n{3,}", "\n\n", body)[: args.text_limit])
        return 0
    finally:
        s.close()


def cmd_read(args, cfg):
    s = Session(cfg)
    try:
        loc = target(s.page(), args.ref)
        value = loc.evaluate("el => el.isContentEditable ? el.innerText : (el.value !== undefined ? el.value : el.innerText)")
        if args.out:
            Path(args.out).write_text(value, encoding="utf-8")
            print("wrote %d chars to %s" % (len(value), args.out))
        else:
            sys.stdout.write(value + ("\n" if not value.endswith("\n") else ""))
        return 0
    finally:
        s.close()


def cmd_fill(args, cfg):
    if (args.text is None) == (args.file is None):
        raise Fail("give exactly one of --text or --file")
    text = args.text if args.text is not None else Path(args.file).read_text(encoding="utf-8")
    text = text.replace("\r\n", "\n")
    s = Session(cfg)
    try:
        page = s.page()
        loc = target(page, args.ref)
        loc.scroll_into_view_if_needed(timeout=5000)
        if loc.evaluate("el => el.isContentEditable"):
            loc.click()
            page.keyboard.press("Control+A")
            page.keyboard.insert_text(text)
        else:
            loc.fill(text, timeout=10000)
        got = loc.evaluate("el => el.isContentEditable ? el.innerText : el.value").replace("\r\n", "\n")
        ok = got.strip() == text.strip()
        print(json.dumps({"ok": ok, "chars": len(got), "expected": len(text)}))
        return 0 if ok else 1
    finally:
        s.close()


def bbcode_to_html(text):
    """Steam BBCode to the HTML a rich text editor accepts on paste (h1-h3, b, i, u, strike, list, olist, url, img, p)."""
    import html as htmllib
    t = htmllib.escape(text.replace("\r\n", "\n"), quote=False)
    simple = {"h1": "h1", "h2": "h2", "h3": "h3", "b": "b", "i": "i", "u": "u", "strike": "s", "p": "p",
              "list": "ul", "olist": "ol", "quote": "blockquote", "code": "pre"}
    for bb, tag in simple.items():
        t = re.sub(r"\[%s\]" % bb, "<%s>" % tag, t, flags=re.I)
        t = re.sub(r"\[/%s\]" % bb, "</%s>" % tag, t, flags=re.I)
    t = re.sub(r"\[url=([^\]]+)\]", lambda m: '<a href="%s">' % m.group(1), t, flags=re.I)
    t = re.sub(r"\[/url\]", "</a>", t, flags=re.I)
    t = re.sub(r"\[img\](.*?)\[/img\]", r'<img src="\1">', t, flags=re.I | re.S)
    t = re.sub(r"\[\*\]\s*(.*?)(?=\[\*\]|</ul>|</ol>)", lambda m: "<li>%s</li>" % m.group(1).strip(), t, flags=re.S)
    # plain lines outside block tags become paragraphs; blank lines only separate
    blocks = r"</?(h1|h2|h3|ul|ol|li|p|blockquote|pre)>"
    out = []
    for line in t.split("\n"):
        s = line.strip()
        if not s:
            continue
        starts = re.match(r"^<(h1|h2|h3|ul|ol|li|p|blockquote|pre|/ul|/ol|/p|/blockquote|/pre)\b", s)
        out.append(s if starts or re.fullmatch(r"(%s\s*)+" % blocks, s) else "<p>%s</p>" % s)
    return "".join(out)


PASTE_JS = r"""
(el, [html, text]) => {
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/html', html);
  dt.setData('text/plain', text);
  el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
  return true;
}
"""


def cmd_paste(args, cfg):
    if (args.text is None) == (args.file is None):
        raise Fail("give exactly one of --text or --file")
    text = args.text if args.text is not None else Path(args.file).read_text(encoding="utf-8")
    text = text.replace("\r\n", "\n")
    html = bbcode_to_html(text) if args.bbcode else (text if args.html else
                                                     "".join("<p>%s</p>" % l for l in text.split("\n") if l.strip()))
    s = Session(cfg)
    try:
        page = s.page()
        loc = target(page, args.ref)
        loc.scroll_into_view_if_needed(timeout=5000)
        loc.click(timeout=5000)
        page.keyboard.press("Control+A")
        page.keyboard.press("Delete")
        page.wait_for_timeout(300)
        loc.evaluate(PASTE_JS, [html, text])
        page.wait_for_timeout(800)
        got = loc.evaluate("el => el.innerText")
        print(json.dumps({"pasted_html_chars": len(html), "editor_text_chars": len(got), "starts": got[:80]},
                         ensure_ascii=False))
        return 0
    finally:
        s.close()


def cmd_select(args, cfg):
    s = Session(cfg)
    try:
        loc = target(s.page(), args.ref)
        try:
            loc.select_option(label=args.value, timeout=5000)
        except Exception:
            loc.select_option(value=args.value, timeout=5000)
        print("selected %s" % args.value)
        return 0
    finally:
        s.close()


def cmd_check(args, cfg, on):
    s = Session(cfg)
    try:
        loc = target(s.page(), args.ref)
        loc.set_checked(on, timeout=5000)
        print("checked" if on else "unchecked")
        return 0
    finally:
        s.close()


def cmd_click(args, cfg):
    s = Session(cfg)
    try:
        page = s.page()
        loc = target(page, args.ref)
        what = describe(page, loc)
        if LIVE_WORDS.search(what or "") and not args.allow_publish:
            raise Fail("%r %s" % (what[:60], GUARD_NOTE))
        loc.scroll_into_view_if_needed(timeout=5000)
        loc.click(timeout=10000)
        wait_settled(page, args.wait)
        print(json.dumps({"clicked": (what or "")[:80], "url": page.url}))
        return 0
    finally:
        s.close()


def cmd_upload(args, cfg):
    files = [str(Path(f).resolve()) for f in args.files]
    for f in files:
        if not Path(f).is_file():
            raise Fail("no such file: %s" % f)
    s = Session(cfg)
    try:
        page = s.page()
        loc = target(page, args.ref)
        loc.set_input_files(files, timeout=10000)
        wait_settled(page, args.wait)
        print(json.dumps({"uploaded": len(files)}))
        return 0
    finally:
        s.close()


def cmd_backup(args, cfg):
    s = Session(cfg)
    try:
        page = s.page()
        data = page.evaluate(BACKUP_JS)
        data["saved"] = datetime.datetime.now().isoformat(timespec="seconds")
        m = re.search(r"/(\d{4,})", data["url"])
        folder = HOME / "backups" / (m.group(1) if m else "other")
        folder.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", (args.label or page.url.split("?")[0].rstrip("/").split("/")[-2]).lower()).strip("-")
        out = folder / ("%s_%s.json" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), slug or "page"))
        out.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        print("%d fields saved to %s" % (len(data["fields"]), out))
        return 0
    finally:
        s.close()


def cmd_shot(args, cfg):
    s = Session(cfg)
    try:
        page = s.page()
        out = Path(args.out) if args.out else HOME / "shots" / (datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".png")
        out.parent.mkdir(parents=True, exist_ok=True)
        if args.ref:
            target(page, args.ref).screenshot(path=str(out))
        else:
            page.screenshot(path=str(out), full_page=args.full)
        print(out)
        return 0
    finally:
        s.close()


def cmd_eval(args, cfg):
    s = Session(cfg)
    try:
        if LIVE_WORDS.search(args.js) and not args.allow_publish:
            raise Fail("this script mentions publish/revert/release: it %s" % GUARD_NOTE)
        result = s.page().evaluate(args.js)
        print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
        return 0
    finally:
        s.close()


def cmd_pages(args, cfg):
    pages = dict(BUILTIN_PAGES)
    pages.update(cfg.get("pages", {}))
    for k in sorted(pages):
        print("%-12s %s%s" % (k, pages[k], "" if k in BUILTIN_PAGES and k not in cfg.get("pages", {}) else "  (config)"))
    return 0


def cmd_page(args, cfg):
    cfg.setdefault("pages", {})
    if args.action == "add":
        if not args.url:
            raise Fail("page add NAME URL")
        cfg["pages"][args.name] = args.url
    else:
        cfg["pages"].pop(args.name, None)
    save_config(cfg)
    print("ok")
    return 0


def cmd_close(args, cfg):
    port = int(cfg.get("port") or DEFAULT_PORT)
    if not devtools_up(port):
        print("not running")
        return 0
    s = Session(cfg)
    try:
        cdp = s.browser.new_browser_cdp_session()
        try:
            cdp.send("Browser.close")
        except Exception:
            pass
    finally:
        s.close()
    print("closed")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="steamstore.py", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("setup")
    p.add_argument("--app")
    p.add_argument("--name")
    p.add_argument("--default", action="store_true", help="make this app the default")
    p.add_argument("--wait", type=int, default=600, help="seconds to wait for the login")
    sub.add_parser("status")
    p = sub.add_parser("open")
    p.add_argument("page", nargs="?", default="landing")
    p.add_argument("--app")
    p.add_argument("--new-tab", action="store_true")
    p.add_argument("--wait", type=float, default=1.5)
    p = sub.add_parser("snapshot")
    p.add_argument("--all", action="store_true", help="hidden fields too (other languages, closed tabs)")
    p.add_argument("--text", action="store_true", help="also print the visible text")
    p.add_argument("--text-limit", type=int, default=6000)
    p.add_argument("--grep", help="only lines matching this regex")
    p.add_argument("--width", type=int, default=100, help="value characters to show")
    p = sub.add_parser("read")
    p.add_argument("ref")
    p.add_argument("--out")
    p = sub.add_parser("fill")
    p.add_argument("ref")
    p.add_argument("--text")
    p.add_argument("--file")
    p = sub.add_parser("paste")
    p.add_argument("ref")
    p.add_argument("--text")
    p.add_argument("--file")
    p.add_argument("--bbcode", action="store_true", help="the text is Steam BBCode: convert it to formatted text")
    p.add_argument("--html", action="store_true", help="the text is HTML already")
    p = sub.add_parser("select")
    p.add_argument("ref")
    p.add_argument("value")
    for name in ("check", "uncheck"):
        sub.add_parser(name).add_argument("ref")
    p = sub.add_parser("click")
    p.add_argument("ref")
    p.add_argument("--wait", type=float, default=1.0)
    p.add_argument("--allow-publish", action="store_true")
    p = sub.add_parser("upload")
    p.add_argument("ref")
    p.add_argument("files", nargs="+")
    p.add_argument("--wait", type=float, default=2.0)
    p = sub.add_parser("backup")
    p.add_argument("--label")
    p = sub.add_parser("shot")
    p.add_argument("--out")
    p.add_argument("--full", action="store_true")
    p.add_argument("--ref", help="only this element")
    p = sub.add_parser("eval")
    p.add_argument("js")
    p.add_argument("--allow-publish", action="store_true")
    sub.add_parser("pages")
    p = sub.add_parser("page")
    p.add_argument("action", choices=["add", "rm"])
    p.add_argument("name")
    p.add_argument("url", nargs="?")
    sub.add_parser("close")

    args = ap.parse_args(argv)
    try:
        cfg = load_config()
        handler = {
            "setup": cmd_setup, "status": cmd_status, "open": cmd_open, "snapshot": cmd_snapshot, "read": cmd_read,
            "fill": cmd_fill, "paste": cmd_paste, "select": cmd_select, "click": cmd_click, "upload": cmd_upload, "backup": cmd_backup,
            "shot": cmd_shot, "eval": cmd_eval, "pages": cmd_pages, "page": cmd_page, "close": cmd_close,
            "check": lambda a, c: cmd_check(a, c, True), "uncheck": lambda a, c: cmd_check(a, c, False),
        }[args.cmd]
        return handler(args, cfg)
    except Fail as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    except Exception as e:  # Playwright timeouts and the like: the first lines say what went wrong
        if type(e).__module__.startswith("playwright"):
            lines = str(e).strip().splitlines()
            print("ERROR: %s" % "\n  ".join(lines[:4]), file=sys.stderr)
            print("(snapshot again: the page may have changed, or the element is behind a dialog)", file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
