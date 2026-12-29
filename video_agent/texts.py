"""Everything the program itself says to the user, in Azerbaijani or English (`UI_LANGUAGE` in .env).

The agent's own replies are not here: it answers in the language of the user's message. Only fixed
program text is: help, approval cards, progress lines, warnings and buttons.
"""

from __future__ import annotations

LANGUAGES = ("az", "en")

TEXTS: dict[str, dict[str, str]] = {
    "az": {
        "help": (
            "🎬 Video agenti\n\n"
            "Səsli mesaj at və ya yaz: necə video istədiyini öz sözlərinlə de (türkcə, azərbaycanca, ingiliscə və ya "
            "rusca).\nSsenarini, şəkilləri, səsi və montajı özüm edirəm. Sonra «3-cü şəkli dəyiş» kimi düzəliş deyə "
            "bilərsən.\n\n/yeni – yeni layihə\n/dayan – işi dayandır\n/durum – vəziyyət\n/kredit – kredit limiti"
        ),
        "stop.cancelled": "⏹ Dayandırdım. Davam etmək üçün yaz və ya səslə de.",
        "stop.max_turns": "⚠️ Addım limitinə çatdım və dayandım. Video tamamlanmayıb. Davam etməyimi istəyirsənsə, «davam et» yaz.",
        "stop.max_usd": "⚠️ Bu tapşırıq üçün model xərci limitinə çatdım və dayandım. «Davam et» yazsan, davam edərəm.",
        "stop.max_time": "⚠️ Vaxt limitinə çatdım və dayandım. «Davam et» yazsan, davam edərəm.",
        "stop.max_tokens": "⚠️ Cavab yarımçıq kəsildi. «Davam et» yaz.",
        "stop.refusal": "⚠️ Model bu tapşırıqdan imtina etdi. Başqa cür ifadə etməyə çalış.",
        "stop.empty_response": "⚠️ Model boş cavab qaytardı. Bir az sonra yenidən yaz.",
        "no_stt": "🎙 Səsin tanınması hələ qoşulmayıb. Mesajını yaz.",
        "stt_failed": "⚠️ Səsi mətnə çevirə bilmədim: {error}",
        "no_words": "⚠️ Səsdə söz eşitmədim. Yenidən göndər.",
        "heard": "🎙 Eşitdiyim ({language}): «{text}»",
        "stale_approval": "ℹ️ Bu sorğu artıq cavablanıb və ya köhnəlib. Heç nə xərclənmədi.",
        "what_to_change": "✏️ Nəyi dəyişim? Yaz və ya səslə de.",
        "new_project": "🆕 Yeni layihə. Necə video istəyirsən?",
        "credits": (
            "💳 Test limiti: {line} kredit istifadə olunub, {remaining} qalıb.\n"
            "Bir videoya ən çox {video_cap} kredit. Hər video üçün bir dəfə icazə istənir."
        ),
        "restarted": "🔄 Proqram yenidən başladı, işin yarımçıq qalıb. «Davam et» yazsan, davam edərəm.",
        "balance_empty": " Model hesabının balansı bitib.",
        "model_failed": "⚠️ Model cavab vermədi, iş dayandı.{hint}\n{detail}",
        "unexpected": "⚠️ Gözlənilməz xəta, iş dayandı: {name}. Ətraflı: data/trace.log",
        "no_project": "Aktiv layihə yoxdur. Necə video istədiyini de.",
        "state.running": "işləyir",
        "state.waiting_approval": "icazəni gözləyir",
        "state.waiting_user": "cavabını gözləyir",
        "state.done": "hazırdır",
        "state.stopped": "dayanıb",
        "status": (
            "🎬 {title}\nVəziyyət: {state}\nŞəkillər: {images}/{scenes}\nSəs: {voice}\n"
            "Video versiyaları: {renders}\nModel xərci: {usd} $"
        ),
        "voice.yes": "var",
        "voice.no": "yoxdur",
        # Telegram
        "button.yes": "✅ Təsdiq et",
        "button.no": "❌ Yox",
        "button.edit": "✏️ Dəyiş",
        "private": "Bu bot şəxsidir. Chat ID: {chat}",
        "voice_too_long": "🎙 Səsli mesaj 10 dəqiqədən uzundur. Daha qısa göndər.",
        "only_voice_text": "Hələlik yalnız səsli mesaj və yazı qəbul edirəm.",
        "will_stop": "⏹ Cari addım bitən kimi dayanacağam.",
        "nothing_running": "Hazırda işləyən iş yoxdur.",
        "queue_cleared": "⏹ Növbə təmizləndi.",
        "queued": "⏳ Hazırda işləyirəm. Bunu növbəyə qoydum.",
        "voice_download_failed": "⚠️ Səsi yükləyə bilmədim: {error}",
        "command.new": "Yeni layihə başlat",
        "command.stop": "İşi dayandır",
        "command.status": "Vəziyyət",
        "command.credits": "Kredit limiti",
        "command.help": "Necə işləyir",
        # progress
        "progress.load_skill": "🧠 Düşünürəm",
        "progress.research_craft": "📚 Köməkçi agent qaydaları araşdırır",
        "progress.save_plan": "📝 Ssenari yazılır",
        "progress.fit_narration": "✂️ Köməkçi agent mətni müddətə uyğunlaşdırır",
        "progress.generate_image": "🎨 Şəkillər çəkilir",
        "progress.inspect_images": "👀 Şəkillər yoxlanır",
        "progress.generate_voiceover": "🎙 Səsləndirilir",
        "progress.render_video": "🎬 Montaj edilir",
        "progress.inspect_video": "🔍 Video yoxlanır",
        # approval card
        "approval.title": "💳 İcazə lazımdır",
        "approval.pictures": "🖼 {count} şəkil (səhnə {scenes}) · {service}: {cost} kredit",
        "approval.voice": "🎙 Səs: {names} · {service}: {cost} kredit",
        "approval.voices": "🎙 Səslər: {names} · {service}: {cost} kredit",
        "approval.narrator": "Rəvayətçi",
        "approval.script": "📜 Mətn:",
        "approval.total": "Cəmi qiymət: {credits} kredit",
        "approval.auto": "✅ Avtomatik təsdiqləndi (bu videonu artıq təsdiqləmisən): {what} · {credits} kredit",
        "budget": "İstifadə olunub: bu video {video} / {video_cap}, bütün test {total}",
        "spent": "💳 {budget} kredit",
    },
    "en": {
        "help": (
            "🎬 Video agent\n\n"
            "Send a voice message or write: describe the video you want in your own words (English, Turkish, Russian "
            "or Azerbaijani).\nI write the script and make the pictures, the voice and the edit myself. Afterwards you "
            "can ask for changes such as \"replace picture 3\".\n\n"
            "/new – new project\n/stop – stop the work\n/status – status\n/credits – credit limit"
        ),
        "stop.cancelled": "⏹ Stopped. Write or say something to continue.",
        "stop.max_turns": "⚠️ I reached the step limit and stopped. The video is not finished. Write \"continue\" if you want me to go on.",
        "stop.max_usd": "⚠️ I reached the model cost limit for this task and stopped. Write \"continue\" and I will go on.",
        "stop.max_time": "⚠️ I reached the time limit and stopped. Write \"continue\" and I will go on.",
        "stop.max_tokens": "⚠️ The answer was cut off. Write \"continue\".",
        "stop.refusal": "⚠️ The model declined this task. Try putting it differently.",
        "stop.empty_response": "⚠️ The model returned an empty answer. Write again in a moment.",
        "no_stt": "🎙 Voice recognition is not connected yet. Please write your message.",
        "stt_failed": "⚠️ I could not turn the voice into text: {error}",
        "no_words": "⚠️ I heard no words in the recording. Please send it again.",
        "heard": "🎙 What I heard ({language}): \"{text}\"",
        "stale_approval": "ℹ️ This request was already answered or is out of date. Nothing was spent.",
        "what_to_change": "✏️ What should I change? Write or say it.",
        "new_project": "🆕 New project. What video would you like?",
        "credits": (
            "💳 Test limit: {line} credits used, {remaining} left.\n"
            "At most {video_cap} credits per video. Each video asks for your approval once."
        ),
        "restarted": "🔄 The program restarted and your work was interrupted. Write \"continue\" and I will go on.",
        "balance_empty": " The model account has no balance left.",
        "model_failed": "⚠️ The model did not answer, so the work stopped.{hint}\n{detail}",
        "unexpected": "⚠️ Unexpected error, the work stopped: {name}. Details: data/trace.log",
        "no_project": "No active project. Tell me what video you would like.",
        "state.running": "working",
        "state.waiting_approval": "waiting for your approval",
        "state.waiting_user": "waiting for your answer",
        "state.done": "ready",
        "state.stopped": "stopped",
        "status": (
            "🎬 {title}\nStatus: {state}\nPictures: {images}/{scenes}\nVoice: {voice}\n"
            "Video versions: {renders}\nModel cost: ${usd}"
        ),
        "voice.yes": "ready",
        "voice.no": "not yet",
        # Telegram
        "button.yes": "✅ Approve",
        "button.no": "❌ No",
        "button.edit": "✏️ Change",
        "private": "This bot is private. Chat ID: {chat}",
        "voice_too_long": "🎙 The voice message is longer than 10 minutes. Please send a shorter one.",
        "only_voice_text": "For now I only accept voice messages and text.",
        "will_stop": "⏹ I will stop as soon as the current step is finished.",
        "nothing_running": "Nothing is running right now.",
        "queue_cleared": "⏹ Queue cleared.",
        "queued": "⏳ I am working right now. I have put this in the queue.",
        "voice_download_failed": "⚠️ I could not download the voice message: {error}",
        "command.new": "Start a new project",
        "command.stop": "Stop the work",
        "command.status": "Status",
        "command.credits": "Credit limit",
        "command.help": "How it works",
        # progress
        "progress.load_skill": "🧠 Thinking",
        "progress.research_craft": "📚 A helper agent is researching the craft",
        "progress.save_plan": "📝 Writing the script",
        "progress.fit_narration": "✂️ A helper agent is fitting the script to the length",
        "progress.generate_image": "🎨 Making the pictures",
        "progress.inspect_images": "👀 Checking the pictures",
        "progress.generate_voiceover": "🎙 Recording the voice",
        "progress.render_video": "🎬 Editing",
        "progress.inspect_video": "🔍 Checking the video",
        # approval card
        "approval.title": "💳 Approval needed",
        "approval.pictures": "🖼 {count} pictures (scenes {scenes}) · {service}: {cost} credits",
        "approval.voice": "🎙 Voice: {names} · {service}: {cost} credits",
        "approval.voices": "🎙 Voices: {names} · {service}: {cost} credits",
        "approval.narrator": "Narrator",
        "approval.script": "📜 Script:",
        "approval.total": "Total price: {credits} credits",
        "approval.auto": "✅ Approved automatically (you already approved this video): {what} · {credits} credits",
        "budget": "Used: this video {video} / {video_cap}, whole test {total}",
        "spent": "💳 {budget} credits",
    },
}

# Telegram's command menu. English names always work too (telegram_bot.ALIASES).
COMMAND_NAMES = {
    "az": [("yeni", "new"), ("dayan", "stop"), ("durum", "status"), ("kredit", "credits"), ("help", "help")],
    "en": [("new", "new"), ("stop", "stop"), ("status", "status"), ("credits", "credits"), ("help", "help")],
}

_language = "az"


def use(language: str) -> None:
    global _language
    if language not in LANGUAGES:
        raise ValueError(f"UI_LANGUAGE must be one of {', '.join(LANGUAGES)}, not {language!r}.")
    _language = language


def language() -> str:
    return _language


def t(key: str, **values: object) -> str:
    return TEXTS[_language][key].format(**values)


def commands() -> list[tuple[str, str]]:
    return [(name, t(f"command.{key}")) for name, key in COMMAND_NAMES[_language]]
