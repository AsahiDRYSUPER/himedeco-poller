"""風俗ヨヤクに予約を入れる部品（pm_book）の確かめ。保存しない（確認の画面で止める）。2026-12-05

なぜ：予備時間まで見て入れる形に直したので、本物の画面で「受付台帳の読み方」と「新規受付の確認の画面まで」を確かめる。
何をするか：
  1. 受付台帳を読み、予約の終わりと予備時間が分けて読めるかを数える
  2. 空きの広い子を選び、にせの予約（名前は「テスト（保存しない）」）で確認の画面まで進める（予備時間の欄を 20分にしてみる）。保存は押さない
どこに出すか：公開リポジトリなので、ログには数と決まった短い言葉だけ。くわしい中身は実行機の中のファイルにだけ書く
     （PROBE_OUT、既定 ~/jp-probe/pm_book_try.json。リポジトリの外なので公開されない）。
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
OUT = Path(os.environ.get("PROBE_OUT", str(Path.home() / "jp-probe" / "pm_book_try.json")))
SHOP = os.environ.get("TRY_SHOP", "cg_kirakira").strip() or "cg_kirakira"
AHEAD = int(os.environ.get("TRY_AHEAD_DAYS", "1") or "1")       # 何日先の営業日で試すか（今日の枠は「今から◯分」で入らないことがある）
HOTEL = os.environ.get("TRY_HOTEL", "アパホテル岡山駅前")
FEE = int(os.environ.get("TRY_FEE", "1000") or "1000")
CLEANUP = int(os.environ.get("TRY_CLEANUP", "20") or "20")


def main():
    try:
        import pm_book
        import yoasobi_book
    except Exception as e:
        print(f"鍵つきの中身を開けないので動かさない（{type(e).__name__}）")
        return 0
    from playwright.sync_api import sync_playwright
    now = datetime.now(JST)
    day = pm_book.business_day(now) + timedelta(days=AHEAD)
    keep = {"at": now.isoformat(), "shop": SHOP, "day": str(day), "tries": []}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            opened = yoasobi_book.open_pm(SHOP, b)
            if not opened:
                print("風俗ヨヤクに入れない")
                return 1
            ctx, page = opened
            chart = pm_book.read_chart(page, day)
            if chart is None:
                print("受付台帳が読めない")
                return 1
            books = [pm_book._b(x) for g in chart for x in g.get("books", [])]
            cl = Counter(ec - e for s, ec, rid, e, loc in books)
            print(f"受付台帳：女の子 {len(chart)}人・出勤あり {sum(1 for g in chart if g.get('work'))}人・予約 {len(books)}件／"
                  f"予備時間の分ごとの件数 {dict(sorted(cl.items()))}／場所が読めた予約 {sum(1 for x in books if x[4])}件・"
                  f"エリアが決まった予約 {sum(1 for x in books if pm_book.zone_of(x[4]))}件")
            keep["cleanup_counts"] = dict(cl)
            keep["places"] = sorted({f"{x[4]} → {pm_book.zone_of(x[4]) or '？'}" for x in books if x[4]})
            # 空きの広い子から順に試す（出勤の始めから1時間後の時刻。前後150分に予約が無い）
            cands = []
            for g in chart:
                w = g.get("work")
                if not w:
                    continue
                s = ((w[0] + 60 + 29) // 30) * 30
                if s + 60 + 30 > w[1]:
                    continue
                if any(x[0] < s + 150 and s - 60 < x[1] for x in (pm_book._b(y) for y in g.get("books", []))):
                    continue
                cands.append((g, s))
            print(f"試せる子：{len(cands)}人")
            done = False
            for g, s in cands[:4]:
                pl = pm_book.plan(g, s, 60, HOTEL)
                start = datetime(day.year, day.month, day.day, tzinfo=JST) + timedelta(minutes=s)
                info = {"name": "テスト（保存しない）", "memo": "", "gid": g["gid"], "start": start, "minutes": 60, "course_word": "YOASOBI",
                        "hotel": HOTEL, "fee": FEE, "kind": "business", "total": None, "own_cleanup": CLEANUP, "prev_fix": pl.get("prev")}
                try:
                    res = pm_book.book(page, info, dry=True, log=lambda *a: None)
                except Exception as e:
                    res = {"ok": False, "why": f"止まった {type(e).__name__}"}
                keep["tries"].append({"gid": g["gid"], "s": s, "plan": pl, "res": {k: v for k, v in res.items() if k != "courses"}})
                print(f"にせの予約の試し：計画 {'OK' if pl['ok'] else 'NG'}／{'OK' if res.get('ok') else 'NG'}（{res.get('why', '')}）"
                      f"／予備時間の欄 {res.get('cleanup')}分／合計 {res.get('total')}円")
                if res.get("ok"):
                    done = True
                    break
            ctx.close()
            print("結果：" + ("確認の画面まで進めた（保存していない）" if done else "確認の画面まで進めた子がいない"))
        finally:
            b.close()
            try:
                OUT.parent.mkdir(parents=True, exist_ok=True)
                OUT.write_text(json.dumps(keep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
