"""Shops 가게 차단 검증.

2026-12-03 사용자 제보 — Shops 상품의 🚫 판매자 차단을 누르면 "더 이상 쓰지 않는 버튼"이
떴다. 메루카리는 Shops 가게의 상당수(실측 36건 중 29건)에 판매자 번호 대신 0 을 주고,
가게를 응답의 `shop.id`(22자)로만 구분한다. 버튼은 `block:0:상품` 을 달았고 명령은 0 을
거절했다.

확인할 것은 넷이다.

- 검색 응답에서 가게 번호를 꺼내는가 (mercapi 는 그 칸을 버린다)
- 판매자 번호가 0 인 상품에는 가게 차단 버튼이 붙고, 눌러서 막히고, 되돌려지는가
- **한 가게를 막아도 판매자 번호가 0 인 다른 가게는 안 막히는가** — 0 은 열쇠가 아니다
- 예전 알림의 `block:0:…` 버튼을 누르면 무슨 일인지 알려주는가

실제 config.yaml · .env · data/ 는 건드리지 않는다. 메루카리에 묻지도 않는다.
"""

import asyncio
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import meralarm.config as cfgmod  # noqa: E402

TMP = Path(tempfile.mkdtemp())
cfgmod.ROOT = TMP
shutil.copy(REPO / "config.example.yaml", TMP / "config.yaml")

from mercapi import Mercapi  # noqa: E402
from mercapi.requests.search import SearchRequestData as S  # noqa: E402

from meralarm.commands import CommandCore, TelegramCommands  # noqa: E402
from meralarm.config import load  # noqa: E402
from meralarm.control import Controls  # noqa: E402
from meralarm.models import TYPE_SHOPS, Item  # noqa: E402
from meralarm.notifiers.discord_bot import ACTION_PREFIX, DiscordBot  # noqa: E402
from meralarm.notifiers.queue import SendQueue  # noqa: E402
from meralarm.scheduler import Scheduler  # noqa: E402
from meralarm.setup_wizard import write_env  # noqa: E402
from meralarm.silence import (  # noqa: E402
    SilenceCommands, action_to_command, item_actions, parse_seller, seller_keys,
    stale_reason, undo_actions,
)
from meralarm.sources.mercapi_source import MercapiSource, items_from  # noqa: E402
from meralarm.store import SeenStore  # noqa: E402

write_env(TMP / ".env", {"TELEGRAM_BOT_TOKEN": "1:x" * 20, "TELEGRAM_CHAT_ID": "55"})
ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {label}")
    else:
        fail += 1
        print(f"  [NG] {label} {detail}")


# 실측한 모양. BM福島北店(스루가야 지점)은 판매자 번호 0, 가게 번호만 있다.
SHOP_A = "2JUK5oZLnD3aDLgWAz3zEG"
SHOP_B = "2JXYNJ9xpgEwN6BSTMZCcP"     # 판매자 번호 0 인 다른 가게
SHOP_C = "b6HyDD9xBpgPjcqFhKHp25"     # 판매자 번호가 있는 가게
SELLER_C = "990183659"
PERSON = "964893670"


def raw(id_, seller, shop=..., price=1200, name="【中古】ユニオンアリーナ 芹沢 あさひ"):
    """검색 응답 원문의 상품 하나. 실측 응답에서 칸 이름과 값의 모양을 그대로 땄다."""
    r = {
        "id": id_, "sellerId": seller, "buyerId": "", "status": "ITEM_STATUS_ON_SALE",
        "name": name, "price": str(price), "created": "1764740000", "updated": "1764740100",
        "thumbnails": ["https://static.mercdn.net/thumb/x.jpg"],
        "itemType": "ITEM_TYPE_BEYOND" if shop is not ... else "ITEM_TYPE_MERCARI",
        "itemConditionId": "3", "shippingPayerId": "0", "itemSizes": [], "itemBrand": None,
        "itemPromotions": [], "shopName": "", "itemSize": None, "shippingMethodId": "0",
        "categoryId": "7339", "isNoPrice": False, "title": "", "isLiked": False, "auction": None,
    }
    if shop is not ...:
        r["shop"] = shop
    return r


BODY = {
    "meta": {"nextPageToken": "", "previousPageToken": "", "numFound": "5"},
    "items": [
        raw("2JaNQh5cQ55D44XJsaGzJg", "0", {"id": SHOP_A}),
        raw("2JaQE5xVLP5THDRizWjo4V", SELLER_C, {"id": SHOP_C}),
        raw("m12345678901", PERSON),
        raw("2JaNAUoK8xajez4sdkzmrX", "0", "이상한 값"),
        raw("2JaKov97XiKSRAYEzYDngh", "0", {}),
    ],
}

