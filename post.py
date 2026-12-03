"""Автопостинг ummati в Threads.
1) Если в schedule.json есть пост на текущий час (Алматы) — публикует его
   ("image" — готовая картинка, "quote/source/explain" — рисует карточку).
2) Если нет — берёт следующий неиспользованный аят из bank.json по времени суток.
   Текст аята каждый раз скачивается заново (перевод Э. Кулиева) и сверяется:
   фрагмент из банка обязан дословно совпасть с переводом, иначе аят пропускается.
   Использованные аяты записываются в used.json.
SLOT=dry:2026-10-10T16:00 — тест: рисует и кладёт карточку, но не публикует.
"""
import base64, io, json, os, re, subprocess, sys, time, datetime, urllib.request, urllib.parse, urllib.error
from zoneinfo import ZoneInfo
import kk                                          # kk.ON — казахский режим (аяты Алтая, хадисов нет)

API = "https://graph.threads.net/v1.0"
import th_token                                     # ключ Threads с автопродлением (раз в неделю)
TOKEN = th_token.get()
REPO = os.environ["GITHUB_REPOSITORY"]
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GH_HDR = {"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"}

def http(method, url, data=None, headers=None, fatal=True):
    for attempt in range(4):                      # временные сбои (5xx, обрыв сети) — повторяем до 4 раз
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            msg = f"Ошибка {method} {url.split('?')[0]} {e.code}: {e.read().decode()}"
            if e.code >= 500 and attempt < 3:
                print(msg, "— повтор через 30 с"); time.sleep(30); continue
        except (urllib.error.URLError, TimeoutError) as e:
            msg = f"Сеть {method} {url.split('?')[0]}: {e}"
            if attempt < 3:
                print(msg, "— повтор через 30 с"); time.sleep(30); continue
        if fatal:
            sys.exit(msg)
        print(msg)
        return None

def threads(method, path, **params):
    params["access_token"] = TOKEN
    q = urllib.parse.urlencode(params)
    if method == "GET":
        return http("GET", f"{API}/{path}?{q}")
    return http("POST", f"{API}/{path}", data=q.encode())

def put_file(path, raw, message):
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    payload = {"message": message, "content": base64.b64encode(raw).decode()}
    try:
        with urllib.request.urlopen(urllib.request.Request(url + "?ref=main", headers=GH_HDR), timeout=30) as r:
            payload["sha"] = json.load(r)["sha"]
    except urllib.error.HTTPError:
        pass
    http("PUT", url, data=json.dumps(payload).encode(), headers=GH_HDR)

def kuliev(ref):
    for _ in range(3):
        try:
            with urllib.request.urlopen(f"https://api.alquran.cloud/v1/ayah/{ref}/ru.kuliev", timeout=30) as r:
                d = json.load(r)["data"]
            if d.get("edition", {}).get("identifier") == "ru.kuliev":
                return d["text"].replace(" - ", " — ").strip()
        except Exception as e:
            print("alquran.cloud:", e)
            time.sleep(5)
    return None

def display_quote(q, full):
    """Фрагмент -> текст для карточки: многоточия там, где аят обрезан; внутренние кавычки «» -> „“."""
    i = full.find(q)
    s = q.strip()
    starts, ends = i == 0, i + len(q) >= len(full.rstrip())
    if not ends:
        s = s.rstrip(" ,;:—-")
        if s.endswith("."):
            s = s[:-1] + "…"
        elif not s.endswith(("!", "?", "»", "…")):
            s += "…"
    elif s.endswith((",", ";", ":", "-", "—")):
        s = s.rstrip(" ,;:—-") + "…"
    if not starts or s[:1].islower():
        s = "…" + s.lstrip("…")
    out, depth = [], 0
    for ch in s:
        if ch == "«":
            depth += 1; out.append("„")
        elif ch == "»":
            if depth: depth -= 1; out.append("“")
        else:
            out.append(ch)
    s = "".join(out)
    if depth:
        s = s.replace("„", "", depth)
    if s.endswith("“."):
        s = s[:-1]
    return s

def category(hour):
    return "m" if 6 <= hour <= 11 else "d" if 12 <= hour <= 17 else "e" if 18 <= hour <= 20 else "n"

