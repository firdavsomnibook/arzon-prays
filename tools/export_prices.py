"""Arzon Prays — ma'lumotlarni boshqa dasturga (masalan dorixona dasturiga) chiqarish.

Arzon Prays bazasidan (Firebase) prayslarni, referent narxlarni va buyurtmalarni o'qib,
CSV fayllarga yozadi. CSV ni Excel ochadi va deyarli har qanday dastur import qila oladi.
Faqat O'QIYDI — Arzon Prays'da hech narsa o'zgartirmaydi.

Ishlatish (Python 3.9+, qo'shimcha kutubxona kerak emas):
    # admin yoki alohida akkaunt bilan (tavsiya etiladi)
    set AP_EMAIL=...        (Linux/Mac: export AP_EMAIL=...)
    set AP_PASSWORD=...
    python export_prices.py

    # yoki "ism bilan kirish" kabi anonim kirish (Firebase'da Anonymous yoqilgan bo'lsa)
    python export_prices.py --anon

Natija (joriy papkada):
    prayslar.csv      — hamma ko'rinadigan optoviklarning hamma takliflari
    eng_arzon.csv     — har bir dori uchun eng arzon taklif
    referent.csv      — rasmiy referent narxlar ro'yxati
    buyurtmalar.csv   — berilgan buyurtmalar (har qator — bitta dori)

Batafsil: ../INTEGRATSIYA.md
"""
import argparse
import base64
import csv
import gzip
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API_KEY = "AIzaSyA50NZ2snvTz25g1f1xQ5L4d7T1FJhdmXc"  # ommaviy kalit (saytning fb.js faylida ham bor)
PROJECT = "arzon-prays"
FS = f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents"
AUTH = "https://identitytoolkit.googleapis.com/v1/accounts:"


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Kirib bo'lmadi: {e.code} {e.read()[:300]!r}")


def login(email=None, password=None, anon=False):
    if anon:
        return _post(AUTH + "signUp?key=" + API_KEY, {"returnSecureToken": True})["idToken"]
    return _post(AUTH + "signInWithPassword?key=" + API_KEY,
                 {"email": email, "password": password, "returnSecureToken": True})["idToken"]


