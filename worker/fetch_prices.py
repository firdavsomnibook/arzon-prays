"""Arzon Prays — Telegram prays kanallarini tekshiruvchi bot.

GitHub Actions har 10 daqiqada ishga tushiradi. Ish tartibi:
  1. Firebase'ga bot login bilan kiradi.
  2. "supinfo" dan "Avtomatik yuklash" yoqilgan va prays kanali yozilgan optoviklarni oladi.
  3. Har bir kanaldagi oxirgi Excel (bo'lmasa PDF) faylni topadi.
  4. Fayl yangi bo'lsa — yuklab olib, Firebase'ga ("tgfiles/<id>__N" bo'laklari) yozadi
     va "tgprice/<id>" ga ma'lumot qoldiradi. Arzon Prays sahifasi shuni ko'rib tabloni yangilaydi.

Kerakli maxfiy sozlamalar (GitHub → Settings → Secrets and variables → Actions):
  TG_API_ID, TG_API_HASH, TG_SESSION, FB_BOT_EMAIL, FB_BOT_PASSWORD

Qo'shimcha: har ~6 soatda rasmiy saytdan (mpa.uz) referent narxlar Excelini oladi. Ro'yxat o'zgargan bo'lsa,
faylni "tgfiles/_ref" ga, ma'lumotini "tgprice/_ref" ga yozadi. Arzon Prays sahifasi (admin) uni o'qib,
tekshirib, yangi referent sifatida saqlaydi va prayslarni qayta tekshiradi.
"""
import asyncio
import base64
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

FB_API_KEY = os.environ.get("FB_API_KEY", "AIzaSyA50NZ2snvTz25g1f1xQ5L4d7T1FJhdmXc")
FB_PROJECT = os.environ.get("FB_PROJECT", "arzon-prays")
FS = f"https://firestore.googleapis.com/v1/projects/{FB_PROJECT}/databases/(default)/documents"
CHUNK = 900_000            # bitta Firestore hujjatiga sig'adigan base64 bo'lak
MAX_BYTES = 8 * 1024 * 1024
SCAN_LIMIT = 60            # kanaldagi oxirgi nechta FAYLLI xabar ko'riladi
FOLDER = os.environ.get("TG_FOLDER", "FIRMALAR")  # Telegramdagi ta'minotchilar papkasi
# shu so'zlar fayl nomida bo'lsa — bu prays emas (masalan, "Новый приход" — narxsiz yangi kelganlar e'loni)
SKIP_WORDS = ("приход", "prixod", "prihod", "новинк")
EXCEL = (".xlsx", ".xls", ".xlsm")
PDF_NEWER_HOURS = 12       # PDF Excel'dan shuncha soat yangi bo'lsagina PDF tanlanadi


