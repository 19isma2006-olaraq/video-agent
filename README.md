# Telegram video agenti

Telegram-a səsli mesaj atırsan, agent hazır video qaytarır. Ssenarini özü qurur, şəkilləri çəkir və onlara baxır, səsləndirir, montaj edir, yoxlayır və göndərir. Addımların sırası kodda yazılmayıb: növbəti addımı hər dəfə model seçir.

## Nə necə işləyir

| Hissə | İndi | Qiymət |
|---|---|---|
| Beyin | DeepSeek `deepseek-flash` (sonra bir sətirlə Claude) | DeepSeek balansından |
| Səsli mesajın tanınması | Groq Whisper (türkcə, ingiliscə, rusca) | pulsuz plan |
| Şəkillər | Higgsfield, Seedream 5.0 Flash | şəkli 0,5 kredit |
| Səs | Higgsfield, Eleven v4 (emosiyalı; türkcə, azərbaycanca, ingiliscə, rusca) | hər 50 simvola 0,23 kredit |
| Montaj | FFmpeg + OpenCV | pulsuz |

## Quraşdırma

Python mühiti, FFmpeg və səs modelləri bu kompüterdə artıq qurulub. Qalan yalnız açarlardır:

1. `.env.example` faylını `.env` adı ilə kopyala.
2. `.env` faylını doldur:
   - **Telegram:** @BotFather → `/newbot`. Yeni bot lazımdır, köhnə botun tokeni olmaz.
   - **DeepSeek:** platform.deepseek.com → API keys.
   - **Groq:** console.groq.com → API Keys.
3. Higgsfield girişi bitibsə («sign in again» xətası), yenidən daxil ol:
   `.\vendor\higgsfield\node_modules\@higgsfield\cli\vendor\hf.exe auth login`
4. Yoxla və işə sal:

```powershell
.\.venv\Scripts\python -m video_agent doctor --online
.\.venv\Scripts\python -m video_agent telegram
```

Ev Wi-Fi-ı Telegram-ı bağlayırsa, telefonun hotspotundan və ya VPN-dən istifadə et.

## Telegram-da

Səsli mesaj at və ya yaz: «Deniz feneri hakkında 40 saniyelik bir video yap». Sonra düzəliş de: «3. resmi değiştir», «sonunu kısalt», «altyazısız ver». Agent yalnız lazım olanı yenidən edir.

| Əmr | Nə edir |
|---|---|
| `/yeni` | Yeni layihə |
| `/dayan` | Cari addımdan sonra dayandırır, növbəni təmizləyir |
| `/durum` | Layihənin vəziyyəti |
| `/kredit` | Kredit limiti |

## Limitlər

- **Higgsfield: bir videoya ən çox 15, bütün test mərhələsi üçün cəmi 30 kredit.** Limit koddadır, agent onu keçə bilməz, `.env` onu yalnız azalda bilər. Hər xərcdən əvvəl Telegram-da dəqiq mətn və qiymətlə icazə istənir. Mətn, emosiya və ya səs dəyişsə və ya şəkil yenidən çəkilsə, yeni icazə lazımdır. Səsin sürətini dəyişmək pulsuzdur.
- Bir tapşırıq: ən çox 40 addım, 20 şəkil, 0,05 $ model xərci və 25 dəqiqə. Limit dolanda agent dayanır və bunu yazır.
- Bot yalnız `.env`-dəki chat ID-lərə cavab verir.

## Sınaq

```powershell
.\.venv\Scripts\python -m video_agent demo tr    # açarsız nümunə video (tr, en, ru)
.\.venv\Scripts\python -m pytest                 # testlər, şəbəkəsiz və xərcsiz
```

Fon musiqisi üçün faylları `assets/music` qovluğuna qoy. Agentin hər addımı `data/trace.log` faylında görünür.

## Mənbələr

Şrift: Montserrat (SIL OFL). Nümunə səsi: Piper (yalnız `demo` üçün). Skill-lərdəki bəzi fikirlər [higgsfield-ai/skills](https://github.com/higgsfield-ai/skills) (MIT) və öz `cinematic-painterly-scene-style`, `social-video-editor` skill-lərindən uyğunlaşdırılıb.
