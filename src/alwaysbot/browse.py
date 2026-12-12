"""Le bot navigue sur le web dans son environnement. L'humain voit et intervient.

Chaque agent a sa session dans agents/<id>/web. Il ouvre une page, suit un lien,
lit, cherche, ou remplit un champ. L'humain voit l'adresse, le texte lisible et
l'historique, puis peut prendre la main, corriger, arrêter et la rendre.

Il n'y a pas de navigateur graphique : la lecture du HTML suffit, et l'interface
le dit. Les adresses internes sont refusées. Les cookies, les mots de passe et
les jetons n'apparaissent ni dans la vue, ni dans l'historique, ni sur le disque.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from alwaysbot.datalock import hold
from alwaysbot.journal import when_label
from alwaysbot.linux_env import safe_id
from alwaysbot.tools import redact

BACKEND = "lecture"
LIMITS = (
    "Vue lisible : le texte, les liens et les champs. "
    "Il n'y a pas de navigateur graphique ici, donc une page qui ne s'affiche qu'avec JavaScript peut rester vide. "
    "Les adresses internes et privées sont refusées. "
    "Les cookies et les mots de passe ne sont pas gardés, et n'apparaissent ni dans la vue ni dans l'historique."
)
SEARCH_URL = "https://html.duckduckgo.com/html/"
WIKI_URL = "https://fr.wikipedia.org/w/index.php"
READABLE_LIMIT = 8000
MAX_BYTES = 1_000_000
MAX_LINKS = 40
MAX_FIELDS = 20
MAX_STEPS = 40
TIMEOUT = 12
ACTIONS = ("open", "follow", "read", "search", "fill", "take", "correct", "stop", "hand")

_BLOCK_V4 = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
)
_HOST_SUFFIX = (".local", ".localhost", ".internal", ".localdomain", ".home.arpa", ".onion")
_SENSITIVE = re.compile(r"(?i)(token|key|password|passwd|secret|auth|cookie|session|credential|signature)")
_PASSWORD = re.compile(r"(?i)\b(?:mot de passe|password|passwd)\b\s*[:=]\s*\S+")
_LONG = re.compile(r"(?<![A-Za-z0-9_./-])[A-Za-z0-9_\-]{40,}(?![A-Za-z0-9_\-])")
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
_BLOCK_TAGS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "br", "ul", "ol", "table"}
_HELD = ("L'humain a pris la main.", "Le bot a la main. Prends-la pour naviguer.", "Navigation arrêtée.")


def _search_blocked(state: dict) -> bool:
    """DuckDuckGo sometimes answers bots with a challenge instead of results."""
    text = (str(state.get("title") or "") + " " + str(state.get("readable") or "")).lower()
    if "duckduckgo" not in str(state.get("url") or "").lower() and "duckduckgo" not in text:
        return False
    return "bots use duckduckgo" in text or "complete the following challenge" in text


def redact_page(text: str, limit: int = READABLE_LIMIT) -> str:
    """Hide keys, passwords and long secrets in something a human or the model will see."""
    clean = redact(str(text or ""))
    clean = _PASSWORD.sub("•••", clean)
    clean = _LONG.sub("•••", clean)
    clean = clean.replace("\x00", "")
    if len(clean) > limit:
        clean = clean[: limit - 1].rstrip() + "…"
    return clean


def _looks_secret(value: str) -> bool:
    value = str(value or "")
    if _SENSITIVE.search(value) and len(value) >= 12:
        return True
    return bool(_LONG.search(value) or _PASSWORD.search(value))


def _sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE.search(str(key or "")))


def public_url(url: str) -> str:
    """The address shown to a human: no login, no token, no fragment."""
    text = str(url or "").strip()
    if not text or len(text) > 4000:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    clean = []
    for key, value in parse_qsl(parts.query, keep_blank_values=False):
        if _sensitive_key(key) or _looks_secret(value):
            clean.append((key, "•••"))
        else:
            clean.append((key, redact_page(value, 180)))
    query = urlencode(clean)
    host = parts.hostname
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    port = parts.port
    netloc = host
    if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        netloc += ":" + str(port)
    path = parts.path or "/"
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def _unwrap(ip: ipaddress.IPv4Address | ipaddress.IPv6Address):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _private_ip(raw: str) -> bool:
    try:
        ip = _unwrap(ipaddress.ip_address(str(raw).strip()))
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        return bool(
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified
        )
    if any(ip in network for network in _BLOCK_V4):
        return True
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _blocked_host(host: str) -> bool:
    name = str(host or "").strip().rstrip(".").lower()
    if not name or name in {"localhost", "metadata", "metadata.google.internal", "metadata.google.com"}:
        return True
    if name.endswith(_HOST_SUFFIX) or name.split(".")[0] in {"localhost", "metadata"}:
        return True
    if re.fullmatch(r"\d+", name):
        return True
    return False


def normalize_url(url: str) -> str:
    """Turn what the human typed into an http(s) address, or refuse it."""
    text = " ".join(str(url or "").split())
    if not text:
        raise ValueError("Indique une adresse.")
    if "://" not in text:
        text = "https://" + text
    if len(text) > 2000:
        raise ValueError("Cette adresse est trop longue.")
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise ValueError("Cette adresse n'est pas valable.") from exc
    if parts.username or parts.password:
        raise ValueError("Cette adresse contient un identifiant : refusée.")
    if parts.scheme not in ("http", "https"):
        raise ValueError("Seules les pages http et https sont ouvertes.")
    if not parts.hostname:
        raise ValueError("Il manque le nom de cette adresse.")
    return text


def resolve_public(host: str) -> list[str]:
    """IP addresses of a hostname. One private address refuses the whole name."""
    try:
        found = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError("Ce nom n'existe pas.") from exc
    ips = []
    for item in found:
        ip = item[4][0]
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise ValueError("Ce nom n'existe pas.")
    return ips


def ensure_public(url: str, resolve=None) -> str:
    """Refuse internal and private targets. Returns the normalized address."""
    text = normalize_url(url)
    parts = urlsplit(text)
    host = parts.hostname or ""
    if _blocked_host(host):
        raise ValueError("Cette adresse est interne ou privée : refusée.")
    try:
        literal = str(_unwrap(ipaddress.ip_address(host)))
    except ValueError:
        literal = ""
    if literal:
        if _private_ip(literal):
            raise ValueError("Cette adresse est interne ou privée : refusée.")
        return text
    lookup = resolve or resolve_public
    try:
        ips = list(lookup(host))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Ce nom n'existe pas.") from exc
    if not ips or any(_private_ip(ip) for ip in ips):
        raise ValueError("Cette adresse est interne ou privée : refusée.")
    return text


def _clean_text(parts: list[str], limit: int = READABLE_LIMIT) -> str:
    text = "".join(parts)
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return redact_page(text.strip(), limit)


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self._title = False
        self._skip = 0
        self.parts: list[str] = []
        self.links: list[dict] = []
        self._link = None
        self.forms: list[dict] = []
        self._form = None
        self._label_for = None
        self._label_parts: list[str] = []
        self.labels: dict[str, str] = {}
        self._field = None

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        attr = {str(key or "").lower(): value or "" for key, value in attrs}
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "title":
            self._title = True
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "label":
            self._label_for = attr.get("for") or ""
            self._label_parts = []
            return
        if tag == "form":
            self._form = {"action": attr.get("action") or "", "method": (attr.get("method") or "get").lower(), "fields": []}
            self.forms.append(self._form)
            return
        if tag == "a":
            self._link = {"href": attr.get("href") or "", "text": []}
            return
        if tag in ("input", "textarea", "select"):
            self._start_field(tag, attr)

    def _start_field(self, tag: str, attr: dict):
        kind = (attr.get("type") or ("textarea" if tag == "textarea" else "text")).lower()
        if kind in {"submit", "button", "image", "reset", "file"}:
            return
        form = self._form
        if form is None:
            form = {"action": "", "method": "get", "fields": []}
            self._form = form
            self.forms.append(form)
        secret = kind == "password" or _sensitive_key(attr.get("name") or "") or _sensitive_key(attr.get("aria-label") or "")
        field = {
            "name": attr.get("name") or "",
            "type": "password" if secret else kind,
            "value": "" if secret or kind == "hidden" else (attr.get("value") or ""),
            "hidden": kind == "hidden",
            "secret": secret or kind == "hidden",
            "label": attr.get("aria-label") or attr.get("placeholder") or "",
            "id": attr.get("id") or "",
        }
        # A hidden value is sent with the form, once, and never copied into the view or the file.
        if kind == "hidden":
            field["_submit"] = attr.get("value") or ""
        form["fields"].append(field)
        if tag == "textarea" and not secret:
            field["value"] = ""
            self._field = field

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
            return
        if self._skip:
            return
        if tag == "title":
            self._title = False
        elif tag == "a" and self._link is not None:
            self.links.append(self._link)
            self._link = None
        elif tag == "label" and self._label_for is not None:
            text = " ".join("".join(self._label_parts).split())
            if self._label_for and text:
                self.labels[self._label_for] = text
            self._label_for = None
        elif tag == "textarea":
            self._field = None
        elif tag == "form":
            self._form = None
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip or not data:
            return
        if self._title:
            self.title.append(data)
        if self._link is not None:
            self._link["text"].append(data)
        if self._label_for is not None:
            self._label_parts.append(data)
        if self._field is not None:
            self._field["value"] += data
            return
        self.parts.append(data)


def _absolute(base: str, href: str) -> str:
    href = str(href or "").strip()
    if not href or href.startswith(("#", "mailto:", "javascript:", "data:", "tel:")):
        return ""
    try:
        absolute = urljoin(base, href)
        parts = urlsplit(absolute)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def parse_document(html: str, base: str) -> dict:
    """Title, readable text, links and fields. Secrets in the text are masked."""
    parser = _Parser()
    try:
        parser.feed(str(html or ""))
        parser.close()
    except Exception:
        pass
    for form in parser.forms:
        for field in form["fields"]:
            label = parser.labels.get(field["id"]) or ""
            if label and not field["label"]:
                field["label"] = label
            if _sensitive_key(field["label"]) or _sensitive_key(field["name"]):
                field["secret"] = True
                field["type"] = "password"
                field["value"] = ""
            elif not field["secret"]:
                field["value"] = redact_page(field.get("value") or "", 180)
    links = []
    for item in parser.links:
        absolute = _absolute(base, item.get("href") or "")
        if not absolute:
            continue
        text = " ".join("".join(item.get("text") or []).split()) or public_url(absolute)
        links.append({"text": redact_page(text, 160), "url": absolute})
        if len(links) >= MAX_LINKS:
            break
    title = redact_page(" ".join("".join(parser.title).split()), 180)
    readable = _clean_text(parser.parts)
    if not readable:
        readable = "Pas de texte lisible sur cette page."
    return {"title": title, "readable": readable, "links": links, "forms": parser.forms}


def model_text(view: dict) -> str:
    """What the bot's model is allowed to read: the public page, never a secret field."""
    lines = []
    if view.get("title"):
        lines.append("titre: " + str(view["title"]))
    if view.get("url"):
        lines.append("url: " + str(view["url"]))
    if view.get("readable"):
        lines.append(str(view["readable"])[:3500])
    links = view.get("links") or []
    if links:
        lines.append("liens:")
        for link in links[:15]:
            lines.append(str(link.get("index")) + ". " + str(link.get("text") or "") + " — " + str(link.get("url") or ""))
    fields = view.get("fields") or []
    if fields:
        lines.append("champs:")
        for field in fields[:15]:
            label = field.get("label") or field.get("name") or "champ"
            hidden = " (masqué)" if field.get("secret") else ""
            lines.append(str(field.get("index")) + ". " + label + hidden)
    return "\n".join(lines) or "Page vide."


