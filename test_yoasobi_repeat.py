"""夜遊びの見張り：同じお客さんへ自動の返事を何度も送らないことの試験（2026-12-08）。
本物のヘブン・Claude・知らせは呼ばない。名前・文はどれも作り物。
動かし方：KNOWLEDGE_KEY と TODO_KEY を入れて python3 test_yoasobi_repeat.py"""
import os
import sys
from datetime import datetime

os.environ.setdefault("YOASOBI_STATE", "out/test_repeat_state.json")
os.environ["AUTO_YOASOBI"] = "on"
import yoasobi_watch as W

ok = True


def check(cond, what):
    global ok
    if not cond:
        print("NG:", what)
    ok &= bool(cond)


# 1) 会話リストの1行の読み方
nw = datetime(2099, 1, 5, 12, 0, tzinfo=W.JST)
a = W.parse_row({"t": "Sample Guest 自分: こんにちは。ご案内です 01/05 11:04", "first": "Sample Guest"}, nw)
check(a["name"] == "Sample Guest" and a["mine"], "空白のある名前・店が最後")
b = W.parse_row("Sample Guest 自分: こんにちは。ご案内です 01/05 11:04", nw)          # 1行目が取れない時も「 自分:」で分ける
check(b["name"] == "Sample Guest" and b["mine"], "1行目なし・店が最後")
c = W.parse_row({"t": "Sample Guest Hi there 01/05 11:02", "first": "Sample Guest"}, nw)
check(c["name"] == "Sample Guest" and not c["mine"] and c["preview"] == "Hi there" and not c["selfmark"], "空白のある名前・お客さんが最後")
d = W.parse_row({"t": "Sample Guest 自分: I WANT TO INQUIRE 01/05 11:50", "first": "Sample Guest"}, nw)
check(d["mine"] and d["inquiry"], "空白のある名前・問い合わせボタン")
e = W.parse_row({"t": "SampleGuest こんにちは 01/05 11:50", "first": "SampleGuest"}, nw)
check(e["name"] == "SampleGuest" and not e["mine"], "空白の無い名前は今までどおり")
f = W.parse_row({"t": "Sample Guest 自分: OK 01/05 11:50", "first": ""}, nw)           # 1行目が空でも「 自分:」で分ける
check(f["name"] == "Sample Guest" and f["mine"], "1行目が空")
g = W.parse_row({"t": "Sample Guest 自分: OK 01/05 11:50", "first": "Sample Guest 自分: OK 01/05 11:50"}, nw)   # 1行目が行の全部
check(g["name"] == "Sample Guest" and g["mine"], "1行目が行の全部でも店が最後と読む")
h = W.parse_row({"t": "Sample Guest 自分: OK 01/05 11:50", "first": "Sample"}, nw)     # 1行目が名前の途中まで（今日の形）
check(h["name"] == "Sample" and not h["mine"] and h["selfmark"], "読み違いの行には印（selfmark）が付く")

# 2) 見張りの回を作り物の画面でくり返す
SHOP = "testshop"
ROWS = []          # 今の会話リスト（{t, first}）
THREAD = {}        # 会話を開いた時に読める物：行の文 → (お客さんの言葉, 直近のやりとり, 読めたか)
SENT, NTFY, ASKED, SAVES = [], [], [], []
CHECK = [(True, "")]
HOLD = "確認してすぐにご連絡します。少々お待ちください"


class FakeChat:
    def evaluate(self, js, *a):
        if js == W.ROWS_JS:
            return list(ROWS)
        return 0

    def click(self, *a, **k):
        pass

    def wait_for_timeout(self, *a):
        pass


class FakeB:
    def close(self):
        pass


class FakeP:
    def stop(self):
        pass


def fake_send(chat, text):
    SENT.append(text)
    return (False, "icon@1") if text == HOLD and HOLD_UNSURE[0] else (True, "icon@1")


HOLD_UNSURE = [False]
W.open_chat = lambda shopdir: (FakeP(), FakeB(), FakeChat())
W.read_thread = lambda chat, row: THREAD.get(row, ("", "", False))
W.send_in_thread = fake_send
W.post_ntfy = lambda title, body, tags="", priority="": (NTFY.append(title) or True)
W.yoasobi_roster.roster_text = lambda *a, **k: ""
W.avail_text = lambda *a, **k: ""
W.ahead_text = lambda *a, **k: ""
W.ai_reply.enabled = lambda: True
_save = W.save_state
W.save_state = lambda st: (SAVES.append(len(SENT)), _save(st))


