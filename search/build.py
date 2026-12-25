"""Rebuild the public quick-search index. Only a complete snapshot can be published."""
import base64
import gzip
import hashlib
import json
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from catalog_parser import parse_listing, parse_priority

ROOT = 'https://sejun2523.cafe24.com/skin-skin92/'
HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
CATEGORIES = (4343, 4529, 3467, 160, 162, 169, 1083, 172, 164,
              166, 176, 167, 1037, 262, 4864, 5204, 2450, 1641)
BRANDS = (
    '지위픽','보레알','오리젠','로얄캐닌','비타크래프트','키피','이나바','몬지','팬시피스트','쉬바',
    '위스카스','퓨리나','알모네이쳐','아카나','아이시아','내추럴발란스','웰니스','고양이사료샘플','동원',
    '카니러브','뉴트로','인디고','후새','쉐지애','캐티맨','스내피톰','닥터폴','하겐','프리스키',
    '힐링타임','캣아이디어','제로랩스','템테이션','오픈팜','어딕션','아보덤','마마샌드','게더','시그니처 서퍼'
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read_page(path, **params):
    """고정된 공개 스킨에서만 조회합니다. 관리자 계정, 쿠키, API 토큰은 사용하지 않습니다."""
    url = ROOT + path + '?' + urlencode(params)
    request = Request(url, headers={'User-Agent': 'MAMACAT-SearchCatalog/1.0',
                                   'Accept-Encoding': 'gzip', 'Accept-Language': 'ko-KR'})
    for attempt in range(3):
        time.sleep((0.35, 2, 6)[attempt])
        try:
            with urlopen(request, timeout=20) as response:
                target = urlsplit(response.geturl())
                allowed = {'sejun2523.cafe24.com','mamacat.co.kr','www.mamacat.co.kr'}
                check(target.scheme == 'https' and target.netloc in allowed
                      and target.path == '/skin-skin92/' + path,
                      f'Unexpected redirect: {target.hostname}, path matches: {target.path.endswith(path)}')
                data = response.read(5_000_001)
                check(0 < len(data) <= 5_000_000, 'Page missing or oversized')
                if response.headers.get('Content-Encoding') == 'gzip':
                    data = gzip.decompress(data)
                return data.decode('utf-8-sig')
        except (OSError, UnicodeError) as exc:
            if attempt == 2 or isinstance(exc, HTTPError) and exc.code < 500:
                raise


def load_base():
    text = read_page('mc-catalog.js', day=datetime.now(KST).date()).strip().replace('\r\n','\n')
    match = re.fullmatch(r'/\* MC_CATALOG_V1\n([A-Za-z0-9+/=\n]+)\n\*/', text)
    check(match, 'Unexpected base file')
    rows = json.loads(gzip.decompress(base64.b64decode(match[1])))
    base = {r[0]: r for r in rows}
    check(len(base) == len(rows) >= 4000, 'Invalid base count')
    return hashlib.sha256(text.encode()).hexdigest(), base


def collect():
    products = {}
    for category in CATEGORIES:
        numbers = set()
        included = 0
        page = 1
        while True:
            html = read_page('mc-catalog-source.html', cate_no=category, page=page)
            count, ids, rows = parse_listing(html)
            if page == 1:
                total = count
                pages = (total + 199) // 200
                check(1 <= pages <= 65, f'{category} unexpected page count {pages}')
            check(count == total and ids and ids[0] not in numbers,
                  f'{category} incomplete or repeated page {page} ({count}, {len(ids)})')
            numbers.update(ids)
            for row in rows:
                products.setdefault(row[0], row)
            included += len(rows)
            if page >= pages:
                break
            page += 1
        check(len(numbers) >= total - max(1, total//100) and included > 0,
              f'{category} incomplete: {len(numbers)}/{total}, included {included}')
        print(f'Category {category}: {len(numbers)}/{total}, eligible {included}', flush=True)
    return products


def rank(products):
    # 미리보기 상단을 쇼핑몰의 공개 검색 순서와 맞춥니다.
    result = {}
    for word in BRANDS:
        if sum(word in row[2] for row in products.values()) <= 30:
            continue
        numbers = parse_priority(read_page('product/mc-search-quick.html', keyword=word))
        check(numbers, f'No search result for {word}')
        eligible = [i for i in numbers if i in products and word in products[i][2]]
        for number in eligible[:6]:
            result[number] = products[number]
    result.update(products)
    return result


def publish(base_hash, base, products):
    # 동일 상품은 번호만 보냅니다. 가격과 회원 데이터는 목록에 포함하지 않습니다.
    status_path = HERE / 'status.json'
    output_path = HERE / 'products.txt'
    previous = set(base)
    if output_path.exists():
        old = json.loads(gzip.decompress(base64.b64decode(output_path.read_text().strip())))
        previous = {row if isinstance(row, int) else row[0] for row in old['items']}
    removed = len(previous - products.keys())
    added = len(products.keys() - previous)
    check(len(products) >= 4000 and removed <= len(previous) * .1 and added <= len(previous) * .2,
          f'Abnormal change (+{added} -{removed}); previous kept')
    items = []
    for key, row in products.items():
        number, code, name, photo = row
        check(type(number) is int and number == key and number > 0 and re.fullmatch('P[A-Z0-9]{7}',code)
              and 0 < len(name) <= 500 and re.fullmatch(r'medium/[\w./-]+', photo, re.ASCII)
              and '..' not in photo, 'Invalid catalog entry')
        items.append(key if base.get(key) == row else row)
    payload = {'schema': 1, 'base': base_hash, 'items': items}
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    compact = base64.b64encode(gzip.compress(raw, mtime=0))
    check(len(compact) < 1_500_000 and json.loads(gzip.decompress(base64.b64decode(compact))) == payload,
          'Compressed catalog check failed')
    status = dict(checked_at=datetime.now(KST).isoformat(timespec='seconds'),
                  count=len(items), categories=len(CATEGORIES), added=added, removed=removed,
                  changed_from_base=sum(type(x) is list for x in items), bytes=len(compact),
                  sha256=hashlib.sha256(compact).hexdigest())
    output_path.write_bytes(compact + b'\n')
    status_path.write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status), flush=True)


if __name__ == '__main__':
    source_hash, source_rows = load_base()
    print('Base checked:', len(source_rows), source_hash, flush=True)
    publish(source_hash, source_rows, rank(collect()))
