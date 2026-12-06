"""即ヒメ直しが開いた CTI のついでに、夜遊び（YOASOBIヘブン）の2つの仕事をする（日本の実行機）。2026-10-25

1. 空き状況の写し：対象の店の女の子の出勤と予約の時間を、暗号化して out/cti_avail.enc.json に残す
   （公開の dataブランチに出るが、鍵 TODO_KEY が無いと読めない）。お客さんのチャットの見張りが使う。
   2026-11-12〜 明日・あさっての分（"ahead"）も写す。見張りが夜遊びの予約を入れる前に、CTIの予約と重ならないかを見るため。
2. 配車の連絡：対象の予約を見分けて、決まりに合ったら非公開側（cast-mypage）の仕組みを起動する。
   見分けの言葉は鍵つき（yoasobi_templates の "dispatch_match"）。開けない時は配車の連絡をしない。
   読んだ中身は公開のログに出さない。送った印は実行機（Mac）の中のファイルにだけ残す。
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import cti_schedule

JST = timezone(timedelta(hours=9))
YO_SHOPS = ("cg_kirakira", "s_matikado", "mrs_orange", "potya_reen")
OUT_DIR = Path(os.environ.get("OUT_DIR", "out"))
AVAIL_NAME = "cti_avail"   # 空き状況の写し（鍵つき out/cti_avail.enc.json。data_box で書く）
AHEAD_DAYS = int(os.environ.get("CTI_YOASOBI_AHEAD_DAYS", "2"))   # 明日から何日先まで写すか（0 で今日だけ）
STATE = Path(os.environ.get("CTI_YOASOBI_STATE", str(Path.home() / "jp-state" / "cti_yoasobi.json")))
MAX_OPEN = int(os.environ.get("CTI_YOASOBI_MAX_OPEN", "12"))       # 1回で開く予約の窓の数の上限（即ヒメ直しを遅らせない）
LOOK_AHEAD = int(os.environ.get("CTI_YOASOBI_AHEAD_MIN", "180"))   # 何分先までの予約を見るか
CAST_REPO = "AsahiDRYSUPER/cast-mypage"


def dispatch_match():
    """配車の連絡の見分けの言葉（鍵つき）。返す: {"customer_prefix", "course_word", "self_drive"} か None（開けない・足りない）"""
    try:
        import secret_box
        m = (secret_box.data("yoasobi_templates") or {}).get("dispatch_match") or {}
    except Exception:
        return None
    if not isinstance(m, dict) or not all(isinstance(m.get(k), str) and m.get(k) for k in ("customer_prefix", "course_word", "self_drive")):
        return None
    return m

WIN_JS = r"""() => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const modals = Array.from(document.querySelectorAll('.modal, .modal-dialog, [role=dialog]')).filter(vis);
  const m = modals[modals.length - 1] || document.body;
  return (m.innerText || '').replace(/[ \t]+/g, ' ');
}"""


def business_day(now):
    """CTIの営業日（深夜 0〜4時台は前の日）を、日付で返す。ヘブン更新失敗の確かめで使う（2026-12-05）"""
    return cti_schedule.business_day(now).date()


def _now_min(now):
    m = now.hour * 60 + now.minute
    return m + 24 * 60 if m < 5 * 60 else m


def _hhmm(m):
    m = int(m)
    return f"{(m // 60) % 24}:{m % 60:02d}"


# ---------- 1. 空き状況の写し（暗号化） ----------
def _girls(people):
    girls = []
    for p in people:
        if p.get("shop") not in YO_SHOPS or not p.get("name"):
            continue
        girls.append({"shop": p["shop"], "name": p["name"], "work": list(p["work"]) if p.get("work") else None,
                      "up": bool(p.get("up")), "absent": bool(p.get("absent")),
                      "busy": [[b["s"], b["e"]] for b in p.get("bookings", []) if b.get("s") is not None]})
    return girls


def read_ahead(cti, now):
    """明日から AHEAD_DAYS 日先までの本日スケジュールを読む。返す: [{"day": 見出し, "girls": […]}, …]（読めた日だけ）"""
    out = []
    for k in range(1, AHEAD_DAYS + 1):
        try:
            people, head = cti.read(now + timedelta(days=k))
        except Exception:
            break
        out.append({"day": head, "girls": _girls(people)})
        AHEAD_PEOPLE.append((business_day(now + timedelta(days=k)), people))
    return out


def save_avail(people, now, head, ahead=None):
    import data_box   # 鍵かけは dataブランチの他の記録と同じ部品で（2026-10-25）
    if not data_box.ready():
        return 0
    girls = _girls(people)
    payload = {"generated_at": now.isoformat(), "day": head, "girls": girls}
    if ahead:
        payload["ahead"] = ahead
    if not data_box.write(AVAIL_NAME, payload, OUT_DIR, generated_at=now.isoformat()):
        return 0
    return len(girls)


# ---------- 2. 配車の連絡 ----------
def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"done": {}, "not_yo": {}}


def save_state(st, now):
    cut = (now - timedelta(days=3)).isoformat()
    if "hv" in st:
        st["hv"] = {k: v for k, v in st["hv"].items() if str(v)[-len(cut):] >= cut}
    st["done"] = {k: v for k, v in st.get("done", {}).items() if v >= cut}
    st["not_yo"] = {k: v for k, v in st.get("not_yo", {}).items() if v >= cut}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def parse_window(text, prefix=""):
    """予約の窓の文 → {顧客, 国, 日時, 料金, 料金システム, ホテル, 部屋, 送りﾄﾞﾗｲﾊﾞｰ, 女子}。
    prefix＝お客さんの名前の頭の印（鍵つき）。名前が「印（国）」の形なら国を取る"""
    out = {}
    i = text.rfind("顧客データ\n")
    if i >= 0:
        for ln in text[i:i + 400].split("\n")[1:6]:
            if "(利用" in ln:
                out["顧客"] = ln.split("(利用")[0].strip()
                break
    m = re.search(re.escape(prefix) + r"[（(]([^)）]+)[)）]", out.get("顧客", "")) if prefix else None
    out["国"] = m.group(1) if m else ""
    j = text.find("予約データ\n日時")
    blk = text[j:text.find("女子メモ", j)] if j >= 0 else ""
    for ln in blk.split("\n"):
        if "：" in ln:
            k, _, v = ln.partition("：")
            out[k.strip()] = v.strip()
    return out


def read_window(cti, rid, prefix=""):
    page = cti.page
    page.keyboard.press("Escape")
    try:
        cti._close_modals()
    except Exception:
        pass
    loc = page.locator(f'apo-resv[resv-id="{rid}"] .resv-item')
    if not loc.count():
        return None
    try:
        loc.first.evaluate("e => e.scrollIntoView({block: 'center', inline: 'nearest'})")
        page.wait_for_timeout(400)
        pt = cti._safe_point(loc)
        if pt is None:
            return None
        page.mouse.dblclick(pt[0], pt[1])
        page.wait_for_selector("button.btn-detail:has-text('編集')", state="visible", timeout=8000)
        page.wait_for_timeout(700)
        return parse_window(page.evaluate(WIN_JS) or "", prefix)
    except Exception:
        return None
    finally:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)


def dispatch(info, shop, girl, start_min, send):
    token = os.environ.get("CAST_MYPAGE_TOKEN", "").strip()
    if not token:
        return False, "鍵（CAST_MYPAGE_TOKEN）が無い"
    drv = re.sub(r"\s+", " ", info.get("送りﾄﾞﾗｲﾊﾞｰ", "").replace("　", " ")).strip()
    plate = drv.split(" ", 1)[1].strip() if " " in drv else ""
    m = re.search(r"(翌)?(\d{1,2}):(\d{2})\s*-", info.get("日時", ""))
    start = f"{int(m.group(2))}:{m.group(3)}" if m else _hhmm(start_min)
    inputs = {"shop": shop, "girl": girl, "start": start, "hotel": info.get("ホテル", ""), "room": info.get("部屋", ""),
              "plate": plate, "country": info.get("国", ""), "course": info.get("料金システム", ""),
              "total": info.get("料金", ""), "send": "on" if send else "off"}
    try:
        r = requests.post(f"https://api.github.com/repos/{CAST_REPO}/actions/workflows/yoasobi-dispatch.yml/dispatches",
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                   "X-GitHub-Api-Version": "2022-11-28"},
                          json={"ref": "main", "inputs": inputs}, timeout=30)
        return r.status_code == 204, f"HTTP {r.status_code}"
    except Exception as e:
        return False, type(e).__name__


def handle(cti, now, dry=False):
    """即ヒメ直しのあと、CTI を閉じる前に呼ばれる。ログには件数だけ出す。"""
    del AHEAD_PEOPLE[:]
    people = _handle(cti, now, dry)
    try:
        check_heaven_fail(cti, [(business_day(now), people)] + list(AHEAD_PEOPLE), now, dry)
    except Exception as e:
        print(f"ヘブン更新失敗の確かめで止まった（{type(e).__name__}）")


# ---------- 3. CTIにだけ入っている予約（箱の札「ﾍﾌﾞﾝ更新失敗」）を見つけて知らせる（2026-12-05） ----------
# なぜ：予約はCTIに入れると、CTIがヘブンの受付台帳（風俗ヨヤク）へ自動で写す。写せなかった時は箱に「ﾍﾌﾞﾝ更新失敗」が付くだけで、
#   誰も気づかないと、ヘブンのネット予約ではその枠が空いたままになる（二重に予約が入る）。
# どうするか：札が付いた予約を、ヘブンの受付台帳で確かめる。入っていれば何もしない（先にヘブンへ入れた予約にも同じ札が付くため）。
#   入っていなければ、理由の見立て（前の予約の予備時間にかかっている・出勤が入っていない など）を添えて、1回だけ知らせる。
AHEAD_PEOPLE = []        # read_ahead が読んだ先の日（[(営業日, 女の子の一覧)]）
HV_MAX_SHOPS = int(os.environ.get("CTI_HV_MAX_SHOPS", "4"))     # 1回で受付台帳を開く（店・日）の数の上限
# 確かめた予約と理由を1行ずつ貯める所（実行機の中だけ。リポジトリの外＝公開されない）。多い理由から直すため。2026-12-06
HV_HISTORY = Path(os.environ.get("CTI_HV_HISTORY", str(Path.home() / "jp-probe" / "cti_hv_history.jsonl")))
SHOP_MARK = {"cg_kirakira": "KG", "mrs_orange": "OR", "potya_reen": "PO", "s_matikado": "MK",
             "torori_angel": "TO", "venus_okayama": "VE", "undercover": "UC"}


def check_heaven_fail(cti, days, now, dry=False):
    st = load_state()
    seen = st.setdefault("hv", {})
    today = business_day(now)
    nm = _now_min(now)
    todo = {}           # (店, 営業日) → [予約]
    for day, people in days:
        for p in people:
            shops = [x for x in (p.get("shops") or [p.get("shop")]) if x]
            if not shops:
                continue
            for b in p.get("bookings", []):
                rid = b.get("rid")
                if b.get("hv") != "fail" or not rid or rid in seen or b.get("s") is None:
                    continue
                # 終わった・始まっている・もうすぐ始まる（30分以内）予約は見ない：ネット予約が入る心配が無い
                if any(f in b.get("flags", []) for f in ("終了", "入室")) or (day == today and b["s"] < nm + 30):
                    continue
                todo.setdefault((shops[0], day), []).append({"rid": rid, "name": p["name"], "s": b["s"], "e": b.get("e"), "shops": shops})
    if not todo:
        print("ヘブン更新失敗：新しい札は0件")
        return
    try:
        import pm_book
        import yoasobi_book
    except Exception:
        pm_book = yoasobi_book = None
    lines, n_ok, n_ng, n_unknown = [], 0, 0, 0
    hist = []
    for (shop, day), items in list(todo.items())[:HV_MAX_SHOPS]:
        chart = None
        if pm_book is not None and getattr(cti, "browser", None) is not None:
            try:
                opened = yoasobi_book.open_pm(shop, cti.browser)
                if opened:
                    ctx, page = opened
                    try:
                        chart = pm_book.read_chart(page, day)
                    finally:
                        ctx.close()
            except Exception:
                chart = None
        for it in items:
            head = f"・{day.month}/{day.day} {_hhmm(it['s'])}〜{_hhmm(it['e']) if it.get('e') else ''} {SHOP_MARK.get(shop, shop)} {it['name']}"
            rec = {"at": now.isoformat(), "day": day.isoformat(), "s": _hhmm(it["s"]), "e": _hhmm(it["e"]) if it.get("e") else "",
                   "shop": shop, "name": it["name"], "rid": it["rid"]}
            if chart is None:
                n_unknown += 1
                lines.append(head + "：ヘブンの受付台帳を開けず、入っているか確かめられていない")
                seen[it["rid"]] = "told " + now.isoformat()
                hist.append(dict(rec, res="unknown", why="受付台帳を開けなかった"))
                continue
            inside, why = pm_book.why_missing(chart, it["name"], it["s"], it.get("e"))
            if inside:
                n_ok += 1
                seen[it["rid"]] = "ok " + now.isoformat()
            else:
                n_ng += 1
                lines.append(head + "：" + why)
                seen[it["rid"]] = "told " + now.isoformat()
            hist.append(dict(rec, res="ok" if inside else "ng", why=why))
    try:        # くわしい中身は実行機の中のファイルにだけ残す（リポジトリの外。公開されない）
        keep = Path.home() / "jp-probe" / "cti_hv_last.json"
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_text(json.dumps({"at": now.isoformat(), "dry": bool(dry), "ok": n_ok, "ng": n_ng, "unknown": n_unknown, "lines": lines},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    print(f"ヘブン更新失敗：札 {sum(len(v) for v in todo.values())}件 → ヘブンに入っている {n_ok}件・入っていない {n_ng}件・確かめられない {n_unknown}件"
          + ("（確かめの回なので知らせない）" if dry else ""))
    if dry:
        return
    try:        # 貯める（確かめの回は貯めない：状態を書かないので同じ予約が何度も入るため）
        HV_HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with HV_HISTORY.open("a", encoding="utf-8") as f:
            for h in hist:
                f.write(json.dumps(h, ensure_ascii=False) + "\n")
    except Exception:
        pass
    if lines:
        from watch_chat import post_ntfy
        post_ntfy("⚠ CTIにだけ入っている予約（ヘブンの枠が空いたまま）",
                  "CTIの箱に「ﾍﾌﾞﾝ更新失敗」が付いていて、ヘブンの受付台帳（風俗ヨヤク）に入っていない予約です。"
                  "ヘブンのネット予約では、この枠がまだ空いて見えます。\n" + "\n".join(lines[:12])
                  + "\n→ 理由を直してから、CTIの予約をもう一度保存する（箱の札が「ﾍﾌﾞﾝ更新待ち」→消える、になれば入った）か、風俗ヨヤクに手で入れてください。",
                  {"Priority": "high", "Tags": "warning"})
    save_state(st, now)


def _handle(cti, now, dry=False):
    """空き状況の写しと、配車の連絡。返す: 今日の女の子の一覧"""
    people, head = cti.read(now)
    n_avail = save_avail(people, now, head)
    mt = dispatch_match()
    if mt is None:
        print(f"夜遊び：空き状況の写し {n_avail}人／配車の見分けの言葉（鍵つき）が開けないので、配車の連絡はしない")
        _save_with_ahead(cti, people, now, head)
        return people
    st = load_state()
    nm = _now_min(now)
    send = (os.environ.get("AUTO_YOASOBI", "off").strip().lower() in ("on", "1", "true", "yes")) and not dry
    cands = []
    for p in people:
        if p.get("shop") not in YO_SHOPS:
            continue
        for b in p.get("bookings", []):
            rid = b.get("rid")
            if not rid or rid in st["done"] or rid in st["not_yo"]:
                continue
            if any(f in b.get("flags", []) for f in ("終了", "入室")):
                continue
            if b.get("s") is None or not (nm - 15 <= b["s"] <= nm + LOOK_AHEAD):
                continue
            cands.append((p, b))
    cands.sort(key=lambda x: x[1]["s"])
    opened = found = sent = waiting = 0
    for p, b in cands:
        if opened >= MAX_OPEN:
            break
        info = read_window(cti, b["rid"], mt["customer_prefix"])
        opened += 1
        if info is None:
            continue
        is_yo = (mt["course_word"] in info.get("料金システム", "")) or info.get("顧客", "").upper().startswith(mt["customer_prefix"].upper())
        if not is_yo:
            st["not_yo"][b["rid"]] = now.isoformat()
            continue
        found += 1
        drv = info.get("送りﾄﾞﾗｲﾊﾞｰ", "").strip()
        if not drv or drv == mt["self_drive"] or not re.search(r"[\s　]\S", drv):
            waiting += 1                 # まだ決まっていない・送れる形でない
            continue
        ok, why = dispatch(info, p["shop"], p["name"], b["s"], send)
        if ok:
            st["done"][b["rid"]] = now.isoformat()
            sent += 1
        else:
            print(f"  夜遊びの配車の連絡を起動できない（{why}）")
    save_state(st, now)
    print(f"夜遊び：空き状況の写し {n_avail}人／対象の予約 {found}件（開いた窓 {opened}）→ 配車の連絡を起動 {sent}件・待ち {waiting}件"
          + ("（送信はOFF。文を作るだけ）" if not send else ""))
    _save_with_ahead(cti, people, now, head)
    return people


def _save_with_ahead(cti, people, now, head):
    """配車の連絡（今日の画面を使う）のあとで、明日から先の日を読み、今日の分と合わせて写しを書き直す"""
    if AHEAD_DAYS <= 0:
        return
    ahead = read_ahead(cti, now)
    if ahead:
        save_avail(people, now, head, ahead)
    print(f"夜遊び：先の日の写し {len(ahead)}日分")
