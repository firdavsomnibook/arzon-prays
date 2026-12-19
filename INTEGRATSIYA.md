# Arzon Prays — ma'lumotlarni boshqa dasturga olish

Bu hujjat Arzon Prays ma'lumotlarini **o'qib**, boshqa dasturga (masalan dorixonadagi sotuv/kirim dasturiga)
o'tkazmoqchi bo'lgan dasturchi yoki AI uchun. Arzon Prays'ni o'zgartirish shart emas — u faqat manba.

## Ikki yo'l

1. **Tayyor eksport (eng oson):** `tools/export_prices.py` ishga tushiriladi va CSV fayllar chiqadi:
   `prayslar.csv`, `eng_arzon.csv`, `referent.csv`, `buyurtmalar.csv`. Ularni dorixona dasturi import qiladi
   (CSV: UTF-8 BOM, ajratuvchi `;` — Excel to'g'ridan-to'g'ri ochadi).
   Ishga tushirish va sozlash — skript boshidagi izohda.
2. **To'g'ridan-to'g'ri o'qish:** dorixona dasturi quyidagi Firebase REST so'rovlari bilan ma'lumotni o'zi o'qiydi.

## Baza

- Firebase loyihasi: `arzon-prays`, Firestore (default), REST API.
- Hujjat: `GET https://firestore.googleapis.com/v1/projects/arzon-prays/databases/(default)/documents/<yo'l>`
- To'plam: shu manzil + `?pageSize=300` (davomi — javobdagi `nextPageToken` bilan `&pageToken=...`).
- Har so'rovda sarlavha: `Authorization: Bearer <idToken>`.

### Kirish (idToken olish)

Ommaviy API kalit (saytning `docs/fb.js` faylida ochiq turadi): `AIzaSyA50NZ2snvTz25g1f1xQ5L4d7T1FJhdmXc`

- Email/parol bilan:
  `POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=<kalit>`
  tana: `{"email": "...", "password": "...", "returnSecureToken": true}` → javobda `idToken` (1 soat amal qiladi),
  `refreshToken`.
- Anonim (saytdagi "ism bilan kirish" kabi):
  `POST https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=<kalit>`, tana: `{"returnSecureToken": true}`.
- Token yangilash: `POST https://securetoken.googleapis.com/v1/token?key=<kalit>`,
  tana (form): `grant_type=refresh_token&refresh_token=<refreshToken>` → `id_token`.

Tavsiya: dorixona dasturi uchun Firebase Console → Authentication'da **alohida akkaunt** oching.
Admin parolini boshqa dasturga bermang. Parol dastur kodiga emas, uning sozlamalariga yozilsin.

### Hujjat ichidagi ma'lumot

Arzon Prays har hujjatni **bitta `j` maydonida JSON matn** sifatida saqlaydi:

```json
{ "fields": { "j": { "stringValue": "{\"id\":\"...\",\"name\":\"...\"}" }, "u": { "timestampValue": "..." } } }
```

Ya'ni: `data = JSON.parse(fields.j.stringValue)`. Quyidagi tuzilmalar shu `data` haqida.

### Katta fayllar (blob)

Prayslar va referent ro'yxati katta, ular alohida saqlanadi:

- `blobs/<assetId>` → `{ "n": bo'laklar soni, "z": 1 bo'lsa gzip, "size": ... }`
- `blobs/<assetId>__0` … `blobs/<assetId>__<n-1>` → `{ "b": "<base64 bo'lak>" }`
- O'qish: bo'laklarni tartib bilan qo'shib → base64 decode → `z=1` bo'lsa gunzip → UTF-8 JSON.

## Bo'limlar (to'plamlar)

| Yo'l | Nima | `data` tuzilmasi |
|---|---|---|
| `suppliers/<id>` | optovik prayslari ro'yxati | `{id, name, fileName, uploadedAt, refVer, count, promoCount, assetId, deleted}` — prays o'zi `assetId` blobida |
| blob (`suppliers.assetId`) | bitta optovik praysi | `{id, name, uploadedAt, items: [...]}` |
| `referent/current` | joriy rasmiy referent | `{ver, fileName, uploadedAt, count, assetId}` |
| blob (`referent.assetId`) | referent ro'yxati | `{ver, fileName, uploadedAt, rows: [...]}` |
| `referent/previous` | oldingi referent | xuddi shunday |
| `watch/hidden` | «Ko'rinmaydi» qilingan optoviklar | `{ids: [optovik id, ...]}` |
| `supinfo/<id>` | optovik kontaktlari, Telegram | erkin obyekt |
| `orders/<id>` | berilgan buyurtmalar | `{id, sup, supName, staff, date, at, items: [{n, q, p, k, mk}]}` |
| `cart/<optovik id>` | hozirgi savat | `{items: [{n, p, q}], updatedAt}` |
| `watch/list` | izlanayotgan dorilar | `{items: [{id, q, added, seen}]}` |
| `settings/main`, `settings/company` | ustama, firma rekvizitlari | erkin obyekt |