def ask(label, name, hist, latest, sched="", roster="", fix="", ahead=""):
    ASKED.append(latest)
    return {"action": "reply", "category": "A", "reply": f"ご案内です（{len(ASKED)}回目）。本日のご予約はこちらからどうぞ"}, "ok"


W.ai_reply.ask_customer = ask
W.ai_reply.check_customer = lambda d: CHECK[0]
W.fill_reply = lambda d, s: d
W.HOLD_TEXT = HOLD
W.AUTO, W.SAFE_STATE, W.MANUAL, W.RESET_GUARD = True, False, False, False

st = {"seen": {}}
T = lambda hh, mm, ss=0: datetime(2099, 1, 5, hh, mm, ss, tzinfo=W.JST)


def row(name, text, hhmm, first=None):
    r = {"t": f"{name} {text} 01/05 {hhmm}", "first": name if first is None else first}
    return r


def see(*rows_and_threads):
    """会話リストと、開いた時に読める物を置く"""
    ROWS[:] = []
    THREAD.clear()
    for r, th in rows_and_threads:
        ROWS.append(r)
        THREAD[r["t"]] = th


def counts():
    return len(SENT), len(ASKED), len(NTFY)


# 11:02 お客さん「Hi」→ 11:03 の回でAIが1回返す
see((row("Sample Guest", "Hi", "11:02"), ("Hi", "[客] Hi", True)))
n_save = len(SAVES)
W.watch_shop(SHOP, st, T(11, 3))
check(len(SENT) == 1, f"1回目は返す（送った {len(SENT)}）")
check(any(s == 1 for s in SAVES[n_save:]), "送った直後に記録を残す（回が切られても送り直さない）")
first_reply = SENT[0]

