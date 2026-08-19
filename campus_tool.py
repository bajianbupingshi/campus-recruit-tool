# -*- coding: utf-8 -*-
"""
校招简历筛选投递一体化工具（2027届）
====================================
功能：
1. 检索开放线上秋招的可投递公司（内置公司库 companies.json，约115家；--fetch 从GitHub
   秋招汇总仓库抓取最新招聘状态并合并）
2. 对照简历画像 profile.json 筛选满足要求的公司：
   - 学历（硕士 >= 岗位要求）
   - 英语水平（CET-4 >= 岗位要求）
   - 专业模糊匹配（如 信息与通信工程/电子信息工程 -> 电子信息类，可投所有电子类岗位，
     且与计算机类互为相近学科，标记"相关匹配"）
3. 生成交互式HTML：按行业板块分类，板块内按 央企/国企/事业单位/私企 分组，
   每家公司标注级别（集团总部/一级子公司/研究院等）
4. 投递功能：勾选公司 -> 点击"投递官网"跳转公司官网投递，本地记录投递状态

用法：
    python campus_tool.py           # 生成 秋招投递清单.html
    python campus_tool.py --fetch   # 先从GitHub秋招汇总仓库同步最新状态，再生成HTML
"""
import json
import os
import re
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ================= 筛选规则 =================
DEGREE_RANK = {"大专": 0, "本科": 1, "硕士": 2, "博士": 3}
ENGLISH_RANK = {"无": 0, "CET-4": 1, "CET-6": 2}

# 专业组关键词（专业名含关键词即归入该组，实现模糊匹配）
MAJOR_GROUP_KEYWORDS = {
    "计算机类": ["计算机", "软件工程", "软件", "人工智能", "信息安全", "网络安全",
                 "网络空间", "数据科学", "大数据", "物联网"],
    "电子信息类": ["电子信息", "通信", "信息与通信", "电子科学", "微电子", "光电信息",
                   "集成电路", "半导体", "信号", "无线电", "电磁场", "电路"],
    "自动化类": ["自动化", "控制", "测控", "机器人", "机电"],
    "电气类": ["电气", "电力"],
    "机械类": ["机械", "车辆", "仪器"],
    "数学类": ["数学", "统计", "运筹"],
    "物理类": ["物理"],
    "化学类": ["化学", "化工", "材料"],
}

# 相近学科组：岗位要求A组时，用户专业属于A的相近组也可投（标记"相关匹配"）
RELATED_GROUPS = {
    "计算机类": {"电子信息类", "自动化类", "数学类"},
    "电子信息类": {"计算机类", "自动化类", "电气类"},
    "自动化类": {"电子信息类", "计算机类", "机械类"},
    "电气类": {"电子信息类"},
    "数学类": {"计算机类"},
}

# ================= GitHub 秋招汇总数据源 =================
GITHUB_SOURCES = [
    ("Campus2026", "https://raw.githubusercontent.com/namewyf/Campus2026/main/README.md"),
    ("GiveMeJob2026", "https://raw.githubusercontent.com/sheep-black/GiveMeJob2026/main/README.md"),
]


def major_groups(major):
    """专业名 -> 专业组集合（模糊匹配）"""
    groups = set()
    for g, kws in MAJOR_GROUP_KEYWORDS.items():
        if any(k in major for k in kws):
            groups.add(g)
    return groups


def evaluate(c, profile):
    """对照简历画像评估一家公司，返回可投递与否及原因"""
    my_groups = set()
    for m in profile["majors"]:
        my_groups |= major_groups(m)

    fails, parts = [], []

    # 学历
    if DEGREE_RANK[profile["degree"]] < DEGREE_RANK[c["degree"]]:
        fails.append(f"学历需{c['degree']}及以上")
    else:
        parts.append(f"学历✓（{profile['degree']}≥{c['degree']}）")

    # 英语
    if ENGLISH_RANK[profile["english"]] < ENGLISH_RANK[c["english"]]:
        fails.append(f"英语需{c['english']}")
    else:
        parts.append(f"英语✓（{c['english']}）")

    # 专业（模糊 + 相近学科）
    req = [m for m in c["majors"] if m != "不限"]
    if not req:
        parts.append("专业✓（不限）")
    else:
        exact = sorted(my_groups & set(req))
        related = sorted(r for r in req if my_groups & RELATED_GROUPS.get(r, set()))
        if exact:
            parts.append(f"专业✓（{'、'.join(exact)}完全匹配）")
        elif related:
            parts.append(f"专业◐（{'、'.join(sorted(my_groups))}可投{'、'.join(related)}岗位）")
        else:
            fails.append(f"专业要求{'、'.join(req)}")

    return {
        "match": not fails,
        "reason": " · ".join(parts) if not fails else "不满足：" + "；".join(fails),
        "fail_short": "；".join(fails) if fails else "",
    }