slot = os.environ.get("SLOT") or datetime.datetime.now(ZoneInfo("Asia/Almaty")).strftime("%Y-%m-%dT%H:00")
dry = slot.startswith("dry:")
slot = slot[4:] if dry else slot
if slot == "dedup":                               # SLOT=dedup — удалить дубли в Threads (с 11/11/2026), оставить самый ранний
    uid = threads("GET", "me", fields="id")["id"]
    items, url = [], f"{API}/{uid}/threads?" + urllib.parse.urlencode(dict(fields="id,text,timestamp", limit=100, since="2026-11-11", access_token=TOKEN))
    while url and len(items) < 2000:
        r = http("GET", url)
        items += r.get("data", [])
        url = r.get("paging", {}).get("next")
    seen, gone, bad = set(), 0, 0
    for it in sorted(items, key=lambda x: x.get("timestamp", "")):
        t = (it.get("text") or "").strip()
        if not t or it.get("timestamp", "") < "2026-11-11":
            continue
        if t in seen:
            ok = http("DELETE", f"{API}/{it['id']}?access_token={TOKEN}", fatal=False)
            gone += bool(ok); bad += not ok
            time.sleep(2)
        seen.add(t)
    print("Постов проверено:", len(items), "| удалено дублей:", gone, "| не удалось:", bad)
    u = json.load(open("used.json", encoding="utf-8"))
    if int(u.get("thr_next", 1)) == 251:          # 2:244 уже висит (оставили один) — дальше идём с 2:245
        u["thr_next"] = 252
        put_file("used.json", json.dumps(u, ensure_ascii=False, indent=1).encode(), "dedup: thr_next 252")
    sys.exit(0)
ig_only = slot.startswith("ig:")                  # SLOT=ig:2026-10-22T19:30 — только Instagram (перевыложить), без Threads и видео
slot = slot[3:] if ig_only else slot
hour = int(slot[11:13])
if False:   # ПАУЗА 20/11/2026: по просьбе Арсена работает только Threads (Instagram Family выключен)
    subprocess.run([sys.executable, "ig.py"], env=dict(os.environ, SLOT=("dry:" if dry else "") + slot))
if ig_only:
    sys.exit(0)
schedule = json.load(open("schedule.json", encoding="utf-8"))
post = schedule.get(slot)
used = json.load(open("used.json", encoding="utf-8")) if os.path.exists("used.json") else {}
if False:                                         # Telegram-бот «Размышление» (аяты для голосовых) отключён по просьбе Арсена 19/10/2026
    try:
        import tg
        tg.run(put_file, datetime.datetime.now(ZoneInfo("Asia/Almaty")))
    except BaseException as e:
        print("Telegram:", e)
yt_key = f"yt {slot[:13]}"
VOICE = False                                     # ролики с голосом автора — пока не используем
if False and hour in (9, 12, 15, 18, 21) and not dry and yt_key not in used:   # ПАУЗА 20/11/2026: по просьбе Арсена работает только Threads (YouTube/TikTok/Reels)
#   # Shorts/TikTok 5 раз в день (+ Reels в 12, 18 и 21)
    try:
        # по кругу аят → хадис → поддержка (сквозной счёт роликов с 15/10/2026), ролик с ковриками — ежедневно в 21:00;
        # аят в 09 и 18 — отрывок Корана по порядку, в остальное время — «Сильный аят»
        n = (datetime.date.fromisoformat(slot[:10]) - datetime.date(2026, 10, 15)).days * 5 + (9, 12, 15, 18, 21).index(hour)
        kind = ["ayah", "hadith", "support"][n % 3]                   # сура/аят → хадис → поддержка
        wd = datetime.date.fromisoformat(slot[:10]).weekday()
        if hour == 9:                                                # YouTube: в 09 — сура/аят, в 15 — «хадис» (в kk — «Сильный аят»), в 21 — коврики
            kind = "ayah"
        if hour == 12:                                               # 12 — «Сүннет», 15 — «Әдеп» (sunnet_kk.json)
            kind = "sunna"
        if hour == 15:
            kind = "adab"
        if hour == 18:                                               # 18 — «Жүрекке демеу» (поддержка)
            kind = "support"
        if hour == 21:                                               # ролик с ковриками — каждый день в 21:00
            kind = "sale"
        if kind == "ayah":
            kind = "auto" if hour in (9, 18) else "card"
        if kk.ON and kind == "hadith":                               # казахский режим: вместо хадиса — «Сильный аят»
            kind = "card"
        spec, vref = f"{kind}:{slot[:13]}", None
        if hour == 18 and VOICE:                      # в 18:00 — ролик с голосом автора, если он записан (пока выключено)
            try:
                import tg
                vref = tg.next_voice()
            except BaseException as e:
                print("Telegram:", e)
            if vref:
                spec = f"voice:{vref}"
        YOUTUBE = True                                # лимит API ~6 загрузок в сутки: 5 Ummati (все слоты) + 1 уағыз (18:00)
        inputs = {"spec": spec, "youtube": "true" if YOUTUBE or spec.startswith("voice") else "false", "reels": "true" if hour == 21 else "false", "tiktok": "true", "threads": "true"}
        urllib.request.urlopen(urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/actions/workflows/video.yml/dispatches", method="POST", headers=GH_HDR,
            data=json.dumps({"ref": "main", "inputs": inputs}).encode()), timeout=30)
        used[yt_key] = "yt"
        put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), yt_key)
        if vref:
            tg.mark_used(vref, put_file)
        print("YouTube Shorts: сборка запущена", inputs)
    except BaseException as e:
        print("YouTube Shorts: не удалось запустить:", e)