print("=== 1. 검색 응답에서 가게 번호 꺼내기 ===")
got = {i.id: i for i in items_from(BODY)}
check("다섯 건 다 옮김", len(got) == 5, list(got))
check("판매자 0 인 Shops → 가게 번호", got["2JaNQh5cQ55D44XJsaGzJg"].shop_id == SHOP_A)
check("  판매자 번호는 0 그대로", got["2JaNQh5cQ55D44XJsaGzJg"].seller_id == "0")
check("판매자가 있는 Shops 도 가게 번호", got["2JaQE5xVLP5THDRizWjo4V"].shop_id == SHOP_C)
check("개인 판매는 빈 가게 번호", got["m12345678901"].shop_id == "")
check("shop 칸이 이상하면 빈 값", got["2JaNAUoK8xajez4sdkzmrX"].shop_id == "")
check("shop 칸이 비었으면 빈 값", got["2JaKov97XiKSRAYEzYDngh"].shop_id == "")
it = got["m12345678901"]
check("다른 칸은 예전처럼 (가격·상태·시각)",
      it.price == 1200 and it.condition_id == 3 and isinstance(it.created, datetime), it)
check("Shops 종류 표시", got["2JaNQh5cQ55D44XJsaGzJg"].is_shops)


async def request_tests():
    # mercapi.search() 가 만들 요청을 가로채서 우리 요청과 견준다. 세션 번호만 매번 다르다.
    api = Mercapi()
    caught = {}

    async def fake_impl(request):
        caught["req"] = request
        return SimpleNamespace(items=[])

    api._search_impl = fake_impl
    for status in (S.Status.STATUS_ON_SALE, S.Status.STATUS_SOLD_OUT):
        await api.search("黛冬優子", sort_by=S.SortBy.SORT_CREATED_TIME,
                         sort_order=S.SortOrder.ORDER_DESC, status=[status])
        theirs = {k: v for k, v in caught["req"].data.items() if k != "searchSessionId"}
        ours = {k: v for k, v in MercapiSource._request("黛冬優子", status).data.items()
                if k != "searchSessionId"}
        check(f"search() 와 같은 요청 ({status.name})", theirs == ours, (theirs, ours))

    # 실제 보내는 길: 서명한 요청을 보내고 원문을 받아 옮긴다.
    src = MercapiSource()
    sent = []

    class Client:
        async def send(self, request):
            sent.append(request)
            return SimpleNamespace(json=lambda: BODY)

    src._api._client = Client()
    items = await src.search("黛冬優子")
    check("search() 가 가게 번호까지 돌려줌", {i.shop_id for i in items} >= {SHOP_A, SHOP_C})
    check("  메루카리 검색 주소로 보냄", "entities:search" in str(sent[-1].url), sent[-1].url)
    check("  서명(DPoP)이 붙음", "dpop" in {k.lower() for k in sent[-1].headers})


asyncio.run(request_tests())


def item(n, seller="0", shop="", price=1200):
    now = datetime.now()
    return Item(
        id=f"2JaTest{n:015d}", name=f"【中古】ユニオンアリーナ #{n}", price=price, thumbnail="",
        created=now, updated=now, condition_id=3, shipping_payer_id=0, seller_id=seller,
        item_type=TYPE_SHOPS, shop_id=shop,
    )


print("\n=== 2. 버튼 ===")
acts = item_actions(item(1, shop=SHOP_A))
check("판매자 0 인 Shops → 가게 차단", acts[1][0] == "🚫 가게 차단", acts)
check("  표식은 shop:가게번호", acts[1][1] == f"block:shop:{SHOP_A}:{item(1).id}", acts[1])
acts = item_actions(item(2, seller=SELLER_C, shop=SHOP_C))
check("판매자 번호가 있으면 예전처럼 판매자 차단", acts[1] == ("🚫 판매자 차단", f"block:{SELLER_C}:{item(2).id}"))
check("판매자 0 · 가게도 없으면 차단 버튼 없음", len(item_actions(item(3))) == 1)
check("판매자 None 도 없음", len(item_actions(item(4, seller="None"))) == 1)
check("0 으로 시작하는 번호도 판매자로 안 봄", len(item_actions(item(5, seller="012345678"))) == 1)
longest = max(len(t.encode()) for _, t in item_actions(item(1, shop=SHOP_A)))
check(f"텔레그램 64바이트 안 (최장 {longest})", longest <= 64)
check(f"디스코드 100자 안 ({longest + len(ACTION_PREFIX)})", longest + len(ACTION_PREFIX) <= 100)

