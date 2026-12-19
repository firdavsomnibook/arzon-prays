# SHI ONE'ni Arzon Prays bilan bog'lash — Claude uchun topshiriq

Bu matnni SHI ONE dasturi ustida ishlayotgan Claude'ga bering.

---

Bizda ikkita dastur bor, ikkalasi ham Firebase'da:
- **Arzon Prays** — optoviklardan dori **oladi** (buyurtma beradi). Kod: https://github.com/firdavsomnibook/arzon-prays
  (sayt `docs/index.html`, Firebase ulanishi `docs/fb.js`, ma'lumotlar tuzilmasi `INTEGRATSIYA.md` da).
- **SHI ONE** — dorixonada dori **sotadi** (sen ishlayotgan dastur).

Vazifa:
1. Avval `INTEGRATSIYA.md` ni to'liq o'qi, ayniqsa «SHI ONE uchun» bo'limini.
2. SHI ONE'ga Arzon Prays'ning `orders` to'plamidan yangi buyurtmalarni o'qib, ularni **kirim (prixod)**
   hujjati qilib qo'shadigan qism qo'sh: dori nomi, soni, olish narxi, optovik, ishlab chiqaruvchi,
   yaroqlilik muddati, tavsiya sotuv narxi.
3. Bir buyurtma ikki marta kirim bo'lmasin (olingan buyurtma `id` larini SHI ONE o'z bazasida saqlasin).
4. Kirim avtomatik saqlanmasin: avval xodimga «Arzon Prays'dan yangi kirim» deb ko'rsatilsin, u tekshirib
   tasdiqlasin (soni yoki narxi farq qilishi mumkin).
5. Arzon Prays'ga faqat **o'qish** uchun kiring, u yerga hech narsa yozmang. Login va parol kodga emas,
   SHI ONE sozlamalariga yozilsin.
6. SHI ONE'dagi dori nomlari optovik praysidagidan boshqacha yozilgan bo'lishi mumkin
   ("N10" / "№10", "0,5г" / "500мг"). Mos keladigan dorini topishda buni hisobga ol, topilmasa xodimdan so'ra.

Keyingi bosqich (hozir emas): SHI ONE'dagi qoldiq va sotuvlarni Arzon Prays ko'radigan qilish.
Buning uchun SHI ONE ma'lumotlari tuzilmasini (qaysi to'plamda qoldiq va sotuv turadi) yozib qo'y.