ug_key = f"ug {slot[:13]}"
if False and hour in (9, 12, 15, 18, 21) and not dry and ug_key not in used:   # ПАУЗА 20/11/2026: по просьбе Арсена работает только Threads (Уағыз)
#   # уағыз: следующий ролик (Instagram или Telegram) — 5 раз в день; в 18 ещё и на YouTube Ummati
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/actions/workflows/uagyz.yml/dispatches", method="POST", headers=GH_HDR,
            data=json.dumps({"ref": "main", "inputs": {"mode": "post_yt" if hour == 18 else "post"}}).encode()), timeout=30)
        used[ug_key] = "ug"
        put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), ug_key)
        print("Уағыз: публикация запущена")
    except BaseException as e:
        print("Уағыз: не удалось запустить:", e)
th_key = "th_refresh " + datetime.date.fromisoformat(slot[:10]).strftime("%G-W%V")
if not dry and th_key not in used:                                   # раз в неделю продлеваем ключ Threads (живёт 60 дней)
    try:
        TOKEN = th_token.refresh(put_file)
        used[th_key] = slot
        put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), th_key)
    except BaseException as e:
        print("Threads ключ: продлить не удалось:", e)
ut_key = f"ut {slot[:13]}"
if False and hour == 20 and not dry and ut_key not in used:   # ПАУЗА 20/11/2026: по просьбе Арсена работает только Threads (Уағыз TikTok)
#                    # уағыз: 1 ролик в день в TikTok (отдельно от слотов видео)
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/actions/workflows/uagyz.yml/dispatches", method="POST", headers=GH_HDR,
            data=json.dumps({"ref": "main", "inputs": {"mode": "tt"}}).encode()), timeout=30)
        used[ut_key] = "ut"
        put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), ut_key)
        print("Уағыз: TikTok запущен")
    except BaseException as e:
        print("Уағыз: TikTok не удалось запустить:", e)
wa_key = f"wa {slot[:13]}"
if False and hour in (9, 12, 15, 20) and not dry and wa_key not in used:   # WhatsApp-канал на паузе (Арсен удалил канал 01/11/2026)           # WhatsApp-канал: готовый пост в Telegram Арсену (он пересылает вручную)
    try:
        try:
            import PIL
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pillow"], check=True)
        import wa
        wa.run(put_file, datetime.datetime.now(ZoneInfo("Asia/Almaty")))
        used[wa_key] = "wa"
        put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), wa_key)
    except BaseException as e:
        print("WhatsApp-канал: не удалось:", e)
if slot in [v for k, v in used.items() if not k.startswith(("ig", "yt", "ug", "ut", "th_", "wa"))] and not dry:
    print(f"{slot} уже опубликован"); sys.exit(0)

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pillow"], check=True)
from render import render
import content as C

