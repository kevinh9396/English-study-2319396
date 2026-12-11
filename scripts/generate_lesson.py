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
import urllib.parse
import urllib.request
from google import genai
from google.genai import types

MODEL_NAME = "gemini-2.5-flash-lite"  # free tier incl. Google Search grounding (gemini-2.5-flash was retired)
EXCLUDED_KEYWORDS = ("toddler", "preschool", "nursery", "abc song", "1 hour", "compilation", "full movie")
DAY_LABELS = ["週日單元", "週三單元", "週六單元"]
EMOJIS = ["👋", "🏫", "🍱", "🏃", "🧭", "🐶", "🌦️", "✨", "🚀", "😊", "⏰", "🎉"]
ACCENTS = ["indigo", "amber", "emerald"]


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


def parse_json_response(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


def search_candidates(client, topic_name: str, track: dict):
    """使用 Gemini + Google Search 尋找真實 YouTube 候選影片並經 oEmbed 驗證"""
    cefr = track.get("cefr_target", "A2")
    channels_hint = ", ".join(track.get("preferred_channels", [])) or "Ana Daily English"
    prompt = (
        f"Search YouTube for 6 animated English story videos at {cefr} level about the topic '{topic_name}'. "
        f"Prefer funny, engaging short stories under {track.get('max_duration_min', 10)} minutes (like {channels_hint}). "
        "Exclude toddler/preschool/nursery/1 hour compilations. "
        'Return ONLY a JSON array of YouTube watch URLs: ["https://www.youtube.com/watch?v=..."]'
    )
    resp = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())]),
    )
    urls = re.findall(r"https?://(?:www\.|m\.)?(?:youtube\.com/watch\?v=[A-Za-z0-9_-]{11}|youtu\.be/[A-Za-z0-9_-]{11})", resp.text or "")
    seen = set()
    verified = []
    for u in urls:
        info = verify_youtube_oembed(u)
        if info and info["videoId"] not in seen:
            seen.add(info["videoId"])
            verified.append(info)
        if len(verified) >= 5:
            break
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