# 11:55 の回：会話リストの最後は店の返事（11:03）→ 何もしない（送ってから52分。今日はここで送り直していた）
see((row("Sample Guest", "自分: " + first_reply, "11:03"), (first_reply, "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(11, 55))
check(counts()[:2] == s0[:2], f"店が最後の回は送らない・AIにも聞かない（{counts()}）")

# 守り1：会話リストの読み違い（1行目が名前の途中まで＝今日の形）→ 送らない・AIにも聞かない・知らせは1回
see((row("Sample Guest", "自分: " + first_reply, "11:03", first="Sample"), (first_reply, "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(11, 56))
check(counts()[:2] == s0[:2], f"読み違い（名前の途中）でも送らない（{counts()}）")
check(counts()[2] == s0[2] + 1, "受付に1回だけ知らせる")
W.watch_shop(SHOP, st, T(11, 58))
W.watch_shop(SHOP, st, T(15, 30))      # 知らせ直しの間（180分）を過ぎても
check(counts() == (s0[0], s0[1], s0[2] + 1), f"同じ行は知らせ直さない（{counts()}）")

# 守り1：アバターの頭文字が名前の前に入る形の読み違い
see((row("S Sample Guest", "自分: " + first_reply, "11:03", first="S"), (first_reply, "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(11, 57))
check(counts()[:2] == s0[:2], f"読み違い（頭文字）でも送らない（{counts()}）")

# AIの返事のすぐ後（1分以内）にお客さんが書いた → ちゃんと返す（取りこぼさない）
see((row("Sample Guest", "Thanks! 3pm ok?", "11:04"), ("Thanks! 3pm ok?", "[店] ...\n[客] Thanks! 3pm ok?", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(11, 4, 30))
check(counts()[0] == s0[0] + 1 and counts()[1] == s0[1] + 1, f"返事のすぐ後のお客さんの発言には返す（{counts()}）")

# 守り4：会話リストではお客さんが最後に見えるのに、会話の中で読んだ「お客さんの言葉」が店の自動の返事だった
see((row("Sample Guest", "Is 4pm ok?", "12:09"), (SENT[-1], "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(12, 10))
check(counts()[:2] == s0[:2], f"自分の返事をお客さんの言葉と読んだ時は送らない（{counts()}）")
check("店の返事をお客さんの言葉" in NTFY[-1], "受付に知らせる")

# お客さんが店の返事を引用して書いた（会話の中で、店の文の後ろにお客さんの文がある）→ 後ろの文だけに返す
see((row("Sample Guest", "Is 5pm ok?", "12:15"), (SENT[-1] + " / Is 5pm ok?", "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(12, 16))
check(counts()[0] == s0[0] + 1 and ASKED[-1] == "Is 5pm ok?", f"引用して書いた時は、後ろの文に返す（{counts()}・{ASKED[-1]}）")

# 送った文と画面の文で、箇条書きの「•」・絵文字・改行の出方がちがっても、同じ書き出しと分かる
sent_txt = "• こんにちは😊 サンプル店です。\n・A さんは今日 18:10 から"
W.mark_sent_text(st, SHOP, sent_txt, T(12, 17))
seen_txt = "こんにちは サンプル店です。 ・A さんは今日 18:10 から"
check(W.after_our_text(st, SHOP, seen_txt) == ("", True), "飾り・絵文字がちがっても店の文と分かる")
check(W.after_our_text(st, SHOP, "Hello, is 6pm ok?") == ("Hello, is 6pm ok?", False), "お客さんの文はそのまま")

# 守り3：会話リストではお客さんが最後なのに、会話の中でお客さんの言葉を読めない（「?」・画像・スタンプだけ など）
# → 送らず強く知らせる。間をあけてもう1回だけ知らせて打ち止め
see((row("Sample Guest", "[image]", "12:20"), ("", "[店] ...", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(12, 21))
check(counts()[:2] == s0[:2] and counts()[2] == s0[2] + 1, f"お客さんの言葉を読めない時は送らず知らせる（{counts()}）")
W.watch_shop(SHOP, st, T(12, 50))
check(counts()[2] == s0[2] + 1, "知らせ直しは間をあける")
W.watch_shop(SHOP, st, T(15, 30))
check(counts()[2] == s0[2] + 2 and "2回目" in NTFY[-1], f"間をあけてもう1回だけ知らせる（{counts()}）")
W.watch_shop(SHOP, st, T(19, 0))
check(counts()[2] == s0[2] + 2 and counts()[:2] == s0[:2], f"3回目は知らせない・送らない（{counts()}）")

# 守り2：会話を開けなかった → 送らない・AIにも聞かない
see((row("Sample Guest", "Hello?", "12:30"), ("", "", False)))
s0 = counts()
W.watch_shop(SHOP, st, T(12, 31))
check(counts()[:2] == s0[:2] and counts()[2] == s0[2] + 1, f"会話を開けない時は送らない（{counts()}）")
W.watch_shop(SHOP, st, T(12, 40))
check(counts()[2] == s0[2] + 1, "開けない時の知らせ直しは間をあける")

# 開いた会話が全部読めない（画面の作りが変わった？）→ 別に強く知らせる
see((row("Guest One", "Hi", "12:32"), ("", "", False)), (row("Guest Two", "Hi", "12:33"), ("", "", False)))
s0 = counts()
W.watch_shop(SHOP, st, T(12, 34))
check(counts()[:2] == s0[:2] and any("1件も読めない" in t for t in NTFY[s0[2]:]), f"全部読めない時は別に知らせる（{NTFY[s0[2]:]}）")

# 受け取りの定型：押したが画面で確かめられない → 次の回に読み違いが起きても、AIの文も定型も重ねない
CHECK[0] = (False, "判断が要る")
HOLD_UNSURE[0] = True
see((row("Other Guest", "Can I get a discount?", "13:00"), ("Can I get a discount?", "[客] Can I get a discount?", True)))
s0 = counts()
n_save = len(SAVES)
W.watch_shop(SHOP, st, T(13, 1))
check(SENT[-1] == HOLD and counts()[0] == s0[0] + 1, f"送れない時は受け取りの定型を1回（{counts()}）")
check(len(SAVES) > n_save, "定型を押した直後に記録を残す")
CHECK[0] = (True, "")
see((row("Other Guest", "自分: " + HOLD, "13:01", first="Other"), (HOLD, "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(13, 50))
check(counts()[:2] == s0[:2], f"定型のあとの読み違い（会話リスト）でも送らない（{counts()}）")
see((row("Other Guest", "Can I get a discount? ", "13:01"), (HOLD, "", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(13, 51))
check(counts()[:2] == s0[:2], f"定型をお客さんの言葉と読んでも送らない（{counts()}）")
HOLD_UNSURE[0] = False

# 名前が似た別のお客さんには、ふつうに返す
see((row("Sample Other", "Hello", "14:00"), ("Hello", "[客] Hello", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(14, 1))
check(counts()[0] == s0[0] + 1, f"名前が似た別の人には返す（{counts()}）")

# ボットの「問い合わせしたい」（店の側に見えるが、押したのはお客さん）は今までどおり返す
see((row("New Guest", "自分: I WANT TO INQUIRE", "14:10"), ("", "[客] ...\n[店] I WANT TO INQUIRE", True)))
s0 = counts()
W.watch_shop(SHOP, st, T(14, 11))
check(counts()[0] == s0[0] + 1, f"問い合わせボタンには返す（{counts()}）")

print("yoasobi_repeat:", "ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