pointer = None                                    # (ключ в used.json, новое значение) — двигаем только после публикации
# тест форматов: 12 часов в сутки — картинка, 12 — чистый текст (пары часов: 0–1 картинка, 2–3 текст, 4–5 картинка…)
TEXT_HOUR = (hour // 2) % 2 == 1
plain = None                                      # текст для текстового поста (≤ 500 знаков), иначе — картинка
ready = None                                      # готовые картинки (рубрика «Аят и наука»)
import science as S
sci = S.entry(slot) if hour == S.HOUR and not post and not kk.ON else None   # «Аят и наука» пока только на русском
if sci:                                           # 12:00 — «Аят и наука» (та же карусель, что в Instagram)
    got = S.build(sci)
    if not got:
        sys.exit("Не удалось получить перевод Кулиева — пропускаю час, ничего не публикую")
    ready, _, text = got
    cards = [("Аят и наука", "", "", "")]
    print("Аят и наука:", sci["refs"])
elif post:                                          # ручной пост из schedule.json
    cards = [] if post.get("image") else [(post["quote"], post["source"], post.get("explain", ""), "СЛОВА ВСЕВЫШНЕГО")]
    text = post.get("text") or post.get("explain", "")
elif kk.ON:                                       # Threads (с 01/11/2026): НА РУССКОМ, только текст. Каждый час — следующий аят,
    def thread_parts(body, tail, head=""):        # плюс «Хадис дня» и «Слово поддержки» по кругу; слова не меняем
        if len(head) + len(body) + len(tail) + 2 <= 490:
            return [head + body + "\n\n" + tail]
        ps = C.chunks(body, 480 - len(tail) - len(head) - 10)   # каждая часть с шапкой и подписью — не длиннее 490 (лимит Threads 500)
        return [(head if i == 0 else "") + f"{x} ({i + 1}/{len(ps)})" + ("\n\n" + tail if i == len(ps) - 1 else "") for i, x in enumerate(ps)]
    upd, th = {}, None
    def sahih(h):                                 # только аль-Бухари/Муслим и только «достоверный»
        return (("Бухари" in h["attr"] or "Муслим" in h["attr"])
                and (h["grade"].startswith("Достоверный") or h["grade"].startswith("Обе версии достоверные"))
                and "в совокупности" not in h["grade"])
    def hadith_post(h, head):
        a = h["attr"]
        who = "Передали аль-Бухари и Муслим" if ("Бухари" in a and "Муслим" in a) else "Передал аль-Бухари" if "Бухари" in a else "Передал Муслим"
        body = h["text"].replace("ﷺ", "(да благословит его Аллах и приветствует)").strip()
        return thread_parts(body, f"{who}. Достоверный хадис.", head)
    kind = ("ayah", "hadith", "ayah", "support")[hour % 4]   # с 03/12/2026 каждый час разный пост: аят → хадис → аят → поддержка
    if kind == "hadith":                          # Хадис дня: Энциклопедия переведённых хадисов (HadeethEnc)
        HP = [h for h in C.hadiths() if sahih(h)]
        k = int(used.get("thr_h", 0))
        h = HP[k % len(HP)]
        chain = hadith_post(h, "Хадис дня\n\n")
        upd["thr_h"] = k + 1
        print("Threads RU: хадис", k, h["id"], "| частей:", len(chain))
    elif kind == "support":                       # Слово поддержки: support.json — дословные аяты (Кулиев) и достоверные хадисы, от себя ничего
        HM = {h["id"]: h for h in C.hadiths()}
        SP_ = [it for it in json.load(open("support.json", encoding="utf-8"))
               if "ayah" in it or (it.get("hadith") in HM and sahih(HM[it["hadith"]]))]
        k = int(used.get("thr_s", 0))
        it = SP_[k % len(SP_)]
        if "ayah" in it:                          # "2:155" или диапазон "2:155-157" — аяты подряд, каждый дословно
            s0, a0 = str(it["ayah"]).split(":")
            lo, hi = (a0.split("-") + [a0])[:2]
            texts = []
            for x in range(int(lo), int(hi) + 1):
                d = C.get_json(f"https://api.alquran.cloud/v1/ayah/{s0}:{x}/ru.kuliev")
                if not d or d.get("data", {}).get("edition", {}).get("identifier") != "ru.kuliev":
                    sys.exit("Threads: перевод Кулиева не получен — час пропускаю")
                texts.append(d["data"]["text"].replace(" - ", " — ").strip())
            ref = f"аяты {lo}–{hi}" if hi != lo else f"аят {lo}"
            chain = thread_parts(f"«{' '.join(texts)}»",
                                 f"Коран, сура «{C.NAMES[int(s0) - 1]}», {ref}. Перевод смыслов Э. Кулиева.",
                                 "Слово поддержки\n\n")
        else:
            chain = hadith_post(HM[it["hadith"]], "Слово поддержки\n\n")
        upd["thr_s"] = k + 1
        print("Threads RU: поддержка", k, it, "| частей:", len(chain))
    else:
        n = int(used.get("thr_next", 1))
        d = C.get_json(f"https://api.alquran.cloud/v1/ayah/{(n - 1) % 6236 + 1}/ru.kuliev")
        if not d or d.get("data", {}).get("edition", {}).get("identifier") != "ru.kuliev":
            sys.exit("Threads: перевод Кулиева не получен — час пропускаю")
        d = d["data"]; s_, a_ = d["surah"]["number"], d["numberInSurah"]
        t_ = d["text"].replace(" - ", " — ").strip()
        chain = thread_parts(f"«{t_}»", f"Коран, сура «{C.NAMES[s_ - 1]}», аят {a_}. Перевод смыслов Э. Кулиева.", "Аят дня\n\n")
        taf = None
        try:
            taf = C.tafsir(s_, a_)                # ас-Саади толкует группами — один и тот же отрывок не повторяем
        except Exception as e:
            print("тафсир:", e)
        if taf:
            import hashlib
            th = hashlib.md5(taf[0].encode()).hexdigest()[:10]
            if th != used.get("thr_taf"):
                chain += thread_parts(f"Смысл: {taf[0]}", f"{taf[1]}. Перевод Э. Кулиева, сокращено.")
            upd["thr_taf"] = th
        upd["thr_next"] = n + 1
        print("Threads RU: аят", n, f"{s_}:{a_}", "| частей:", len(chain))
    if dry:
        print("\n---\n".join(chain)); sys.exit(0)
    if used.get(f"slot {slot}"):
        print("Этот час уже опубликован — повтор не нужен"); sys.exit(0)
    uid = threads("GET", "me", fields="id")["id"]
    prev = None
    for i, part in enumerate(chain):
        q = dict(media_type="TEXT", text=part[:495])
        if prev:
            q["reply_to_id"] = prev
        try:
            cid = threads("POST", f"{uid}/threads", **q)["id"]
            time.sleep(20)
            prev = threads("POST", f"{uid}/threads_publish", creation_id=cid)["id"]
        except SystemExit as e:
            if i == 0:
                raise
            print("продолжение не ушло, первый пост уже опубликован:", e); break
        if i == 0:                                # первый пост вышел — сразу фиксируем, чтобы не было дублей
            used[f"slot {slot}"] = slot
            used.update(upd)
            put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), f"used {slot}")
        time.sleep(5)
    print("Опубликовано", slot)
    sys.exit(0)
