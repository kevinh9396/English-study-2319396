#!/usr/bin/env python3
"""
每週三次自動更新腳本（讀取 config.json，產出 lessons.json）
步驟 1: 計算台灣日期 ISO 週次 % 12
步驟 2: 搜尋 YouTube 候選影片並用 oEmbed 驗證存在（HTTP 200）
步驟 3: 呼叫 Gemini 審核影片（最多 5 支）
步驟 4 & 5: 呼叫 Gemini 規劃課程（含錯題簡單複習與類似題再測）並驗證格式
"""
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from google import genai
from google.genai import types

MODEL_NAME = "gemini-3.5-flash-lite"  # free tier (2.5 models retired for new users)
EXCLUDED_KEYWORDS = ("toddler", "preschool", "nursery", "abc song", "1 hour", "compilation", "full movie")
DAY_LABELS = ["週日單元", "週三單元", "週六單元"]
EMOJIS = ["👋", "🏫", "🍱", "🏃", "🧭", "🐶", "🌦️", "✨", "🚀", "😊", "⏰", "🎉"]
ACCENTS = ["indigo", "amber", "emerald"]


def gemini_call(client, **kwargs):
    """Gemini 忙線（503）或短暫限流（429）時自動等待重試，最多 5 次"""
    import time
    from google.genai import errors as genai_errors
    delay = 20
    for attempt in range(5):
        try:
            return client.models.generate_content(**kwargs)
        except (genai_errors.ServerError, genai_errors.ClientError) as e:
            code = getattr(e, "code", None) or getattr(e, "status_code", None)
            if code not in (429, 500, 503) or attempt == 4:
                raise
            print(f"Gemini busy ({code}); retrying in {delay}s...", file=sys.stderr)
            time.sleep(delay)
            delay = min(delay * 2, 120)


def get_taipei_now():
    tz_tw = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz_tw)


def verify_youtube_oembed(url: str):
    """確認 YouTube 影片真實存在並回傳 video dict"""
    m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    if not m:
        return None
    vid = m.group(1)
    clean_url = f"https://www.youtube.com/watch?v={vid}"
    oembed_url = "https://www.youtube.com/oembed?url=" + urllib.parse.quote(clean_url, safe="") + "&format=json"
    try:
        req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            title = data.get("title", "")
            channel = data.get("author_name", "")
            low = title.lower()
            if any(bad in low for bad in EXCLUDED_KEYWORDS):
                return None
            return {"videoId": vid, "url": clean_url, "title": title, "channel": channel}
    except Exception:
        return None


def video_still_available(vid: str) -> bool:
    """影片是否還能在網頁裡播放：oEmbed 回 401/403/404 代表被下架、設成私人或禁止嵌入；網路錯誤當成還在（不誤判）"""
    url = "https://www.youtube.com/oembed?url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}", safe="") + "&format=json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10):
            return True
    except urllib.error.HTTPError as e:
        return e.code not in (401, 403, 404)
    except Exception:
        return True


def parse_json_response(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


def youtube_search_ids(query: str, limit: int = 15):
    """不需 API Key：讀取 YouTube 搜尋結果頁，取出影片 ID"""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query) + "&hl=en&gl=US"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "CONSENT=YES+1",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception as e:
        print(f"YouTube search failed for '{query}': {e}", file=sys.stderr)
        return []
    return list(dict.fromkeys(re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html)))[:limit]


