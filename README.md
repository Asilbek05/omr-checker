# OMRChecker

Guruhlar, variantli testlar, QR-blankalar, skanerlash va natijalar.

## Ishga tushirish

Python 3.11 yoki yangiroq versiya kerak.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/python -m src.web
```

[Mahalliy panelni oching](http://127.0.0.1:8000). Hisob yarating va «Tayyor namunani sinash»ni tanlang.

Server `.env` faylidan manzil, port va ma’lumotlar papkasini oladi. `OMR_SECRET_KEY` bo‘sh bo‘lsa, tizim kalitni bazada saqlaydi. Jonli kamera uchun localhost yoki HTTPS ishlating. Serverda HTTPS yoqilganda `OMR_SECURE_COOKIES=true` qo‘ying.

## Tekshiruv

```sh
.venv/bin/python -m pip install -r requirements.dev.txt
.venv/bin/python -m pytest
```

Oflayn tekshiruv uchun `python main.py -i <kirish-papkasi> -o outputs`.

[Texnik topshiriq](docs/TZ.md) · [MIT litsenziyasi](LICENSE)