elif hour % 3 == 0:                               # аят → хадис → слова поддержки по кругу: 0, 3, 6… — аят Корана по порядку
    n = int(used.get("q_next", 1))
    got = C.ayah_cards((n - 1) % C.TOTAL_AYAHS + 1)
    if not got:
        sys.exit("Не удалось получить перевод Кулиева — пропускаю час, ничего не публикую")
    cards, text, ref = got
    pointer = ("q_next", n + 1)
    print("Аят", n, ref)
    if TEXT_HOUR:                                 # текстовый пост: аят целиком, дословно, если влезает
        a = C.ayah((n - 1) % C.TOTAL_AYAHS + 1)
        if a and kk.ON:
            plain = f"«{a[2]}»\n\n{kk.caption(a[0], a[1])}"
        elif a:
            plain = f"«{a[2]}»\n\nКоран, сура «{C.NAMES[a[0] - 1]}», аят {a[1]}. Перевод смыслов Э. Кулиева."
elif hour % 3 == 1 and kk.ON:                     # казахский режим: вместо хадиса — аят из подборки bank.json
    bank = [b["ref"] for b in json.load(open("bank.json", encoding="utf-8")) if not b.get("q")]
    k = int(used.get("kb_next", 0))
    s_, a_ = kk.parse_ref(bank[k % len(bank)]); t_ = kk.text(s_, a_)
    parts = C.chunks(t_)
    cards = [(C.show(p, i, len(parts)), kk.ref(s_, a_) + (f" · {i + 1}/{len(parts)}" if len(parts) > 1 else ""),
              f"{kk.sura(s_)}. {kk.SOURCE}", kk.K_QURAN) for i, p in enumerate(parts)]
    text = kk.caption(s_, a_) + "\n\n" + kk.TAGS + " #аят"
    pointer = ("kb_next", k + 1)
    if TEXT_HOUR:
        plain = f"«{t_}»\n\n{kk.caption(s_, a_)}"
    print("Аят (подборка)", k, s_, a_)
