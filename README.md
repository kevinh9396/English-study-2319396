# 每週三次全自動更新・動畫英日語教室（GitHub Actions 版）

## 檔案結構
- `index.html`：網站主程式（含 `noindex` 防收錄、密碼鎖、多程度切換列、錯題分析與一次類似題再測）
- `config.json`：**唯一需要改的設定檔**（改密碼、改難度、啟用第二個程度都在這裡！）
- `lessons.json`：由 GitHub Actions 每週自動更新的教材檔
- `.github/workflows/auto-update.yml`：每週日、三、六早上 07:00（台灣時間）自動排程
- `scripts/generate_lesson.py`：自動找片、驗證、審核並產出課程的腳本
- `robots.txt`：防止搜尋引擎收錄

## 一次性上架設定（約 5 分鐘）
1. **免費取得 Gemini API Key**：前往 https://aistudio.google.com/apikey 點「Create API key」複製金鑰。
2. **上傳檔案到 GitHub**：建立專案並把解壓縮後的全部檔案（包含 `.github` 資料夾與 `scripts` 資料夾）上傳。
3. **填入 API Key**：到專案 `Settings` → `Secrets and variables` → `Actions` → 點 `New repository secret`，Name 填 `GEMINI_API_KEY`，Secret 貼上剛才的金鑰。
4. **開啟網站**：到 `Settings` → `Pages` → Branch 選 `main`、`/ (root)` → 按 `Save`。

## 一段時間後想改設定、調高難度或加第二個程度怎麼做？
完全不用改程式碼！用手機 GitHub App 打開 **`config.json`** 點鉛筆編輯並存檔即可：
- **改密碼**：改 `"passcode": "2026"`
- **調高難度**：把 `"cefr_target": "A2"` 改成 `"B1"`、`"max_sentence_words": 6` 改成 `10`、`"tense_rule"` 改成 `"可使用現在式與過去式"`
- **啟用第二個程度的教材**：把第二組 track 的 `"enabled": false` 改成 `true`
- **想立刻生效**：到 GitHub 專案上方點 `Actions` → `Auto Update Weekly Lessons` → 點 `Run workflow`（可選 `all` 一次更新 3 課），約 1–2 分鐘網站就會自動換上新難度課程！
