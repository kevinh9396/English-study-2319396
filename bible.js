// 一年讀經一遍：獨立的讀經班（不走 lessons.json 與每日出題流程）
// 英文：有設定 LSM 官方 API 金鑰時即時讀取恢復版（依條款不儲存經文，只留在記憶體）；沒有金鑰時用公版 ASV 暫代
// 中文：和合本（公版）
(function () {
  const VISIBLE = 5, API = "https://api.lsm.org/recver/txo.php";
  const $ = id => document.getElementById(id);
  const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
  const btn = (x, c, f) => { const b = el("button", c, x); b.type = "button"; b.onclick = f; return b; };
  const today = () => { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
  let plan = null, dict = null, active = false, cur = 0, view = null, loadSeq = 0;
  const files = {};

  // ---------- 進度（放在共用的 state.bible，跟著原本的雲端同步走） ----------
  const obj = x => (x && typeof x === "object" && !Array.isArray(x)) ? x : {};
  function normalize(raw) {
    const r = obj(raw), out = { done: {}, unk: {}, voc: {}, rev: {}, cred: null };
    Object.entries(obj(r.done)).forEach(([k, v]) => { if (/^d\d+$/.test(k) && v) out.done[k] = { v: v.v ? 1 : 0, t: Number(v.t) || 0 }; });
    Object.entries(obj(r.unk)).forEach(([k, v]) => { if (/^[a-z'’-]+$/.test(k) && v) out.unk[k] = { v: v.v ? 1 : 0, t: Number(v.t) || 0, day: Number(v.day) || 0, ref: String(v.ref || ""), on: String(v.on || "") }; });
    Object.entries(obj(r.voc)).forEach(([k, v]) => { if (/^d\d+$/.test(k) && v && v.w) out.voc[k] = { src: String(v.src), w: String(v.w) }; });
    Object.entries(obj(r.rev)).forEach(([k, v]) => { if (/^\d{4}-\d{2}$/.test(k)) out.rev[k] = Number(v) || 0; });
    if (r.cred && typeof r.cred === "object") out.cred = { id: String(r.cred.id || ""), tok: String(r.cred.tok || ""), t: Number(r.cred.t) || 0 };
    return out;
  }
  // 每一筆各自以時間較新的為準，任何裝置的進度都不會被整包蓋掉
  function merge(a, b) {
    a = normalize(a); b = normalize(b);
    ["done", "unk"].forEach(m => Object.keys(b[m]).forEach(k => { if (!a[m][k] || b[m][k].t > a[m][k].t) a[m][k] = b[m][k]; }));
    Object.keys(b.voc).forEach(k => { if (!a.voc[k] || (a.voc[k].src !== "rcv" && b.voc[k].src === "rcv")) a.voc[k] = b.voc[k]; });
    Object.keys(b.rev).forEach(k => { a.rev[k] = Math.max(a.rev[k] || 0, b.rev[k]); });
    if (b.cred && (!a.cred || b.cred.t > a.cred.t)) a.cred = b.cred;
    return a;
  }
  const S = () => state.bible || (state.bible = normalize(null));
  const isDone = d => !!(S().done["d" + d] && S().done["d" + d].v);
  const isUnk = w => !!(S().unk[w] && S().unk[w].v);
  const hasKey = () => !!(S().cred && S().cred.id && S().cred.tok);
  const openDays = () => { const o = []; for (let d = 1; d <= plan.days.length && o.length < VISIBLE; d++) if (!isDone(d)) o.push(d); return o; };
  const doneCount = () => plan.days.reduce((n, _, i) => n + (isDone(i + 1) ? 1 : 0), 0);

  // ---------- 資料 ----------
  const getJson = async u => { const r = await fetch(u); if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); };
  async function base() { if (!plan) plan = await getJson("./bible/plan.json"); if (!dict) dict = await getJson("./bible/dict.json"); }
  const dayFile = async d => files[d] || (files[d] = await getJson("./bible/d" + String(d).padStart(3, "0") + ".json"));
  const oneChapter = b => [31, 57, 63, 64, 65].includes(b);
  function label(d, lang) {
    const [a, z] = plan.days[d - 1], N = plan[lang], ch = lang === "zh" ? " 章" : "";
    if (a[0] === z[0]) return `${N[a[0] - 1]} ${a[1] === z[1] ? a[1] : a[1] + "–" + z[1]}${ch}`;
    return `${N[a[0] - 1]} ${a[1]}${ch} – ${N[z[0] - 1]} ${z[1]}${ch}`;
  }
  async function askApi(q) {
    const c = S().cred;
    const r = await fetch(`${API}?String=${encodeURIComponent(q)}&Out=json`, { headers: { Authorization: "Basic " + btoa(c.id + ":" + c.tok) }, cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const j = await r.json();
    const vs = Array.isArray(j.verses) ? j.verses : [];
    if (!vs.length) throw new Error(String(j.message || "沒有回傳經文").replace(/\s+/g, " ").slice(0, 160));
    return { vs, copyright: String(j.copyright || "") };
  }
  async function rcvChapter(b, c, count) {
    const out = Array(count).fill(""); let cp = "";
    const ask = async (a, z) => {
      const rg = a === z ? String(a) : a + "-" + z;
      const r = await askApi(`${plan.ab[b - 1]} ${oneChapter(b) ? "" : c + ":"}${rg}`);
      cp = r.copyright || cp;
      r.vs.forEach(v => { const m = String(v.ref || "").match(/(\d+)[a-z]?\s*$/); const n = m ? Number(m[1]) : 0; if (n >= a && n <= z) out[n - 1] = String(v.text || "").replace(/<[^>]*>/g, "").trim(); });
    };
    const blocks = []; for (let a = 1; a <= count; a += 30) blocks.push([a, Math.min(count, a + 29)]);
    await Promise.all(blocks.map(x => ask(x[0], x[1])));
    // 若官方對單次節數有更小的上限，把缺的補問一次
    for (let a = 1; a <= count; a++) if (!out[a - 1]) { let z = a; while (z < count && !out[z] && z - a < 9) z++; try { await ask(a, z); } catch (e) {} a = z; }
    return { out, cp };
  }
  async function loadDay(d) {
    const f = await dayFile(d), v = { d, src: "asv", note: "", copyright: "", names: f.names, ch: f.chapters.map(c => ({ b: c.b, c: c.c, en: c.en, zh: c.zh })) };
    if (hasKey()) {
      try {
        const rs = await Promise.all(f.chapters.map(c => rcvChapter(c.b, c.c, c.en.length + (c.b === 66 && c.c === 12 ? 1 : 0))));
        const miss = rs.reduce((n, r, i) => n + r.out.filter((t, k) => !t && (f.chapters[i].en[k] || k >= f.chapters[i].en.length)).length, 0); // 啟示錄 12:18 在 ASV 併入 13:1，恢復版自成一節
        rs.forEach((r, i) => { v.ch[i].en = r.out; v.copyright = r.cp || v.copyright; });
        v.src = "rcv"; if (miss) v.note = `有 ${miss} 節恢復版經文沒有取回，請重新整理再試。`;
      } catch (e) { v.note = "恢復版讀取失敗（" + e.message + "），先顯示公版 ASV。"; }
    }
    return v;
  }

  // ---------- 單字 ----------
  const RULES = [["ies", "y"], ["ied", "y"], ["es", "", "e"], ["s", ""], ["ed", "", "e"], ["ing", "", "e"], ["eth", "", "e"], ["est", "", "e"], ["er", "", "e"]];
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  function lemma(raw) {
    const w = raw.toLowerCase().replace(/[’']s?$/, "");
    if (has(dict.l, w)) return dict.l[w];
    if (has(dict.d, w)) return w;
    for (const [s, ...adds] of RULES) {
      if (!w.endsWith(s) || w.length - s.length < 2) continue;
      const st = w.slice(0, -s.length), c = adds.map(a => st + a);
      if (st.length > 2 && st[st.length - 1] === st[st.length - 2]) c.push(st.slice(0, -1));
      for (const x of c) { if (has(dict.d, x)) return x; if (has(dict.l, x)) return dict.l[x]; }
    }
    return w;
  }
  const WORD = /([A-Za-zÀ-ɏ]+(?:[-’'][A-Za-zÀ-ɏ]+)*)/;
  const AMBI = /^(?:On|No|So|Put|Sin|Ed)$/;   // 也是普通字的地名：句首大寫時不當成名字
  function pickVocab(v) {
    const key = "d" + v.d, sv = S().voc[key];
    if (sv && sv.src === v.src) return sv.w.split(",");
    // 先挑沒教過的難字；不夠時才放 30 天以前教過的，最後放寬到較常見的字，每天至少湊到 6 個
    const last = {}; Object.keys(S().voc).forEach(k => { const d = Number(k.slice(1)); if (k !== key) S().voc[k].w.split(",").forEach(w => { last[w] = Math.max(last[w] || -99, d < v.d ? d : v.d); }); });
    const cand = new Map(), nm = new Set(dict.names); let i = 0;
    v.ch.forEach(c => c.en.forEach(t => (t.match(/\b[a-z]{4,}\b/g) || []).forEach(x => {
      i++; const w = lemma(x), e = has(dict.d, w) ? dict.d[w] : null;
      if (e && e[2] >= 2500 && e[2] < 60000 && !nm.has(w) && !cand.has(w)) cand.set(w, { w, r: e[2], i });
    })));
    const all = [...cand.values()].sort((a, b) => b.r - a.r), isNew = x => !has(last, x.w), hard = x => x.r >= 5000;
    const pick = all.filter(x => hard(x) && isNew(x)).slice(0, 8);
    const more = (f, n) => all.forEach(x => { if (pick.length < n && !pick.includes(x) && f(x)) pick.push(x); });
    more(x => hard(x) && v.d - last[x.w] >= 30, 6); more(isNew, 6); more(x => v.d - last[x.w] >= 30, 6);
    const ws = pick.sort((a, b) => a.i - b.i).map(x => x.w);
    if (ws.length) { S().voc[key] = { src: v.src, w: ws.join(",") }; saveState(); }
    return ws;
  }
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function namesIn(v) {
    const txt = v.ch.map(c => c.en.join(" ")).join(" ");
    return v.names.map(([ens, zh, k, ref]) => ({ en: ens.find(e => new RegExp("(?:^|[^A-Za-zÀ-ɏ])" + esc(e) + "(?:s|es)?(?![A-Za-zÀ-ɏ])").test(txt)) || ens[0], zh, k, ref }));
  }
  function meaning(w) { const n = view && view.nameMap.get(w); return n || (has(dict.d, w) ? dict.d[w][1] : "字典裡沒有這個字"); }
  const phon = w => (has(dict.d, w) && dict.d[w][0]) ? "/" + dict.d[w][0] + "/" : "";
  function findRef(w) { for (const c of (view ? view.ch : [])) for (let i = 0; i < c.en.length; i++) if (c.en[i].split(WORD).some((x, j) => j % 2 && lemma(x) === w)) return `${c.b}.${c.c}.${i + 1}`; return ""; }
  function refText(r) { const [b, c, v] = String(r).split(".").map(Number); return b && plan.zh[b - 1] ? `${plan.zh[b - 1]} ${c}:${v}` : ""; }
  function toggleUnk(w) {
    const old = S().unk[w], on = !(old && old.v);
    S().unk[w] = { v: on ? 1 : 0, t: Date.now(), day: on ? cur : (old.day || 0), ref: on ? (findRef(w) || (old && old.ref) || "") : (old.ref || ""), on: on ? today() : (old.on || "") };
    saveState(); paintMarks();
  }

  // ---------- 朗讀 ----------
  const synth = window.speechSynthesis; let run = 0, idx = 0, playing = false, flat = [], lock = null;
  const rate = () => Number(($("bb-rate") || {}).value) || 1;
  async function wake(on) { try { if (on && navigator.wakeLock && !lock) { const l = await navigator.wakeLock.request("screen"); if (playing) { lock = l; l.addEventListener("release", () => { if (lock === l) lock = null; }); } else l.release(); } else if (!on && lock) { const l = lock; lock = null; l.release(); } } catch (e) {} }
  // 瀏覽器唸太長的句子會中斷，依標點切成短段
  function chunks(t) {
    const out = []; let s = "";
    (t.replace(/[\[\]]/g, "").match(/[^,;:.!?]+[,;:.!?’”"')]*\s*/g) || [t]).forEach(p => { if (s && (s + p).length > 180) { out.push(s); s = ""; } s += p; });
    if (s.trim()) out.push(s); return out;
  }
  function speak(t, r, done) {
    const my = run, q = chunks(t);
    const next = () => {
      if (my !== run) return; const x = q.shift(); if (!x) return done && done();
      const u = new SpeechSynthesisUtterance(x); u.lang = "en-US"; u.rate = r;
      const vs = synth.getVoices(); const vo = vs.find(v => /^en[-_]US/i.test(v.lang) && v.localService) || vs.find(v => /^en[-_]US/i.test(v.lang)) || vs.find(v => /^en/i.test(v.lang)); if (vo) u.voice = vo;
      u.onend = next; u.onerror = () => { if (my !== run) return; halt(); showToast("⚠️ 這台裝置現在無法發音，請再按一次播放"); };
      window.__bibleUtter = u; synth.speak(u);
    }; next();
  }
  function halt() { run++; playing = false; if (synth) synth.cancel(); wake(false); label2(); }
  function say(t) { if (!synth) return showToast("這個瀏覽器不支援發音"); halt(); speak(t, .85); }
  function label2() { if (!$("bb-play")) return; $("bb-play").textContent = playing ? "⏸ 暫停" : idx ? "▶ 繼續播放" : "▶ 播放今天全部英文"; $("bb-pos").textContent = flat[idx] && (playing || idx) ? flat[idx].c + ":" + flat[idx].v : ""; }
  const clearNow = () => document.querySelectorAll("#bible-root p.now").forEach(p => p.classList.remove("now"));
  function step() {
    clearNow(); if (idx >= flat.length) { idx = 0; halt(); return showToast("🎉 今天的英文唸完了"); }
    const p = $("bv" + idx); if (p) { p.classList.add("now"); p.scrollIntoView({ block: "center", behavior: "smooth" }); }
    label2(); speak(flat[idx].t, rate(), () => { idx++; step(); });
  }
  function play() { if (!synth) return showToast("這個瀏覽器不支援發音"); run++; synth.cancel(); playing = true; wake(true); step(); }

  // ---------- 畫面 ----------
  const spk = t => { const b = btn("🔊", "", () => say(t)); b.setAttribute("aria-label", t + " 發音"); return b; };
  const mark = w => { const b = btn(isUnk(w) ? "✓ 沒學過" : "標記沒學過", "bb-mark" + (isUnk(w) ? " on" : ""), () => toggleUnk(w)); b.dataset.m = w; return b; };
  let popW = null;
  function pop(w, raw) {
    popW = w; const P = $("bible-pop"); P.replaceChildren(el("b", "", w), el("span", "mut", " " + phon(w)), el("div", "pre", meaning(w)));
    const r = el("div", "row"); r.append(spk(raw || w)); if (!view.nameMap.has(w)) r.append(mark(w)); r.append(btn("關閉", "", () => { P.hidden = true; popW = null; })); P.append(r); P.hidden = false;
  }
  function wordItem(w, sub) { const d = el("div", "item"), q = el("div"); q.append(el("b", "", w), el("span", "mut", " " + phon(w)), el("div", "pre", meaning(w))); if (sub) q.append(el("div", "mut", sub)); d.append(q, spk(w), mark(w)); return d; }
  function paintMarks() {
    document.querySelectorAll("#bb-en .w").forEach(e => e.classList.toggle("unk", isUnk(e.dataset.w)));
    document.querySelectorAll("#bible-root .bb-mark, #bible-pop .bb-mark").forEach(b => { const on = isUnk(b.dataset.m); b.classList.toggle("on", on); b.textContent = on ? "✓ 沒學過" : "標記沒學過"; });
    paintMine();
  }
  const unkList = () => Object.keys(S().unk).filter(isUnk).sort((a, b) => S().unk[a].t - S().unk[b].t);
  function paintMine() {
    const ws = unkList(), box = $("bb-mine"); if (!box) return;
    $("bb-mine-h").textContent = `我的「沒學過」單字（${ws.length}）`;
    box.replaceChildren(...(ws.length ? ws.map(w => wordItem(w, [refText(S().unk[w].ref), S().unk[w].on].filter(Boolean).join("・"))) : [el("p", "mut", "還沒有標記任何單字。點經文裡的單字就能標記。")]));
    paintReviewBar();
  }
  function paintReviewBar() {
    const box = $("bb-revbar"), n = unkList().length, d = new Date(), mk = today().slice(0, 7), due = d.getDate() >= 15 && !S().rev[mk] && n > 0;
    box.replaceChildren(); box.className = "card" + (due ? " due" : "");
    box.append(el("b", "", due ? `📅 ${d.getMonth() + 1} 月月中總複習：${n} 個單字` : "📅 月中總複習"), el("div", "mut", due ? "把標記「沒學過」的單字複習一次。" : S().rev[mk] ? "本月已完成，下個月 15 日再複習。" : `每月 15 日提醒，目前累積 ${n} 個單字。`));
    if (n) { const r = el("div", "row"); r.append(btn(due ? "開始總複習" : "現在就複習", due ? "pri" : "", startReview)); box.append(r); }
  }
  async function verseText(ref) {
    const [b, c, v] = ref.split(".").map(Number); if (!b) return "";
    const h = view && view.ch.find(x => x.b === b && x.c === c); if (h) return h.en[v - 1] || "";
    if (hasKey()) try { const r = await askApi(`${plan.ab[b - 1]} ${oneChapter(b) ? "" : c + ":"}${v}`); return String(r.vs[0].text || "").replace(/<[^>]*>/g, ""); } catch (e) {}
    const i = plan.days.findIndex(([a, z]) => (b > a[0] || (b === a[0] && c >= a[1])) && (b < z[0] || (b === z[0] && c <= z[1]))); if (i < 0) return "";
    const f = await dayFile(i + 1), k = f.chapters.find(x => x.b === b && x.c === c); return k ? (k.en[v - 1] || "") + "（ASV）" : "";
  }
  function startReview() {
    halt(); const q = unkList(), box = $("bb-review"); let i = 0, learned = 0; box.hidden = false;
    const show = () => {
      box.replaceChildren();
      if (i >= q.length) {
        S().rev[today().slice(0, 7)] = new Date().getDate() >= 15 ? Date.now() : (S().rev[today().slice(0, 7)] || 0); saveState();
        box.append(el("h2", "", "🎉 總複習完成"), el("p", "", `複習了 ${q.length} 個單字，學會 ${learned} 個，其餘留到下次。`), btn("關閉", "pri", () => { box.hidden = true; })); paintMarks(); return;
      }
      const w = q[i], a = el("div", "pre"); a.hidden = true;
      const ex = el("div", "mut"); const row = el("div", "row"), row2 = el("div", "row"); row2.hidden = true;
      row.append(spk(w), btn("看意思", "pri", async e => { e.target.hidden = true; a.hidden = false; row2.hidden = false; const ref = S().unk[w].ref; if (ref) { const t = await verseText(ref).catch(() => ""); ex.textContent = refText(ref) + "　" + t; } }));
      row2.append(btn("學會了", "ok", () => { toggleUnk(w); learned++; i++; show(); }), btn("還不熟", "", () => { i++; show(); }));
      a.append(el("div", "", meaning(w)), ex); box.append(el("div", "mut", `${i + 1} / ${q.length}`), el("div", "big", w), el("div", "mut", phon(w)), a, row, row2);
    }; show(); box.scrollIntoView({ block: "center" });
  }
  function finish(d) {
    halt(); idx = 0; S().done["d" + d] = { v: 1, t: Date.now() }; saveState(); cur = openDays()[0] || 0;
    showToast(`✅ 第 ${d} 天讀完，已移除並補上新的一天`); render(); $("bible-root").scrollIntoView();
  }
  function undo() {
    const k = Object.keys(S().done).filter(x => S().done[x].v).sort((a, b) => S().done[b].t - S().done[a].t)[0]; if (!k) return;
    halt(); idx = 0; S().done[k] = { v: 0, t: Date.now() }; saveState(); cur = Number(k.slice(1)); render(); showToast(`第 ${cur} 天已放回清單`);
  }
  function keyPanel() {
    const c = el("details", "card"), s = el("summary", "", hasKey() ? "🔑 恢復版金鑰：已設定" : "🔑 設定恢復版金鑰（英文經文目前是公版 ASV）"); c.append(s);
    c.append(el("p", "mut", "在 api.lsm.org 註冊並建立 App 後，把 App ID 和 Token 貼在這裡。金鑰存在這台裝置和您自己的雲端同步資料庫，不會放上 GitHub。"));
    const a = el("input"), b = el("input"); a.placeholder = "App ID"; b.placeholder = "Token"; b.type = "password"; a.autocomplete = b.autocomplete = "off"; a.setAttribute("aria-label", "App ID"); b.setAttribute("aria-label", "Token"); if (hasKey()) a.value = S().cred.id;
    const m = el("div", "mut"), r = el("div", "row");
    r.append(btn("測試並儲存", "pri", async () => {
      const old = S().cred, id = a.value.trim(), tok = b.value.trim(); if (!id || !tok) { m.textContent = "兩個欄位都要填。"; return; }
      S().cred = { id, tok, t: Date.now() }; m.textContent = "測試中…";
      try { await askApi("Gen. 1:1"); saveState(); showToast("✅ 金鑰可用，英文改用恢復版"); render(); } catch (e) { S().cred = old; m.textContent = "金鑰無法使用：" + e.message; }
    })); if (hasKey()) r.append(btn("移除金鑰", "", () => { S().cred = { id: "", tok: "", t: Date.now() }; saveState(); render(); }));
    c.append(a, b, r, m); return c;
  }
  async function render() {
    const root = $("bible-root"), my = ++loadSeq; $("bible-pop").hidden = true; popW = null;
    try { await base(); } catch (e) { root.replaceChildren(el("div", "card", "⚠️ 讀經資料讀取失敗，請檢查網路後重新整理。")); return; }
    if (my !== loadSeq) return;
    const days = openDays(); if (!days.includes(cur)) { cur = days[0] || 0; idx = 0; }
    const n = doneCount(), head = el("section", "card"); head.append(el("h1", "", "一年讀經一遍"), el("div", "mut", `已讀完 ${n} / ${plan.days.length} 天。讀完一天就會移除，並自動補上新的一天。`));
    const g = el("div", "days"); days.forEach(d => { const b = btn("", d === cur ? "day on" : "day", () => { if (d === cur) return; halt(); idx = 0; cur = d; render(); }); b.append(el("b", "", "第 " + d + " 天"), el("span", "", label(d, "zh"))); g.append(b); }); head.append(g);
    if (n) { const r = el("div", "row"); r.append(btn("↩ 放回上一個讀完的一天", "", undo)); head.append(r); }
    const rb = el("section", "card"); rb.id = "bb-revbar"; const rv = el("section", "card"); rv.id = "bb-review"; rv.hidden = true;
    const body = el("div"); body.id = "bb-body"; root.replaceChildren(head, rb, rv, body);
    if (!cur) { body.append(el("section", "card", "🎉 365 天全部讀完了！")); $("bible-bar").hidden = true; view = null; }
    else {
      body.append(el("section", "card mut", "經文載入中…"));
      let v; try { v = await loadDay(cur); } catch (e) { if (my === loadSeq) body.replaceChildren(el("section", "card", "⚠️ 這一天的內容讀取失敗，請檢查網路後重新整理。")); return; }
      if (my !== loadSeq) return; view = v; v.nameList = namesIn(v); v.nameMap = new Map(); v.nameList.forEach(x => { v.nameMap.set(x.en.toLowerCase(), x.zh); v.nameMap.set(x.en.toLowerCase() + "s", x.zh); });
      renderDay(body, v);
    }
    const mine = el("section", "card"), mh = el("h2"); mh.id = "bb-mine-h"; const mb = el("div"); mb.id = "bb-mine"; mine.append(mh, mb); root.append(mine, keyPanel(),
      el("p", "mut", "中文經文：和合本。單字解釋：ECDICT（MIT）。人名地名整理自 STEPBible TIPNR（CC BY 4.0）與信望愛站和合本原文編號資料。"));
    paintMarks(); sig = signature();
  }
  function renderDay(body, v) {
    flat = []; const voc = pickVocab(v), vs = new Set(voc);
    const en = el("section", "card en"); en.append(el("h2", "", label(v.d, "en")), el("div", "mut", v.src === "rcv" ? "Recovery Version・點單字看中文，點節號從那裡開始唸" : "公版 ASV（尚未設定恢復版金鑰）・點單字看中文，點節號從那裡開始唸"));
    if (v.note) en.append(el("div", "warn", v.note));
    const eb = el("div"); eb.id = "bb-en"; const zb = el("div");
    v.ch.forEach(c => {
      eb.append(el("h3", "", `${plan.en[c.b - 1]} ${c.c}`)); zb.append(el("h3", "", `${plan.zh[c.b - 1]} 第 ${c.c} ${c.b === 19 ? "篇" : "章"}`));
      c.en.forEach((t, i) => {
        if (!t) return; const k = flat.length, p = el("p"); p.id = "bv" + k; flat.push({ c: c.c, v: i + 1, t });
        const b = btn(i + 1, "v", () => { idx = k; play(); }); b.setAttribute("aria-label", `從第 ${i + 1} 節開始唸`); p.append(b);
        t.split(WORD).forEach((s, j, a) => { if (!(j % 2)) return p.append(s); const nm = v.nameMap.has(s.toLowerCase()) && /^[A-ZÀ-Þ]/.test(s) && !(AMBI.test(s) && (j === 1 || /[.?!:;“"‘]\s*$/.test(a[j - 1]))), w = el("span", "w", s); w.dataset.w = nm ? s.toLowerCase() : lemma(s); if (nm) w.classList.add("nm"); else if (vs.has(w.dataset.w)) w.classList.add("voc"); w.tabIndex = 0; w.setAttribute("role", "button"); p.append(w); });
        eb.append(p);
      });
      c.zh.forEach((t, i) => { if (!t) return; const p = el("p"); p.append(el("span", "v", i + 1), t); zb.append(p); });
    });
    const open = e => { const w = e.target.closest && e.target.closest(".w"); if (w && (e.type === "click" || e.key === "Enter")) pop(w.dataset.w, w.textContent); }; eb.onclick = open; eb.onkeydown = open;
    en.append(eb); if (v.copyright) en.append(el("div", "mut", v.copyright.replace(/&copy;/g, "©")));
    const zh = el("section", "card zh"); zh.append(el("h2", "", "中文翻譯（和合本）"), zb);
    const vc = el("section", "card"); vc.append(el("h2", "", "今日單字")); voc.forEach(w => vc.append(wordItem(w, refText(findRef(w))))); if (!voc.length) vc.append(el("p", "mut", "今天沒有特別困難的單字。"));
    body.replaceChildren(en, zh, vc);
    [["p", "人名"], ["l", "地名"], ["g", "族群與其他名稱"]].forEach(([k, t]) => {
      const l = v.nameList.filter(x => x.k === k); if (!l.length && k === "g") return; const s = el("section", "card"); s.append(el("h2", "", `${t}（${l.length}）`));
      const g = el("div", "names"); l.forEach(x => { const d = el("div", "name"), q = el("div"); q.append(el("b", "", x.en), el("div", "", x.zh)); d.append(q, spk(x.en)); g.append(d); }); s.append(l.length ? g : el("p", "mut", "今天沒有。")); body.append(s);
    });
    const f = el("section", "card center"); f.append(btn(`✅ 第 ${v.d} 天讀完了`, "pri big2", () => finish(v.d))); body.append(f);
    $("bible-bar").hidden = !active; label2();
  }
  function build() {
    if ($("bible-pop")) return;
    const st = el("style"); st.textContent = `main.bible-mode>*:not(#track-switcher-bar):not(#bible-root){display:none!important}main.bible-mode{padding-bottom:130px}
#bible-root[hidden],#bible-root [hidden],#bible-pop[hidden],#bible-bar[hidden]{display:none!important}
#bible-root{max-width:860px;margin-left:auto;margin-right:auto;line-height:1.6}#bible-root .card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:18px;margin-bottom:16px}#bible-root .due{border:2px solid #f59e0b;background:#fffbeb}
#bible-root h1{font-size:1.5rem;font-weight:900}#bible-root h2{font-size:1.1rem;font-weight:800;margin-bottom:8px}#bible-root h3{color:#4338ca;font-weight:700;margin:18px 0 6px}
#bible-root .mut,#bible-pop .mut,#bible-bar .mut{color:#64748b;font-size:.875rem}.warn{color:#9f1239;background:#fff1f2;border-radius:10px;padding:8px 12px;margin-top:8px;font-size:.9rem}
#bible-root button:not(.v),#bible-pop button,#bible-bar button,#bible-bar select{border:1px solid #cbd5e1;background:#fff;border-radius:10px;padding:8px 14px;min-height:44px}#bible-root button.pri,#bible-bar button.pri{background:#4f46e5;border-color:#4f46e5;color:#fff;font-weight:700}#bible-root button.ok{background:#047857;border-color:#047857;color:#fff;font-weight:700}#bible-root button.on:not(.day),#bible-pop button.on{background:#fecdd3;border-color:#fb7185}
#bible-root .days{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-top:14px}#bible-root .day{text-align:left;display:flex;flex-direction:column;font-size:.9rem}#bible-root .day.on{background:#0f172a;color:#fff;border-color:#0f172a}
#bible-root .en p{font-family:Georgia,serif;font-size:1.14rem;line-height:1.85;padding:2px 8px;border-radius:8px;margin:.3em 0}#bible-root .zh p{padding:2px 8px;margin:.35em 0}#bible-root .v{color:#64748b;font:700 .75rem system-ui;margin-right:6px;padding:6px 4px}#bible-root p.now{background:#e0e7ff}
#bible-root .w{cursor:pointer;border-radius:4px}#bible-root .w:hover{background:#eef2ff}#bible-root .w.voc{border-bottom:2px dotted #4f46e5}#bible-root .w.nm{color:#0f766e}#bible-root .w.unk{background:#fecdd3}
#bible-root .item{display:flex;gap:8px;align-items:center;padding:10px 0;border-top:1px solid #e2e8f0}#bible-root .item>div{flex:1;min-width:0}#bible-root .item button{flex-shrink:0;white-space:nowrap}.pre{white-space:pre-line}
#bible-root .names{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px}#bible-root .name{display:flex;align-items:center;gap:8px;border:1px solid #e2e8f0;border-radius:12px;padding:8px 10px}#bible-root .name>div{flex:1;min-width:0;overflow-wrap:anywhere}
#bible-root .row,#bible-pop .row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}#bible-root .center{text-align:center}#bible-root .big{font-size:2rem;font-weight:800}#bible-root .big2{font-size:1.05rem;padding:12px 26px}#bible-root input{display:block;width:100%;border:1px solid #cbd5e1;border-radius:10px;padding:10px 12px;margin-top:8px}#bible-root summary{cursor:pointer;font-weight:700}
#bible-bar{position:fixed;left:0;right:0;bottom:0;z-index:30;background:#fff;border-top:1px solid #e2e8f0;padding:10px 12px;display:flex;gap:8px;justify-content:center;align-items:center;flex-wrap:wrap}#bible-pop{position:fixed;z-index:31;left:50%;transform:translateX(-50%);bottom:84px;width:min(420px,calc(100% - 24px));background:#fff;border:1px solid #e2e8f0;border-radius:16px;box-shadow:0 12px 40px #0f172a40;padding:16px}#bible-pop b{font-size:1.15rem}`;
    document.head.append(st);
    const p = el("div"); p.id = "bible-pop"; p.hidden = true; p.setAttribute("role", "dialog"); p.setAttribute("aria-label", "單字");
    const bar = el("div"); bar.id = "bible-bar"; bar.hidden = true;
    const pl = btn("▶ 播放今天全部英文", "pri", () => playing ? halt() : play()); pl.id = "bb-play";
    const sel = el("select"); sel.id = "bb-rate"; sel.setAttribute("aria-label", "播放速度"); [["0.7", "慢"], ["0.85", "稍慢"], ["1", "正常"], ["1.15", "稍快"]].forEach(([a, b]) => { const o = el("option", "", b); o.value = a; sel.append(o); }); sel.value = "1";
    const pos = el("span", "mut"); pos.id = "bb-pos"; bar.append(pl, btn("■ 停止", "", () => { halt(); idx = 0; clearNow(); label2(); }), sel, pos); document.body.append(p, bar);
    window.addEventListener("pagehide", halt);
  }
  // 其他裝置同步進來時：清單有變才重畫，避免打斷正在讀／唸的內容
  let sig = "";
  const signature = () => plan ? openDays().join() + "|" + (hasKey() ? S().cred.id + S().cred.tok : "") : "";
  window.BibleTrack = {
    normalize, merge, isActive: () => active,
    show() { build(); active = true; $("bible-root").hidden = false; document.querySelector("main").classList.add("bible-mode"); render(); },
    hide() { if (!active) return; halt(); active = false; loadSeq++; $("bible-root").hidden = true; $("bible-bar").hidden = true; $("bible-pop").hidden = true; document.querySelector("main").classList.remove("bible-mode"); },
    refresh() { if (!active || !plan) return; const s = signature(); if (s !== sig && !playing) { sig = s; render(); } else if (view) paintMarks(); }
  };
})();
