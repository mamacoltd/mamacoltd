"""카페24 공개 목록과 빠른 검색 화면에서 상품 식별 정보만 추출합니다."""
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

VOID = set("area base br col embed hr img input link meta param source track wbr".split())
FIELDS = {"mc-name", "mc-total", "mc-sold", "mc-cart-source"}
NUMBER = re.compile(r"[1-9][0-9]{0,14}")
CODE = re.compile(r"""['"](P[0-9A-Z]{7})['"]""")


@dataclass
class Card:
    number: str
    option: str
    image: str
    name: list[str] = field(default_factory=list)
    sold: bool = False
    command: str = ""

    def candidate(self):
        if self.sold or self.option != "F" or not NUMBER.fullmatch(self.number):
            return None
        # data-code 대신 실제 장바구니 버튼에서 확인한 단일 상품 코드만 사용합니다.
        code = CODE.search(self.command)
        if not code or re.search(r"selectOption|optionselect", self.command, re.I):
            return None
        name = " ".join("".join(self.name).split())
        photo = self.image.partition("/web/product/")[2]
        if not name or ".." in photo or not re.fullmatch(r"medium/[a-zA-Z0-9_./-]+", photo):
            return None
        return [int(self.number), code[1], name, photo]


class ProductList(HTMLParser):
    def __init__(self, root_id):
        super().__init__(convert_charrefs=True)
        self.root_id = root_id
        self.stack = []
        self.cards = []
        self.total = []

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in reversed(attrs)}
        classes = set(attrs.get("class", "").split())
        # 지정된 목록 안에서만 상위 요소의 필드와 현재 상품을 이어받습니다.
        if self.stack:
            _, fields, card = self.stack[-1]
        elif attrs.get("id") == self.root_id:
            fields, card = set(), None
        else:
            return
        if "mc-item" in classes and card is None:
            card = Card(attrs.get("data-product-no", ""), attrs.get("data-option", ""),
                        attrs.get("data-photo", ""))
            self.cards.append(card)
        if tag == "img" and card is not None:
            if "mc-sold" in fields:
                card.sold = True
            if "mc-cart-source" in fields and "cart" in classes and not card.command:
                card.command = attrs.get("onclick", "")
        if tag not in VOID:
            self.stack.append((tag, fields | (classes & FIELDS), card))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if not self.stack:
            return
        _, fields, card = self.stack[-1]
        if card is None and "mc-total" in fields:
            self.total.append(data)
        elif card is not None and "mc-name" in fields:
            card.name.append(data)


def parse_listing(html: str) -> tuple[int, list[str], list[list]]:
    grid = ProductList("mcCatalog")
    grid.feed(html)
    grid.close()
    total = int(re.sub(r"[^0-9]", "", "".join(grid.total)) or 0)
    numbers = [card.number for card in grid.cards]
    rows = [row for card in grid.cards if (row := card.candidate())]
    return total, numbers, rows


def parse_priority(html: str) -> list[int]:
    grid = ProductList("mcQuickSearch")
    grid.feed(html)
    grid.close()
    return [int(card.number) for card in grid.cards
            if not card.sold and NUMBER.fullmatch(card.number)]