def audit_video(client, video: dict, track: dict):
    """步驟 3：Gemini 觀看影片審核"""
    prompt = (
        "Watch this whole video carefully. Answer in JSON only: "
        '{"duration_mmss":"<total length MM:SS>","cefr_level":"<A1/A2/B1...>","speech_speed":"<slow/normal/fast>",'
        '"is_animated":true/false,"suitable_for_13yo":true/false,"funny_score_1to5":3,'
        '"summary_zh_tw":"<3 sentences Traditional Chinese>","key_english_words_heard":["..."],'
        '"sample_lines_heard":["<3 short lines actually spoken>"]}'
    )
    resp = client.models.generate_content(
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    audit = parse_json_response(resp.text)
    max_min = float(track.get("max_duration_min", 10))
    cefr_target = track.get("cefr_target", "A2").upper()
    ok = (
        duration_to_minutes(audit.get("duration_mmss", "99:00")) <= max_min
        and cefr_target in str(audit.get("cefr_level", "")).upper()
        and bool(audit.get("is_animated"))
        and bool(audit.get("suitable_for_13yo"))
        and int(audit.get("funny_score_1to5", 0)) >= 3
    )
    return ok, audit


def generate_course(client, video: dict, topic_name: str, track: dict):
    """步驟 4 & 5：根據 config.json 的程度設定產出課程 JSON（含錯題複習與類似題再測）"""
    max_w = track.get("max_sentence_words", 6)
    prompt = f"""
你是一位專業台灣國中英文老師。請根據這支影片與主題「{topic_name}」，只回傳合法 JSON。
學生設定：{track.get("student_profile", "台灣國一基礎")}
難度規則：CEFR {track.get("cefr_target", "A2")}；例句與對話每句 3–{max_w} 個字；時態規則：{track.get("tense_rule", "只用現在式")}。

JSON 必須包含：
- watch_task_zh: 一句「注意聽」問題（答案在影片裡聽得到）
- funny_point_zh: 一句好笑看點（不劇透太多）
- vocab: 5 個英文單字（盡量取自影片），每項含 word, kk（KK 音標）, zh, example（<= {max_w} 字原創例句）, example_zh
- japanese: {track.get("japanese_rule", "3 個 2-3 字純平假名基本詞")}，每項含 kana, romaji, zh, emoji
- pattern: {{"en": "...", "zh": "..."}}
- dialogue: 4 句原創簡短對話，每項含 speaker, en（<= {max_w} 字）, zh
- quiz: 6 題，每題都必須包含 review_zh（一句簡單複習）和 retest（同題型類似題，結構與原題相同，供答錯時再測 1 次）：
  - 第 1-2 題: type="listening", listen_en（3-{max_w} 字，與 vocab 例句不同）, question_zh（不可出現英文原句）, options（三個中文選項 A./B./C.）, answer（"A"/"B"/"C"）, explain_zh, review_zh, retest
  - 第 3-4 題: type="mcq", question, options（A./B./C.）, answer, explain_zh, review_zh, retest
  - 第 5 題: type="fill", question（中翻英填空只缺 1 字）, answer（1 個英文單字）, explain_zh, review_zh, retest
  - 第 6 題: type="ja_mcq", question, options（A./B./C.）, answer, explain_zh, review_zh, retest
"""
    resp = client.models.generate_content(
        model=MODEL_NAME,
        contents=[types.Part.from_uri(file_uri=video["url"], mime_type="video/mp4"), prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    course = parse_json_response(resp.text)
    assert len(course.get("vocab", [])) == 5, "vocab must have 5 items"
    assert len(course.get("japanese", [])) == 3, "japanese must have 3 items"
    assert len(course.get("dialogue", [])) == 4, "dialogue must have 4 lines"
    assert len(course.get("quiz", [])) == 6, "quiz must have 6 questions"
    return course


def build_lesson_for_slot(client, slot_idx: int, topic_idx: int, topic_name: str, track: dict):
    candidates = search_candidates(client, topic_name, track)
    chosen_video = None
    chosen_audit = None
    for cand in candidates:
        try:
            ok, audit = audit_video(client, cand, track)
            if ok:
                chosen_video, chosen_audit = cand, audit
                break
        except Exception as e:
            print(f"Audit skip {cand['videoId']}: {e}")
    if not chosen_video and candidates:
        chosen_video = candidates[0]
        _, chosen_audit = audit_video(client, chosen_video, track)
    if not chosen_video:
        return None
    course = generate_course(client, chosen_video, topic_name, track)
    return {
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
    date_label = now_tw.strftime("%Y-%m-%d")
    iso_week = now_tw.isocalendar()[1]

    # 如果是定時觸發（每月 28-31 號），僅在該月最後一天執行月度標記更新
    if event_name == "schedule" and not is_last_day_of_month(now_tw):
        print(f"Today ({date_label}) is not the last day of the month. Skipping scheduled run.")
        return

    topics_12 = cfg["topics_12"]
    client = genai.Client(api_key=api_key)
    existing_tracks = {t["id"]: t for t in existing.get("tracks", [])}
    out_tracks = []

    for track in cfg["tracks"]:
        tid = track["id"]
        prev_track = existing_tracks.get(tid, {})
        prev_lessons = list(prev_track.get("lessons", []))
        prev_pool = list(prev_track.get("autoPool", []))

        should_gen = (
            event_name != "schedule"
            and track.get("enabled", True)
            and (target_track == "all" or target_track == tid)
        )

        if should_gen:
            next_num = len(prev_lessons) + len(prev_pool) + 1
            t_idx = next_num % len(topics_12)
            t_name = topics_12[t_idx]
            print(f"[{tid}] On-demand generating next unit #{next_num}: {t_name}")
            new_lesson = build_lesson_for_slot(client, (next_num - 1) % 3, t_idx, t_name, track)
            if new_lesson:
                new_lesson["id"] = f"{tid}-gen-{next_num}"
                new_lesson["dayLabel"] = f"第 {next_num} 回"
                prev_pool.append(new_lesson)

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