def search_candidates(client, topic_name: str, track: dict, queries_override=None, limit: int = 5):
    """Gemini 產生英文搜尋關鍵字（免費方案不含 Google Search 工具）→ 讀 YouTube 搜尋結果 → oEmbed 驗證"""
    cefr = track.get("cefr_target", "A2")
    channels = track.get("preferred_channels", []) or []
    sub = track.get("_kevin_sub")
    if sub == "en":
        want = (f"intermediate-to-advanced English videos for adult learners (about 5 minutes, "
                f"e.g. TED-Ed, BBC Learning English, TED talks) about '{topic_name}'")
        # en_topic_channels 裡設成 [] 代表此主題不指定頻道，讓搜尋自由找
        chmap = track.get("en_topic_channels", {}) or {}
        channels = chmap[topic_name] if topic_name in chmap else track.get("en_channels", ["TED-Ed", "BBC Learning English"])
        fallback = f"{topic_name} English lesson TED-Ed"
    elif sub == "ja":
        want = (f"very slow Japanese lessons for absolute beginners (2-5 minutes) about '{topic_name}', "
                f"taught in English (for kana topics: videos that teach how to read and write those exact "
                f"hiragana/katakana characters, e.g. 'learn hiragana ka ki ku ke ko')")
        channels = (track.get("ja_topic_channels", {}) or {}).get(topic_name) or track.get("ja_channels", [])
        fallback = f"{topic_name} Japanese for beginners slow"
    elif track.get("search_want"):
        want = track["search_want"].replace("{topic}", topic_name)
        fallback = f"{topic_name} explained for students"
    else:
        want = (f"funny animated English story videos for CEFR {cefr} learners about the topic '{topic_name}' "
                f"(under {track.get('max_duration_min', 10)} minutes)")
        fallback = f"{topic_name} animated English story {cefr}"
    prompt = f"Write 3 short English YouTube search queries to find {want}. Return ONLY a JSON array of strings."
    queries = list(queries_override or [])
    if queries_override:
        channels = []
    else:
        try:
            resp = gemini_call(client, 
                model=MODEL_NAME,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            queries = [str(q) for q in parse_json_response(resp.text) if str(q).strip()][:3]
        except Exception as e:
            print(f"Query generation failed: {e}", file=sys.stderr)
    if not queries:
        queries = [fallback]
    queries = [f"{ch} {queries[0]}" for ch in channels[:2]] + queries

    seen = set(track.get("_used_video_ids") or [])
    verified = []
    for q in queries:
        for vid in youtube_search_ids(q):
            if vid in seen:
                continue
            seen.add(vid)
            info = verify_youtube_oembed(f"https://www.youtube.com/watch?v={vid}")
            if info:
                verified.append(info)
            if len(verified) >= limit:
                return verified
    return verified


def duration_to_minutes(mmss: str) -> float:
    parts = str(mmss).split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) + int(parts[1]) / 60.0
        if len(parts) == 3:
            return int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 60.0
    except ValueError:
        pass
    return 99.0


def topic_required_ok(audit: dict, track: dict) -> bool:
    """require_topic_match=false 的班（Refugee）不要求影片主題完全對上清單主題"""
    return topic_ok(audit) or not track.get("require_topic_match", True)


def topic_ok(audit: dict) -> bool:
    """影片必須被明確判定為符合主題；欄位缺漏一律視為不符合"""
    return str(audit.get("matches_topic", "")).strip().lower() == "true"


def level_too_high(audit: dict, track: dict) -> bool:
    """reject_cefr：該班不接受的程度（例如 Refugee 班不超過 B1 → 拒絕 B2/C1/C2）"""
    level = str(audit.get("cefr_level", "")).upper()
    return any(lv in level for lv in (track.get("reject_cefr") or []))


def acceptable_fallback(audit: dict, track: dict) -> bool:
    """備援條件：主題相符、適合 13 歲、長度在該班範圍內（好笑度可放寬；設了 reject_cefr 的班程度不放寬）"""
    if not topic_required_ok(audit, track) or not bool(audit.get("suitable_for_13yo")) or level_too_high(audit, track):
        return False
    mins = duration_to_minutes(audit.get("duration_mmss", "99:00"))
    sub = track.get("_kevin_sub")
    if sub == "en":
        return float(track.get("en_min_duration_min", 3)) <= mins <= float(track.get("en_max_duration_min", 10))
    if sub == "ja":
        return float(track.get("ja_min_duration_min", 0)) <= mins <= float(track.get("ja_max_duration_min", 6))
    return float(track.get("min_duration_min", 0)) <= mins <= float(track.get("max_duration_min", 10))