for token, want in [
    (f"block:shop:{SHOP_A}:{item(1).id}", f"/block add shop:{SHOP_A} {item(1).id}"),
    (f"unblock:shop:{SHOP_A}", f"/block del shop:{SHOP_A}"),
    (f"block:{PERSON}:m12345678901", f"/block add {PERSON} m12345678901"),
    (f"unblock:{PERSON}", f"/block del {PERSON}"),
]:
    check(f"{token[:44]:<46} → 명령", action_to_command(token) == want, action_to_command(token))
for bad in ["block:0:2JNFpD5XJCgRewsN5CYXyg", "unblock:0", "block:shop::m12345678901",
            f"block:shop:{SHOP_A}", "block:shop:abc:m12345678901", "unblock:shop:",
            f"block:shop:{SHOP_A} /del 1:m12345678901", f"block:SHOP:{SHOP_A}:m12345678901",
            "block:000:m12345678901"]:
    check(f"엉뚱한 표식은 실행 안 함 {bad[:34]!r}", action_to_command(bad) is None)
check("가게 차단 → 되돌리기는 가게 풀기",
      undo_actions(f"block:shop:{SHOP_A}:{item(1).id}") == (("↩ 되돌리기", f"unblock:shop:{SHOP_A}"),))

print("\n=== 3. 예전 알림의 block:0 버튼 ===")
reason = stale_reason("block:0:2JNFpD5XJCgRewsN5CYXyg")
check("무슨 일인지 알려줌", "가게 차단" in reason and "예전 알림" in reason, reason)
check("텔레그램 토스트 길이 안", len(reason) <= 180, len(reason))
check("다른 모르는 버튼은 예전 문구", stale_reason("rm:-rf") == "더 이상 쓰지 않는 버튼입니다.")

print("\n=== 4. 주소·번호 읽기 ===")
for text, want in [
    (f"https://jp.mercari.com/shops/profile/{SHOP_A}", f"shop:{SHOP_A}"),
    (f"<https://jp.mercari.com/shops/profile/{SHOP_A}/details>", f"shop:{SHOP_A}"),
    (f"shop:{SHOP_A}", f"shop:{SHOP_A}"),
    (PERSON, PERSON),
    (f"https://jp.mercari.com/user/profile/{PERSON}", PERSON),
    ("0", None), ("012345678", None), ("shop:", None), ("shop:abc", None), (SHOP_A, None),
]:
    check(f"{text[:48]!r:<52} → {want}", parse_seller(text) == want, parse_seller(text))
check("가게 번호 대소문자 그대로", parse_seller(f"shop:{SHOP_A}").endswith("oZLnD3aDLgWAz3zEG"))

print("\n=== 5. 열쇠 — 0 은 절대 열쇠가 아니다 ===")
check("판매자 0 · 가게 A → 가게 열쇠만", seller_keys(item(1, shop=SHOP_A)) == (f"shop:{SHOP_A}",))
check("판매자 · 가게 둘 다 있으면 둘 다",
      seller_keys(item(2, seller=SELLER_C, shop=SHOP_C)) == (SELLER_C, f"shop:{SHOP_C}"))
check("둘 다 없으면 열쇠 없음", seller_keys(item(3)) == ())

print("\n=== 6. /block 명령 ===")
store = SeenStore(TMP / "cmd.db")
store.record("k", [item(1, shop=SHOP_A)])
cmd = SilenceCommands(store)
reply = cmd.block(f"add shop:{SHOP_A} {item(1).id}")
check("가게를 막았다고", "가게를 차단했습니다" in reply, reply[:80])
check("  가게 페이지 링크", f"jp.mercari.com/shops/profile/{SHOP_A}" in reply)
check("  체인 지점 안내", "지점" in reply)
check("  메모에 보던 상품", "ユニオンアリーナ #1" in reply)
check("  되돌리는 법", f"/block del shop:{SHOP_A}" in reply)
check("또 하면 이미", "이미 차단한 가게" in cmd.block(f"shop:{SHOP_A}"))
check("가게 주소만 붙여넣어도", "가게를 차단했습니다" in cmd.block(f"https://jp.mercari.com/shops/profile/{SHOP_B}"))
listed = cmd.block("")
check("목록에 🏪 와 가게 링크", "🏪" in listed and f"shops/profile/{SHOP_A}" in listed, listed[:300])
check("0 은 막을 수 없음", "모르는 사용법" in cmd.block("0") and "못 읽었습니다" in cmd.block("add 0"))
check("가게 풀기", "이 가게의 상품도 다시 알립니다" in cmd.block(f"del shop:{SHOP_B}"))
check("판매자는 예전 문구 그대로", "판매자를 차단했습니다" in cmd.block(f"add {PERSON}"))
check("  판매자 풀기도 그대로", "이 판매자의 상품도" in cmd.block(f"del {PERSON}"))
store.close()

