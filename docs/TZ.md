# OMRChecker texnik topshirig‘i

O‘qituvchi qog‘oz testni tayyorlaydi va tekshiradi. O‘quvchi o‘z natijasini shaxsiy havolada ko‘radi.

## Ish jarayoni

1. **Hisob.** Bitta superadmin o‘qituvchi hisobini yaratadi. O‘qituvchi o‘z kabinetida guruh va testlarini boshqaradi. Superadmin barcha kabinet, guruh, test va natijalarni ko‘ra oladi. Email orqali tiklash havolasi 30 daqiqa amal qiladi va bir marta ishlatiladi.
2. **Guruh.** Ismlarni kiritish yoki CSV/TSV’dan olish. Tahrirlash, arxiv va testlar tarixi.
3. **Test.** Oddiy test 5–60 savol, DTM sinovi 90 savol. A–D kalitlari, variant PDF’i va testdan nusxa olish.
4. **Chop etish.** Guruh uchun A4 QR-blankalar. O‘quvchi paketi tegishli variant savollari va javob varaqasidan iborat.
5. **Tekshirish.** Kamera, JPG/PNG yoki PDF. Fayllar tanlanadi va «Tekshirish» bosilgach yuklama yakuni alohida oynada ko‘rsatiladi. Shubhali javobni qo‘lda tasdiqlash yoki o‘sha varaqni qayta skanerlash mumkin.
6. **Natija.** Variant bo‘yicha tahlil, CSV, natijani e’lon qilish va shaxsiy havola.

## Qoidalar

- Oddiy testda har to‘g‘ri javob 1 ball. DTM bloklari 1,1, 3,1 va 2,1 balldan baholanadi. Maksimal ball 189. Xato va bo‘sh javob 0 ball. [Baholash mezoni](https://uzbmb.uz/upload/file/pdf/qabul2026/Baholash%20mezoni.pdf)
- Bir guruhda 240 o‘quvchigacha. Skan yuklamasi 32 MB va 60 sahifagacha. Savollar PDF’i 8 MB gacha.
- Variant almashganda eski QR bekor bo‘ladi. Takroriy skan saqlangan ballni almashtirmaydi. Shubhali varaqning avvalgi surati va javoblari yangi skan o‘qilgach yangilanadi.
- Natija e’lon qilingach shaxsiy havola ishlaydi. Qayta ochilgan testni tuzatib, yana e’lon qilish mumkin.
- SQLite ma’lumotlari va `.env` mahalliy saqlanadi. Avvalgi umumiy ma’lumotlar superadmin kabinetida ko‘rinadi.

## Qabul mezonlari

- Tayyor namuna QR orqali 8/10 chiqadi.
- 30 va 90 savollik testda ball tegishli variant kalitidan hisoblanadi.
- Shaxsiy havola e’lon qilingach ishlaydi. E’lon qilishdan oldin natijani test egasi va superadmin ko‘ra oladi.
- O‘qituvchi boshqa hisobning ma’lumotiga kira olmaydi. Superadmin boshqa kabinetdagi ma’lumotlarni ko‘radi, ularni kabinet egasi tahrirlaydi.
- Parol tiklanganda eski seanslar yopiladi va o‘qituvchi yangi parol bilan kiradi.
- Pilotda iPhone va Android’da kamida 100 ta bosma varaqni qo‘lda tekshirilgan javoblar bilan solishtirish kerak.
