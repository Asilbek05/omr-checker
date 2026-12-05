# OMRChecker texnik topshirig‘i

O‘qituvchi qog‘oz testni telefon bilan tekshiradi. Oldindan o‘quvchilar ro‘yxatini kiritish shart emas.

## Ish jarayoni

1. **Test.** Nomi, sinfi (ixtiyoriy), savollar soni (1–90) va 1–4 variant. Kalit harflar bilan yoziladi, bosib belgilanadi yoki to‘g‘ri javoblar bo‘yalgan blankani suratga olib o‘qitiladi. Kalitni skanerlashdan keyin ham kiritish mumkin.
2. **Blanka.** Har test uchun bitta A4 sahifa. Hamma o‘quvchiga bir xil, shuning uchun nusxa ko‘chirsa bo‘ladi. O‘quvchi ismini yozadi, jurnal raqamini (1–99) va variant bir nechta bo‘lsa variantini bo‘yaydi.
3. **Skanerlash.** Kamera rejimida har varaq uchun bitta bosish. JPG/PNG/PDF fayllar tanlangan zahoti tekshiriladi. QR-kod varaqni o‘z testiga yo‘naltiradi, shuning uchun turli testlar varaqlarini birga skanerlash mumkin.
4. **Tekshiruv.** Noaniq belgi yoki variant belgilanmagan varaq «Tekshirish kerak» bo‘ladi. Tekshiruv sahifasida varaq surati to‘g‘ri, xato va noaniq javoblar belgisi bilan ko‘rinadi.
5. **Ismlar.** Natijalar ro‘yxatida qo‘lda yozilgan ism surati ko‘rinadi. O‘qituvchi ismni bir marta yozsa, shu sinf va jurnal raqami keyingi testlarda o‘zi to‘ladi.
6. **Natija.** Ball, foiz, savollar bo‘yicha to‘g‘ri javoblar ulushi va Excel (.xlsx) fayli.

## Qoidalar

- Oddiy testda har to‘g‘ri javob 1 ball. 90 savollik testda DTM baholashini yoqish mumkin: bloklar 1,1, 3,1 va 2,1 ball, jami 189. Xato, bo‘sh va bir nechta bo‘yalgan javob 0 ball.
- Bir yuklama 32 MB va 60 sahifagacha.
- Aynan bir fayl qayta yuklansa, natija takrorlanmaydi. Shu varaqning yangi surati (raqam, variant, javoblar va qo‘lyozma mos kelsa) avvalgi natijani yangilaydi. Boshqa varaqda shu raqam bo‘lsa, ikkala qator «!» belgisini oladi.
- Birinchi varaq skanerlangach savollar soni va variantlar qulflanadi. Kalit va nomni istalgan vaqtda o‘zgartirish mumkin, ballar darhol qayta hisoblanadi.
- Hisoblarni admin ochadi. O‘qituvchi faqat o‘z testlarini ko‘radi. Email orqali tiklash havolasi 30 daqiqa amal qiladi va bir marta ishlatiladi.

## Qabul mezonlari

- Qiyshiq, soyali va shovqinli suratda 30 va 90 savollik blankalar to‘g‘ri o‘qiladi (`src/tests/test_app.py`).
- O‘qituvchi boshqa hisobning testi, varag‘i yoki natijasiga kira olmaydi.
- Pilotda iPhone va Android’da kamida 100 ta bosma varaqni qo‘lda tekshirilgan javoblar bilan solishtirish kerak.