def audit_video(client, video: dict, track: dict, topic_name: str = ""):
    """步驟 3：Gemini 觀看影片審核"""
    prompt = (
        "Watch this whole video carefully. Answer in JSON only: "
        '{"duration_mmss":"<total length MM:SS>","cefr_level":"<A1/A2/B1...>","speech_speed":"<slow/normal/fast>",'
        '"is_animated":true/false,"suitable_for_13yo":true/false,"funny_score_1to5":3,'
        '"summary_zh_tw":"<3 sentences Traditional Chinese>","key_english_words_heard":["..."],'
        '"sample_lines_heard":["<3 short lines actually spoken>"],'
        f'"video_main_subject":"<what the video is actually about, 1 short English phrase>",'
        f'"matches_topic":true/false (true ONLY if the main subject of the whole video is clearly: {topic_name or "any topic"}; '
        f'false if the topic is only mentioned briefly, loosely related, or the video is about something else)}}'
    )
    resp = gemini_call(client, 
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    audit = parse_json_response(resp.text)
    sub = track.get("_kevin_sub")
    if sub == "en":
        ok = (
            float(track.get("en_min_duration_min", 3))
            <= duration_to_minutes(audit.get("duration_mmss", "99:00"))
            <= float(track.get("en_max_duration_min", 10))
            and any(lv in str(audit.get("cefr_level", "")).upper() for lv in ("B1", "B2", "C1"))
            and bool(audit.get("suitable_for_13yo"))
            and topic_ok(audit)
        )
        return ok, audit
    if sub == "ja":
        ok = (
            float(track.get("ja_min_duration_min", 0))
            <= duration_to_minutes(audit.get("duration_mmss", "99:00"))
            <= float(track.get("ja_max_duration_min", 6))
            and str(audit.get("speech_speed", "")).lower() in ("slow", "normal")
            and bool(audit.get("suitable_for_13yo"))
            and topic_ok(audit)
        )
        return ok, audit
    max_min = float(track.get("max_duration_min", 10))
    accept_cefr = [x.upper() for x in (track.get("accept_cefr") or [track.get("cefr_target", "A2")])]
    level = str(audit.get("cefr_level", "")).upper()
    ok = (
        float(track.get("min_duration_min", 0)) <= duration_to_minutes(audit.get("duration_mmss", "99:00")) <= max_min
        and any(lv in level for lv in accept_cefr)
        and not level_too_high(audit, track)
        and (bool(audit.get("is_animated")) or not track.get("require_animated", True))
        and bool(audit.get("suitable_for_13yo"))
        and int(audit.get("funny_score_1to5", 0) or 0) >= int(track.get("min_funny", 3))
        and topic_required_ok(audit, track)
    )
    return ok, audit


def generate_course(client, video: dict, topic_name: str, track: dict):
    """步驟 4 & 5：根據 config.json 的程度設定產出課程 JSON（含錯題複習與類似題再測）"""
    max_w = track.get("max_sentence_words", 6)
    with_ja = bool(track.get("include_japanese", True))
    n_quiz = 6 if with_ja else 5
    ja_line = (f'- japanese: {track.get("japanese_rule", "3 個 2-3 字純平假名基本詞")}，每項含 kana, romaji, zh, emoji'
               if with_ja else "- japanese: []（空陣列；本班是純英文課，任何欄位都不可出現日文）")
    ja_quiz = ('\n  - 第 6 題: type="ja_mcq", question, options（A./B./C.）, answer, explain_zh, review_zh, retest'
               if with_ja else "")
    prompt = f"""
你是一位專業台灣國中英文老師。請根據這支影片與主題「{topic_name}」，只回傳合法 JSON。
學生設定：{track.get("student_profile", "台灣國一基礎")}
{track.get("course_context", "")}
難度規則：CEFR {track.get("cefr_target", "A2")}；例句與對話每句 3–{max_w} 個字；時態規則：{track.get("tense_rule", "只用現在式")}。

JSON 必須包含：
- watch_task_zh: 一句「注意聽」問題（答案在影片裡聽得到）
- funny_point_zh: 一句好笑看點（不劇透太多）
- vocab: 5 個英文單字（盡量取自影片），每項含 word, kk（KK 音標）, zh, example（<= {max_w} 字原創例句）, example_zh
{ja_line}
- pattern: {{"en": "...", "zh": "..."}}
- dialogue: 4 句原創簡短對話，每項含 speaker, en（<= {max_w} 字）, zh
- quiz: {n_quiz} 題，每題都必須包含 review_zh（一句簡單複習）和 retest（同題型類似題，結構與原題相同，供答錯時再測 1 次）：
  - 第 1-2 題: type="listening", listen_en（3-{max_w} 字，與 vocab 例句不同）, question_zh（不可出現英文原句）, options（三個中文選項 A./B./C.）, answer（"A"/"B"/"C"）, explain_zh, review_zh, retest
  - 第 3-4 題: type="mcq", question, options（A./B./C.）, answer, explain_zh, review_zh, retest
  - 第 5 題: type="fill", question（附中文意思的英文句子，整個單字用一段 _____ 代替，不可只挖掉單字裡的幾個字母）, answer（1 個完整的英文單字，不可只寫缺的字母）, explain_zh, review_zh, retest{ja_quiz}
"""
    resp = gemini_call(client, 
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    course = parse_json_response(resp.text)
    assert len(course.get("vocab", [])) == 5, "vocab must have 5 items"
    if with_ja:
        assert len(course.get("japanese", [])) == 3, "japanese must have 3 items"
    else:
        course["japanese"] = []
        course["quiz"] = [q for q in course.get("quiz", []) if q.get("type") != "ja_mcq"]
    assert len(course.get("dialogue", [])) == 4, "dialogue must have 4 lines"
    assert len(course.get("quiz", [])) == n_quiz, f"quiz must have {n_quiz} questions"
    return course


RETEST_RULE = "每題都必須包含 review_zh（一句簡單複習）和 retest（同題型類似題，結構與原題相同，供答錯時再測 1 次）"


def generate_kevin_en_course(client, video: dict, topic_name: str, track: dict):
    prompt = f"""
你是一位專業的成人英語教練。請根據這支影片與主題「{topic_name}」，只回傳合法 JSON。
學習者：{track.get("en_profile", "中高級英語學習者")}
難度：CEFR B1–C1，使用道地、可直接用在簡報與口說的英文。

JSON 必須包含：
- watch_task_zh: 一句「注意聽」問題（答案在影片裡聽得到）
- funny_point_zh: 一句影片亮點
- vocab: 6 個中高級英文單字或片語（取自影片），每項含 word, kk（KK 音標）, zh, example（原創例句 8–16 字）, example_zh
- grammar_notes: 2 個實用句型，每項含 pattern（英文句型字串，用 ___ 表示空格）, zh（句型中文意思，字串）, explain（中文說明用法）, example_en, example_zh
- pattern: {{"en": "可套用的句型（用 ___ 表示空格）", "zh": "中文"}}
- japanese: []（空陣列）
- dialogue: []（空陣列）
- quiz: 4 題，{RETEST_RULE}：
  - 第 1 題: type="listening", listen_en（8–16 字）, question_zh（不可出現英文原句）, options（三個中文選項 A./B./C.）, answer（"A"/"B"/"C"）, explain_zh, review_zh, retest
  - 第 2-3 題: type="mcq", question, options（A./B./C.）, answer, explain_zh, review_zh, retest
  - 第 4 題: type="fill", question（附中文意思的英文句子，整個單字用一段 _____ 代替，不可只挖掉單字裡的幾個字母）, answer（1 個完整的英文單字，不可只寫缺的字母）, explain_zh, review_zh, retest
"""
    resp = gemini_call(client, 
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    course = parse_json_response(resp.text)
    course["japanese"] = []
    course["dialogue"] = []
    for g in course.get("grammar_notes", []):
        if isinstance(g.get("pattern"), dict):
            pz = g["pattern"].get("zh", "")
            g["pattern"] = g["pattern"].get("en", "")
            if pz and not g.get("zh"):
                g["zh"] = pz
    assert len(course.get("vocab", [])) >= 4, "vocab must have >= 4 items"
    assert len(course.get("grammar_notes", [])) >= 1, "grammar_notes required"
    assert len(course.get("quiz", [])) >= 3, "quiz must have >= 3 questions"
    return course


def generate_kevin_ja_course(client, video: dict, topic_name: str, track: dict):
    if "假名" in topic_name or "濁音" in topic_name or "長音" in topic_name:
        kana_rule = (f"這是五十音課：ja_kana 要涵蓋主題「{topic_name}」裡的每一個假名（通常 5 個，最多 8 個），"
                     "japanese 的單字盡量只用這一課與前面學過的假名。")
    else:
        kana_rule = "這是生活主題課：ja_kana 挑 3 個本課單字裡的假名，順便複習五十音。"
    prompt = f"""
你是一位專教台灣成人的日語老師。請根據這支影片與主題「{topic_name}」，只回傳合法 JSON。
學習者：{track.get("ja_profile", "極簡零基礎日語")}
內容要極簡，5–8 分鐘手機讀完。

JSON 必須包含：
- watch_task_zh: 一句「注意聽」問題
- funny_point_zh: 一句學了馬上能用的亮點
- vocab: []（空陣列）
- japanese: 3 個 2–3 個假名的超基本詞（盡量取自影片），每項含 kana, romaji（用 - 分音節）, zh, emoji
- ja_phrases: 1 句極短萬用句（不超過 6 個假名），每項含 kana, romaji, zh（附使用情境）
- ja_tip: 一句白話提醒（字串，例如字形容易搞混的地方）
- ja_kana: 五十音記憶卡，每項含 char, romaji, from_word（用這個假名的簡單單字，附中文）, mnemonic（中文圖形聯想口訣）
- grammar_notes: []（空陣列）
- pattern: {{"en": "", "zh": ""}}
- dialogue: []（空陣列）
- quiz: 3 題 type="ja_mcq"，每題含 question, options（A./B./C.）, answer（只寫字母 A/B/C）, explain_zh, review_zh, retest；{RETEST_RULE}

難度規則（一定要遵守）：
- 不可出現任何漢字。單字、短句、題目裡的日文一律用平假名；只有片假名課或外來語才用片假名。
- 不教文法、不用敬語長句，只教看得懂、唸得出來的假名與單字。
- {kana_rule}
- 測驗以「看假名選讀音」「聽讀音選假名」「這個單字是什麼意思」為主，選項不可含漢字。
"""
    resp = gemini_call(client, 
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    course = parse_json_response(resp.text)
    course["vocab"] = []
    course["grammar_notes"] = []
    course["dialogue"] = []
    course["pattern"] = {"en": "", "zh": ""}
    assert len(course.get("japanese", [])) >= 2, "japanese must have >= 2 items"
    assert len(course.get("quiz", [])) >= 1, "quiz required"
    assert len(course.get("ja_kana", [])) >= 2, "ja_kana must have >= 2 items"
    # 網頁讀的欄位名稱是 kana_spotlight（kana）與 ja_tip_zh，兩種都存，舊網頁也看得到
    course["kana_spotlight"] = [
        {"kana": k.get("char") or k.get("kana", ""), "romaji": k.get("romaji", ""),
         "from_word": k.get("from_word", ""), "mnemonic": k.get("mnemonic", "")}
        for k in course.get("ja_kana", []) if isinstance(k, dict)
    ]
    if course.get("ja_tip") and not course.get("ja_tip_zh"):
        course["ja_tip_zh"] = course["ja_tip"]
    return course


def fix_choice_answer(q):
    """選擇題答案一律存成選項字母；模型偶爾回傳「B. 整句選項」，網頁會因此把答對判成答錯"""
    if not isinstance(q, dict):
        return
    opts = q.get("options")
    ans = q.get("answer")
    if not isinstance(opts, list) or not opts or not isinstance(ans, str):
        return
    m = re.match(r"^\s*([A-Da-d])(?:[.)、．:：\s]|$)", ans)
    if m:
        q["answer"] = m.group(1).upper()
        return
    strip = lambda x: re.sub(r"^[A-Da-d][.)、．:：]\s*", "", str(x).strip()).strip()
    for i, o in enumerate(opts):
        if strip(o) == strip(ans):
            q["answer"] = "ABCD"[i]
            return


def fix_fill_answer(q) -> bool:
    """填空題答案一律存成完整單字；題目有給部分字母（例如 c_ean）時，只填缺的字母也算對（accept）。
    答案和題目對不起來時回傳 False。"""
    if not isinstance(q, dict) or q.get("type") != "fill":
        return True
    ans = str(q.get("answer") or "").strip()
    if not ans:
        return False
    # 「b _ _ d _ r」這種逐字母分開的寫法先併成「b__d_r」
    # （句子裡單獨的冠詞 a 或 I 不算單字的一部分）
    text = re.sub(r"(?<![A-Za-z_])(?![aAI] )(?:[A-Za-z]_|[A-Za-z_])(?: [A-Za-z_](?![A-Za-z_]))+",
                  lambda m: m.group(0).replace(" ", "") if "_" in m.group(0) else m.group(0), str(q.get("question") or ""))
    tokens = [t for t in re.findall(r"[A-Za-z_]+", text) if "_" in t]
    token = next((t for t in tokens if re.search("[A-Za-z]", t)), None)
    if not token:
        return True  # 整個單字都挖空，答案本來就是完整單字
    pattern = re.compile("".join("([A-Za-z]+)" if part.startswith("_") else re.escape(part)
                                 for part in re.findall(r"_+|[A-Za-z]+", token)), re.I)
    prefix = re.match(r"[A-Za-z]*", token).group(0)
    suffix = re.search(r"[A-Za-z]*$", token).group(0)
    candidates = [(ans, True)] + [(w, False) for w in (prefix + ans + suffix, prefix + ans, ans + suffix)]
    for word, as_is in candidates:
        m = pattern.fullmatch(word)
        # 拼回去的單字：字尾有給字母時長度要和題目一致，避免把缺漏的答案拼成錯字
        if not m or (not as_is and suffix and len(word) != len(token)):
            continue
        q["answer"] = word
        q["accept"] = sorted({"".join(m.groups()), ans} - {word})
        return True
    return False


def drop_bad_fills(course):
    """答案救不回來的填空題不放進課程；只有再測題壞掉時，用原題當再測題"""
    keep = []
    for q in course.get("quiz", []) or []:
        if not fix_fill_answer(q):
            continue
        rt = q.get("retest")
        if isinstance(rt, dict) and not fix_fill_answer(rt):
            q["retest"] = {k: v for k, v in q.items() if k != "retest"}
        keep.append(q)
    course["quiz"] = keep
    return course


def has_bad_fill(course) -> bool:
    return any(not fix_fill_answer(x) for q in course.get("quiz", []) or [] for x in (q, q.get("retest") or {}))


def normalize_course_quiz(course):
    for q in (course or {}).get("quiz", []) or []:
        fix_choice_answer(q)
        rt = q.get("retest") if isinstance(q, dict) else None
        if isinstance(rt, dict):
            rt.setdefault("type", q.get("type"))
            fix_choice_answer(rt)
    return course


def build_lesson_for_slot(client, slot_idx: int, topic_idx: int, topic_name: str, track: dict):
    candidates = search_candidates(client, topic_name, track)
    chosen_video = None
    chosen_audit = None
    length_ok = []
    broad = list(track.get("broad_queries") or [])
    if broad:
        # 主題搜尋之後，再用較廣的關鍵字補候選影片（同一支影片不重複）
        import random
        random.shuffle(broad)
        t2 = dict(track)
        t2["_used_video_ids"] = list(track.get("_used_video_ids") or []) + [c["videoId"] for c in candidates]
        candidates = candidates + search_candidates(client, topic_name, t2, queries_override=broad[:4], limit=6)
    for cand in candidates:
        try:
            ok, audit = audit_video(client, cand, track, topic_name)
            if ok:
                chosen_video, chosen_audit = cand, audit
                break
            if acceptable_fallback(audit, track):
                length_ok.append((cand, audit))
        except Exception as e:
            print(f"Audit skip {cand['videoId']}: {e}")
    if not chosen_video and length_ok:
        chosen_video, chosen_audit = length_ok[0]
    if not chosen_video:
        # 沒有任何主題相符的影片就跳過這一輪（隔天排程會再試），不硬塞不相關的影片
        print(f"[{track.get('id')}] No on-topic candidate for '{topic_name}'; skipping this round.")
        return None
    sub = track.get("_kevin_sub")
    make_course = {"en": generate_kevin_en_course, "ja": generate_kevin_ja_course}.get(sub, generate_course)
    for attempt in range(3):
        course = normalize_course_quiz(make_course(client, chosen_video, topic_name, track))
        if not has_bad_fill(course):
            break
        print(f"[{track.get('id')}] fill answer does not match its question, attempt {attempt + 1}/3")
    course = drop_bad_fills(course)
    lesson = {
        "id": f"lesson-{slot_idx + 1}",
        "topicIndex": topic_idx,
        "dayLabel": DAY_LABELS[slot_idx],
        "topicName": topic_name,
        "emoji": EMOJIS[topic_idx % len(EMOJIS)],
        "accent": ACCENTS[slot_idx % len(ACCENTS)],
        "video": chosen_video,
        "audit": chosen_audit,
        "course": course,
    }
    if sub in ("en", "ja"):
        lesson["mode"] = f"kevin_{sub}"
        lesson["accent"] = "indigo" if sub == "en" else "amber"
    return lesson


CLONES_PENDING = {}


def load_cloud_progress():
    """讀取雲端同步紀錄（GitHub Secret: FIREBASE_SYNC_URL），回傳已解鎖／已作答／已移除的課程 ID；讀不到回傳 None"""
    url = os.environ.get("FIREBASE_SYNC_URL", "").strip()
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8")) or {}
    except Exception as e:
        print(f"Cloud progress unavailable: {e}", file=sys.stderr)
        return None
    used = set()
    removed = {k for k, v in (data.get("removedLessonIds") or {}).items() if v}
    answered = set((data.get("quizAnswers") or {}).keys())
    used.update(removed)
    used.update(answered)
    CLONES_PENDING.clear()
    for tid, lst in (data.get("generatedLessonsByTrack") or {}).items():
        items = lst if isinstance(lst, list) else list((lst or {}).values())
        used.update(l.get("id") for l in items if isinstance(l, dict) and l.get("id"))
        # 網頁上還沒作答的「變化挑戰回」：網頁會用新課替換，所以要多補這幾課
        CLONES_PENDING[tid] = sum(
            1 for l in items
            if isinstance(l, dict) and re.search(r"-auto-r\d+$", str(l.get("id", "")))
            and l.get("id") not in removed and l.get("id") not in answered)
    return used


def is_last_day_of_month(dt: datetime.datetime) -> bool:
    tomorrow = dt + datetime.timedelta(days=1)
    return tomorrow.day == 1


def main():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY secret is not set.", file=sys.stderr)
        sys.exit(1)

    with open("config.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)

    existing = {}
    if os.path.exists("lessons.json"):
        with open("lessons.json", "r", encoding="utf-8") as f:
            existing = json.load(f)

    now_tw = get_taipei_now()
    event_name = os.environ.get("EVENT_NAME", "workflow_dispatch").strip()
    target_track = os.environ.get("TARGET_TRACK", "all").strip()
    if target_track == "daily-topup":
        event_name = "schedule"  # 手動觸發「每日補課」，行為與每天排程相同
    date_label = now_tw.strftime("%Y-%m-%d")
    iso_week = now_tw.isocalendar()[1]

    # 每日排程：只在某班「還沒解鎖的存貨」少於 MIN_UNUSED_POOL 時補 1 課
    used_ids = load_cloud_progress() if event_name == "schedule" else None
    if event_name == "schedule":
        print("Daily top-up run; cloud progress " + ("loaded" if used_ids is not None else "NOT available (counting whole pool as unused)"))

    topics_12 = cfg["topics_12"]
    client = genai.Client(api_key=api_key)
    existing_tracks = {t["id"]: t for t in existing.get("tracks", [])}
    out_tracks = []

    for track in cfg["tracks"]:
        tid = track["id"]
        prev_track = existing_tracks.get(tid, {})
        prev_lessons = list(prev_track.get("lessons", []))
        prev_pool = list(prev_track.get("autoPool", []))
        # 影片被下架的課標成 retired（不刪，課號才不會重複）；網頁不再拿它，補課也不把它算成存貨
        for l_ in prev_lessons + prev_pool:
            vid_ = (l_.get("video") or {}).get("videoId")
            if vid_ and not l_.get("retired") and not video_still_available(vid_):
                l_["retired"] = True
                print(f"[{tid}] video gone, retiring {l_.get('id')} ({vid_})")

        if event_name == "schedule":
            unused = [l for l in prev_pool if l.get("id") not in (used_ids or set()) and not l.get("retired")]
            # 存貨不足時一次補到「未解鎖 ≥ daily_min_unused_pool」，每次最多 daily_max_new_per_track 課
            clones = CLONES_PENDING.get(tid, 0)
            shortfall = max(0, int(cfg.get("daily_min_unused_pool", 2)) + clones - len(unused))
            gen_count = min(shortfall, int(cfg.get("daily_max_new_per_track", 3))) if track.get("enabled", True) else 0
            print(f"[{tid}] unused pool lessons: {len(unused)}, clones to replace: {clones} -> generate {gen_count}")
            should_gen = gen_count > 0
        else:
            should_gen = (
                track.get("enabled", True)
                and (target_track == "all" or target_track == tid)
            )
            gen_count = 1

        for _round in range(gen_count if should_gen else 0):
            next_num = len(prev_lessons) + len(prev_pool) + 1
            gen_track = dict(track)
            if "en_profile" in track:
                # Kevin英日語：奇數回中高級英語、偶數回極簡日語，各自用自己的主題清單
                sub = "en" if next_num % 2 == 1 else "ja"
                gen_track["_kevin_sub"] = sub
                topics = track.get(f"{sub}_topics") or topics_12
                # ja_topic_start_at：日語主題清單從第幾回開始從第 1 個主題輪（英語不受影響）
                start = int(track.get("ja_topic_start_at", 0)) if sub == "ja" else 0
                t_idx = ((next_num - start) // 2) % len(topics)
                t_name = topics[t_idx]
            else:
                sub = None
                topics = track.get("topics") or topics_12
                # topic_start_at：新主題清單從第幾回開始套用（讓清單從第 1 個主題開始輪）
                t_idx = (next_num - int(track.get("topic_start_at", 0))) % len(topics)
                t_name = topics[t_idx]
            used_vids = set()
            for t_ in existing.get("tracks", []) + [{"autoPool": prev_pool}]:
                for l_ in list(t_.get("lessons", [])) + list(t_.get("autoPool", [])):
                    v_ = (l_.get("video") or {}).get("videoId")
                    if v_:
                        used_vids.add(v_)
            gen_track["_used_video_ids"] = sorted(used_vids)
            new_lesson = None
            tries = int(track.get("max_topic_tries", 3))
            for attempt in range(tries):
                # 這個主題找不到合格影片 → 同一次執行改試清單上的下一個主題，盡量當天補到課
                idx = (t_idx + attempt) % len(topics)
                name = topics[idx]
                print(f"[{tid}] On-demand generating next unit #{next_num} ({sub or 'std'}), try {attempt + 1}/{tries}: {name}")
                new_lesson = build_lesson_for_slot(client, (next_num - 1) % 3, idx, name, gen_track)
                if new_lesson:
                    break
            if new_lesson:
                new_lesson["id"] = f"{tid}-gen-{next_num}"
                if sub == "en":
                    new_lesson["dayLabel"] = f"第 {next_num} 回・中高級英語"
                elif sub == "ja":
                    new_lesson["dayLabel"] = f"第 {next_num} 回・極簡零基礎日語"
                else:
                    new_lesson["dayLabel"] = f"第 {next_num} 回"
                prev_pool.append(new_lesson)
            else:
                break  # 連換 3 個主題都找不到，這一班今天先停，省額度

        out_tracks.append({
            "id": tid,
            "name": track["name"],
            "badge": track["badge"],
            "description": track.get("description", ""),
            "lessons": prev_lessons,
            "autoPool": prev_pool,
        })

    final_payload = {
        "passcode": cfg.get("passcode", "2026"),
        "generationMode": "on_quiz_complete",
        "dateRestricted": False,
        "monthlyReviewRule": "last_day_of_month",
        "isoWeek": iso_week,
        "dateLabel": date_label,
        "tracks": out_tracks,
    }
    with open("lessons.json", "w", encoding="utf-8") as f:
        json.dump(final_payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"Done! Updated lessons.json ({date_label}).")


if __name__ == "__main__":
    main()
