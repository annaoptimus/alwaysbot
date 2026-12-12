"""Invoices, orders and reservations.

The owner connects a supplier account or imports a file, then opens the pieces.
A password or token is stored in the vault. It is not written in this index, in
the journal, or in a prompt. Gmail reuses the connector opened through the
Google window: no password is asked here.

A piece is a file of the project library. A confidential piece goes to the
coffre, and its name stays out of this index.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from alwaysbot.browse import ensure_public
from alwaysbot.datalock import hold
from alwaysbot.project_files import clean_name
from alwaysbot.vault import MASK

KINDS = ("invoice", "order", "reservation")
KIND_LABEL = {"invoice": "Facture", "order": "Commande", "reservation": "Réservation"}
KIND_ALIASES = {
    "invoice": "invoice",
    "facture": "invoice",
    "order": "order",
    "commande": "order",
    "reservation": "reservation",
    "réservation": "reservation",
    "booking": "reservation",
}
_INVOICE_WORDS = ("facture", "invoice", "quittance", "recu", "receipt")
_ORDER_WORDS = ("commande", "purchase order", "bon de commande")
_RESERVATION_WORDS = ("reservation", "booking", "billet")
_SECRET_KEYS = {
    "password", "passwd", "secret", "token", "api_key", "access_token",
    "refresh_token", "client_secret",
}
_KEEP_RAW = {"id", "kind", "source", "auth", "coffre_id", "project_id", "account_id"}
_CURRENCIES = {"EUR": "EUR", "€": "EUR", "USD": "USD", "$": "USD", "GBP": "GBP", "£": "GBP"}
_AMOUNT_RE = re.compile(
    r"(?P<num>\d{1,7}(?:[ \u00a0]\d{3})*(?:[.,]\d{2})?)\s*(?P<cur>€|EUR|USD|GBP|£|\$)",
    re.IGNORECASE,
)
_PROJECT_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
GMAIL_QUERY = (
    "newer_than:2y ("
    "subject:facture OR subject:invoice OR subject:quittance OR subject:reçu OR subject:receipt "
    "OR subject:commande OR subject:\"purchase order\" OR subject:order "
    "OR subject:réservation OR subject:reservation OR subject:booking OR subject:billet)"
)
GMAIL_LIST = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
TOKEN_URL = "https://oauth2.googleapis.com/token"
MAX_HTTP = 12 * 1024 * 1024
MAX_ACCOUNTS = 40
MAX_ITEMS = 400
MAX_MESSAGES = 15


class RecordsError(Exception):
    """A readable failure. Nothing was invented."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value == 1
    return str(value or "").strip().lower() in {"1", "true", "oui", "yes", "on"}


def _fold(text: str) -> str:
    folded = []
    for char in str(text or "").lower():
        for piece in unicodedata.normalize("NFKD", char):
            if not unicodedata.combining(piece):
                folded.append(piece)
    return "".join(folded)


def _has_word(folded: str, word: str) -> bool:
    if " " in word:
        return word in folded
    if len(word) <= 5:
        return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", folded) is not None
    return word in folded


def classify(text: str) -> str:
    """invoice, order, reservation, or empty when the text is none of those."""
    folded = _fold(text)
    if any(_has_word(folded, word) for word in _INVOICE_WORDS):
        return "invoice"
    if any(_has_word(folded, word) for word in _RESERVATION_WORDS):
        return "reservation"
    if any(_has_word(folded, word) for word in _ORDER_WORDS):
        return "order"
    if _has_word(folded, "order"):
        return "order"
    return ""


def _kind_of(value: str, hint: str = "") -> str:
    key = _fold(value).strip()
    if key in KIND_ALIASES:
        return KIND_ALIASES[key]
    return classify(hint or value)


def _b64url(text: str) -> bytes:
    raw = str(text or "").strip()
    if not raw:
        return b""
    raw += "=" * (-len(raw) % 4)
    try:
        return base64.urlsafe_b64decode(raw.encode("ascii"))
    except (ValueError, UnicodeError):
        return b""


def _b64std(text: str) -> bytes:
    try:
        return base64.b64decode(str(text or ""), validate=True)
    except (ValueError, TypeError):
        raise ValueError("Le fichier n'a pas pu être lu.")


def _google_app() -> tuple[str, str]:
    return os.environ.get("GOOGLE_CLIENT_ID", ""), os.environ.get("GOOGLE_CLIENT_SECRET", "")