def strip_link(cell):
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell).replace("*", "").strip()


def parse_github_tables(text):
    """解析GitHub README中的Markdown招聘表格，返回 [(公司名, 链接, 状态)]"""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [x.strip() for x in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        name = url = None
        # 链接可能在第一格（GiveMeJob格式）或第二格（Campus2026格式）
        for i, cell in enumerate(cells[:2]):
            m = re.search(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", cell)
            if m:
                url = m.group(2)
                name = strip_link(cells[0]) if i == 0 else strip_link(cells[0])
                break
        if not url or not name:
            continue
        status = ""
        for cell in cells[1:4]:
            t = strip_link(cell)
            if re.search(r"秋招|提前批|正式批|实习|内推|春招", t):
                status = t
                break
        if len(name) < 2 or "http" in name:
            continue
        rows.append((name, url, status))
    return rows


def norm_name(s):
    return re.sub(r"集团|股份|有限|公司|（.*?）|\(.*?\)|\s", "", s)


def fetch_updates(companies):
    """从GitHub秋招汇总仓库抓取最新状态：更新已有公司，追加新发现公司"""
    updated, added = 0, 0
    for src, url in GITHUB_SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "campus-tool/1.0"})
            text = urllib.request.urlopen(req, timeout=20).read().decode("utf-8")
        except Exception as e:
            print(f"[跳过] {src}: {e}")
            continue
        rows = parse_github_tables(text)
        print(f"[抓取] {src}: 解析到 {len(rows)} 条招聘信息")
        for name, link, status in rows:
            hit = None
            lname = name.lower()
            for c in companies:
                cn = c["name"].lower()
                if lname in cn or cn in lname:
                    hit = c
                    break
            if hit is None:
                n1 = norm_name(name).lower()
                for c in companies:
                    n2 = norm_name(c["name"]).lower()
                    if n1 and n2 and (n1 in n2 or n2 in n1):
                        hit = c
                        break
            if hit is not None:
                hit["github"] = f"{src}: {status or '招聘中'}"
                updated += 1
            elif len(name) <= 12:
                companies.append({
                    "id": "gh_" + re.sub(r"\W", "", norm_name(name))[:20],
                    "name": name, "industry": "新发现（待归类）", "type": "待确认",
                    "level": "未知", "degree": "本科", "majors": ["不限"],
                    "english": "无", "url": link,
                    "note": f"来自{src}汇总（状态：{status or '招聘中'}），请点击官网链接核验并自行判断是否投递",
                })
                added += 1
    print(f"[合并] 已更新 {updated} 家公司的GitHub最新状态，新发现 {added} 家待归类公司")
    return updated + added