class DB:
    """Firestore REST — Arzon Prays har hujjatni bitta "j" maydonida JSON matn qilib saqlaydi"""

    def __init__(self, token):
        self.token = token

    def _get(self, url):
        req = urllib.request.Request(url, headers={"authorization": "Bearer " + self.token})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return 200, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, {}

    @staticmethod
    def _path(p):
        return "/".join(urllib.parse.quote(s, safe="") for s in p.split("/"))

    @staticmethod
    def decode(fields):
        f = fields or {}
        if "j" in f and "stringValue" in f["j"]:
            try:
                return json.loads(f["j"]["stringValue"])
            except ValueError:
                return {}
        return {}

    def doc(self, path):
        st, j = self._get(f"{FS}/{self._path(path)}")
        if st == 404:
            return None
        if st != 200:
            raise SystemExit(f"O'qib bo'lmadi: {path} ({st})")
        return self.decode(j.get("fields"))

    def collection(self, name):
        out, token = {}, ""
        while True:
            q = "?pageSize=300" + ("&pageToken=" + urllib.parse.quote(token) if token else "")
            st, j = self._get(f"{FS}/{self._path(name)}{q}")
            if st == 404:
                return out
            if st != 200:
                raise SystemExit(f"O'qib bo'lmadi: {name} ({st})")
            for d in j.get("documents", []):
                out[d["name"].rsplit("/", 1)[1]] = self.decode(d.get("fields"))
            token = j.get("nextPageToken")
            if not token:
                return out

    def blob_json(self, asset_id):
        """katta fayl: blobs/<id> (n — bo'laklar soni, z=1 — gzip) va blobs/<id>__0..n-1 (base64 bo'laklar)"""
        meta = self.doc("blobs/" + asset_id)
        if not meta:
            raise ValueError("fayl topilmadi: " + asset_id)
        parts = []
        for i in range(int(meta.get("n") or 1)):
            c = self.doc(f"blobs/{asset_id}__{i}")
            if not c:
                raise ValueError(f"fayl bo'lagi topilmadi: {asset_id}__{i}")
            parts.append(c.get("b", ""))
        raw = base64.b64decode("".join(parts))
        if meta.get("z"):
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def write_csv(name, header, rows):
    # utf-8-sig — Excel kirill harflarini to'g'ri ochishi uchun; ajratuvchi ";" — Excel (ru/uz) uchun qulay
    with open(name, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(header)
        w.writerows(rows)
    print(f"  {name}: {len(rows)} qator")


def export(db, include_hidden=False):
    print("Referent o'qilmoqda…")
    ref_meta = db.doc("referent/current") or {}
    ref = db.blob_json(ref_meta["assetId"]) if ref_meta.get("assetId") else {"rows": []}
    rows = ref.get("rows") or []   # [savdo nomi, MNN, ishlab chiqaruvchi, qadoq, optom narx, chakana narx, ID]
    write_csv("referent.csv", ["Savdo nomi", "MNN", "Ishlab chiqaruvchi", "Qadoq", "Optom chegara", "Chakana chegara", "ID", "Ro'yxat sanasi"],
              [r[:7] + [ref_meta.get("uploadedAt", "")] for r in rows])

    hidden = set(((db.doc("watch/hidden") or {}).get("ids")) or [])
    sups = db.collection("suppliers")
    print(f"Optoviklar: {len(sups)} ta")
    offers = []
    for sid, s in sorted(sups.items(), key=lambda kv: (kv[1].get("name") or kv[0])):
        if s.get("deleted") or not s.get("assetId"):
            continue
        if sid in hidden and not include_hidden:
            print(f"  {s.get('name')}: «Ko'rinmaydi» qilingan — o'tkazildi")
            continue
        try:
            data = db.blob_json(s["assetId"])
        except Exception as e:  # bitta optovik ochilmasa ham qolganlari chiqsin
            print(f"  {s.get('name')}: ochilmadi ({e})")
            continue
        # har bir taklif: [nomi, narx, ishlab chiqaruvchi, yaroqlilik, referent qatori (-1 = topilmagan), ...]
        for it in data.get("items") or []:
            ri = it[4] if len(it) > 4 and isinstance(it[4], int) else -1
            r = rows[ri] if 0 <= ri < len(rows) else None
            offers.append({"sup": s.get("name") or sid, "sid": sid, "date": s.get("uploadedAt", ""), "name": it[0], "price": it[1],
                           "maker": it[2] if len(it) > 2 else "", "exp": it[3] if len(it) > 3 else "",
                           "ref_name": r[3] if r else "", "ref_brand": r[0] if r else "", "ref_opt": r[4] if r else "", "ref_id": r[6] if r else ""})
    head = ["Optovik", "Prays sanasi", "Dori nomi (praysdagi)", "Ishlab chiqaruvchi", "Narx", "Yaroqlilik", "Referent nomi", "Referent optom chegara", "Referent ID"]
    line = lambda o: [o["sup"], o["date"], o["name"], o["maker"], o["price"], o["exp"], o["ref_name"], o["ref_opt"], o["ref_id"]]
    write_csv("prayslar.csv", head, [line(o) for o in offers])

    best = {}
    for o in offers:
        if not isinstance(o["price"], (int, float)) or o["price"] <= 0:
            continue
        k = ("id", o["ref_id"]) if o["ref_id"] else ("nom", str(o["name"]).strip().lower())
        if k not in best or o["price"] < best[k]["price"]:
            best[k] = o
    write_csv("eng_arzon.csv", head, [line(o) for o in sorted(best.values(), key=lambda o: str(o["ref_name"] or o["name"]))])

    orders = db.collection("orders")
    ol = []
    for o in sorted(orders.values(), key=lambda o: o.get("at", "")):
        for it in o.get("items") or []:
            ol.append([o.get("date", ""), o.get("at", ""), o.get("supName", ""), o.get("staff", ""), it.get("n", ""), it.get("mk", ""), it.get("q", ""), it.get("p", "")])
    write_csv("buyurtmalar.csv", ["Sana", "Vaqt (UTC)", "Optovik", "Xodim", "Dori", "Ishlab chiqaruvchi", "Soni", "Narx"], ol)


def main():
    ap = argparse.ArgumentParser(description="Arzon Prays ma'lumotlarini CSV ga chiqarish")
    ap.add_argument("--anon", action="store_true", help="anonim kirish (email/parolsiz)")
    ap.add_argument("--all", action="store_true", help="«Ko'rinmaydi» qilingan optoviklarni ham qo'shish")
    a = ap.parse_args()
    email, pw = os.environ.get("AP_EMAIL"), os.environ.get("AP_PASSWORD")
    if not a.anon and not (email and pw):
        sys.exit("AP_EMAIL va AP_PASSWORD ni o'rnating yoki --anon bilan ishga tushiring")
    db = DB(login(email, pw, a.anon))
    export(db, include_hidden=a.all)
    print("Tayyor.")


if __name__ == "__main__":
    main()