### Optovik praysidagi bitta taklif (`items` elementi — massiv)

`[nomi, narx, ishlab_chiqaruvchi, yaroqlilik, referent_qatori, ishlab_chiqaruvchi_mos, muqobil_qatorlar, aksiyalar]`

- `narx` — so'mda (son).
- `referent_qatori` — referent `rows` massividagi indeks (`-1` = referentda topilmagan).
- `ishlab_chiqaruvchi_mos` — 1 bo'lsa referentdagi ishlab chiqaruvchi bilan aniq mos.
- `aksiyalar` — `[[nechtasiga, nechta_bepul, bepul_nomi, o'zi_bepulmi, dan, gacha, faqat_muddatli], ...]`.

### Referent qatori (`rows` elementi — massiv)

`[savdo_nomi, MNN, ishlab_chiqaruvchi, qadoq, optom_chegara_narx, chakana_chegara_narx, ID]`

### Buyurtma qatori (`orders.items`)

`{n: dori nomi, q: soni, p: narx, k: ichki kalit, mk: ishlab chiqaruvchi}`

## Muhim

- **Faqat o'qing.** Arzon Prays'dagi hujjatlarga boshqa dastur yozmasin — sayt ularni o'zi boshqaradi
  (masalan `suppliers` ni qayta yozish prayslarni buzishi mumkin).
- Prayslar yangilanadi (Telegram bot har 10 daqiqada tekshiradi). Yangiligini `suppliers/<id>.uploadedAt`
  yoki `assetId` o'zgargani bo'yicha bilsa bo'ladi.
- Narxlarni solishtirishda `effektiv narx` (aksiya hisobga olingan) Arzon Prays ichida hisoblanadi; bu yerda
  xom narx beriladi.
- Referent narxlar manbasi: `https://api.mpa.uz/drug-catalog-api/v2/referent-price/excel` (bot har 6 soatda oladi).

## SHI ONE uchun: buyurtmani kirim (prixod) qilib olish

Maqsad: Arzon Prays'da «Buyurtma berildi» bosilgan har buyurtma SHI ONE'da kirim hujjatiga aylansin.

1. `orders` to'plamini o'qing (`GET .../documents/orders?pageSize=300`). Har hujjat = bitta buyurtma:
   `{id, sup, supName, staff, date, at, items: [{n, q, p, mk}]}`.
   - `id` — buyurtma raqami. SHI ONE qaysi `id` larni olganini **o'zi saqlasin** (ikki marta kirim bo'lmasin).
   - `date` — buyurtma sanasi (YYYY-MM-DD), `at` — aniq vaqt (ISO).
   - `sup` — optovik id, `supName` — optovik nomi, `staff` — buyurtma bergan xodim.
   - `items[].n` — dori nomi (optovik praysidagidek), `q` — soni, `p` — bir dona olish narxi (so'm), `mk` — ishlab chiqaruvchi.
2. Yaroqlilik muddati va referent narxi kerak bo'lsa: `suppliers/<sup>` → `assetId` blobini oching, `items` ichidan
   nomi `n` ga teng qatorni toping → `yaroqlilik` (3-element) va `referent_qatori` (5-element).
   Referent qatori ≥ 0 bo'lsa, `referent` blobidagi `rows[referent_qatori]` → optom va chakana chegara narxlari.
3. Sotuv narxi tavsiyasi: `olish narxi × (1 + ustama%)`, lekin referent chakana chegarasidan oshmasin.
   Ustama `settings/main` dagi `markup` (odatda 20).
4. Yangi buyurtmalarni bilish: har necha daqiqada `orders` ni o'qib, hali olinmagan `id` larni kirim qiling.

Kirish uchun SHI ONE'ga Firebase Console → Authentication'da **alohida email/parol** oching (faqat o'qish uchun).
Arzon Prays hujjatlariga SHI ONE **hech narsa yozmasin**.