def _decode(data: bytes, content_type: str) -> str:
    charset = "utf-8"
    match = re.search(r"charset=([A-Za-z0-9._\-]+)", content_type or "", re.I)
    if match:
        charset = match.group(1)
    try:
        return data.decode(charset, "replace")
    except LookupError:
        return data.decode("utf-8", "replace")


class Web:
    """One browsing session per bot, shared by the bot and the human watching it."""

    def __init__(self, home: Path, fetch=None, resolve=None):
        self.home = Path(home)
        self._fetch = fetch
        self._resolve = resolve
        self._lock = threading.RLock()
        self._states: dict[str, dict] = {}
        self._pages: dict[str, dict] = {}
        self._gen: dict[str, int] = {}
        self._events: dict[str, threading.Event] = {}

    def _dir(self, bot_id: str) -> Path:
        folder = (self.home / "agents" / safe_id(bot_id) / "web").resolve()
        base = self.home.resolve()
        if folder != base and base not in folder.parents:
            raise ValueError("Le dossier web sort de l'environnement du bot.")
        return folder

    def _blank(self) -> dict:
        return {
            "control": "bot",
            "stopped": False,
            "url": "",
            "title": "",
            "readable": "",
            "links": [],
            "fields": [],
            "steps": [],
        }

    def _load_state(self, bot_id: str) -> dict:
        if bot_id in self._states:
            return self._states[bot_id]
        path = self._dir(bot_id) / "session.json"
        state = self._blank()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            state["control"] = "humain" if data.get("control") == "humain" else "bot"
            state["stopped"] = bool(data.get("stopped"))
            for key in ("url", "title", "readable"):
                state[key] = redact_page(str(data.get(key) or ""), READABLE_LIMIT if key == "readable" else 300)
            state["url"] = public_url(state["url"]) or state["url"]
            links = []
            for item in data.get("links") or []:
                if isinstance(item, dict) and len(links) < MAX_LINKS:
                    links.append({
                        "index": len(links) + 1,
                        "text": redact_page(str(item.get("text") or ""), 160),
                        "url": public_url(str(item.get("url") or "")),
                    })
            state["links"] = links
            fields = []
            for item in data.get("fields") or []:
                if isinstance(item, dict) and len(fields) < MAX_FIELDS:
                    secret = bool(item.get("secret"))
                    fields.append({
                        "index": len(fields) + 1,
                        "name": redact_page(str(item.get("name") or ""), 80),
                        "label": redact_page(str(item.get("label") or ""), 120),
                        "type": "password" if secret else redact_page(str(item.get("type") or "text"), 40),
                        "secret": secret,
                        "value": "" if secret else redact_page(str(item.get("value") or ""), 180),
                    })
            state["fields"] = fields
            steps = []
            for item in data.get("steps") or []:
                if isinstance(item, dict):
                    steps.append(self._public_step(item))
            state["steps"] = steps[-MAX_STEPS:]
        self._states[bot_id] = state
        return state

    def _public_step(self, item: dict) -> dict:
        return {
            "at": int(item.get("at") or 0),
            "when": redact_page(str(item.get("when") or ""), 40),
            "action": redact_page(str(item.get("action") or ""), 40),
            "by": "humain" if item.get("by") == "humain" else "bot",
            "url": public_url(str(item.get("url") or "")),
            "summary": redact_page(str(item.get("summary") or ""), 180),
            "ok": bool(item.get("ok", True)),
        }

    def _save(self, bot_id: str) -> None:
        state = self._states.get(bot_id) or self._blank()
        folder = self._dir(bot_id)
        with hold(self.home):
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "session.json"
            tmp = folder / "session.json.tmp"
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def view(self, bot_id: str) -> dict:
        bot_id = safe_id(bot_id)
        with self._lock:
            state = self._load_state(bot_id)
            return self._view_of(bot_id, state)

    def _view_of(self, bot_id: str, state: dict) -> dict:
        who = "Tu as la main" if state["control"] == "humain" else "Le bot a la main"
        if state["stopped"]:
            who = "Navigation arrêtée. " + who + "."
        return {
            "bot_id": bot_id,
            "backend": BACKEND,
            "limits": LIMITS,
            "control": state["control"],
            "control_label": who,
            "stopped": state["stopped"],
            "url": state["url"],
            "title": state["title"],
            "readable": state["readable"],
            "links": [dict(item) for item in state["links"]],
            "fields": [dict(item) for item in state["fields"]],
            "steps": [dict(item) for item in state["steps"]],
            "folder": "agents/" + bot_id + "/web",
        }

    def _note(self, bot_id: str, action: str, by: str, summary: str, url: str = "", ok: bool = True) -> None:
        import time
        state = self._load_state(bot_id)
        now = time.time()
        state["steps"].append(self._public_step({
            "at": int(now),
            "when": when_label(now),
            "action": action,
            "by": by,
            "url": public_url(url) if url else state.get("url") or "",
            "summary": summary,
            "ok": ok,
        }))
        state["steps"] = state["steps"][-MAX_STEPS:]

    def _gate(self, bot_id: str, by: str, watching: bool = False) -> dict:
        state = self._load_state(bot_id)
        if state["stopped"]:
            raise ValueError("Navigation arrêtée.")
        if watching and by == "humain":
            return state
        if by == "bot" and state["control"] != "bot":
            raise ValueError("L'humain a pris la main.")
        if by == "humain" and state["control"] != "humain":
            raise ValueError("Le bot a la main. Prends-la pour naviguer.")
        return state

    def _event(self, bot_id: str) -> threading.Event:
        event = self._events.get(bot_id)
        if event is None:
            event = threading.Event()
            self._events[bot_id] = event
        return event

    def _begin(self, bot_id: str) -> tuple[int, threading.Event]:
        event = self._event(bot_id)
        self._gen[bot_id] = self._gen.get(bot_id, 0) + 1
        event.clear()
        return self._gen[bot_id], event

    def _current(self, bot_id: str, gen: int, event: threading.Event) -> None:
        if event.is_set() or self._gen.get(bot_id) != gen:
            raise ValueError("Navigation arrêtée.")

    def act(self, bot_id: str, action: str, by: str = "bot", url: str = "", query: str = "", link: str = "", field: str = "", value: str = "") -> dict:
        """Run one navigation or intervention. Raises ValueError in French when it cannot."""
        bot_id = safe_id(bot_id)
        action = str(action or "")
        by = "humain" if by == "humain" else "bot"
        if action not in ACTIONS:
            raise ValueError("Action inconnue.")
        with self._lock:
            if action == "stop":
                return self._stop(bot_id)
            if action == "take":
                return self._take(bot_id)
            if action == "hand":
                return self._hand(bot_id)
            self._gate(bot_id, by, watching=(action == "read" and by == "humain"))
            gen, event = self._begin(bot_id)
        names = {"open": "ouvrir", "follow": "suivre", "read": "lire", "search": "chercher", "fill": "remplir", "correct": "corriger"}
        try:
            if action == "open":
                self._go(bot_id, by, url, gen, event, "ouvrir", "")
            elif action == "follow":
                self._follow(bot_id, by, link, gen, event, "suivre", "")
            elif action == "read":
                self._read(bot_id, by, gen, event)
            elif action == "search":
                self._search(bot_id, by, query, gen, event)
            elif action == "fill":
                self._fill(bot_id, by, field, value, gen, event, "remplir")
            elif action == "correct":
                self._correct(bot_id, url, link, field, value, gen, event)
        except ValueError as exc:
            with self._lock:
                if self._gen.get(bot_id) == gen:
                    self._note(bot_id, names.get(action, action), by, str(exc), ok=False)
                    self._save(bot_id)
            raise
        with self._lock:
            return self.view(bot_id)

    def _stop(self, bot_id: str) -> dict:
        event = self._event(bot_id)
        event.set()
        self._gen[bot_id] = self._gen.get(bot_id, 0) + 1
        state = self._load_state(bot_id)
        if not state["stopped"]:
            state["stopped"] = True
            self._note(bot_id, "arrêter", "humain", "Navigation arrêtée.")
            self._save(bot_id)
        event.set()
        return self._view_of(bot_id, state)

    def _take(self, bot_id: str) -> dict:
        event = self._event(bot_id)
        event.set()
        self._gen[bot_id] = self._gen.get(bot_id, 0) + 1
        state = self._load_state(bot_id)
        changed = state["control"] != "humain" or state["stopped"]
        state["control"] = "humain"
        state["stopped"] = False
        if changed:
            self._note(bot_id, "prendre", "humain", "L'humain a pris la main.")
            self._save(bot_id)
        event.clear()
        return self._view_of(bot_id, state)

    def _hand(self, bot_id: str) -> dict:
        state = self._load_state(bot_id)
        changed = state["control"] != "bot" or state["stopped"]
        state["control"] = "bot"
        state["stopped"] = False
        if changed:
            self._note(bot_id, "rendre", "humain", "La main est rendue au bot.")
            self._save(bot_id)
        self._event(bot_id).clear()
        return self._view_of(bot_id, state)

    def _search(self, bot_id: str, by: str, query: str, gen: int, event: threading.Event) -> None:
        text = " ".join(str(query or "").split())
        if not text:
            raise ValueError("Écris ce qu'il faut chercher.")
        if len(text) > 200:
            raise ValueError("Cette recherche est trop longue.")
        shown = redact_page(text, 160)
        if not re.sub(r"[•\s.…]+", "", shown):
            raise ValueError("Cette recherche contient un secret : refusée.")
        primary = SEARCH_URL + "?" + urlencode({"q": shown})
        try:
            self._go(bot_id, by, primary, gen, event, "chercher", "Recherche : " + shown)
            with self._lock:
                self._current(bot_id, gen, event)
                state = self._load_state(bot_id)
                blocked = _search_blocked(state)
            if not blocked:
                return
        except ValueError as exc:
            if str(exc) in _HELD or str(exc).startswith("Navigation arrêtée"):
                raise
        fallback = WIKI_URL + "?" + urlencode({"search": shown})
        self._go(bot_id, by, fallback, gen, event, "chercher", "Recherche : " + shown)

    def _correct(self, bot_id: str, url: str, link: str, field: str, value: str, gen: int, event: threading.Event) -> None:
        if str(url or "").strip():
            self._go(bot_id, "humain", url, gen, event, "corriger", "Adresse corrigée.")
        elif str(link or "").strip():
            self._follow(bot_id, "humain", link, gen, event, "corriger", "Lien corrigé.")
        elif str(field or "").strip():
            self._fill(bot_id, "humain", field, value, gen, event, "corriger")
        else:
            raise ValueError("Indique une adresse, un lien ou un champ à corriger.")

    def _read(self, bot_id: str, by: str, gen: int, event: threading.Event) -> None:
        with self._lock:
            self._current(bot_id, gen, event)
            page = self._pages.get(bot_id) or {}
            target = page.get("raw_url") or self._load_state(bot_id).get("url") or ""
        if not target:
            raise ValueError("Aucune page ouverte.")
        self._go(bot_id, by, target, gen, event, "lire", "Page relue.")

    def _follow(self, bot_id: str, by: str, link: str, gen: int, event: threading.Event, action: str, summary: str) -> None:
        with self._lock:
            self._current(bot_id, gen, event)
            raw = list((self._pages.get(bot_id) or {}).get("raw_links") or [])
        if not raw:
            raise ValueError("Aucune page ouverte.")
        chosen = self._pick_link(raw, link)
        self._go(bot_id, by, chosen, gen, event, action, summary)

    def _pick_link(self, raw: list[str], link: str) -> str:
        text = str(link or "").strip()
        if not text:
            raise ValueError("Choisis un lien.")
        if text.isdigit():
            index = int(text)
            if 1 <= index <= len(raw):
                return raw[index - 1]
            raise ValueError("Ce lien n'est pas sur la page.")
        wanted = public_url(text)
        for item in raw:
            if item == text or public_url(item) == text or (wanted and public_url(item) == wanted):
                return item
        raise ValueError("Ce lien n'est pas sur la page.")

    def _fill(self, bot_id: str, by: str, field: str, value: str, gen: int, event: threading.Event, action: str) -> None:
        with self._lock:
            self._current(bot_id, gen, event)
            page = self._pages.get(bot_id)
        if not page:
            raise ValueError("Aucune page ouverte.")
        found = self._pick_field(page, field)
        if found is None:
            raise ValueError("Ce champ n'est pas sur la page.")
        form, target = found
        secret = bool(target.get("secret"))
        if secret:
            target["value"] = ""
        else:
            target["value"] = str(value or "")
        label = target.get("label") or target.get("name") or "champ"
        summary = "Champ « " + redact_page(label, 80) + " » " + ("rempli (valeur masquée)." if secret else "rempli.")
        # The secret stays only for this request, then the new page replaces it.
        if secret:
            target["_once"] = str(value or "")
        try:
            self._submit(bot_id, by, page, form, gen, event, action, summary)
        finally:
            target.pop("_once", None)
            target["value"] = "" if secret else target.get("value") or ""

    def _pick_field(self, page: dict, field: str):
        text = str(field or "").strip()
        visible = []
        for form in page.get("forms") or []:
            for item in form.get("fields") or []:
                if item.get("hidden"):
                    continue
                visible.append((form, item))
        if not visible:
            return None
        if text.isdigit():
            index = int(text)
            if 1 <= index <= len(visible):
                return visible[index - 1]
            return None
        folded = text.casefold()
        for form, item in visible:
            if folded and folded in {str(item.get("name") or "").casefold(), str(item.get("label") or "").casefold()}:
                return form, item
        return None

    def _submit(self, bot_id: str, by: str, page: dict, form: dict, gen: int, event: threading.Event, action: str, summary: str) -> None:
        pairs = []
        for item in form.get("fields") or []:
            name = str(item.get("name") or "")
            if not name:
                continue
            if item.get("_once") is not None:
                pairs.append((name, str(item.get("_once") or "")))
            elif item.get("hidden"):
                pairs.append((name, str(item.get("_submit") or "")))
            else:
                pairs.append((name, "" if item.get("secret") else str(item.get("value") or "")))
        action_url = _absolute(page.get("raw_url") or "", form.get("action") or "") or page.get("raw_url") or ""
        method = "post" if str(form.get("method") or "").lower() == "post" else "get"
        if method == "post":
            body = urlencode(pairs).encode("utf-8")
            self._go(bot_id, by, action_url, gen, event, action, summary, method="POST", body=body)
        else:
            parts = urlsplit(action_url)
            target = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(pairs), ""))
            self._go(bot_id, by, target, gen, event, action, summary)

    def _go(self, bot_id: str, by: str, url: str, gen: int, event: threading.Event, action: str, summary: str, method: str = "GET", body: bytes | None = None) -> None:
        final, content_type, data = self._retrieve(url, method, body, event)
        with self._lock:
            self._current(bot_id, gen, event)
            self._apply(bot_id, by, final, content_type, data, action, summary)

    def _apply(self, bot_id: str, by: str, final: str, content_type: str, data: bytes, action: str, summary: str) -> None:
        if b"\x00" in data[:200]:
            raise ValueError("Cette adresse ne renvoie pas une page lisible.")
        kind = (content_type or "").split(";", 1)[0].strip().lower()
        if kind and not (kind.startswith("text/") or kind in {"application/xhtml+xml", "application/json", "application/xml"}):
            raise ValueError("Cette adresse ne renvoie pas une page lisible.")
        document = parse_document(_decode(data, content_type or ""), final)
        state = self._load_state(bot_id)
        state["url"] = public_url(final)
        state["title"] = document["title"]
        state["readable"] = document["readable"]
        raw_links = []
        public_links = []
        for item in document["links"]:
            raw_links.append(item["url"])
            public_links.append({"index": len(public_links) + 1, "text": item["text"], "url": public_url(item["url"])})
        fields = []
        forms = []
        for form in document["forms"]:
            copied = {"action": form.get("action") or "", "method": form.get("method") or "get", "fields": []}
            for item in form.get("fields") or []:
                secret = bool(item.get("secret"))
                copied_field = {
                    "name": item.get("name") or "",
                    "type": item.get("type") or "text",
                    "value": "" if secret else item.get("value") or "",
                    "hidden": bool(item.get("hidden")),
                    "secret": secret,
                    "label": redact_page(item.get("label") or "", 120),
                    "id": item.get("id") or "",
                }
                if item.get("hidden"):
                    copied_field["_submit"] = str(item.get("_submit") or "")
                copied["fields"].append(copied_field)
                if copied_field["hidden"] or len(fields) >= MAX_FIELDS:
                    continue
                if not copied_field["name"] and not copied_field["label"]:
                    continue
                fields.append({
                    "index": len(fields) + 1,
                    "name": redact_page(copied_field["name"], 80),
                    "label": copied_field["label"] or redact_page(copied_field["name"], 80),
                    "type": "password" if secret else redact_page(copied_field["type"], 40),
                    "secret": secret,
                    "value": "" if secret else redact_page(copied_field["value"], 180),
                })
            forms.append(copied)
        state["links"] = public_links
        state["fields"] = fields
        self._pages[bot_id] = {"raw_url": final, "raw_links": raw_links, "forms": forms}
        if not summary:
            if action == "ouvrir":
                summary = "Page ouverte" + (" : " + document["title"] if document["title"] else ".")
            elif action in {"suivre", "corriger"}:
                summary = "Lien suivi" + (" : " + document["title"] if document["title"] else ".")
            else:
                summary = document["title"] or "Page affichée."
        summary = redact_page(summary, 180)
        self._note(bot_id, action, by, summary, final, ok=True)
        self._save(bot_id)

    def _retrieve(self, url: str, method: str, body: bytes | None, event: threading.Event):
        current = url
        sent = body
        verb = method or "GET"
        for _hop in range(6):
            if event.is_set():
                raise ValueError("Navigation arrêtée.")
            current = ensure_public(current, self._resolve)
            status, location, content_type, data = self._request(current, verb, sent)
            if status in {301, 302, 303, 307, 308} and location:
                current = urljoin(current, location.strip())
                if status in {301, 302, 303}:
                    verb, sent = "GET", None
                continue
            if status < 200 or status >= 300:
                raise ValueError("La page a répondu " + str(status) + ".")
            if len(data) > MAX_BYTES:
                raise ValueError("La page est trop grosse.")
            return current, content_type, data
        raise ValueError("Trop de redirections.")

    def _request(self, url: str, method: str, body: bytes | None):
        if self._fetch is not None:
            status, location, content_type, data = self._fetch(url, method, body)
            return int(status), str(location or ""), str(content_type or ""), data if isinstance(data, bytes) else bytes(data or b"")
        return self._request_pinned(url, method, body)

    def _request_pinned(self, url: str, method: str, body: bytes | None):
        """Fetch a public page, connecting to an address that was checked first."""
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            ip = str(_unwrap(ipaddress.ip_address(host)))
        except ValueError:
            ips = [item for item in (self._resolve or resolve_public)(host) if not _private_ip(item)]
            if not ips:
                raise ValueError("Cette adresse est interne ou privée : refusée.")
            ip = ips[0]
        if _private_ip(ip):
            raise ValueError("Cette adresse est interne ou privée : refusée.")
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        headers = {
            "Host": host if port in {80, 443} else host + ":" + str(port),
            "User-Agent": "AlwaysBot/1.0",
            "Accept": "text/html,text/plain,application/xhtml+xml",
            "Connection": "close",
        }
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            if parts.scheme == "https":
                context = ssl.create_default_context()
                raw = socket.create_connection((ip, port), timeout=TIMEOUT)
                sock = context.wrap_socket(raw, server_hostname=host)
                conn = http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=context)
                conn.sock = sock
            else:
                conn = http.client.HTTPConnection(ip, port, timeout=TIMEOUT)
            conn.request(method or "GET", path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read(MAX_BYTES + 1)
            location = response.getheader("Location") or ""
            content_type = response.getheader("Content-Type") or ""
            status = response.status
            conn.close()
        except ssl.SSLError as exc:
            raise ValueError("Le certificat de cette page a été refusé.") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ValueError("La page n'a pas répondu.") from exc
        except OSError as exc:
            raise ValueError("La page n'a pas répondu.") from exc
        return status, location, content_type, data