print("\n=== 7. 스케줄러 — 그 가게만 막히고 다른 0 가게는 그대로 ===")


def kwcfg():
    from meralarm.config import KeywordConfig
    return KeywordConfig(name="k", query="k", interval_sec=15, price_min=None, price_max=None,
                         exclude=(), require=(), conditions=(), shipping_payers=(),
                         max_age_days=30, max_bump_days=0)


class Source:
    name = "scripted"

    def __init__(self, script):
        self.script, self.turn = list(script), 0

    async def search(self, keyword):
        out = self.script[min(self.turn, len(self.script) - 1)]
        self.turn += 1
        return list(out)


async def drive(sch, state, queue):
    """한 회차. 알림 (종류, 상품) 목록. 실제 전송처럼 on_sent 를 부른다."""
    await sch._poll(state)
    out = []
    while queue.pending:
        a = queue._queue.get_nowait()
        out.append((a.kind, a.item.id if a.item else None))
        if a.on_sent:
            a.on_sent()
    return out


async def scheduler_tests():
    a1, b1, c1 = item(1, shop=SHOP_A), item(2, shop=SHOP_B), item(3, seller=SELLER_C, shop=SHOP_C)
    seed = [item(9, seller=PERSON)]
    rounds = [
        seed,
        seed + [a1, b1, c1],
        seed + [item(1, shop=SHOP_A, price=900), item(2, shop=SHOP_B, price=900), c1],
        seed + [item(1, shop=SHOP_A, price=900), item(2, shop=SHOP_B, price=900),
                item(3, seller=SELLER_C, shop=SHOP_C, price=900)],
        seed + [item(1, shop=SHOP_A, price=900), item(2, shop=SHOP_B, price=800),
                item(3, seller=SELLER_C, shop=SHOP_C, price=800)],
    ]
    from meralarm.config import (BackoffConfig, Config, NightMode, NotifyConfig, PollConfig,
                                 StoreConfig)
    from datetime import time as dtime
    cfg = Config(
        poll=PollConfig(15, 0.2, 0.0, NightMode(False, dtime(2), dtime(7), 180)),
        backoff=BackoffConfig(3, 900, 5), store=StoreConfig(60),
        notify=NotifyConfig(False, True, 5, None, True, 30, 0),
        keywords=(kwcfg(),), exclude=(), telegram_token="t", telegram_chat_id="1",
        discord_webhook="", discord_bot_token="", discord_channel_id=0, discord_owner_id=0,
        config_path=TMP / "config.yaml", db_path=TMP / "x.db", log_path=TMP / "l.log",
        fx_cache_path=TMP / "fx.json",
    )
    store = SeenStore(TMP / "sch.db")
    queue = SendQueue([])
    sch = Scheduler(cfg, Source(rounds), store, queue)
    st = sch._states[0]
    await drive(sch, st, queue)                                  # 최초 적재

    store.block(f"shop:{SHOP_A}", "")
    # 혹시 누가 0 을 막아 둔 일이 있어도(예전 DB 를 손으로 고쳤거나) 0 가게 전부가 막히면 안 된다
    store.block("0", "")
    r = await drive(sch, st, queue)
    check("가게 A 는 신규로 안 옴", ("new", a1.id) not in r, r)
    check("같은 0 인 가게 B 는 옴", ("new", b1.id) in r, r)
    check("판매자 있는 가게 C 도 옴", ("new", c1.id) in r, r)
    check("막힌 가게 상품도 가격은 기록", store.known_prices("k", [a1.id]) == {a1.id: 1200})

    r = await drive(sch, st, queue)
    check("가게 A 인하도 안 옴", ("drop", a1.id) not in r, r)
    check("가게 B 인하는 옴", ("drop", b1.id) in r, r)

    store.block(f"shop:{SHOP_C}", "")                         # 판매자 번호는 그대로 두고 가게로
    r = await drive(sch, st, queue)
    check("판매자 번호가 있는 가게도 가게 번호로 막힘", ("drop", c1.id) not in r, r)

    store.unblock(f"shop:{SHOP_C}")
    store.block(SELLER_C, "")                                   # 이번엔 판매자 번호로
    r = await drive(sch, st, queue)
    check("판매자 번호로도 막힘", ("drop", c1.id) not in r, r)
    check("가게 B 는 여전히 옴", ("drop", b1.id) in r, r)
    store.close()