def _restrict(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def default_http(method: str, url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
    """One request. Redirects are not followed: the owner gives the final address."""
    request = urllib.request.Request(url, data=body, headers={str(k): str(v) for k, v in (headers or {}).items()}, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=20) as response:
            raw = response.read(MAX_HTTP + 1)
            status = int(getattr(response, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(8000)
        except Exception:
            raw = b""
        return int(exc.code), raw
    except urllib.error.URLError as exc:
        raise RecordsError("Le service n'a pas répondu. Aucune pièce n'a été ajoutée.") from exc
    if len(raw) > MAX_HTTP:
        raise RecordsError("La réponse du service est trop volumineuse. Aucune pièce n'a été ajoutée.")
    return status, raw


def _status_error(status: int, who: str) -> str:
    if status in {301, 302, 303, 307, 308}:
        return who + " a renvoyé une redirection. Indique l'adresse finale. Aucune pièce n'a été ajoutée."
    if status in {401, 403}:
        return who + " a refusé l'accès (" + str(status) + "). Aucune pièce n'a été ajoutée."
    if status == 404:
        return who + " est introuvable (404). Aucune pièce n'a été ajoutée."
    return who + " a répondu " + str(status) + ". Aucune pièce n'a été ajoutée."


def _remote_detail(payload: bytes) -> str:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, str):
        text = err
    elif isinstance(err, dict):
        text = str(err.get("message") or err.get("status") or "")
    else:
        text = ""
    text = " ".join(text.split())
    return text[:160]


def _amount_in(text: str) -> tuple[str, str]:
    found = _AMOUNT_RE.search(str(text or ""))
    if not found:
        return "", ""
    number = found.group("num").replace("\u00a0", " ").strip()
    currency = _CURRENCIES.get(found.group("cur").upper(), "")
    if found.group("cur") in {"€", "$", "£"}:
        currency = _CURRENCIES[found.group("cur")]
    return number[:32], currency


def _clean_amount(value) -> str:
    text = " ".join(str(value or "").replace("\u00a0", " ").split())
    if not text or len(text) > 32:
        return ""
    if not re.fullmatch(r"\d{1,9}(?:[ .]\d{3})*(?:[.,]\d{2})?", text):
        return ""
    return text


def _clean_currency(value) -> str:
    text = str(value or "").strip()
    if text in _CURRENCIES:
        return _CURRENCIES[text]
    upper = text.upper()
    if upper in _CURRENCIES:
        return _CURRENCIES[upper]
    if re.fullmatch(r"[A-Z]{3}", upper):
        return upper
    return ""


def _header(headers: list, name: str) -> str:
    wanted = name.lower()
    for item in headers or []:
        if isinstance(item, dict) and str(item.get("name") or "").lower() == wanted:
            return " ".join(str(item.get("value") or "").split())
    return ""


def _party_from(value: str) -> str:
    text = " ".join(str(value or "").split())
    if "<" in text:
        text = text.split("<", 1)[0].strip().strip('"')
    return text[:120]


def _walk_parts(part, found: list) -> None:
    if not isinstance(part, dict):
        return
    filename = str(part.get("filename") or "")
    body = part.get("body") if isinstance(part.get("body"), dict) else {}
    mime = str(part.get("mimeType") or "")
    if filename and (body.get("attachmentId") or body.get("data")):
        found.append(part)
    elif mime.startswith("text/plain") and body.get("data") and not filename:
        found.append(part)
    for child in part.get("parts") or []:
        _walk_parts(child, found)


def _blank() -> dict:
    return {
        "v": 1,
        "seq": 0,
        "gmail_error": "",
        "gmail_note": "",
        "gmail_pull": 0,
        "accounts": [],
        "items": [],
    }


def _project_id(project_id: str, confidential: bool) -> str:
    project_id = str(project_id or "").strip()
    if project_id and not _PROJECT_RE.fullmatch(project_id):
        raise ValueError("Ce projet n'existe plus.")
    if not confidential and not project_id:
        raise ValueError(
            "Choisis un projet. Les pièces vont dans ses fichiers. "
            "Coche Confidentiel pour les mettre au coffre."
        )
    return project_id


def nominative_count(home: Path, person: dict) -> int:
    """How many names in the index mention this person. Nothing is written."""
    path = Path(home) / "records.json"
    if not path.is_file():
        return 0
    from alwaysbot.erasure import mentions

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return 0
    if not isinstance(data, dict):
        return 0
    return _count_names(data, person, mentions)


def scrub_person(home: Path, person: dict) -> int:
    """Drop a person's name from the index. Amounts, dates and references stay."""
    path = Path(home) / "records.json"
    if not path.is_file():
        return 0
    from alwaysbot.erasure import mentions, redact

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return 0
    if not isinstance(data, dict):
        return 0
    count = _redact_names(data, person, mentions, redact)
    if not count:
        return 0
    with hold(path):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        _restrict(tmp)
        tmp.replace(path)
        _restrict(path)
    return count


def _each_text(data: dict):
    for key, value in data.items():
        if key not in _KEEP_RAW and isinstance(value, str):
            yield data, key, value
    for account in data.get("accounts") or []:
        if isinstance(account, dict):
            for key, value in account.items():
                if key not in _KEEP_RAW and isinstance(value, str):
                    yield account, key, value
    for item in data.get("items") or []:
        if isinstance(item, dict):
            for key, value in item.items():
                if key not in _KEEP_RAW and isinstance(value, str):
                    yield item, key, value


def _count_names(data: dict, person: dict, mentions) -> int:
    total = 0
    for _obj, _key, value in _each_text(data):
        if value and mentions(value, person):
            total += 1
    return total


def _redact_names(data: dict, person: dict, mentions, redact) -> int:
    total = 0
    for obj, key, value in _each_text(data):
        if value and mentions(value, person):
            obj[key] = redact(value, person)
            total += 1
    return total


class Records:
    def __init__(self, home, vault, connectors, project_files, coffre, http=None, check_url=None, google_app=None):
        self.home = Path(home)
        self.path = self.home / "records.json"
        self.vault = vault
        self.connectors = connectors
        self.project_files = project_files
        self.coffre = coffre
        self.http = default_http if http is None else http
        self.check_url = ensure_public if check_url is None else check_url
        self.google_app = _google_app if google_app is None else google_app
        self._lock = threading.Lock()
        self.home.mkdir(parents=True, exist_ok=True)

    def view(self) -> dict:
        with self._lock:
            data = self._load()
            names = self._coffre_names()
            fields = self._gmail_fields()
            connected = bool(fields.get("access_token") or fields.get("refresh_token"))
            return {
                "gmail": {
                    "connected": connected,
                    "account": str(fields.get("email") or "") if connected else "",
                    "error": str(data.get("gmail_error") or ""),
                    "note": str(data.get("gmail_note") or ""),
                },
                "accounts": [self._public_account(item, data) for item in data["accounts"] if isinstance(item, dict)],
                "items": [self._present(item, names) for item in reversed(data["items"]) if isinstance(item, dict)],
            }

    def connect_account(
        self,
        name: str,
        url: str,
        secret: str,
        username: str = "",
        auth: str = "bearer",
        project_id: str = "",
        confidential: bool = False,
    ) -> dict:
        name = " ".join(str(name or "").split())
        username = " ".join(str(username or "").split())
        secret = str(secret or "")
        auth = "basic" if str(auth or "") == "basic" else "bearer"
        if not name or len(name) > 80:
            raise ValueError("Indique un nom pour ce compte (80 caractères au plus).")
        if any(ch in name for ch in "\r\n") or any(ch in username for ch in "\r\n") or any(ch in secret for ch in "\r\n"):
            raise ValueError("Le nom, l'identifiant ou le jeton contient un caractère interdit.")
        if name == secret or (username and username == secret):
            raise ValueError("Le nom ne peut pas être le mot de passe ou le jeton.")
        if len(secret.strip()) < 8:
            raise ValueError("Le mot de passe ou le jeton doit faire au moins 8 caractères.")
        if len(secret) > 8000:
            raise ValueError("Ce jeton est trop long.")
        if auth == "basic" and not username:
            raise ValueError("Indique l'identifiant, en plus du mot de passe.")
        if secret and secret in str(url or ""):
            raise ValueError("L'adresse ne doit pas contenir le mot de passe ou le jeton.")
        checked = self.check_url(str(url or "").strip())
        project_id = _project_id(project_id, confidential)
        if username == secret:
            username = ""
        with self._lock:
            data = self._load()
            if len(data["accounts"]) >= MAX_ACCOUNTS:
                raise ValueError("Trop de comptes (40). Retire-en un avant d'en ajouter.")
            account_id = self._next(data, "c")
            self.vault.put(self._secret_name(account_id), secret)
            account = {
                "id": account_id,
                "name": self._clip(name, 80),
                "base_url": str(checked),
                "username": "" if username == secret else self._clip(username, 120),
                "auth": auth,
                "project_id": project_id,
                "confidential": bool(confidential),
                "created": int(time.time()),
                "last_error": "",
                "last_note": "Compte enregistré. Le jeton est dans le coffre. Rien n'a encore été récupéré.",
                "last_added": 0,
                "last_pull": 0,
            }
            data["accounts"].append(account)
            self._write(data)
            return {
                "ok": True,
                "note": account["last_note"],
                "account": self._public_account(account, data),
            }

    def disconnect_account(self, account_id: str) -> dict:
        account_id = str(account_id or "")
        with self._lock:
            data = self._load()
            kept = [item for item in data["accounts"] if isinstance(item, dict) and item.get("id") != account_id]
            if len(kept) == len([item for item in data["accounts"] if isinstance(item, dict)]):
                raise LookupError("Ce compte n'existe plus.")
            data["accounts"] = kept
            self._write(data)
        self.vault.delete(self._secret_name(account_id))
        return {"ok": True, "note": "Compte retiré. Le jeton a été effacé du coffre. Les pièces déjà enregistrées restent."}

    def pull_gmail(self, project_id: str, confidential: bool = False) -> dict:
        project_id = _project_id(project_id, confidential)
        with self._lock:
            return self._pull_gmail(project_id, bool(confidential))

    def pull_account(self, account_id: str) -> dict:
        with self._lock:
            return self._pull_account(str(account_id or ""))

    def import_file(
        self,
        kind: str,
        name: str,
        content: str,
        project_id: str = "",
        confidential: bool = False,
        title: str = "",
        ref: str = "",
        when: str = "",
        amount: str = "",
        currency: str = "",
        party: str = "",
    ) -> dict:
        chosen = _kind_of(kind, title or name)
        if not chosen:
            raise ValueError("Indique s'il s'agit d'une facture, d'une commande ou d'une réservation.")
        project_id = _project_id(project_id, confidential)
        raw = _b64std(content)
        if not raw:
            raise ValueError("Ce fichier est vide.")
        if len(raw) > 10 * 1024 * 1024:
            raise ValueError("Ce fichier dépasse 10 Mo.")
        filename = self._safe_name(name, self._fallback(chosen, Path(str(name or "")).suffix.lower()))
        raw = self._prepare(raw, filename)
        title = self._clip(title or Path(filename).stem, 160)
        ref = self._clip(ref, 80)
        when = self._clip(when, 40)
        amount = _clean_amount(self._clip(amount, 32))
        currency = _clean_currency(currency)
        party = self._clip(party, 120)
        with self._lock:
            data = self._load()
            if len(data["items"]) >= MAX_ITEMS:
                raise ValueError("La liste contient déjà 400 pièces. Retire-en une avant d'en ajouter.")
            item_id = self._next(data, "r")
            stored = self._store(filename, raw, project_id, confidential)
            item = self._item_row(
                item_id, chosen, title, ref, when, amount, currency, party,
                "import", "", "import:" + item_id, stored, confidential,
            )
            data["items"].append(item)
            self._write(data)
            names = self._coffre_names()
            return {"ok": True, "note": "1 pièce importée.", "item": self._present(item, names)}

    def remove_item(self, item_id: str) -> dict:
        item_id = str(item_id or "")
        with self._lock:
            data = self._load()
            item = self._find_item(data, item_id)
            if item is None:
                raise LookupError("Cette pièce n'existe plus.")
            self._delete_payload(item)
            data["items"] = [row for row in data["items"] if not (isinstance(row, dict) and row.get("id") == item_id)]
            self._write(data)
        return {"ok": True, "note": "Pièce retirée."}

    def open_item(self, item_id: str) -> dict:
        with self._lock:
            data = self._load()
            item = self._find_item(data, str(item_id or ""))
            names = self._coffre_names()
            presented = self._present(item, names) if item else None
        if item is None or presented is None:
            raise LookupError("Cette pièce n'existe plus.")
        try:
            if item.get("confidential"):
                preview = self.coffre.preview(str(item.get("coffre_id") or ""))
            else:
                preview = self.project_files.preview(str(item.get("project_id") or ""), str(item.get("file") or ""))
        except (LookupError, ValueError) as exc:
            raise LookupError("Ce fichier n'existe plus.") from exc
        preview = dict(preview)
        if preview.get("kind") == "other" and preview.get("type") == "application/pdf":
            preview["kind"] = "pdf"
        if isinstance(preview.get("text"), str):
            preview["text"] = self._redact(preview["text"])
        return {"item": presented, "file": preview}

    def read_file(self, item_id: str) -> tuple[bytes, dict]:
        with self._lock:
            item = self._find_item(self._load(), str(item_id or ""))
        if item is None:
            raise LookupError("Cette pièce n'existe plus.")
        try:
            if item.get("confidential"):
                info = self.coffre.get_info(str(item.get("coffre_id") or ""))
                return self.coffre.read(str(item.get("coffre_id") or "")), info
            target = self.project_files.path(str(item.get("project_id") or ""), str(item.get("file") or ""))
        except (LookupError, ValueError) as exc:
            raise LookupError("Ce fichier n'existe plus.") from exc
        return target.read_bytes(), self.project_files._info(target)

    def _pull_gmail(self, project_id: str, confidential: bool) -> dict:
        fields = self._gmail_fields()
        token = str(fields.get("access_token") or "")
        refresh = str(fields.get("refresh_token") or "")
        if not token and not refresh:
            message = (
                "Gmail n'est pas connecté. Branche-le dans Connecteurs, par la fenêtre Google. "
                "Aucune pièce n'a été ajoutée."
            )
            self._remember_gmail(message, "")
            return {"ok": False, "error": message, "note": "", "added": []}
        try:
            token = self._header_token(token)
            status, payload = (401, b"")
            if token:
                status, payload = self._call("GET", GMAIL_LIST + "?" + urllib.parse.urlencode({"q": GMAIL_QUERY, "maxResults": str(MAX_MESSAGES)}), self._bearer(token))
            if status == 401 and refresh:
                token = self._refresh_gmail(refresh)
                status, payload = self._call(
                    "GET",
                    GMAIL_LIST + "?" + urllib.parse.urlencode({"q": GMAIL_QUERY, "maxResults": str(MAX_MESSAGES)}),
                    self._bearer(token),
                )
            if status != 200:
                detail = self._redact(_remote_detail(payload))
                message = _status_error(status, "Gmail")
                if detail and detail not in message:
                    message = message[:-len(" Aucune pièce n'a été ajoutée.")] + " " + detail + ". Aucune pièce n'a été ajoutée."
                self._remember_gmail(message, "")
                return {"ok": False, "error": message, "note": "", "added": []}
            try:
                listed = json.loads(payload.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise RecordsError("Gmail a renvoyé une réponse illisible. Aucune pièce n'a été ajoutée.") from exc
            if not isinstance(listed, dict):
                raise RecordsError("Gmail a renvoyé une réponse illisible. Aucune pièce n'a été ajoutée.")
            ids = []
            for row in listed.get("messages") or []:
                if isinstance(row, dict) and row.get("id"):
                    ids.append(str(row["id"])[:80])
            ids = ids[:MAX_MESSAGES]
        except RecordsError as exc:
            self._remember_gmail(str(exc), "")
            return {"ok": False, "error": str(exc), "note": "", "added": []}
        added = []
        skipped = 0
        ignored = 0
        capped = False
        for message_id in ids:
            if len(self._load()["items"]) >= MAX_ITEMS:
                capped = True
                break
            try:
                status, payload = self._call(
                    "GET",
                    GMAIL_LIST + "/" + urllib.parse.quote(message_id) + "?format=full",
                    self._bearer(token),
                )
            except RecordsError as exc:
                self._remember_gmail(str(exc), "")
                return {"ok": False, "error": str(exc), "note": "", "added": [self._present(item, self._coffre_names()) for item in added]}
            if status != 200:
                ignored += 1
                continue
            try:
                message = json.loads(payload.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                ignored += 1
                continue
            if not isinstance(message, dict):
                ignored += 1
                continue
            made, skipped_one, ignored_one = self._save_gmail(message, token, project_id, confidential)
            added.extend(made)
            skipped += skipped_one
            ignored += ignored_one
            if len(self._load()["items"]) >= MAX_ITEMS:
                capped = True
                break
        note = self._note(len(added), skipped, ignored, bool(ids), capped)
        self._remember_gmail("", note)
        names = self._coffre_names()
        return {"ok": True, "error": "", "note": note, "added": [self._present(item, names) for item in added]}

    def _save_gmail(self, message: dict, token: str, project_id: str, confidential: bool):
        payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
        headers = payload.get("headers") if isinstance(payload.get("headers"), list) else []
        subject = _header(headers, "Subject")
        party = _party_from(_header(headers, "From"))
        when = _header(headers, "Date")[:40]
        snippet = str(message.get("snippet") or "")
        parts = []
        _walk_parts(payload, parts)
        body = ""
        attachments = []
        for part in parts:
            filename = str(part.get("filename") or "")
            body_part = part.get("body") if isinstance(part.get("body"), dict) else {}
            if filename:
                attachments.append(part)
                continue
            body += _b64url(str(body_part.get("data") or "")).decode("utf-8", "replace")
        kind = classify(" ".join([subject, snippet, body[:500]]))
        if not kind:
            return [], 0, 1
        amount, currency = _amount_in(subject + " " + snippet)
        message_id = str(message.get("id") or "")[:80]
        added = []
        skipped = 0
        ignored = 0
        targets = attachments or [None]
        for part in targets:
            if len(self._load()["items"]) >= MAX_ITEMS:
                break
            if part is None:
                filename = self._fallback(kind, ".txt")
                raw = self._sheet(kind, subject or KIND_LABEL[kind], "", when, amount, currency, party, body[:4000]).encode("utf-8")
                marker = "body"
            else:
                filename = str(part.get("filename") or "") or self._fallback(kind, self._ext_of(part))
                part_body = part.get("body") if isinstance(part.get("body"), dict) else {}
                size = int(part_body.get("size") or 0) if str(part_body.get("size") or "").isdigit() else 0
                if size > 10 * 1024 * 1024:
                    ignored += 1
                    continue
                raw = b""
                if part_body.get("data"):
                    raw = _b64url(str(part_body.get("data") or ""))
                elif part_body.get("attachmentId"):
                    try:
                        status, fetched = self._call(
                            "GET",
                            GMAIL_LIST + "/" + urllib.parse.quote(message_id) + "/attachments/" + urllib.parse.quote(str(part_body.get("attachmentId"))),
                            self._bearer(token),
                        )
                    except RecordsError:
                        ignored += 1
                        continue
                    if status != 200:
                        ignored += 1
                        continue
                    try:
                        wrapped = json.loads(fetched.decode("utf-8"))
                    except (UnicodeError, json.JSONDecodeError):
                        ignored += 1
                        continue
                    raw = _b64url(str((wrapped or {}).get("data") or "")) if isinstance(wrapped, dict) else b""
                marker = filename or "file"
            if not raw or len(raw) > 10 * 1024 * 1024:
                ignored += 1
                continue
            external = "gmail:" + message_id + ":" + hashlib.sha256(marker.encode("utf-8", "replace")).hexdigest()[:12]
            if self._known(external):
                skipped += 1
                continue
            safe = self._safe_name(filename, self._fallback(kind, Path(filename).suffix.lower()))
            raw = self._prepare(raw, safe)
            try:
                stored = self._store(safe, raw, project_id, confidential)
            except ValueError:
                ignored += 1
                continue
            data = self._load()
            item = self._item_row(
                self._next(data, "r"), kind, subject or KIND_LABEL[kind], "", when, amount, currency, party,
                "gmail", "", external, stored, confidential,
            )
            data["items"].append(item)
            self._write(data)
            added.append(item)
        return added, skipped, ignored

    def _pull_account(self, account_id: str) -> dict:
        data = self._load()
        account = self._find_account(data, account_id)
        if account is None:
            raise LookupError("Ce compte n'existe plus.")
        url = str(account.get("base_url") or "")
        secret = self.vault.get(self._secret_name(account_id)) or ""
        if not url or not secret:
            if not url:
                message = "Non connecté. Il manque l'adresse du service. Aucune pièce n'a été ajoutée."
            else:
                message = "Non connecté. Le jeton n'est pas dans le coffre. Aucune pièce n'a été ajoutée."
            self._remember_account(account_id, message, "", 0)
            return {"ok": False, "error": message, "note": "", "added": []}
        try:
            secret = self._header_token(secret)
            checked = self.check_url(url)
        except ValueError as exc:
            message = str(exc)
            if "Aucune pièce" not in message:
                message += " Aucune pièce n'a été ajoutée."
            self._remember_account(account_id, message, "", 0)
            return {"ok": False, "error": message, "note": "", "added": []}
        except RecordsError as exc:
            self._remember_account(account_id, str(exc), "", 0)
            return {"ok": False, "error": str(exc), "note": "", "added": []}
        username = str(account.get("username") or "")
        if str(account.get("auth") or "") == "basic":
            blob = base64.b64encode((username + ":" + secret).encode("utf-8")).decode("ascii")
            headers = {"Authorization": "Basic " + blob, "Accept": "application/json", "User-Agent": "AlwaysBot"}
        else:
            headers = self._bearer(secret)
        try:
            status, payload = self._call("GET", checked, headers)
        except RecordsError as exc:
            self._remember_account(account_id, str(exc), "", 0)
            return {"ok": False, "error": str(exc), "note": "", "added": []}
        if status != 200:
            detail = self._redact(_remote_detail(payload))
            message = _status_error(status, "Le service")
            if detail:
                message = "Le service a répondu : " + detail + ". Aucune pièce n'a été ajoutée."
            self._remember_account(account_id, message, "", 0)
            return {"ok": False, "error": message, "note": "", "added": []}
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            message = "Le service n'a pas renvoyé une liste « items ». Aucune pièce n'a été ajoutée."
            self._remember_account(account_id, message, "", 0)
            return {"ok": False, "error": message, "note": "", "added": []}
        rows = parsed.get("items") if isinstance(parsed, dict) else None
        if not isinstance(rows, list):
            message = "Le service n'a pas renvoyé une liste « items ». Aucune pièce n'a été ajoutée."
            self._remember_account(account_id, message, "", 0)
            return {"ok": False, "error": message, "note": "", "added": []}
        added = []
        skipped = 0
        ignored = 0
        capped = False
        project_id = str(account.get("project_id") or "")
        confidential = bool(account.get("confidential"))
        for row in rows[:50]:
            if len(self._load()["items"]) >= MAX_ITEMS:
                capped = True
                break
            if not isinstance(row, dict):
                ignored += 1
                continue
            made = self._save_service_row(account_id, row, project_id, confidential)
            if made == "skip":
                skipped += 1
            elif made == "ignore":
                ignored += 1
            elif isinstance(made, dict):
                added.append(made)
        note = self._note(len(added), skipped, ignored, bool(rows), capped)
        self._remember_account(account_id, "", note, len(added))
        names = self._coffre_names()
        return {"ok": True, "error": "", "note": note, "added": [self._present(item, names) for item in added]}

    def _save_service_row(self, account_id: str, row: dict, project_id: str, confidential: bool):
        title = self._clip(row.get("title") or row.get("name") or "", 160)
        kind = _kind_of(str(row.get("kind") or ""), title)
        if not kind:
            return "ignore"
        ref = self._clip(row.get("ref") or row.get("reference") or "", 80)
        when = self._clip(row.get("date") or row.get("when") or "", 40)
        amount = _clean_amount(row.get("amount"))
        currency = _clean_currency(row.get("currency"))
        party = "" if confidential else self._clip(row.get("party") or row.get("from") or "", 120)
        filename = str(row.get("filename") or "")
        raw = b""
        if row.get("content_base64"):
            try:
                raw = _b64std(str(row.get("content_base64") or ""))
            except ValueError:
                return "ignore"
        elif row.get("text"):
            raw = self._sheet(kind, title, ref, when, amount, currency, self._clip(row.get("party") or "", 120), self._clip(row.get("text"), 4000)).encode("utf-8")
            if not filename:
                filename = self._fallback(kind, ".txt")
        else:
            raw = self._sheet(kind, title or KIND_LABEL[kind], ref, when, amount, currency, self._clip(row.get("party") or "", 120)).encode("utf-8")
            if not filename:
                filename = self._fallback(kind, ".txt")
        if not raw or len(raw) > 10 * 1024 * 1024:
            return "ignore"
        marker = filename or ref or title or kind
        external = "service:" + account_id + ":" + hashlib.sha256(self._clip(marker, 180).encode("utf-8")).hexdigest()[:16]
        if self._known(external):
            return "skip"
        safe = self._safe_name(filename or self._fallback(kind, ".txt"), self._fallback(kind, Path(filename).suffix.lower() if filename else ".txt"))
        raw = self._prepare(raw, safe)
        try:
            stored = self._store(safe, raw, project_id, confidential)
        except ValueError:
            return "ignore"
        data = self._load()
        item = self._item_row(
            self._next(data, "r"), kind, title or KIND_LABEL[kind], ref, when, amount, currency, party,
            "service", account_id, external, stored, confidential,
        )
        data["items"].append(item)
        self._write(data)
        return item

    def _note(self, added: int, skipped: int, ignored: int, had_rows: bool, capped: bool) -> str:
        if not had_rows and not added:
            note = "Aucune facture, commande ou réservation trouvée."
        elif added == 1:
            note = "1 pièce ajoutée."
        elif added:
            note = str(added) + " pièces ajoutées."
        else:
            note = "Aucune pièce nouvelle."
        if skipped:
            note += " " + str(skipped) + (" déjà enregistrée." if skipped == 1 else " déjà enregistrées.")
        if ignored:
            note += " " + str(ignored) + (" ignorée." if ignored == 1 else " ignorées.")
        if capped:
            note += " La liste est pleine (400)."
        return note.strip()

    def _item_row(self, item_id, kind, title, ref, when, amount, currency, party, source, account_id, external, stored, confidential) -> dict:
        row = {
            "id": item_id,
            "kind": kind,
            "title": "" if confidential else self._clip(title, 160),
            "ref": self._clip(ref, 80),
            "when": self._clip(when, 40),
            "amount": _clean_amount(amount),
            "currency": _clean_currency(currency),
            "party": "" if confidential else self._clip(party, 120),
            "source": source,
            "account_id": account_id,
            "external_id": self._clip(external, 200),
            "project_id": stored.get("project_id") or "",
            "file": "" if confidential else stored.get("file") or "",
            "coffre_id": stored.get("coffre_id") or "",
            "confidential": bool(confidential),
            "at": int(time.time()),
        }
        return row

    def _store(self, name: str, raw: bytes, project_id: str, confidential: bool) -> dict:
        if confidential:
            saved = self.coffre.put(name, raw)
            return {"coffre_id": saved["id"], "file": "", "project_id": project_id}
        info = self.project_files.save(project_id, name, raw)
        return {"coffre_id": "", "file": info["name"], "project_id": project_id}

    def _delete_payload(self, item: dict) -> None:
        try:
            if item.get("confidential"):
                self.coffre.delete(str(item.get("coffre_id") or ""))
            elif item.get("file") and item.get("project_id"):
                self.project_files.delete(str(item.get("project_id") or ""), str(item.get("file") or ""))
        except (LookupError, ValueError, OSError):
            return

    def _prepare(self, raw: bytes, name: str) -> bytes:
        if Path(name).suffix.lower() not in {".txt", ".md", ".markdown", ".csv", ".json", ".html", ".xml"}:
            return raw
        try:
            text = raw.decode("utf-8")
        except UnicodeError:
            return raw
        return self._redact(text).encode("utf-8")

    def _sheet(self, kind, title, ref, when, amount, currency, party, extra="") -> str:
        lines = [KIND_LABEL.get(kind, "Pièce")]
        if title:
            lines.append("Titre : " + title)
        if ref:
            lines.append("Référence : " + ref)
        if when:
            lines.append("Date : " + when)
        if amount:
            lines.append("Montant : " + amount + ((" " + currency) if currency else ""))
        if party:
            lines.append("Partie : " + party)
        if extra:
            lines.append("")
            lines.append(extra)
        return "\n".join(lines)

    def _safe_name(self, name: str, fallback: str) -> str:
        cleaned = self._clip(name, 120)
        try:
            cleaned = clean_name(cleaned)
        except ValueError:
            cleaned = ""
        if not cleaned:
            try:
                return clean_name(fallback)
            except ValueError:
                return "piece.txt"
        return cleaned

    def _fallback(self, kind: str, ext: str) -> str:
        stem = {"invoice": "facture", "order": "commande", "reservation": "reservation"}.get(kind, "piece")
        ext = str(ext or "").lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
            ext = ".txt"
        return stem + ext

    def _ext_of(self, part: dict) -> str:
        mime = str(part.get("mimeType") or "")
        if mime == "application/pdf":
            return ".pdf"
        if mime == "image/png":
            return ".png"
        if mime == "image/jpeg":
            return ".jpg"
        if mime.startswith("text/"):
            return ".txt"
        return ".bin"

    def _known(self, external: str) -> bool:
        external = self._clip(external, 200)
        for item in self._load()["items"]:
            if isinstance(item, dict) and item.get("external_id") == external:
                return True
        return False

    def _refresh_gmail(self, refresh: str) -> str:
        client_id, client_secret = self.google_app()
        client_id = str(client_id or "").strip()
        client_secret = str(client_secret or "")
        if not client_id:
            raise RecordsError(
                "Le jeton Gmail a expiré. La fenêtre Google n'est pas configurée (il manque GOOGLE_CLIENT_ID). "
                "Reconnecte Gmail dans Connecteurs. Aucune pièce n'a été ajoutée."
            )
        refresh = self._header_token(refresh)
        form = {"client_id": client_id, "refresh_token": refresh, "grant_type": "refresh_token"}
        if client_secret:
            form["client_secret"] = client_secret
        status, payload = self._call(
            "POST",
            TOKEN_URL,
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": "AlwaysBot"},
            urllib.parse.urlencode(form).encode(),
        )
        if status != 200:
            raise RecordsError(
                "Gmail a refusé de renouveler l'accès. Reconnecte-le dans Connecteurs, par la fenêtre Google. "
                "Aucune pièce n'a été ajoutée."
            )
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise RecordsError("Gmail a renvoyé une réponse illisible. Aucune pièce n'a été ajoutée.") from exc
        token = str((data or {}).get("access_token") or "") if isinstance(data, dict) else ""
        if not token:
            raise RecordsError("Gmail n'a pas renvoyé de jeton. Reconnecte-le dans Connecteurs. Aucune pièce n'a été ajoutée.")
        token = self._header_token(token)
        email = str(self._gmail_fields().get("email") or "")
        saved = {"access_token": token}
        if email:
            saved["email"] = email
        new_refresh = str(data.get("refresh_token") or "") if isinstance(data, dict) else ""
        if new_refresh:
            saved["refresh_token"] = new_refresh
        self.connectors.save("gmail", saved)
        return token

    def _bearer(self, token: str) -> dict:
        return {"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": "AlwaysBot"}

    def _header_token(self, value: str) -> str:
        text = str(value or "").strip()
        if any(ch in text for ch in "\r\n"):
            raise RecordsError("Le jeton est illisible. Aucune pièce n'a été ajoutée.")
        return text

    def _call(self, method: str, url: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
        try:
            status, payload = self.http(method, url, headers, body)
        except RecordsError:
            raise
        except Exception as exc:
            raise RecordsError("Le service n'a pas répondu. Aucune pièce n'a été ajoutée.") from exc
        if not isinstance(status, int) or isinstance(status, bool) or not isinstance(payload, (bytes, bytearray)):
            raise RecordsError("Le service a renvoyé une réponse illisible. Aucune pièce n'a été ajoutée.")
        return status, bytes(payload)

    def _gmail_fields(self) -> dict:
        try:
            fields = self.connectors.fields("gmail")
        except Exception:
            return {}
        return fields if isinstance(fields, dict) else {}

    def _remember_gmail(self, error: str, note: str) -> None:
        data = self._load()
        data["gmail_error"] = self._clip(error, 300)
        data["gmail_note"] = self._clip(note, 300)
        if not error:
            data["gmail_pull"] = int(time.time())
        self._write(data)

    def _remember_account(self, account_id: str, error: str, note: str, added: int) -> None:
        data = self._load()
        for account in data["accounts"]:
            if isinstance(account, dict) and account.get("id") == account_id:
                account["last_error"] = self._clip(error, 300)
                account["last_note"] = self._clip(note, 300)
                account["last_added"] = int(added)
                if not error:
                    account["last_pull"] = int(time.time())
                break
        self._write(data)

    def _public_account(self, account: dict, data: dict) -> dict:
        url = str(account.get("base_url") or "")
        has_secret = bool(url) and self.vault.has(self._secret_name(str(account.get("id") or "")))
        if not url:
            detail = "Non connecté. Il manque l'adresse du service."
        elif not self.vault.has(self._secret_name(str(account.get("id") or ""))):
            detail = "Non connecté. Le jeton n'est pas dans le coffre."
        else:
            detail = "Connecté"
            username = str(account.get("username") or "")
            if username:
                detail += " · " + username
        return {
            "id": account.get("id") or "",
            "name": account.get("name") or "",
            "base_url": url,
            "username": account.get("username") or "",
            "auth": account.get("auth") or "bearer",
            "project_id": account.get("project_id") or "",
            "confidential": bool(account.get("confidential")),
            "connected": has_secret,
            "status": "connected" if has_secret else "disconnected",
            "detail": detail,
            "error": account.get("last_error") or "",
            "note": account.get("last_note") or "",
        }

    def _present(self, item: dict, names: dict) -> dict:
        confidential = bool(item.get("confidential"))
        title = str(item.get("title") or "")
        filename = str(item.get("file") or "")
        if confidential:
            title = names.get(str(item.get("coffre_id") or ""), "") or "Fichier confidentiel"
            filename = title
        account_name = ""
        source = str(item.get("source") or "")
        if source == "gmail":
            source_label = "Gmail"
        elif source == "import":
            source_label = "Import"
        else:
            account = self._find_account(self._load(), str(item.get("account_id") or ""))
            account_name = str(account.get("name") or "") if account else ""
            source_label = account_name or "Compte"
        return {
            "id": item.get("id") or "",
            "kind": item.get("kind") or "invoice",
            "kind_label": KIND_LABEL.get(item.get("kind") or "", "Facture"),
            "title": title,
            "ref": item.get("ref") or "",
            "when": item.get("when") or "",
            "amount": item.get("amount") or "",
            "currency": item.get("currency") or "",
            "party": "" if confidential else (item.get("party") or ""),
            "source": source,
            "source_label": source_label,
            "account_id": item.get("account_id") or "",
            "account_name": account_name,
            "project_id": item.get("project_id") or "",
            "file": filename,
            "confidential": confidential,
            "at": int(item.get("at") or 0),
        }

    def _coffre_names(self) -> dict:
        try:
            return {str(item.get("id") or ""): str(item.get("name") or "") for item in self.coffre.public_list()}
        except (ValueError, OSError, KeyError):
            return {}

    def _find_account(self, data: dict, account_id: str):
        for account in data.get("accounts") or []:
            if isinstance(account, dict) and account.get("id") == account_id:
                return account
        return None

    def _find_item(self, data: dict, item_id: str):
        for item in data.get("items") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                return item
        return None

    def _secret_name(self, account_id: str) -> str:
        return "records:" + str(account_id or "compte") + ":secret"

    def _next(self, data: dict, prefix: str) -> str:
        used = set()
        for bucket in (data.get("accounts") or [], data.get("items") or []):
            for item in bucket:
                if isinstance(item, dict) and item.get("id"):
                    used.add(str(item["id"]))
        data["seq"] = int(data.get("seq") or 0)
        while True:
            data["seq"] += 1
            candidate = prefix + str(data["seq"])
            if candidate not in used:
                return candidate

    def _clip(self, value, limit: int) -> str:
        text = " ".join(str(value or "").split())
        text = self._redact(text)
        if len(text) > limit:
            text = text[:limit].rstrip()
        return text

    def _redact(self, text: str) -> str:
        try:
            return self.vault.redact(str(text if text is not None else ""))
        except Exception:
            return str(text or "")

    def _load(self) -> dict:
        data = self._read()
        if self._exile_secrets(data):
            self._write(data)
        return data

    def _read(self) -> dict:
        if not self.path.is_file():
            return _blank()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return _blank()
        if not isinstance(raw, dict):
            return _blank()
        base = _blank()
        base["seq"] = int(raw.get("seq") or 0) if str(raw.get("seq") or "").isdigit() or isinstance(raw.get("seq"), int) else 0
        if isinstance(raw.get("seq"), int) and not isinstance(raw.get("seq"), bool):
            base["seq"] = max(0, raw["seq"])
        for key in ("gmail_error", "gmail_note"):
            if isinstance(raw.get(key), str):
                base[key] = raw[key][:300]
        if isinstance(raw.get("gmail_pull"), int) and not isinstance(raw.get("gmail_pull"), bool):
            base["gmail_pull"] = raw["gmail_pull"]
        base["accounts"] = [item for item in raw.get("accounts") or [] if isinstance(item, dict)]
        base["items"] = [item for item in raw.get("items") or [] if isinstance(item, dict)]
        return base

    def _exile_secrets(self, data: dict) -> bool:
        changed = False
        blobs = [data]
        blobs.extend(item for item in data.get("accounts") or [] if isinstance(item, dict))
        blobs.extend(item for item in data.get("items") or [] if isinstance(item, dict))
        for obj in blobs:
            account_id = str(obj.get("id") or "")
            for key in list(obj):
                if key not in _SECRET_KEYS:
                    continue
                value = obj.get(key)
                if isinstance(value, str) and value.strip() and account_id:
                    try:
                        if not self.vault.has(self._secret_name(account_id)):
                            self.vault.put(self._secret_name(account_id), value)
                    except ValueError:
                        pass
                obj.pop(key, None)
                changed = True
        return changed

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with hold(self.path):
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            _restrict(tmp)
            tmp.replace(self.path)
            _restrict(self.path)
