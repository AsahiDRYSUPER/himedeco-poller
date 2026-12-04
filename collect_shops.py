"""共有ボード（店長・スタッフ用）のデータを集める（店ごとの出勤の数・次の出勤日・声をかける子）。
公開リポジトリで動くので、書き出すものは鍵つき（data_box.py。2026-10-25〜 shops・kpi_history も）。ログにも名前は出さない。
2026-12-04〜 shops に日ごとの出勤の名前（names）も入る（ボードの全店舗合計で同時在籍の子を1人にまとめるため）。鍵が無ければ shops は書かないので、名前が平文で出ることはない。"""
import base64
import json
import os
import re
import unicodedata
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from cityheaven_api import SHOPS_API, fetch_shift_list, parse_girls

JST = timezone(timedelta(hours=9))
OUT_DIR = Path(os.environ.get("OUT_DIR", "out"))
OUT_DIR.mkdir(parents=True, exist_ok=True)
PUBLIC_RAW = os.environ.get("PUBLIC_RAW", "https://raw.githubusercontent.com/AsahiDRYSUPER/himedeco-poller/data")
import secret_box
import data_box   # dataブランチに出すものの鍵かけ（2026-10-25）

_PUB = json.loads(Path("shops_config.json").read_text(encoding="utf-8"))   # 公開：店の表示名と祝日だけ
CONFIG = secret_box.data("shops_config") or _PUB                              # 鍵つき：目標人数・ライバル店など（鍵が無ければ公開ぶんだけ）2026-10-25
RIVALS = tuple(CONFIG.get("rivals") or ())
HOLIDAYS = set(CONFIG.get("holidays", []))
WEEK = "月火水木金土日"
ATT_EXTRA = {}
ATT_NAMES = {}   # 店 → {日付: [その日に出る子の名前]}（鍵つきの shops にだけ載せる。2026-12-04）
GIRLS_BY_SHOP = {}
CASTS_MAP = json.loads(os.environ["CASTS_MAP"])  # 金庫(GitHub Secret)から。名前を含むので、リポジトリには置かない

RANK_KEYS = {
    "キラキラ学園": "cg_kirakira", "街角レディ": "s_matikado", "オレンジな気持ち": "mrs_orange",
    "VENUS": "venus_okayama", "ぽちゃりーん": "potya_reen", "とろ〜りAngel": "torori_angel", "UNDERCOVER": "undercover",
}
RANKING_URLS = {
    "weekly": "https://www.cityheaven.net/okayama/shop-ranking-203711/",
    "daily": "https://www.cityheaven.net/okayama/shop-list/ranking_sort_daily/",
}


BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja-JP,ja;q=0.9",
    "Referer": "https://www.cityheaven.net/okayama/",
}


def is_weekend(d: datetime) -> bool:
    return d.weekday() >= 5 or d.strftime("%Y%m%d") in HOLIDAYS


FAR_BY_SHOP = {}
FAR_CACHE = OUT_DIR / "far_shifts.json"   # 名前を含むので、公開データ(dataブランチ)には載せない
FAR_TTL = 1800                            # 30分。8日目以降の予定は、そう頻繁には変わらない
FAR_WEEKS = (7, 14, 21)                   # 今日から4週先まで見る


PAST_BY_SHOP = {}
PAST_OK = {}                                # 店ごとに、過ぎた日が本当に取れたかどうか
PAST_CACHE = OUT_DIR / "past_shifts.json"   # 名前を含むので、公開データ(dataブランチ)には載せない
PAST_TTL = 10800                            # 3時間。過ぎた日の出勤は、もう変わらない


def past_is_real(shopdir, base):
    """その店の「過ぎた日の出勤」が、月のはじめの方まで本当に取れているか。

    ヘブンの出勤APIは、基準日を過去にしても、過ぎた日をほとんど返さない(2026-09-23に判明。
    9月23日に1日・8日・15日を基準に呼んでも、返ってきたのは21日以降だけだった)。
    取れていないまま月のカレンダーを出すと「今月は2日しか出勤していない」と嘘を見せてしまうので、
    月の3日目より前の出勤が1件でもあるかどうかで、本物かどうかを判定する。"""
    if base.day <= 4:
        return False   # 月のはじめは、そもそも過ぎた日がほとんど無いので判定できない
    limit = base.strftime("%Y%m") + "03"
    for days in (PAST_BY_SHOP.get(shopdir) or {}).values():
        if any(d < limit for d in days):
            return True
    return False