asyncio.run(scheduler_tests())

print("\n=== 8. 텔레그램 버튼 누름 ===")


class Captured:
    def __init__(self):
        self.calls = []

    async def post(self, url, data=None, **_):
        self.calls.append((url.rsplit("/", 1)[-1], data or {}))
        return SimpleNamespace(json=lambda: {"ok": True})

    async def aclose(self):
        pass


class Q:
    def __init__(self):
        self.items = []

    def put(self, a):
        self.items.append(a)


FakeScheduler = SimpleNamespace(
    stats=SimpleNamespace(uptime_seconds=lambda: 1.0, requests=0, failures=0,
                          new_items=0, price_drops=0),
    keyword_names=[], reload_keywords=lambda kws: None,
)


async def telegram_tests():
    seen = SeenStore(TMP / "tg.db")
    seen.record("k", [item(1, shop=SHOP_A)])
    core = CommandCore(load(), Controls(), FakeScheduler, seen)
    q = Q()
    tgc = TelegramCommands(load(), core, q)
    await tgc._client.aclose()
    tgc._client = Captured()

    def query(data):
        return {"id": "q1", "data": data, "message": {"chat": {"id": 55}}}

    await tgc._on_callback(query(f"block:shop:{SHOP_A}:{item(1).id}"))
    toast = tgc._client.calls[-1][1]["text"]
    check("누르면 가게 차단 토스트", "가게를 차단했습니다" in toast, toast)
    check("실제로 막힘", seen.silenced([], [f"shop:{SHOP_A}"])[1] == {f"shop:{SHOP_A}"})
    check("답장에 되돌리기", q.items[-1].actions == (("↩ 되돌리기", f"unblock:shop:{SHOP_A}"),))
    await tgc._on_callback(query(f"unblock:shop:{SHOP_A}"))
    check("되돌리기 누르면 풀림", seen.silenced([], [f"shop:{SHOP_A}"])[1] == set())

    before = len(q.items)
    await tgc._on_callback(query("block:0:2JNFpD5XJCgRewsN5CYXyg"))
    toast = tgc._client.calls[-1][1]["text"]
    check("예전 block:0 버튼 → 이유를 알려줌", "가게 차단" in toast, toast)
    check("  아무것도 막지 않음", len(q.items) == before and seen.blocked() == [])
    seen.close()


asyncio.run(telegram_tests())

print("\n=== 9. 디스코드 버튼 ===")


class Interaction:
    def __init__(self):
        self.user = SimpleNamespace(id=9)
        self.sent = []
        self.response = SimpleNamespace(send_message=self._send)

    async def _send(self, text, ephemeral=False):
        self.sent.append((text, ephemeral))


async def discord_tests():
    seen = SeenStore(TMP / "dc.db")
    bot = DiscordBot("MTIz.x.y", 7, 9, CommandCore(load(), Controls(), FakeScheduler, seen))
    view = bot._view(item_actions(item(1, shop=SHOP_A)))
    ids = [c.custom_id for c in view.children]
    check("가게 차단 custom_id", ids[1] == f"{ACTION_PREFIX}block:shop:{SHOP_A}:{item(1).id}", ids)
    check("  빨간 버튼", view.children[1].item.style.name == "danger", view.children[1].item.style)
    match = bot._Action.__discord_ui_compiled_template__.fullmatch(ids[1])
    check("재시작 뒤에도 붙잡는 모양", match is not None and match["token"] == ids[1][len(ACTION_PREFIX):])

    calls = []

    async def fake_run(interaction, text, actions=()):
        calls.append((text, actions))

    bot._run = fake_run
    await bot._on_action(Interaction(), f"block:shop:{SHOP_A}:{item(1).id}")
    check("누르면 가게 차단 명령", calls[-1][0] == f"/block add shop:{SHOP_A} {item(1).id}", calls)
    check("  되돌리기 붙음", calls[-1][1] == (("↩ 되돌리기", f"unblock:shop:{SHOP_A}"),))
    it = Interaction()
    await bot._on_action(it, "block:0:2JNFpD5XJCgRewsN5CYXyg")
    check("예전 block:0 → 본인에게만 이유", it.sent and "가게 차단" in it.sent[0][0] and it.sent[0][1])
    seen.close()


asyncio.run(discord_tests())

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'=' * 54}\n통과 {ok} · 실패 {fail}")
sys.exit(1 if fail else 0)