elif hour % 3 == 1:                               # 1, 4, 7… — следующий хадис
    H = C.hadiths()
    k = int(used.get("h_next", 0))
    h = H[k % len(H)]
    cards, text = C.hadith_cards(h)
    pointer = ("h_next", k + 1)
    if TEXT_HOUR:                                 # текстовый пост: ближайший хадис, который целиком влезает в 490 знаков
        for j in range(k, k + 40):
            hj = H[j % len(H)]
            intro, body = C.hadith_parts(hj)
            attr = hj.get("attr", ""); attr = attr[:1].upper() + attr[1:]
            t = (intro + "\n\n" if intro else "") + (f"«{body}»" if intro else body) + \
                f"\n\n{attr}. {hj.get('grade') or 'Хадис'}."
            if len(t) <= 490:
                plain, pointer = t, ("h_next", j + 1)
                print("Хадис текстом", j, hj["id"]); break
    print("Хадис", k, h["id"])
else:                                             # 2, 5, 8… — «Слова поддержки» (аяты и хадисы утешения, дословно)
    import support as SP
    k = int(used.get("s_next", 0))
    x = SP.item(k)
    if not x:
        sys.exit("Не удалось получить текст для «Слов поддержки» — пропускаю час")
    cards, text = SP.cards(x)
    pointer = ("s_next", k + 1)
    if TEXT_HOUR:
        plain = SP.plain(x)
    print("Поддержка", k, x[0])

if plain and len(plain) > 490:                    # длинный аят/хадис — Threads не пустит, публикуем картинкой
    print("Текст длиннее 490 знаков — публикую картинкой"); plain = None
if plain:
    paths, cards = [], [(plain[:60], "", "", "ТЕКСТ")]
elif post and post.get("image"):
    paths = [post["image"]]
elif ready:
    paths = []
    for i, img in enumerate(ready, 1):
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=90)
        path = f"cards/{slot.replace(':', '-')}_{i}.jpg"
        put_file(path, buf.getvalue(), f"card {path}")
        paths.append(path)
    time.sleep(5)
else:
    paths = []
    for i, (q, src, ex, kicker) in enumerate(cards[:20], 1):
        img = render(q, src, ex, hour, kicker=kicker)
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=90)
        path = f"cards/{slot.replace(':', '-')}" + (f"_{i}" if len(cards) > 1 else "") + ".jpg"
        put_file(path, buf.getvalue(), f"card {path}")
        paths.append(path)
    time.sleep(5)

urls = [f"https://raw.githubusercontent.com/{REPO}/main/{urllib.parse.quote(p)}" for p in paths]
print("CARDS:", [c[0][:60] for c in cards])
if dry:
    print("DRY", urls, "\n", plain or text)
    sys.exit(0)
user_id = threads("GET", "me", fields="id")["id"]
if plain:
    container = threads("POST", f"{user_id}/threads", media_type="TEXT", text=plain)
elif len(urls) == 1:
    container = threads("POST", f"{user_id}/threads", media_type="IMAGE", image_url=urls[0], text=text)
else:
    kids = [threads("POST", f"{user_id}/threads", media_type="IMAGE", image_url=u, is_carousel_item="true")["id"] for u in urls]
    time.sleep(10)
    container = threads("POST", f"{user_id}/threads", media_type="CAROUSEL", children=",".join(kids), text=text)
time.sleep(30)
result = threads("POST", f"{user_id}/threads_publish", creation_id=container["id"])
print(f"Опубликовано {slot}: {paths} -> {result}")
used[f"slot {slot}"] = slot
if pointer:
    used[pointer[0]] = pointer[1]
put_file("used.json", json.dumps(used, ensure_ascii=False, indent=1).encode(), f"used {slot}")