def fetch_past(shopdir, base):
    """今月1日から今日までの出勤日を、名前ごとに集める(がんばりカレンダー用)。
    出勤APIは1回で7日分しか返さないので、1日・8日・15日…と基準日をずらして呼ぶ。"""
    info = SHOPS_API[shopdir]
    out = {}
    day = base.replace(day=1)
    while day.date() <= base.date():
        for g in parse_girls(fetch_shift_list(info["shopid"], info["apikey"], base_day=day.strftime("%Y%m%d"))):
            d = out.setdefault(clean_name(g["name"]), {})
            for x in g["days"]:
                if x["start_time"]:
                    d[x["date"]] = [x["start_time"][:4], x["end_time"][:4]]
        day += timedelta(days=7)
    return out


def load_past(base):
    """今月の過ぎた日の出勤を用意する。3時間以内に取ったものがあれば、それを使い回す。"""
    import time as _t
    cached = {}
    try:
        x = json.loads(PAST_CACHE.read_text(encoding="utf-8"))
        cached = x.get("shops", {})
        if _t.time() - x.get("at", 0) < PAST_TTL and x.get("month") == base.strftime("%Y%m"):
            PAST_BY_SHOP.update(cached)
            for shopdir in CONFIG["shops"]:
                PAST_OK[shopdir] = past_is_real(shopdir, base)
            return
    except Exception:
        pass
    for shopdir in CONFIG["shops"]:
        try:
            PAST_BY_SHOP[shopdir] = fetch_past(shopdir, base)
        except Exception as e:
            PAST_BY_SHOP[shopdir] = cached.get(shopdir, {})
            print(shopdir, "今月の過ぎた日の出勤を取れませんでした:", type(e).__name__)
        PAST_OK[shopdir] = past_is_real(shopdir, base)
        if not PAST_OK[shopdir]:
            print(shopdir, "過ぎた日の出勤が返ってきません(カレンダーには出しません)")
    try:
        PAST_CACHE.write_text(json.dumps({"at": _t.time(), "month": base.strftime("%Y%m"), "shops": PAST_BY_SHOP},
                                         ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def fetch_far(shopdir, base):
    """8日目以降(最大4週先)の出勤日を、名前ごとに集める。
    ヘブンの出勤APIは1回で7日分しか返さないため、基準日をずらして何回か呼ぶ。"""
    info = SHOPS_API[shopdir]
    out = {}
    for wk in FAR_WEEKS:
        day = (base + timedelta(days=wk)).strftime("%Y%m%d")
        for g in parse_girls(fetch_shift_list(info["shopid"], info["apikey"], base_day=day)):
            d = out.setdefault(clean_name(g["name"]), {})
            for x in g["days"]:
                if x["start_time"]:
                    d[x["date"]] = [x["start_time"][:4], x["end_time"][:4]]
    return out   # {名前: {日付: [開始HHMM, 終了HHMM]}}


def load_far(base):
    """8日目以降の出勤日を用意する。30分以内に取ったものがあれば、それを使い回す。"""
    import time as _t
    cached = {}
    try:
        x = json.loads(FAR_CACHE.read_text(encoding="utf-8"))
        cached = x.get("shops", {})
        if _t.time() - x.get("at", 0) < FAR_TTL:
            FAR_BY_SHOP.update(cached)
            return
    except Exception:
        pass
    for shopdir in CONFIG["shops"]:
        try:
            FAR_BY_SHOP[shopdir] = fetch_far(shopdir, base)
        except Exception as e:
            FAR_BY_SHOP[shopdir] = cached.get(shopdir, {})   # 取れなければ前回のものを使う
            print(shopdir, "8日目以降の出勤を取れませんでした:", type(e).__name__)
    try:
        FAR_CACHE.write_text(json.dumps({"at": _t.time(), "shops": FAR_BY_SHOP}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def future_dates(shopdir, g, today):
    """その子の「今日より後の出勤日」。7日先までの分と、8日目以降の分を合わせる。"""
    ds = {x["date"] for x in g["days"] if x["date"] > today and x["start_time"]}
    ds |= {d for d in FAR_BY_SHOP.get(shopdir, {}).get(clean_name(g["name"]), []) if d > today}
    return sorted(ds)


def attendance(shopdir, days):
    info = SHOPS_API[shopdir]
    girls = parse_girls(fetch_shift_list(info["shopid"], info["apikey"], base_day=days[0].strftime("%Y%m%d")))
    GIRLS_BY_SHOP[shopdir] = girls
    today = days[0].strftime("%Y%m%d")
    no_next = 0  # 今日出勤していて、明日以降の出勤が1件も出ていない人数(人数のみ。名前は載せない)
    for g in girls:
        t = next((x for x in g["days"] if x["date"] == today), None)
        if t and t["start_time"] and not future_dates(shopdir, g, today):
            no_next += 1
    ATT_EXTRA[shopdir] = no_next
    out, names = {}, {}
    for d in days:
        key = d.strftime("%Y%m%d")
        out[key] = sum(1 for g in girls for x in g["days"] if x["date"] == key and x["start_time"])
        # その日に出る子の名前（数と同じ数だけ並べる）。ボードの「全店舗合計」で、2つの店に同時在籍の子を
        # 1人にまとめるために使う（2026-12-04 一希さん）。鍵つきの shops.enc.json の中にだけ入る。ログには出さない
        names[key] = [clean_name(g["name"]) for g in girls for x in g["days"] if x["date"] == key and x["start_time"]]
    ATT_NAMES[shopdir] = names
    return out


def rankings():
    out = {}
    for name, url in RANKING_URLS.items():
        r = requests.get(url, headers=BROWSER_HEADERS, timeout=30)
        r.encoding = "utf-8"
        soup = BeautifulSoup(r.text, "html.parser")
        print("ランキング取得", name, r.status_code, len(r.text), (soup.title.string if soup.title else "")[:40])
        items = []
        for i, li in enumerate(soup.select("li.shop_list"), 1):
            n = li.select_one(".shop_title_shop")
            if not n:
                continue
            title = n.get_text(strip=True)
            ours = next((k for w, k in RANK_KEYS.items() if w in title), None)
            items.append({"rank": i, "name": title, "ours": ours, "rival": any(r in title for r in RIVALS)})
        text = soup.get_text()
        period = re.search(r"\((\d+/\d+～\d+/\d+)\s*集計\)", text)
        total = re.search(r"／\s*全\s*(\d+)\s*件", text.replace("\n", ""))
        out[name] = {"period": period.group(1) if period else "", "total": int(total.group(1)) if total else None, "list": items}
    return out


def clean_name(name: str) -> str:
    """名前の後ろの肩書き(【PREMIUM】など)を外す。"""
    return re.sub(r"[\[【(（].*?[\]】)）]", "", unicodedata.normalize("NFKC", name or "")).strip()


def load_prev_todo():
    """前回書き出した声かけリストを読み戻す(声かけ対象だった子が、あとから出勤を出したかを判定するため)。"""
    key_b64 = os.environ.get("TODO_KEY", "")
    if not key_b64:
        return None
    try:
        local = OUT_DIR / "todo.enc.json"
        if local.exists():
            x = json.loads(local.read_text(encoding="utf-8"))
        else:
            r = requests.get(f"{PUBLIC_RAW}/todo.enc.json?t={int(datetime.now().timestamp())}", timeout=30)
            if r.status_code != 200:
                return None
            x = r.json()
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return json.loads(AESGCM(base64.b64decode(key_b64)).decrypt(base64.b64decode(x["iv"]), base64.b64decode(x["ct"]), None).decode("utf-8"))
    except Exception as e:
        print("前回の声かけリストを読めませんでした:", type(e).__name__)
        return None


def todo_list(today: str, prev=None):
    """今日出勤していて、次回(明日以降)の出勤が1件も出ていない子=声かけの対象(status=open)。
    今日の前回の対象だった子が、いま次回の出勤を出していれば、声かけ成功(status=ok、次の出勤日つき)。"""
    prev_by_shop = {x["key"]: x for x in prev["shops"]} if prev and prev.get("date") == today else {}
    out = []
    for shopdir, cfg in CONFIG["shops"].items():
        girls = GIRLS_BY_SHOP.get(shopdir)
        if girls is None:
            if prev_by_shop.get(shopdir):
                out.append(prev_by_shop[shopdir])
            continue
        by_name = {clean_name(g["name"]): g for g in girls}
        rows, seen = [], set()
        for g in girls:
            t = next((x for x in g["days"] if x["date"] == today and x["start_time"]), None)
            if t and not future_dates(shopdir, g, today):
                nm = clean_name(g["name"])
                rows.append({"name": nm, "start": t["start_time"], "end": t["end_time"], "status": "open"})
                seen.add(nm)
        for pr in prev_by_shop.get(shopdir, {}).get("list", []):
            if pr["name"] in seen:
                continue
            g = by_name.get(pr["name"])
            nxt = None
            if g:
                fd = future_dates(shopdir, g, today)
                nxt = fd[0] if fd else None
            if nxt or pr.get("status") == "ok":
                rows.append({"name": pr["name"], "start": pr["start"], "end": pr["end"], "status": "ok", "next": nxt or pr.get("next")})
            else:
                rows.append({"name": pr["name"], "start": pr["start"], "end": pr["end"], "status": "open"})
        rows.sort(key=lambda r: (r["status"] != "open", r["start"], r["name"]))
        out.append({"key": shopdir, "label": cfg["label"], "list": rows})
    return out


def encrypt_todo(payload: dict):
    """名前を含むので、暗号化して置く(復号の鍵は、合言葉つきのボードの中にだけある)。"""
    key_b64 = os.environ.get("TODO_KEY", "")
    if not key_b64:
        return None
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    iv = os.urandom(12)
    ct = AESGCM(base64.b64decode(key_b64)).encrypt(iv, json.dumps(payload, ensure_ascii=False).encode("utf-8"), None)
    return {"iv": base64.b64encode(iv).decode(), "ct": base64.b64encode(ct).decode(), "generated_at": payload["generated_at"]}


def norm(s):
    t = unicodedata.normalize("NFKC", s or "")
    t = re.sub(r"[\[【(（].*?[\]】)）]", "", t)  # 名前の後ろの肩書き(【PREMIUM】など)は照合から外す
    return t.replace(" ", "").replace("\u3000", "")


def next_shifts(today):
    """裏姫デコのミミ用: キャストごとの「次の出勤日」。名前は載せず、キーは girl_id の HMAC（鍵＝TODO_KEY）の頭16文字。
    2026-10-25 sha256 から HMAC に変えた（girl_id は公開の番号なので、ただのハッシュだと誰の行か当てられる）。
    鍵が無い時は None を返す（呼ぶ側は今回は書かない）。cast-mypage 側のページも同じ式（data_box.shift_key）にそろえること。"""
    if not data_box.ready():
        return None
    out = {}
    for slug, c in CASTS_MAP.items():
        girls = GIRLS_BY_SHOP.get(c["shopdir"])
        if girls is None:
            continue
        g = next((x for x in girls if norm(x["name"]) == norm(c["name"])), None)
        if g is None:
            out[data_box.shift_key(c["girl_id"])] = {"next": "", "today": False}
            continue
        # 日ごとの出勤時間(7日先まではAPIの本体、その先は8日目以降の分)。
        # 出勤時間はヘブンの公開ページにも出ている情報。名前は載せず、キーはgirl_idのハッシュのまま
        times = {x["date"]: [x["start_time"][:4], x["end_time"][:4]] for x in g["days"] if x["start_time"]}
        far = FAR_BY_SHOP.get(c["shopdir"], {}).get(clean_name(g["name"]), {})
        if isinstance(far, dict):
            for k, v in far.items():
                times.setdefault(k, v)
        work = sorted(set(times) | (set(far) if not isinstance(far, dict) else set()))
        nxt = next((d for d in work if d > today), "")
        # がんばりカレンダー用に、今月の過ぎた日の出勤も合わせる
        month = today[:6]
        past = PAST_BY_SHOP.get(c["shopdir"], {}).get(clean_name(g["name"]), {})
        if isinstance(past, dict):
            for k, v in past.items():
                times.setdefault(k, v)
        key = data_box.shift_key(c["girl_id"])
        row = {"next": nxt, "today": today in work,
               "shifts": {d: times[d] for d in sorted(times) if d >= today}}
        # 過ぎた日が本当に取れている店だけ、月のカレンダー用のデータを出す。
        # 取れていないのに出すと「今月は2日しか出勤していない」と嘘を見せてしまう
        if PAST_OK.get(c["shopdir"]):
            row["month"] = {d: times[d] for d in sorted(times) if d[:6] == month}
        out[key] = row
    return out


def save_kpi_history(now, shops):
    """KPI用に、日ごとの店別の数を残す（名前は無い。鍵つき kpi_history.enc.json。2026-10-25〜）。
    今日の分を毎回上書きするので、日付が変わった時点で前の日の分が「日の終わりの値」になる。
    前の分は 手元 → dataブランチ（enc → 無ければ平文）の順に読む。読めない時・鍵が無い時は今回は書かない（前のものを消さない）。
    ここで失敗しても、ボードのデータ更新は止めない。"""
    try:
        if not data_box.ready():
            print("KPIの履歴: 鍵（TODO_KEY）が無いので、今回は書きません")
            return
        found, hist = data_box.read_local("kpi_history", OUT_DIR)
        if found and hist is None:
            print("KPIの履歴: 手元の記録を開けなかったので、今回は書きません")
            return
        if not found:
            for _ in range(3):
                state, hist = data_box.fetch("kpi_history", base=PUBLIC_RAW, timeout=30)
                if state == "ok":
                    break
                if state == "missing":   # まだ一度も書いていない
                    hist = {"days": {}}
                    break
                hist = None
            if hist is None:
                print("KPIの履歴を読めなかったので、今回は書きません")
                return
        if not isinstance(hist, dict) or not isinstance(hist.get("days"), dict):
            hist = {"days": {}}
        today = now.strftime("%Y%m%d")
        day = hist["days"].get(today) or {"attendance": {}, "no_next": {}}
        for s in shops:
            if s["error"]:
                continue   # 取れなかった店は、前に取れた値を残す
            att = s["attendance"].get(today)
            if att is not None:
                day["attendance"][s["label"]] = att
            if s["no_next"] is not None:
                day["no_next"][s["label"]] = s["no_next"]
        day["updated_at"] = now.isoformat(timespec="seconds")
        hist["days"][today] = day
        for k in sorted(hist["days"])[:-120]:   # 120日より前は消す
            del hist["days"][k]
        hist["note"] = "日ごとの店別の人数（その日の最後に集めた値）。attendance=出勤人数、no_next=今日出勤で次回未提出の人数"
        data_box.write("kpi_history", hist, OUT_DIR, generated_at=now.isoformat(timespec="seconds"))
    except Exception as e:
        print("KPIの履歴を書けませんでした:", type(e).__name__)


def main():
    now = datetime.now(JST)
    days = [now + timedelta(days=i) for i in range(7)]
    load_far(now)   # 8日目以降(最大4週先)の出勤。これが無いと「10月の日程を出した子」を未提出と誤判定する
    load_past(now)  # 今月の過ぎた日の出勤(がんばりカレンダー用)
    shops = []
    for shopdir, cfg in CONFIG["shops"].items():
        row = {"key": shopdir, "label": cfg["label"], "target": cfg.get("target"), "attendance": {}, "no_next": None, "error": ""}
        try:
            row["attendance"] = attendance(shopdir, days)
            row["no_next"] = ATT_EXTRA.get(shopdir)
            row["names"] = ATT_NAMES.get(shopdir, {})   # 全店舗合計で同時在籍の子を1人にまとめる用（鍵つきの中だけ）
        except Exception as e:
            row["error"] = f"出勤情報を取得できませんでした({type(e).__name__})"
        shops.append(row)
        print(shopdir, "OK" if not row["error"] else "失敗")
    rank = {}
    data = {
        "generated_at": now.isoformat(timespec="seconds"),
        "days": [{"date": d.strftime("%Y%m%d"), "label": d.strftime("%-m/%-d"), "week": WEEK[d.weekday()], "weekend": is_weekend(d)} for d in days],
        "shops": shops,
        "rank": rank,
        "weekend_note": CONFIG.get("weekend_note", ""),
    }
    today_s = now.strftime("%Y%m%d")
    shifts = {"generated_at": now.isoformat(timespec="seconds"), "shifts": next_shifts(today_s)}
    prev = load_prev_todo()
    # 日付が変わったら、その瞬間に前の日の分を「昨日」として確定させ、そのまま持ち回る
    if prev and prev.get("date") == today_s:
        yday = prev.get("prev")
    elif prev:
        yday = {"date": prev.get("date", ""), "shops": prev.get("shops", [])}
    else:
        yday = None
    todo_shops = todo_list(today_s, prev)
    todo_enc = encrypt_todo({"generated_at": now.isoformat(timespec="seconds"), "date": today_s,
                             "shops": todo_shops, "prev": yday})
    # ボードの店ごとの数は鍵つき（shops.enc.json。ボードは enc を試して無ければ平文を読む。2026-10-25〜）。鍵が無ければ書かない
    data_box.write("shops", data, OUT_DIR, generated_at=data["generated_at"])
    save_kpi_history(now, shops)
    if shifts["shifts"] is not None:
        (OUT_DIR / "next_shifts.json").write_text(json.dumps(shifts, ensure_ascii=False), encoding="utf-8")
    else:
        print("次の出勤日: 鍵（TODO_KEY）が無いので、今回は書きません")
    if todo_enc:
        (OUT_DIR / "todo.enc.json").write_text(json.dumps(todo_enc), encoding="utf-8")
        allrows = [r for x in todo_shops for r in x["list"]]
        print("声かけリスト: 暗号化して書き出し(件数のみ) 未:", sum(1 for r in allrows if r["status"] == "open"), "名 / 成功:", sum(1 for r in allrows if r["status"] == "ok"), "名")
    failed = sum(1 for s in shops if s["error"])
    print("共有ボード用データを書き出しました(店舗の取得失敗:", failed, "件)")
    return 0 if failed < len(shops) else 1


if __name__ == "__main__":
    raise SystemExit(main())
