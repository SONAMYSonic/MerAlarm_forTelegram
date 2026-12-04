"""mercapi 기반 수집기 (주력).

mercapi 가 메루카리 내부 API 의 DPoP 서명을 대신 처리해준다. 이 프로젝트에서
기술적으로 가장 어려운 부분이 이 라이브러리 안에 들어 있다.
"""

import logging

import httpx
from mercapi import Mercapi
from mercapi.mapping import map_to_class
from mercapi.models import SearchResults
from mercapi.requests.search import SearchRequestData as S

from ..models import Item

log = logging.getLogger(__name__)

BLOCKED_CODES = (403, 429)


async def _raise_on_block(response: httpx.Response) -> None:
    """차단 응답을 명시적인 예외로 바꾼다.

    mercapi 는 상태 코드를 보지 않고 곧바로 json() 을 부른다. 그래서 429 나 403 이
    와도 호출부에는 JSON 파싱 오류로만 보이고, 그러면 스케줄러가 이것을 차단으로
    인식하지 못해 주기 자동 감속이 영영 동작하지 않는다.
    """
    if response.status_code in BLOCKED_CODES:
        await response.aread()
        raise httpx.HTTPStatusError(
            f"메루카리가 {response.status_code} 로 응답했습니다",
            request=response.request,
            response=response,
        )


class MercapiSource:
    name = "mercapi"

    def __init__(self) -> None:
        self._api = Mercapi()
        self._install_block_detection()

    def _install_block_detection(self) -> None:
        # mercapi 의 내부 클라이언트에 훅을 건다. 라이브러리가 바뀌어 붙이지 못하게
        # 되더라도 수집 자체는 계속되어야 하므로 경고만 남기고 넘어간다.
        client = getattr(self._api, "_client", None)
        if isinstance(client, httpx.AsyncClient):
            client.event_hooks["response"].append(_raise_on_block)
        else:
            log.warning(
                "mercapi 내부 클라이언트를 찾지 못해 차단 감지를 붙이지 못했습니다. "
                "429/403 응답이 와도 주기 자동 감속이 동작하지 않습니다."
            )

    async def search(self, keyword: str) -> list[Item]:
        """판매중인 상품만. 이미 팔린 것을 알려줘 봐야 살 수 없다."""
        return await self._search(keyword, S.Status.STATUS_ON_SALE)

    async def search_sold(self, keyword: str) -> list[Item]:
        """판매완료된 상품. 알림 대상이 아니라 **진단용**이다.

        판매중이 0건일 때 "검색어가 틀린 것"과 "지금 다 팔린 것"을 가른다.
        둘은 사용자가 할 일이 정반대다 — 앞은 고쳐야 하고 뒤는 기다리면 된다.
        겉으로는 똑같이 "0건"이라 이것 없이는 구분할 방법이 없다.
        """
        return await self._search(keyword, S.Status.STATUS_SOLD_OUT)

    async def _search(self, keyword: str, status) -> list[Item]:
        # mercapi 의 search() 와 똑같은 요청을 보내되 응답 원문을 직접 받는다. search() 는
        # 응답을 자기 모델로 옮기면서 `shop` 칸을 버리는데, Shops 가게의 상당수는 판매자
        # 번호 대신 0 을 주고 가게를 그 칸으로만 구분한다. 그게 없으면 가게를 막을 수 없다.
        response = await self._api._client.send(self._api._search(self._request(keyword, status)))
        return items_from(response.json())

    @staticmethod
    def _request(keyword: str, status) -> S:
        """search(keyword, sort_by=최신, sort_order=내림, status=[status]) 와 같은 요청.

        mercapi 0.4.2 의 인자 순서를 그대로 따른다. 같은지는 tests/test_shop_block.py 가 대조한다.
        """
        return S(
            S.SearchConditions(
                keyword, [], [], [], 0, 0, [], [], [], [], [status],
                S.SortBy.SORT_CREATED_TIME, S.SortOrder.ORDER_DESC, None,
            ),
            None,
        )


def _shop_id(raw: dict) -> str:
    shop = raw.get("shop")
    return str(shop.get("id") or "") if isinstance(shop, dict) else ""


def items_from(body: dict) -> list[Item]:
    """검색 응답 원문을 Item 으로. 다른 칸은 mercapi 가 옮기고 가게 번호만 직접 꺼낸다."""
    shops = {raw.get("id"): _shop_id(raw) for raw in body.get("items") or []}
    return [
        Item(
            id=r.id_,
            name=r.name,
            price=r.price,
            thumbnail=r.thumbnails[0] if r.thumbnails else "",
            created=r.created,
            updated=r.updated,
            condition_id=r.item_condition_id,
            shipping_payer_id=r.shipping_payer_id,
            seller_id=str(r.seller_id),
            item_type=r.item_type,
            shop_id=shops.get(r.id_, ""),
        )
        for r in map_to_class(body, SearchResults).items
    ]