# ---------------- Firebase (REST) ----------------
class Firebase:
    def __init__(self, opener=urllib.request.urlopen):
        self.token = None
        self._open = opener
        self._cred = None      # (email, parol) — kalit eskirganda qayta kirish uchun
        self._login_at = 0.0

    def _req(self, method, url, body=None, headers=None, form=False, _retry=True):
        # Firebase kaliti 1 soat yashaydi; bot soatlab ishlaydi — 45 daqiqada yangilab turamiz
        is_db = "googleapis.com/v1/projects" in url
        if is_db and self._cred and time.time() - self._login_at > 45 * 60:
            try:
                self.login(*self._cred)
            except Exception as e:
                print(f"kalitni yangilab bo'lmadi: {e}")
        st, j = self._req0(method, url, body, headers, form)
        if is_db and st in (401, 403) and self._cred and _retry:
            try:
                self.login(*self._cred)
            except Exception as e:
                print(f"qayta kirib bo'lmadi: {e}")
                return st, j
            return self._req(method, url, body, headers, form, _retry=False)
        return st, j

    def _req0(self, method, url, body=None, headers=None, form=False):
        data = None
        h = dict(headers or {})
        if body is not None:
            if form:
                data = urllib.parse.urlencode(body).encode()
                h["content-type"] = "application/x-www-form-urlencoded"
            else:
                data = json.dumps(body).encode()
                h["content-type"] = "application/json"
        if self.token and "googleapis.com/v1/projects" in url:
            h["authorization"] = "Bearer " + self.token
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with self._open(req, timeout=60) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"raw": raw.decode(errors="replace")[:300]}

    def login(self, email, password):
        st, j = self._req("POST", f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FB_API_KEY}",
                          {"email": email, "password": password, "returnSecureToken": True})
        if st != 200:
            raise RuntimeError(f"Firebase'ga kirib bo'lmadi: {j.get('error', j)}")
        self.token = j["idToken"]
        self._cred = (email, password)
        self._login_at = time.time()

    @staticmethod
    def _path(p):
        return "/".join(urllib.parse.quote(s, safe="") for s in p.split("/"))

    @staticmethod
    def _decode(fields):
        if fields and "j" in fields and "stringValue" in fields["j"]:
            try:
                return json.loads(fields["j"]["stringValue"])
            except Exception:
                return {}
        return {}

    def get(self, path):
        st, j = self._req("GET", f"{FS}/{self._path(path)}")
        if st == 404:
            return None
        if st != 200:
            raise RuntimeError(f"o'qib bo'lmadi {path}: {st} {j}")
        return self._decode(j.get("fields"))

    def set(self, path, obj):
        fields = {"j": {"stringValue": json.dumps(obj, ensure_ascii=False)},
                  "u": {"timestampValue": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}
        if isinstance(obj, dict) and isinstance(obj.get("status"), str):
            fields["s"] = {"stringValue": obj["status"]}  # navbatni arzon so'rov bilan topish uchun
        st, j = self._req("PATCH", f"{FS}/{self._path(path)}", {"fields": fields})
        if st != 200:
            raise RuntimeError(f"yozib bo'lmadi {path}: {st} {j}")

    def delete(self, path):
        st, j = self._req("DELETE", f"{FS}/{self._path(path)}")
        if st not in (200, 404):
            raise RuntimeError(f"o'chirib bo'lmadi {path}: {st} {j}")

    def list(self, coll):
        out, token = {}, ""
        for _ in range(50):
            q = "?pageSize=300" + (("&pageToken=" + urllib.parse.quote(token)) if token else "")
            st, j = self._req("GET", f"{FS}/{self._path(coll)}{q}")
            if st == 404:
                break
            if st != 200:
                raise RuntimeError(f"ro'yxatni o'qib bo'lmadi {coll}: {st} {j}")
            for d in j.get("documents", []):
                out[d["name"].rsplit("/", 1)[1]] = self._decode(d.get("fields"))
            token = j.get("nextPageToken")
            if not token:
                break
        return out

    def queued(self, coll):
        """faqat status='queued' hujjatlar — bo'sh navbat 1 ta o'qish turadi (bepul limit tejaladi)"""
        q = {"structuredQuery": {"from": [{"collectionId": coll}],
                                 "where": {"fieldFilter": {"field": {"fieldPath": "s"}, "op": "EQUAL", "value": {"stringValue": "queued"}}}}}
        st, j = self._req("POST", f"{FS}:runQuery", q)
        if st != 200:
            raise RuntimeError(f"navbatni o'qib bo'lmadi: {st} {j}")
        out = {}
        for r in (j if isinstance(j, list) else []):
            d = r.get("document")
            if d:
                out[d["name"].rsplit("/", 1)[1]] = self._decode(d.get("fields"))
        return out

    def put_file(self, sid, data: bytes, prev_n: int, meta: dict) -> int:
        b64 = base64.b64encode(data).decode()
        n = max(1, -(-len(b64) // CHUNK))
        for i in range(n):
            self.set(f"tgfiles/{sid}__{i}", {"b": b64[i * CHUNK:(i + 1) * CHUNK]})
        self.set(f"tgfiles/{sid}", dict(meta, n=n, size=len(data)))
        for i in range(n, prev_n or 0):  # eski faylning ortiqcha bo'laklari
            self.delete(f"tgfiles/{sid}__{i}")
        return n


# ---------------- Telegram ----------------
def channel_ref(v: str):
    """'@nom', 't.me/nom', 'https://t.me/s/nom', 't.me/+HASH', 't.me/joinchat/HASH', '-100…' ni Telethon tushunadigan ko'rinishga keltiradi."""
    v = (v or "").strip()
    if not v:
        return None
    if re.fullmatch(r"-?\d{5,}", v):
        return int(v)
    m = re.search(r"(?:t\.me|telegram\.me)/(?:s/)?(\+[\w-]+|joinchat/[\w-]+|[A-Za-z0-9_]{4,})", v, re.I)
    if m:
        part = m.group(1)
        if part.startswith("+") or part.lower().startswith("joinchat/"):
            return "https://t.me/" + part   # yopiq kanal taklif havolasi — akkaunt a'zo bo'lishi kerak
        return part
    if v.startswith("@"):
        return v[1:]
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", v):
        return v
    return v


def kind_of(name: str):
    n = (name or "").lower()
    if n.endswith(EXCEL):
        return "xlsx"
    if n.endswith(".pdf"):
        return "pdf"
    return None


def name_ok(name: str, match: str = "") -> bool:
    n = (name or "").lower()
    if any(w in n for w in SKIP_WORDS):
        return False
    words = [w.strip().lower() for w in re.split(r"[,;]", match or "") if w.strip()]
    return not words or any(w in n for w in words)


def pick(messages, match: str = ""):
    """Eng yangi Excel; Excel umuman yo'q yoki PDF ancha yangi bo'lsa — PDF.
    "приход" fayllari va (agar berilgan bo'lsa) nomida kalit so'z bo'lmagan fayllar o'tkazib yuboriladi."""
    ex = pd = None
    for m in messages:  # yangidan eskiga
        f = getattr(m, "file", None)
        name = getattr(f, "name", None) if f else None
        k = kind_of(name)
        if not k or not name_ok(name, match):
            continue
        if k == "xlsx" and ex is None:
            ex = m
        elif k == "pdf" and pd is None:
            pd = m
        if ex is not None and pd is not None:
            break
    if ex is None:
        return (pd, "pdf") if pd is not None else (None, None)
    if pd is not None and (pd.date - ex.date).total_seconds() > PDF_NEWER_HOURS * 3600:
        return pd, "pdf"
    return ex, "xlsx"


def _title(t):
    return getattr(t, "text", t) if t is not None else ""


async def read_folder(client, fb, log=print):
    """Telegramdagi FOLDER papkasidagi chatlar ro'yxatini "tgprice/_chats" ga yozadi; {chat_id: entity} qaytaradi."""
    from telethon.tl.functions.messages import GetDialogFiltersRequest
    from telethon import utils
    res = await client(GetDialogFiltersRequest())
    filters = getattr(res, "filters", res)
    folder = None
    for f in filters or []:
        if _title(getattr(f, "title", None)).strip().lower() == FOLDER.lower():
            folder = f
            break
    out, ents = [], {}
    if folder is None:
        log(f"'{FOLDER}' papkasi topilmadi")
    else:
        peers = list(getattr(folder, "pinned_peers", []) or []) + list(getattr(folder, "include_peers", []) or [])
        for p in peers:
            try:
                e = await client.get_entity(p)
            except Exception as ex:  # noqa
                log(f"papkadagi chatni ochib bo'lmadi: {ex}")
                continue
            cid = str(utils.get_peer_id(e))
            if cid in ents:
                continue
            ents[cid] = e
            out.append({"id": cid, "title": getattr(e, "title", None) or getattr(e, "first_name", "") or cid,
                        "username": getattr(e, "username", None) or ""})
    fb.set("tgprice/_chats", {"folder": FOLDER, "found": folder is not None, "chats": out,
                              "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    log(f"Papkada {len(out)} ta chat")
    return ents


async def run(fb: Firebase, client, log=print, folder_reader=None):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = {"lastRun": now, "checked": [], "updated": [], "errors": {}}
    try:
        ents = await (folder_reader or read_folder)(client, fb, log)
    except Exception as e:
        ents = {}
        status["folderError"] = f"{type(e).__name__}: {e}"[:200]
        log("papkani o'qib bo'lmadi: " + status["folderError"])
    sup = fb.list("supinfo")
    targets = {sid: i for sid, i in sup.items()
               if i.get("tgAuto") and ((i.get("tgChat") or "").strip() or (i.get("tgPrice") or "").strip())}
    log(f"Kuzatiladigan ta'minotchilar: {len(targets)}")
    for sid, info in targets.items():
        chat = (info.get("tgChat") or "").strip()
        source = chat or info["tgPrice"].strip()
        try:
            if chat:
                ent = ents.get(chat)
                if ent is None:
                    ent = await client.get_entity(int(chat))
            else:
                ent = await client.get_entity(channel_ref(info["tgPrice"]))
            try:
                from telethon.tl.types import InputMessagesFilterDocument
                flt = {"filter": InputMessagesFilterDocument}
            except Exception:
                flt = {}
            msgs = [m async for m in client.iter_messages(ent, limit=SCAN_LIMIT, **flt)]
            m, kind = pick(msgs, info.get("tgMatch") or "")
            status["checked"].append(sid)
            if m is None:
                status["errors"][sid] = ("kalit so'z bo'yicha fayl topilmadi: " + info["tgMatch"]) if info.get("tgMatch") else "kanalda Excel yoki PDF fayl topilmadi"
                continue
            prev = fb.get(f"tgprice/{sid}") or {}
            if prev.get("tgId") == m.id and prev.get("channel") == source:
                log(f"{sid}: yangi fayl yo'q ({prev.get('fileName')})")
                continue
            size = getattr(m.file, "size", 0) or 0
            if size > MAX_BYTES:
                status["errors"][sid] = f"fayl juda katta ({size // 1024} KB)"
                continue
            # sahifa solishtiradigan raqam: fayl vaqti; har doim oldingisidan katta bo'lishi kafolatlanadi
            key = max(int(m.date.timestamp()), (prev.get("msgId") or 0) + 1)
            data = await client.download_media(m, file=bytes)
            prev_files = fb.get(f"tgfiles/{sid}") or {}
            n = fb.put_file(sid, data, prev_files.get("n", 0), {"fileName": m.file.name})
            fb.set(f"tgprice/{sid}", {"msgId": key, "tgId": m.id, "date": m.date.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                      "fileName": m.file.name, "kind": kind, "n": n, "size": len(data),
                                      "channel": source, "fetchedAt": now})
            status["updated"].append(sid)
            log(f"{sid}: yangi {kind} — {m.file.name} ({len(data) // 1024} KB)")
        except Exception as e:  # bitta kanal xatosi boshqalarini to'xtatmasin
            msg = f"{type(e).__name__}: {e}"[:240]
            if "ChannelPrivate" in msg or "InviteHash" in msg or "not part" in msg.lower():
                msg = "kanalga kirib bo'lmadi — @shifoatuz akkaunti shu kanalga a'zo bo'lishi kerak"
            elif "No user has" in msg or "Cannot find any entity" in msg or "Nobody is using" in msg:
                msg = "kanal topilmadi — havolani yoki papkani tekshiring"
            status["errors"][sid] = msg
            log(f"{sid}: XATO {msg}")
    try:
        await check_referent(fb, client, log)
    except Exception as e:
        log(f"referent: {e}")
    fb.set("tgprice/_status", status)
    return status


# ---------------- 📋 Referent narxlar (rasmiy sayt, login kerak emas) ----------------
REF_URL = os.environ.get("REF_URL", "https://api.mpa.uz/drug-catalog-api/v2/referent-price/excel")
REF_EVERY = int(os.environ.get("REF_EVERY", str(6 * 3600)))  # necha soniyada bir tekshiriladi
REF_MIN_BYTES = 200_000
REF_MIN_ROWS = 3000
# yangi ro'yxat haqida xabar kimlarga boradi ("me" = bot akkauntining Избранное'si)
REF_NOTIFY = [x.strip() for x in os.environ.get("REF_NOTIFY", "me,@ShoxruxRuzimatov_Farm_01").split(",") if x.strip()]
_ref_next = 0.0


async def ref_notify(fb, client, meta, log=print, changed=True, first=False):
    """xabarni hali olmaganlarga yuboradi; kim olganini meta['sentTo'] da saqlaydi"""
    if client is None:
        return
    sent = list(meta.get("sentTo") or [])
    what = (meta.get("day") or meta.get("fileName") or "") + f" ({meta.get('rows', '?')} ta dori)"
    if changed and not first:
        txt = "📋 Yangi referent narxlar ro'yxati chiqdi: " + what + ".\n" + \
              "Arzon Prays'ni admin sifatida ochganingizda o'zi qo'llanadi va prayslar qayta tekshiriladi."
    else:
        txt = "📋 Referent narxlar avtomatik kuzatuvi ishlayapti. Hozirgi rasmiy ro'yxat: " + what + ".\n" + \
              "Yangi ro'yxat chiqqanda shu yerga xabar keladi."
    new = False
    for to in REF_NOTIFY:
        if to in sent:
            continue
        try:
            ent = await resolve_to(client, to)
            await client.send_message(ent, txt)
            sent.append(to)
            new = True
        except Exception as e:
            log(f"referent xabari {to} ga yuborilmadi: {e}")
    if new:
        meta["sentTo"] = sent
        fb.set("tgprice/_ref", meta)


def fetch_referent(opener=urllib.request.urlopen):
    """rasmiy saytdan eng yangi referent Excelini oladi -> (baytlar, fayl nomi, ro'yxat sanasi 'YYYY-MM-DD')"""
    req = urllib.request.Request(REF_URL, headers={"user-agent": "Mozilla/5.0 (ArzonPrays bot)", "accept": "*/*"})
    with opener(req, timeout=120) as r:
        data = r.read(MAX_BYTES + 1)
        disp = (r.headers.get("content-disposition") if getattr(r, "headers", None) else "") or ""
    if len(data) > MAX_BYTES:
        raise ValueError("fayl juda katta")
    if len(data) < REF_MIN_BYTES or data[:2] != b"PK":
        raise ValueError(f"Excel fayl kelmadi ({len(data)} bayt) — sayt bloklagan bo'lishi mumkin")
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disp, re.I)
    name = urllib.parse.unquote(m.group(1)).strip() if m else "referent-prices.xlsx"
    d = re.search(r"(\d{4}-\d{2}-\d{2})", name)
    return data, name, (d.group(1) if d else "")


def referent_key(data: bytes):
    """faylning MAZMUNI bo'yicha kalit (sayt har safar baytlarini biroz boshqacha yaratadi).
    Qatorlar tartibi va katak manzillari hisobga olinmaydi -> (kalit, qatorlar soni)"""
    z = zipfile.ZipFile(io.BytesIO(data))
    sheets = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml"))
    if not sheets:
        raise ValueError("Excel ichida varaq topilmadi")
    xml = z.read(sheets[0]).decode("utf-8", errors="replace")
    rows = re.findall(r"<row\b.*?</row>", xml, re.S)
    clean = sorted(re.sub(r'\s(?:r|spans)="[^"]*"', "", x) for x in rows)
    h = hashlib.sha1()
    for x in clean:
        h.update(x.encode())
        h.update(b"\n")
    try:
        h.update(z.read("xl/sharedStrings.xml"))
    except KeyError:
        pass
    return h.hexdigest(), max(0, len(rows) - 1)


def _xlsx_rows(data: bytes):
    """xlsx ning birinchi varag'ini qatorlar ro'yxatiga aylantiradi (kutubxonasiz)"""
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(ns + "si"):
            shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
    sheet = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml"))[0]
    out = []
    for row in ET.fromstring(z.read(sheet)).iter(ns + "row"):
        cells = {}
        for c in row.iter(ns + "c"):
            ref = c.get("r") or ""
            letters = re.match(r"[A-Z]+", ref)
            if not letters:
                continue
            col = 0
            for ch in letters.group(0):
                col = col * 26 + (ord(ch) - 64)
            t = c.get("t")
            if t == "inlineStr":
                v = "".join(x.text or "" for x in c.iter(ns + "t"))
            else:
                ve = c.find(ns + "v")
                v = ve.text if ve is not None else None
                if t == "s" and v is not None:
                    v = shared[int(v)] if int(v) < len(shared) else ""
            cells[col - 1] = v
        if cells:
            out.append([cells.get(i) for i in range(max(cells) + 1)])
    return out


def _num(v):
    if v is None:
        return None
    try:
        return float(str(v).replace("\u00a0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def referent_prices(data: bytes):
    """referent Excel -> {kalit: optom narx}; kalit — 'ИД упаковки' (bo'lmasa nomi+qadog'i)"""
    rows = _xlsx_rows(data)
    h = next((i for i, r in enumerate(rows[:50]) if re.search("торговая марка", "|".join(str(x or "") for x in r), re.I)
              and re.search("оптов", "|".join(str(x or "") for x in r), re.I)), -1)
    if h < 0:
        raise ValueError("referent fayl tanilmadi")
    head = [re.sub(r"\s+", " ", str(x or "")).strip().lower() for x in rows[h]]
    col = lambda pat: next((i for i, x in enumerate(head) if re.search(pat, x)), -1)
    cb, cp, co, ci = col("торговая марка"), col("упаковка"), col("оптов"), col("ид упаковки")
    out = {}
    for r in rows[h + 1:]:
        g = lambda i: r[i] if 0 <= i < len(r) else None
        if not g(cb):
            continue
        opt = _num(g(co))
        if opt is None:
            continue
        idv = _num(g(ci)) if ci >= 0 else None
        key = str(int(idv)) if idv else (str(g(cb)).strip().lower() + "|" + str(g(cp) or "").strip().lower())
        out[key] = round(opt, 2)
    return out


def referent_diff(old: dict, new: dict):
    """ikki referent ro'yxat farqi"""
    cheaper = sum(1 for k, v in new.items() if k in old and v < old[k])
    pricier = sum(1 for k, v in new.items() if k in old and v > old[k])
    added = sum(1 for k in new if k not in old)
    removed = sum(1 for k in old if k not in new)
    return {"old": len(old), "new": len(new), "cheaper": cheaper, "pricier": pricier, "added": added, "removed": removed}


def _fmt(n):
    return f"{int(n):,}".replace(",", " ")


def ref_change_text(meta, prev, d):
    """yangi ro'yxat haqidagi xabar: oldin/hozir soni va nima o'zgargani"""
    day, pday = meta.get("day") or meta.get("fileName") or "", prev.get("day") or prev.get("fileName") or ""
    if d is None:
        return (f"📋 Yangi referent narxlar ro'yxati chiqdi: {day} ({_fmt(meta.get('rows', 0))} ta dori).\n"
                f"Oldingisi: {pday} ({_fmt(prev.get('rows', 0))} ta dori). Farqini hisoblab bo'lmadi.\n"
                "Arzon Prays'ni admin sifatida ochganingizda o'zi qo'llanadi va prayslar qayta tekshiriladi.")
    moved = d["cheaper"] + d["pricier"] + d["added"] + d["removed"]
    head = f"📋 Referent narxlar: {pday} → {day}\nOldin: {_fmt(d['old'])} ta dori → hozir: {_fmt(d['new'])} ta dori"
    if d["new"] != d["old"]:
        head += f" ({'+' if d['new'] > d['old'] else '−'}{_fmt(abs(d['new'] - d['old']))})"
    if not moved:
        return head + "\n⚪ Narxlar O'ZGARMADI — ro'yxat bir xil, faqat fayl qayta chiqarilgan."
    return (head + "\n✅ Haqiqatan O'ZGARDI:\n"
            f"⬇️ {_fmt(d['cheaper'])} ta arzonlashdi\n⬆️ {_fmt(d['pricier'])} ta qimmatlashdi\n"
            f"➕ {_fmt(d['added'])} ta yangi qo'shildi\n✖️ {_fmt(d['removed'])} ta ro'yxatdan chiqdi\n"
            "Arzon Prays'ni admin sifatida ochganingizda o'zi qo'llanadi va prayslar qayta tekshiriladi.")


async def ref_send(client, text, log=print):
    if client is None:
        return
    for to in REF_NOTIFY:
        try:
            await client.send_message(await resolve_to(client, to), text)
        except Exception as e:
            log(f"referent xabari {to} ga yuborilmadi: {e}")


def _old_ref_file(fb, prev_files):
    n = int(prev_files.get("n") or 0)
    if not n:
        return b""
    return base64.b64decode("".join((fb.get(f"tgfiles/_ref__{i}") or {}).get("b", "") for i in range(n)))


async def check_referent(fb, client=None, log=print, opener=urllib.request.urlopen, force=False):
    global _ref_next
    if not force and time.time() < _ref_next:
        return None
    _ref_next = time.time() + REF_EVERY
    prev = fb.get("tgprice/_ref") or {}
    now = _now()
    try:
        data, name, day = fetch_referent(opener)
        key, nrows = referent_key(data)
        try:  # sarlavha va bo'sh qatorlarsiz — haqiqiy dorilar soni
            nrows = len(referent_prices(data)) or nrows
        except Exception:
            pass
        if nrows < REF_MIN_ROWS:
            raise ValueError(f"faylda qatorlar juda kam ({nrows} ta)")
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"[:200]
        fb.set("tgprice/_ref", dict(prev, checkedAt=now, error=msg, notify=REF_NOTIFY))
        log("referent: XATO " + msg)
        return None
    if prev.get("sha") == key:
        cur = dict(prev, checkedAt=now, error="", notify=REF_NOTIFY)
        if day and prev.get("day") and day != prev.get("day"):
            # saytda yangi sana bilan fayl chiqdi, lekin ichidagi ro'yxat aynan o'sha — "o'zgarmadi" deb xabar beramiz
            await ref_send(client, f"📋 mpa.uz'da yangi sanali ro'yxat chiqdi: {prev.get('day')} → {day}\n"
                                   f"Oldin: {_fmt(prev.get('rows', 0))} ta dori → hozir: {_fmt(nrows)} ta dori\n"
                                   "⚪ Hech narsa O'ZGARMADI — ro'yxat aynan oldingisi bilan bir xil.", log)
            cur.update(day=day, fileName=name)
        if "sentTo" not in cur:
            cur["sentTo"] = ["me"]  # oldingi versiya faqat "me" ga yuborgan
        fb.set("tgprice/_ref", cur)
        log(f"referent: yangi ro'yxat yo'q ({prev.get('day') or prev.get('fileName')})")
        await ref_notify(fb, client, cur, log, changed=False)  # yangi qo'shilgan qabul qiluvchilarga bir marta
        return None
    prev_files = fb.get("tgfiles/_ref") or {}
    diff = None
    if prev.get("sha"):
        try:  # eski fayl bilan solishtiramiz (ustidan yozilishidan oldin)
            old = _old_ref_file(fb, prev_files)
            if old:
                diff = referent_diff(referent_prices(old), referent_prices(data))
        except Exception as e:
            log(f"referent: farqni hisoblab bo'lmadi: {e}")
    n = fb.put_file("_ref", data, prev_files.get("n", 0), {"fileName": name})
    meta = {"msgId": max(int(time.time()), (prev.get("msgId") or 0) + 1), "sha": key, "fileName": name, "day": day,
            "rows": nrows, "n": n, "size": len(data), "fetchedAt": now, "checkedAt": now, "error": "", "kind": "ref",
            "notify": REF_NOTIFY}
    fb.set("tgprice/_ref", meta)
    log(f"referent: yangi ro'yxat — {name} ({nrows} qator) {diff or ''}")
    if prev.get("sha"):
        if diff is not None:
            meta["diff"] = diff
        if client is not None:
            meta["sentTo"] = list(REF_NOTIFY)
        fb.set("tgprice/_ref", meta)
        await ref_send(client, ref_change_text(meta, prev, diff), log)
    else:
        await ref_notify(fb, client, meta, log, changed=True, first=True)
    return meta


# ---------------- ✈️ Buyurtmalarni agentlarga yuborish (sayt "Hammasiga jo'natish") ----------------
OUTBOX_LOOP_SEC = int(os.environ.get("OUTBOX_LOOP_SEC", "19800"))  # bitta ishga tushishda ~5.5 soat ishlaydi
OUTBOX_POLL = 5            # navbat har 5 soniyada tekshiriladi (bo'sh navbat = 1 o'qish)
PRICE_EVERY = 600          # prayslar har 10 daqiqada


def _now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def out_file(fb, key, n):
    b64 = "".join((fb.get(f"outfiles/{key}__{i}") or {}).get("b", "") for i in range(int(n or 1)))
    return base64.b64decode(b64) if b64 else b""


async def resolve_to(client, to, name=""):
    """@nom, t.me/nom, +998... raqam yoki 'me' -> Telegram suhbatdoshi"""
    v = str(to or "").strip()
    if not v:
        raise ValueError("manzil yo'q")
    if v == "me":
        return "me"
    m = re.search(r"(?:t\.me/|telegram\.me/)([A-Za-z0-9_]+)", v, re.I)
    if m:
        return await client.get_entity(m.group(1))
    if v.startswith("@"):
        return await client.get_entity(v[1:])
    digits = re.sub(r"\D", "", v)
    if len(digits) >= 9:
        if len(digits) == 9:
            digits = "998" + digits
        phone = "+" + digits
        try:
            return await client.get_entity(phone)
        except Exception:
            from telethon.tl.functions.contacts import ImportContactsRequest
            from telethon.tl.types import InputPhoneContact
            r = await client(ImportContactsRequest([InputPhoneContact(client_id=0, phone=phone, first_name=(name or "Agent")[:60], last_name="")]))
            if r.users:
                return r.users[0]
            raise ValueError(f"{phone} raqami Telegram'da topilmadi (yoki raqam yashirilgan) — agentning @username'ini kiriting")
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", v):
        return await client.get_entity(v)
    raise ValueError("manzil tushunarsiz: " + v)


async def process_outbox(fb, client, log=print, full=True):
    if full or not hasattr(fb, "queued"):
        box = fb.list("outbox")
    else:
        try:
            box = fb.queued("outbox")
        except Exception as e:  # arzon so'rov ishlamasa — buyurtma kechikmasin, to'liq ro'yxat o'qiladi
            log(f"navbat so'rovi ishlamadi, to'liq o'qiyman: {e}")
            box = fb.list("outbox")
    now = dt.datetime.now(dt.timezone.utc)
    sent = 0
    for oid, o in sorted(box.items(), key=lambda kv: kv[1].get("at", "")):
        st = o.get("status")
        # eski (7 kundan) yozuvlarni tozalash
        try:
            age = (now - dt.datetime.fromisoformat(str(o.get("at", "")).replace("Z", "+00:00"))).days
        except Exception:
            age = 0
        if st in ("sent", "error") and age > 3:
            fb.delete(f"outbox/{oid}")
            continue
        if st != "queued":
            continue
        o["status"] = "sending"
        fb.set(f"outbox/{oid}", o)
        try:
            ent = await resolve_to(client, o.get("to"), o.get("supName", ""))
            await client.send_message(ent, o.get("text") or "Buyurtma")
            import io
            for f in o.get("files", []):
                data = out_file(fb, f["key"], f.get("n"))
                if not data:
                    raise ValueError("fayl topilmadi: " + f.get("name", ""))
                bio = io.BytesIO(data)
                bio.name = f.get("name") or "buyurtma"
                await client.send_file(ent, bio, caption=f.get("caption") or None, force_document=not f.get("photo"))
                await asyncio.sleep(1)
            o.update(status="sent", sentAt=_now(), error="")
            for f in o.get("files", []):
                for i in range(int(f.get("n") or 1)):
                    fb.delete(f"outfiles/{f['key']}__{i}")
            sent += 1
            log(f"yuborildi: {o.get('supName')} -> {o.get('to')}")
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:240]
            if "No user has" in msg or "Nobody is using" in msg or "Cannot find any entity" in msg:
                msg = "Telegram'da bunday foydalanuvchi topilmadi — manzilni tekshiring"
            elif "FloodWait" in msg or "PeerFlood" in msg:
                msg = "Telegram vaqtincha chekladi (juda ko'p xabar) — keyinroq qayta jo'nating"
            o.update(status="error", error=msg)
            log(f"XATO {o.get('supName')}: {msg}")
        fb.set(f"outbox/{oid}", o)
        await asyncio.sleep(3)
    return sent


async def outbox_loop(fb, client, seconds=OUTBOX_LOOP_SEC, log=print, price_fn=None):
    loop = asyncio.get_event_loop()
    end = loop.time() + seconds
    next_price = loop.time() + PRICE_EVERY
    started = _now()
    ends_at = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    next_beat = 0
    next_full = loop.time() + 900
    last_err = ""
    while True:
        if loop.time() >= next_beat:  # sayt bot tirikligini ko'rsin
            next_beat = loop.time() + 60
            try:
                fb.set("tgprice/_bot", {"beat": _now(), "startedAt": started, "endsAt": ends_at, "run": os.environ.get("GITHUB_RUN_NUMBER", ""), "err": last_err})
            except Exception as e:
                log(f"heartbeat: {e}")
        full = loop.time() >= next_full  # 15 daqiqada bir marta to'liq ko'rib chiqish (ehtiyot chorasi + tozalash)
        if full:
            next_full = loop.time() + 900
        try:
            await process_outbox(fb, client, log, full=full)
            last_err = ""
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"[:200]
            log(f"navbatni o'qib bo'lmadi: {e}")
        if price_fn and loop.time() >= next_price:
            next_price = loop.time() + PRICE_EVERY
            try:
                await price_fn()
            except Exception as e:
                log(f"prayslarni tekshirib bo'lmadi: {e}")
        # kechasi (Toshkent 00:00–06:00) navbat sekinroq tekshiriladi — bepul limit tejaladi
        poll = 60 if dt.datetime.now(dt.timezone.utc).hour in (19, 20, 21, 22, 23, 0) and OUTBOX_POLL < 60 and seconds > 3600 else OUTBOX_POLL
        if loop.time() + poll >= end:
            break
        await asyncio.sleep(poll)


async def main():
    need = ["TG_API_ID", "TG_API_HASH", "TG_SESSION", "FB_BOT_EMAIL", "FB_BOT_PASSWORD"]
    miss = [k for k in need if not os.environ.get(k)]
    if miss:
        print("Yetishmayotgan maxfiy sozlamalar: " + ", ".join(miss))
        sys.exit(1)
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    fb = Firebase()
    fb.login(os.environ["FB_BOT_EMAIL"], os.environ["FB_BOT_PASSWORD"])
    client = TelegramClient(StringSession(os.environ["TG_SESSION"]), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await client.connect()
    try:
        if not await client.is_user_authorized():
            fb.set("tgprice/_status", {"lastRun": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       "error": "Telegram sessiyasi bekor bo'lgan — tools/tg_login.py ni qayta ishga tushiring"})
            print("Telegram sessiyasi bekor bo'lgan")
            sys.exit(2)
        await client.get_dialogs()  # chatlar ro'yxatini keshga oladi (id bo'yicha topish uchun)
        try:
            await process_outbox(fb, client)  # navbatda turgan buyurtmalar — avval shular
        except Exception as e:
            print(f"navbat: {e}")
        await run(fb, client)
        await outbox_loop(fb, client, price_fn=lambda: run(fb, client))
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