# ================= HTML 模板 =================
HTML_TMPL = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>2027校招</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: "Microsoft YaHei", sans-serif; background: #f0f2f5; color: #374151; }
header { background: #1D3557; color: #fff; padding: 22px 28px 18px; }
header h1 { font-size: 22px; letter-spacing: 1px; }
header .profile { margin-top: 8px; font-size: 13px; color: #cdd8e4; }
header .stats { margin-top: 12px; display: flex; flex-wrap: wrap; gap: 10px; font-size: 13px; }
header .stats span { background: rgba(255,255,255,.12); border-radius: 4px; padding: 4px 10px; }
header .stats b { color: #ffd166; }
.controls { position: sticky; top: 0; z-index: 10; background: #fff; border-bottom: 1px solid #e5e7eb;
  padding: 10px 28px; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.controls select, .controls button, .controls label { font-size: 13px; }
select { padding: 5px 8px; border: 1px solid #d1d5db; border-radius: 4px; background: #fff; }
button { cursor: pointer; border: none; border-radius: 4px; padding: 6px 14px; }
#openSelected { background: #1D3557; color: #fff; }
#openSelected:hover { background: #2a4a73; }
#toggleCond { background: #eef2f7; color: #1D3557; border: 1px solid #d6dbe3; }
#toggleCond:hover, #toggleCond.on { background: #1D3557; color: #fff; }
#cConfirm { background: #047857; color: #fff; padding: 6px 22px; }
#cConfirm:hover { background: #059669; }
#condPanel { position: sticky; top: 44px; z-index: 9; background: #fff; border-bottom: 1px solid #e5e7eb;
  padding: 14px 28px; box-shadow: 0 2px 6px rgba(0,0,0,.06); }
.cond-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 13px; }
.cond-row:last-child { margin-bottom: 0; }
.cond-row .cl { color: #1D3557; font-weight: bold; min-width: 64px; }
.cond-row input[type="text"] { padding: 5px 8px; border: 1px solid #d1d5db; border-radius: 4px; width: 150px; }
#chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { background: #1D3557; color: #fff; border-radius: 12px; padding: 3px 10px; font-size: 12px;
  display: inline-flex; align-items: center; gap: 5px; }
.chip b { cursor: pointer; font-weight: normal; opacity: .8; }
.chip b:hover { opacity: 1; }
.hint { color: #6b7280; font-size: 12px; }
#cReset { background: #f3f4f6; color: #374151; border: 1px solid #d1d5db; }
.cond-row label { font-size: 13px; }
main { max-width: 1180px; margin: 18px auto 60px; padding: 0 28px; }
section.industry { background: #fff; border-radius: 8px; margin-bottom: 18px; overflow: hidden;
  box-shadow: 0 1px 3px rgba(0,0,0,.08); }
section.industry > h2 { padding: 14px 20px; font-size: 16px; color: #1D3557;
  border-bottom: 2px solid #1D3557; display: flex; justify-content: space-between; align-items: center; }
section.industry > h2 .count { font-size: 12px; color: #6b7280; font-weight: normal; }
.type-group { padding: 6px 14px 12px; }
.type-group > h3 { font-size: 13px; padding: 8px 8px 6px; letter-spacing: 1px; }
h3.t-央企 { color: #b91c1c; } h3.t-国企 { color: #1d4ed8; }
h3.t-事业单位 { color: #6d28d9; } h3.t-外企 { color: #0f766e; }
h3.t-私企 { color: #047857; } h3.t-待确认 { color: #92400e; }
.card { display: flex; align-items: stretch; gap: 10px; border: 1px solid #e5e7eb;
  border-left: 4px solid #9ca3af; border-radius: 6px; padding: 10px 12px; margin: 7px 4px; background: #fff; }
.card.ok { border-left-color: #059669; }
.card.no { border-left-color: #d1d5db; background: #fafafa; }
.card.applied { background: #f0fdf4; }
.pick { display: flex; align-items: center; }
.pick input { width: 16px; height: 16px; cursor: pointer; }
.info { flex: 1; min-width: 0; }
.row1 { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.name { font-size: 15px; font-weight: bold; color: #121c26; }
.badge { font-size: 11px; padding: 2px 8px; border-radius: 10px; white-space: nowrap; }
.badge.level { background: #eef2f7; color: #1D3557; border: 1px solid #d6dbe3; }
.badge.b-ok { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.badge.b-no { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.badge.b-applied { background: #1D3557; color: #fff; }
.badge.b-gh { background: #fffbeb; color: #92400e; border: 1px solid #fde68a; }
.row2 { font-size: 12px; color: #556070; margin-top: 5px; }
.row3 { font-size: 12px; color: #6b7280; margin-top: 3px; }
.row4 { font-size: 12px; margin-top: 5px; color: #374151; }
.card.ok .row4 { color: #047857; }
.card.no .row4 { color: #b91c1c; }
.actions { display: flex; flex-direction: column; justify-content: center; gap: 6px; min-width: 112px; }
.btn { display: block; text-align: center; text-decoration: none; font-size: 12px;
  padding: 6px 10px; border-radius: 4px; cursor: pointer; }
.btn.apply { background: #1D3557; color: #fff; }
.btn.apply:hover { background: #2a4a73; }
.btn.mark { background: #fff; color: #556070; border: 1px solid #d1d5db; }
.btn.mark:hover { border-color: #1D3557; color: #1D3557; }
.applied-ctl { display: flex; align-items: center; justify-content: space-between; gap: 4px;
  font-size: 12px; color: #556070; }
.applied-ctl select, .statusSel { font-size: 12px; padding: 4px 6px; border: 1px solid #d1d5db;
  border-radius: 4px; background: #fff; max-width: 118px; cursor: pointer; }
.statusSel { width: 100%; }
.badge.b-prog { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; }
.badge.b-offer { background: #fef9c3; color: #a16207; border: 1px solid #fde047; }
.empty { text-align: center; color: #9ca3af; padding: 60px 0; font-size: 14px; }
footer { max-width: 1180px; margin: 0 auto 40px; padding: 0 28px; font-size: 12px; color: #9ca3af; line-height: 1.8; }
</style>
</head>
<body>
<header>
  <h1>2027校招</h1>
  <div class="profile" id="profileLine"></div>
  <div class="stats" id="stats"></div>
</header>
<div class="controls">
  <button id="toggleCond">筛选条件 ▾</button>
  <label>匹配 <select id="fMatch">
    <option value="ok" selected>仅可投递</option>
    <option value="all">全部公司</option>
    <option value="no">仅不满足条件</option>
    <option value="mine">我投递的</option>
  </select></label>
  <label>行业 <select id="fIndustry"><option value="all">全部行业</option></select></label>
  <label>性质 <select id="fType"><option value="all">全部性质</option>
    <option value="央企">央企</option><option value="国企">国企</option>
    <option value="事业单位">事业单位</option><option value="外企">外企</option>
    <option value="私企">私企</option>
    <option value="待确认">待确认</option></select></label>
  <label><input type="checkbox" id="fHideApplied"> 隐藏已投递</label>
  <button id="openSelected">批量打开已勾选（0）</button>
</div>
<div id="condPanel" style="display:none">
  <div class="cond-row"><span class="cl">我的学历</span>
    <select id="cDegree"></select>
    <span class="cl">英语水平</span>
    <select id="cEnglish"></select>
    <span class="cl">专业匹配</span>
    <label><input type="radio" name="cFuzzy" value="1" checked> 模糊（含相近学科，电子信息可投计算机类岗位）</label>
    <label><input type="radio" name="cFuzzy" value="0"> 严格（仅完全对口专业组）</label>
  </div>
  <div class="cond-row"><span class="cl">我的专业</span>
    <span id="chips"></span>
    <select id="cMajorPick"></select>
    <input type="text" id="cMajorInput" placeholder="或输入专业名">
    <button id="cMajorAdd">添加</button>
    <span class="hint" id="groupHint"></span>
  </div>
  <div class="cond-row"><span class="cl">意向地区</span>
    <span id="locChips"></span>
    <select id="cLocPick"></select>
    <input type="text" id="cLocInput" placeholder="或输入城市名">
    <button id="cLocAdd">添加</button>
    <span class="hint" id="locHint"></span>
  </div>
  <div class="cond-row">
    <button id="cConfirm">确 认</button>
    <button id="cReset">恢复默认（简历画像）</button>
    <span class="hint">修改后点击「确认」才会更新公司列表；未确认直接收起面板则放弃修改。条件保存在本机浏览器</span>
  </div>
</div>
<main id="list"></main>
<footer>
  __FOOTER__
</footer>
<script>
const DATA = __DATA__;
const PROFILE = __PROFILE__;
const MAJOR_KW = __MAJOR_KW__;
const RELATED = __RELATED__;
const TYPE_ORDER = ["央企", "国企", "事业单位", "外企", "私企", "待确认"];
const DEGREES = ["大专", "本科", "硕士", "博士"];
const ENGLISHES = ["无", "CET-4", "CET-6"];
const DEGREE_RANK = { "大专": 0, "本科": 1, "硕士": 2, "博士": 3 };
const ENGLISH_RANK = { "无": 0, "CET-4": 1, "CET-6": 2 };
const COMMON_MAJORS = ["信息与通信工程", "电子信息工程", "通信工程", "电子科学与技术", "微电子科学与工程",
  "光电信息科学与工程", "计算机科学与技术", "软件工程", "人工智能", "数据科学与大数据技术",
  "网络空间安全", "物联网工程", "自动化", "测控技术与仪器", "机器人工程", "电气工程及其自动化",
  "机械工程", "车辆工程", "数学与应用数学", "应用物理学"];
const COMMON_CITIES = ["北京", "上海", "深圳", "广州", "杭州", "成都", "重庆", "武汉", "西安", "南京",
  "苏州", "天津", "合肥", "长沙", "郑州", "青岛", "济南", "厦门", "珠海", "东莞",
  "宁波", "无锡", "大连", "沈阳", "哈尔滨", "长春", "昆明", "贵阳", "南宁", "福州"];
let applied = JSON.parse(localStorage.getItem("campus2027_applied") || "{}");
// 旧格式 {id: 1} 迁移为新格式 {id: {st, rounds}}
Object.keys(applied).forEach(k => {
  if (!applied[k] || typeof applied[k] !== "object") applied[k] = { st: "已投递", rounds: 2 };
  if (!applied[k].rounds) applied[k].rounds = 2;
  if (!applied[k].st) applied[k].st = "已投递";
});

// ---- 用户筛选条件（可自定义，localStorage 持久化） ----
function defaultCond() {
  return { degree: PROFILE.degree || "硕士", english: PROFILE.english || "CET-4",
           majors: (PROFILE.majors || []).slice(), locations: [], fuzzy: 1 };
}
let cond;
try { cond = JSON.parse(localStorage.getItem("campus2027_cond")) || defaultCond(); }
catch (e) { cond = defaultCond(); }
if (!cond.majors || !cond.majors.length) cond.majors = defaultCond().majors;
if (!Array.isArray(cond.locations)) cond.locations = [];
function saveCond() { localStorage.setItem("campus2027_cond", JSON.stringify(cond)); }

function groupsOfMajors(majors) {
  const g = new Set();
  majors.forEach(m => {
    for (const [grp, kws] of Object.entries(MAJOR_KW))
      if (kws.some(k => m.includes(k))) g.add(grp);
  });
  return g;
}

// 按当前用户条件动态评估一家公司
function evalCompany(c) {
  const my = groupsOfMajors(cond.majors);
  const fails = [], parts = [];
  if ((DEGREE_RANK[cond.degree] ?? 1) < (DEGREE_RANK[c.degree] ?? 1)) fails.push("学历需" + c.degree + "及以上");
  else parts.push("学历✓（" + cond.degree + "≥" + c.degree + "）");
  if ((ENGLISH_RANK[cond.english] ?? 0) < (ENGLISH_RANK[c.english] ?? 0)) fails.push("英语需" + c.english);
  else parts.push("英语✓（" + (c.english === "无" ? "不限" : c.english) + "）");
  const req = c.majors.filter(m => m !== "不限");
  if (!req.length) parts.push("专业✓（不限）");
  else {
    const exact = [...my].filter(g => req.includes(g));
    const related = cond.fuzzy ? req.filter(r => [...my].some(g => (RELATED[r] || []).includes(g))) : [];
    if (exact.length) parts.push("专业✓（" + exact.join("、") + "完全匹配）");
    else if (related.length) parts.push("专业◐（" + [...my].join("、") + "可投" + related.join("、") + "岗位）");
    else fails.push("专业要求" + req.join("、"));
  }
  // 意向地区（未设置则不限；设置为硬性筛选）
  if (cond.locations.length) {
    const locs = c.locations || [];
    if (!locs.length) parts.push("地区◐（工作城市未知，投递前查官网）");
    else if (locs.includes("全国")) parts.push("地区✓（全国招聘）");
    else {
      const hit = locs.filter(l => cond.locations.includes(l));
      if (hit.length) parts.push("地区✓（" + hit.join("、") + "）");
      else fails.push("岗位城市未覆盖意向地区（" + locs.slice(0, 6).join("、") + (locs.length > 6 ? "等" : "") + "）");
    }
  } else {
    parts.push("地区✓（不限）");
  }
  return { match: !fails.length,
           reason: fails.length ? "不满足：" + fails.join("；") : parts.join(" · "),
           fail_short: fails.join("；") };
}

// ---- 条件面板（草稿模式：编辑draft，点击「确认」才应用到cond并刷新列表） ----
let draft = null;

function fillSelect(sel, items, val) {
  sel.innerHTML = items.map(i => `<option${i === val ? " selected" : ""}>${i}</option>`).join("");
}
function renderChips() {
  document.getElementById("chips").innerHTML = draft.majors.map((m, i) =>
    `<span class="chip">${m}<b onclick="removeMajor(${i})">✕</b></span>`).join("");
  const g = [...groupsOfMajors(draft.majors)];
  document.getElementById("groupHint").textContent =
    g.length ? "→ 归入专业组：" + g.join("、") : "→ 未识别专业组（仅可投专业不限的公司）";
  document.getElementById("locChips").innerHTML = draft.locations.map((m, i) =>
    `<span class="chip">${m}<b onclick="removeLoc(${i})">✕</b></span>`).join("");
  document.getElementById("locHint").textContent = draft.locations.length
    ? "→ 仅保留这些城市有岗（或全国招聘）的公司"
    : "→ 未设置（不限地区）";
}
function removeMajor(i) { draft.majors.splice(i, 1); syncPanel(); }
function addMajor(m) {
  m = (m || "").trim();
  if (!m) return;
  if (!draft.majors.includes(m)) draft.majors.push(m);
  syncPanel();
}
function removeLoc(i) { draft.locations.splice(i, 1); syncPanel(); }
function addLoc(m) {
  m = (m || "").trim();
  if (!m) return;
  if (!draft.locations.includes(m)) draft.locations.push(m);
  syncPanel();
}
function syncPanel() {
  fillSelect(document.getElementById("cDegree"), DEGREES, draft.degree);
  fillSelect(document.getElementById("cEnglish"), ENGLISHES, draft.english);
  document.querySelector(`input[name="cFuzzy"][value="${draft.fuzzy}"]`).checked = true;
  renderChips();
}
function updateProfileLine() {
  const g = [...groupsOfMajors(cond.majors)].join("、") || "无";
  document.getElementById("profileLine").innerHTML =
    `当前筛选条件：${cond.degree} · ${cond.english} · ${cond.majors.join("、")}（归组：${g}） · ` +
    `意向地区：${cond.locations.length ? cond.locations.join("、") : "不限"} · ` +
    `${cond.fuzzy ? "模糊匹配" : "严格匹配"} —— 点击上方「筛选条件」可修改`;
}

(function init() {
  const inds = [...new Set(DATA.map(c => c.industry))];
  const sel = document.getElementById("fIndustry");
  inds.forEach(i => { const o = document.createElement("option"); o.value = o.text = i; sel.appendChild(o); });

  document.getElementById("cMajorPick").innerHTML =
    '<option value="">常用专业…</option>' + COMMON_MAJORS.map(m => `<option>${m}</option>`).join("");
  document.getElementById("cLocPick").innerHTML =
    '<option value="">常用城市…</option>' + COMMON_CITIES.map(m => `<option>${m}</option>`).join("");
  ["fMatch", "fIndustry", "fType"].forEach(id =>
    document.getElementById(id).addEventListener("change", render));
  document.getElementById("fHideApplied").addEventListener("change", render);
  document.getElementById("openSelected").addEventListener("click", batchOpen);

  document.getElementById("toggleCond").addEventListener("click", () => {
    const p = document.getElementById("condPanel");
    const show = p.style.display === "none";
    if (show) { draft = JSON.parse(JSON.stringify(cond)); syncPanel(); }  // 打开面板时载入当前条件为草稿
    p.style.display = show ? "block" : "none";  // 收起=放弃未确认的修改
    document.getElementById("toggleCond").classList.toggle("on", show);
  });
  document.getElementById("cDegree").addEventListener("change", e => { draft.degree = e.target.value; });
  document.getElementById("cEnglish").addEventListener("change", e => { draft.english = e.target.value; });
  document.querySelectorAll('input[name="cFuzzy"]').forEach(r =>
    r.addEventListener("change", e => { draft.fuzzy = +e.target.value; }));
  document.getElementById("cMajorPick").addEventListener("change", e => { addMajor(e.target.value); e.target.value = ""; });
  document.getElementById("cMajorAdd").addEventListener("click", () => {
    addMajor(document.getElementById("cMajorInput").value);
    document.getElementById("cMajorInput").value = "";
  });
  document.getElementById("cMajorInput").addEventListener("keydown", e => {
    if (e.key === "Enter") { addMajor(e.target.value); e.target.value = ""; }
  });
  document.getElementById("cLocPick").addEventListener("change", e => { addLoc(e.target.value); e.target.value = ""; });
  document.getElementById("cLocAdd").addEventListener("click", () => {
    addLoc(document.getElementById("cLocInput").value);
    document.getElementById("cLocInput").value = "";
  });
  document.getElementById("cLocInput").addEventListener("keydown", e => {
    if (e.key === "Enter") { addLoc(e.target.value); e.target.value = ""; }
  });
  document.getElementById("cReset").addEventListener("click", () => {
    draft = defaultCond(); syncPanel();  // 只重置草稿，仍需点击「确认」生效
  });
  document.getElementById("cConfirm").addEventListener("click", () => {
    cond = JSON.parse(JSON.stringify(draft));
    saveCond(); render();
    document.getElementById("condPanel").style.display = "none";
    document.getElementById("toggleCond").classList.remove("on");
  });
  render();
})();

function batchOpen() {
  const ids = [...document.querySelectorAll(".sel:checked")].map(cb => cb.closest(".card").dataset.id);
  if (!ids.length) { alert("请先勾选要投递的公司"); return; }
  if (!confirm("将打开 " + ids.length + " 个公司官网页面（若被浏览器拦截，请允许弹出窗口）。继续？")) return;
  ids.forEach(id => { const c = DATA.find(x => x.id === id); window.open(c.url, "_blank"); });
  render();
}

// ---- 投递状态与进度跟踪（显式标记，勾选/打开官网不会自动算作已投递） ----
const CN_NUM = { "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10 };
function cnNum(n) { return n >= 0 && n <= 10 ? ["零","一","二","三","四","五","六","七","八","九","十"][n] : String(n); }
function saveApplied() { localStorage.setItem("campus2027_applied", JSON.stringify(applied)); }

function setApplied(id, v) {
  if (v === "是") { if (!applied[id]) applied[id] = { st: "已投递", rounds: 2 }; }
  else delete applied[id];
  saveApplied(); render();
}

function allStatuses(a) {
  const l = ["已投递", "简历过", "简历挂", "笔试过", "笔试挂"];
  for (let i = 1; i <= a.rounds; i++) l.push(cnNum(i) + "面");
  l.push("HR面", "Offer");
  return l;
}

function setStatus(id, st) {
  const a = applied[id];
  if (!a) return;
  if (st === "__add__") { a.rounds++; a.st = cnNum(a.rounds) + "面"; }  // 添加下一轮面试
  else a.st = st;
  saveApplied(); render();
}

// 进度排序：Offer > HR面 > N面 > 笔试过 > 简历过 > 已投递，挂科排最后
function stageRank(st) {
  if (st === "简历挂" || st === "笔试挂") return -1;
  if (st === "Offer") return 1000;
  if (st === "HR面") return 900;
  if (/面$/.test(st)) return 100 + (CN_NUM[st.slice(0, -1)] || parseInt(st) || 1);
  if (st === "笔试过") return 3;
  if (st === "简历过") return 2;
  return 1;
}

function statusBadge(st) {
  if (st === "Offer") return "b-offer";
  if (st.includes("挂")) return "b-no";
  if (st === "已投递") return "b-applied";
  return "b-prog";
}

function cardHTML(c) {
  const ev = evalCompany(c);
  const a = applied[c.id];
  return `<div class="card ${ev.match ? "ok" : "no"}${a ? " applied" : ""}" data-id="${c.id}">
    <label class="pick"><input type="checkbox" class="sel"></label>
    <div class="info">
      <div class="row1">
        <span class="name">${c.name}</span>
        <span class="badge level">${c.level}</span>
        ${ev.match ? '<span class="badge b-ok">✓ 可投递</span>'
                   : `<span class="badge b-no">✗ ${ev.fail_short}</span>`}
        ${a ? `<span class="badge ${statusBadge(a.st)}">已投递 · ${a.st}</span>` : ""}
        ${c.github ? `<span class="badge b-gh">GitHub最新：${c.github}</span>` : ""}
      </div>
      <div class="row2">要求：${c.degree}及以上 · ${c.majors.join("/") === "不限" ? "专业不限" : c.majors.join("/")} · 英语${c.english === "无" ? "不限" : c.english} · 📍${c.locations ? (c.locations.includes("全国") ? "全国" : c.locations.join("、")) : "见官网"}</div>
      ${c.note ? `<div class="row3">${c.note}</div>` : ""}
      <div class="row4">${ev.reason}</div>
    </div>
    <div class="actions">
      <a class="btn apply" href="${c.url}" target="_blank">投递官网 ↗</a>
      <div class="applied-ctl">已投递？
        <select onchange="setApplied('${c.id}', this.value)">
          <option value="否"${a ? "" : " selected"}>否</option>
          <option value="是"${a ? " selected" : ""}>是</option>
        </select>
      </div>
      ${a ? `<select class="statusSel" onchange="setStatus('${c.id}', this.value)">
        ${allStatuses(a).map(s => `<option${s === a.st ? " selected" : ""}>${s}</option>`).join("")}
        <option value="__add__">＋ 添加下一轮面试</option>
      </select>` : ""}
    </div>
  </div>`;
}

function render() {
  const mf = document.getElementById("fMatch").value;
  const inf = document.getElementById("fIndustry").value;
  const tf = document.getElementById("fType").value;
  const ha = document.getElementById("fHideApplied").checked;
  let html = "";

  if (mf === "mine") {
    // 我投递的公司：扁平列表，按进度排序（Offer/HR面/多轮面试在前，挂科在后）
    const list = DATA.filter(c => applied[c.id] &&
      (inf === "all" || c.industry === inf) &&
      (tf === "all" || c.type === tf));
    list.sort((x, y) => stageRank(applied[y.id].st) - stageRank(applied[x.id].st));
    if (list.length) {
      const ids = list.map(c => applied[c.id].st);
      const offers = ids.filter(s => s === "Offer").length;
      const failed = ids.filter(s => s.includes("挂")).length;
      html = `<section class="industry"><h2>我投递的公司<span class="count">共 ${list.length} 家 · Offer ${offers} · 流程中 ${list.length - offers - failed} · 已挂 ${failed}</span></h2>
        <div class="type-group">${list.map(cardHTML).join("")}</div></section>`;
    } else {
      html = '<p class="empty">还没有标记为「已投递」的公司 —— 在公司右侧「已投递？」选择「是」即可开始跟踪进度</p>';
    }
  } else {
    const list = DATA.filter(c =>
      (mf === "all" || (mf === "ok") === evalCompany(c).match) &&
      (inf === "all" || c.industry === inf) &&
      (tf === "all" || c.type === tf) &&
      (!ha || !applied[c.id]));

    const byInd = {};
    list.forEach(c => (byInd[c.industry] = byInd[c.industry] || []).push(c));

    for (const [ind, comps] of Object.entries(byInd)) {
      html += `<section class="industry"><h2>${ind}<span class="count">共 ${comps.length} 家</span></h2>`;
      for (const t of TYPE_ORDER) {
        const sub = comps.filter(c => c.type === t);
        if (!sub.length) continue;
        html += `<div class="type-group"><h3 class="t-${t}">【${t}】 ${sub.length} 家</h3>${sub.map(cardHTML).join("")}</div>`;
      }
      html += `</section>`;
    }
    html = html || '<p class="empty">当前筛选条件下没有公司，试试放宽筛选</p>';
  }

  document.getElementById("list").innerHTML = html;
  updateStats();
  updateProfileLine();
  const n = document.querySelectorAll(".sel:checked").length;
  document.getElementById("openSelected").textContent = `批量打开已勾选（${n}）`;
}

function updateStats() {
  const ok = DATA.filter(c => evalCompany(c).match);
  const cnt = t => ok.filter(c => c.type === t).length;
  const ids = Object.keys(applied);
  const offers = ids.filter(i => applied[i].st === "Offer").length;
  const failed = ids.filter(i => (applied[i].st || "").includes("挂")).length;
  document.getElementById("stats").innerHTML =
    `<span>共收录 <b>${DATA.length}</b> 家</span>` +
    `<span>可投递 <b>${ok.length}</b> 家（央企${cnt("央企")} · 国企${cnt("国企")} · 事业单位${cnt("事业单位")} · 外企${cnt("外企")} · 私企${cnt("私企")}）</span>` +
    `<span>已投递 <b>${ids.length}</b> 家${ids.length ? `（Offer ${offers} · 流程中 ${ids.length - offers - failed} · 已挂 ${failed}）` : ""}</span>`;
}
</script>
</body>
</html>
"""


def build_html(companies, profile, fetched):
    footer = (
        "数据说明：公司要求（学历/专业/英语）为依据历年校招公告整理的典型要求，具体以各公司官方公告为准。<br>"
        "筛选条件：点击「筛选条件」修改学历、英语、意向地区、专业与匹配模式（模糊/严格），"
        "修改后点击「确认」才会更新公司列表（收起面板即放弃未确认的修改）；"
        "确认的条件保存在本机浏览器，「恢复默认」回到 profile.json 中的简历画像。<br>"
        "使用：勾选公司后点击「批量打开」可同时打开多家官网（勾选/打开不会自动计为已投递）；"
        "在公司右侧「已投递？」选择「是」才计入已投递数，随后可为该公司选择进度"
        "（简历过/挂、笔试过/挂、一面/二面/…可点「添加下一轮面试」增加轮次、HR面、Offer）；"
        "「匹配」筛选切换到「我投递的」集中查看全部投递进展（按进度排序）。<br>"
        f"更新：终端运行 python campus_tool.py --fetch 可从GitHub秋招汇总仓库（Campus2026/GiveMeJob）同步最新招聘状态。本页生成于 __TIME__"
        + ("（含GitHub最新数据）。" if fetched else "（仅内置数据库，未联网抓取）。")
    )
    import datetime
    footer = footer.replace("__TIME__", datetime.date.today().strftime("%Y-%m-%d"))

    def js(obj):
        return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")

    # 前端仅需学历/英语/专业（默认条件用），不注入姓名等个人信息
    profile_min = {k: profile[k] for k in ("degree", "english", "majors") if k in profile}
    html = (HTML_TMPL
            .replace("__FOOTER__", footer)
            .replace("__DATA__", js(companies))
            .replace("__PROFILE__", js(profile_min))
            .replace("__MAJOR_KW__", js(MAJOR_GROUP_KEYWORDS))
            .replace("__RELATED__", js({k: sorted(v) for k, v in RELATED_GROUPS.items()})))
    out = os.path.join(BASE, "秋招投递清单.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    return out


def main():
    do_fetch = "--fetch" in sys.argv

    with open(os.path.join(BASE, "profile.json"), encoding="utf-8") as f:
        profile = json.load(f)
    with open(os.path.join(BASE, "companies.json"), encoding="utf-8") as f:
        companies = json.load(f)["companies"]

    fetched = False
    if do_fetch:
        n = fetch_updates(companies)
        if n:
            fetched = True
            with open(os.path.join(BASE, "companies.json"), "w", encoding="utf-8") as f:
                json.dump({"_说明": "2027届秋招公司数据库（含GitHub抓取更新）", "companies": companies},
                          f, ensure_ascii=False, indent=2)

    out = build_html(companies, profile, fetched)
    ok = sum(1 for c in companies if evaluate(c, profile)["match"])
    print(f"已生成: {out}")
    print(f"共 {len(companies)} 家公司，其中可投递 {ok} 家（双击HTML打开使用）")


if __name__ == "__main__":
    main()
