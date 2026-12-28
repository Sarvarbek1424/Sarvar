# QuizBot Pro (Telegram Viktorina & Test Boti)

Python (`aiogram 3` + `aiosqlite`) da yozilgan, **@QuizBot** dan ham kuchliroq Telegram test/viktorina boti.

## Asosiy imkoniyatlar

- **Barcha fayl formatlari:** `.txt`, `.md`, `.pdf`, `.docx`, `.doc`, `.xlsx`, `.xls`, `.csv`, `.tsv`, `.json`, `.pptx`, `.odt`, `.rtf`, `.html`, `.xml` (va noma'lum matnli fayllar).
- **Barcha rasm formatlari:** Telegram rasmlari, `.jpg`, `.jpeg`, `.png`, `.webp`, `.heic`, `.heif`, `.bmp`, `.tiff`, `.gif` (Gemini Vision AI yoki lokal Tesseract OCR orqali).
- **@QuizBot uslubidagi qo'lda yaratish:**
  - Sarlavha → Tavsif (`/skip`) → Ixtiyoriy savoldan oldingi matn/media → **`Savol tuzish`** tugmasi (Telegram'ning o'z *"Yangi viktorina"* oynasi) → Anonim bo'lmagan so'rovnoma tekshiruvi.
  - Qo'lda oddiy matn bilan qadam-baqadam yoki bir necha savolni birdan tashlash.
- **Qat'iy tekshiruvlar va cheklovlar:**
  - Maksimal fayl hajmi: **10 MB**.
  - Maksimal savollar soni: fayl ichida **800 tagacha**.
  - **Javoblar majburiy:** to'g'ri javobi ko'rsatilmagan fayl/rasmlar rad etilib, foydalanuvchiga xabar beriladi.
  - **Takroriy savollarni tozalash:** savoli va to'g'ri javobi bir xil bo'lgan takrorlardan faqat **bittasi** olinadi.
- **Aralashtirish va savollar soni:**
  - **15**, **25**, **30**, **50**, **Barchasi** yoki foydalanuvchi o'zi kiritgan savollar soni.
  - **Savollar tartibi aralash** keladi.
  - **Javob variantlari ham aralash** keladi (faylda `A` da turgan to'g'ri javob testda `D`, `B`, `C` da chiqishi mumkin).
- **Sozlamalar (@QuizBot skrinshotlaridagidek):**
  - *Kimlar ovoz berganini ko'rsatish* (anonim emas / anonim)
  - *Bir nechta javobga ruxsat* (Inline rejim)
  - *Qayta ovoz berishga ruxsat* (Inline rejim)
  - *Variantlarni aralashtirish*
  - *Savollarni aralashtirish*
  - *Davomiylikni cheklash* (`10s`, `15s`, `30s`, `45s`, `60s`, `2 min`, `5 min`)
- **Shaxsiy va guruhda o'ynash + Reyting:**
  - Har bir ishtirokchining to'g'ri javoblar soni va sarflangan vaqti hisoblanadi.
  - Test yakunida **G'oliblar ro'yxati** (🥇 🥈 🥉) chiqariladi va SQLite bazasida saqlanadi.

## O'rnatish va ishga tushirish

1. Kutubxonalarni o'rnating:
   ```bash
   pip install -r requirements.txt
   ```

2. `.env.example` dan `.env` faylini nusxalang:
   ```bash
   copy .env.example .env
   ```
   va `.env` ichiga Telegram `@BotFather` dan olgan **`BOT_TOKEN`** ni yozing.

3. *(Tavsiya etiladi)* Har qanday tartibsiz fayl va rasmlarni (skrinshot, qo'lyozma, PDF skan) yuqori aniqlikda o'qish uchun bepul **Google Gemini API** kalitini `GEMINI_API_KEY` ga kiriting:
   https://aistudio.google.com/apikey

   *(Agar Gemini kaliti bo'lmasa, standart tuzilgan fayllar lokal parser orqali ishlaydi; rasmlar uchun lokal Tesseract OCR o'rnatilgan bo'lishi kerak.)*

4. Botni ishga tushiring:
   ```bash
   python bot.py
   ```
