"""Daily MAMACAT search index. This job has no Cafe24 admin credentials."""
import base64
import gzip
import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = 'https://sejun2523.cafe24api.com/api/v2/'
FOLDER = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
COUNT = 100
CATEGORIES = (4343, 4529, 3467, 160, 162, 169, 1083, 172, 164,
              166, 176, 167, 1037, 262, 4864, 5204, 2450, 1641)
FIELDS = ('product_no,product_code,product_name,list_image,display,'
          'exposure_limit_type,selling,sold_out,options')
MAX_BYTES = 1_500_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 인증 헤더가 다른 호스트로 전달되지 않도록 리디렉션은 따라가지 않습니다.
        destination = urlsplit(newurl)
        same_api = destination.path.startswith('/api/v2/')
        raise ValueError(f'API redirect refused: {code} {destination.hostname}, api_path={same_api}')


def request(path, **params):
    # 공개 Front API에서 조회만 합니다. URL에는 인증 정보를 넣지 않습니다.
    client = os.environ.get('CAFE24_CLIENT_ID', '').strip()
    require(re.fullmatch(r'[A-Za-z0-9_-]{8,128}', client), 'Configure CAFE24_CLIENT_ID')
    url = API + path + '?' + urlencode(dict(shop_no=1, **params))
    req = Request(url, method='GET', headers={
        'X-Cafe24-Client-Id': client, 'Content-Type': 'application/json',
        'Accept': 'application/json', 'User-Agent': 'MAMACAT-Product-Search/1.0'
    })
    opener = build_opener(NoRedirect())
    for attempt in range(3):
        time.sleep((1.1, 8, 20)[attempt])
        try:
            with opener.open(req, timeout=20) as res:
                require(res.status == 200, 'Unexpected API response')
                data = res.read(4_000_001)
                require(len(data) <= 4_000_000, 'Unexpected response size')
                return json.loads(data)
        except HTTPError as exc:
            if exc.code < 500 and exc.code != 429 or attempt == 2:
                raise RuntimeError(f'Front API returned HTTP {exc.code}') from None
        except OSError:
            if attempt == 2:
                raise


def to_row(item):
    # 게시 가능한 값은 이 네 가지로 한정합니다. 상품 설명, 가격, 회원 정보는 저장하지 않습니다.
    if item.get('display') != 'T' or item.get('exposure_limit_type') != 'A':
        return None
    if item.get('selling') != 'T' or item.get('sold_out') != 'F':
        return None
    # 목록 API에서는 options 하위 리소스로 옵션 사용 여부를 확인합니다.
    options = item.get('options')
    if not isinstance(options, dict) or options.get('has_option') != 'F':
        return None
    number = int(item['product_no'])
    if str(options.get('product_no', number)) != str(number):
        return None
    code = item['product_code']
    name = ' '.join(html.unescape(re.sub('<[^>]*>', '', item['product_name'])).split())
    path = urlsplit(item.get('list_image') or '').path.partition('/web/product/')[2]
    if not re.fullmatch(r'medium/[a-zA-Z0-9_./-]+', path) or '..' in path:
        return None
    if not 0 < number <= 2147483647 or not re.fullmatch(r'P[0-9A-Z]{7}', code):
        return None
    if not 0 < len(name) <= 500 or re.search(r'[<>\x00-\x1f]', name):
        return None
    return [number, code, name, path]


def retrieve():
    # 일반 진열 분류에 실제로 포함된 상품만 조회합니다. 페이지가 중복되면 게시하지 않습니다.
    order = {}
    for category in CATEGORIES:
        seen = set()
        for offset in range(0, 5001, COUNT):
            page = request(f'categories/{category}/products', display_group=1,
                           limit=COUNT, fields='product_no',
                           **({'offset': offset} if offset else {}))['products']
            ids = [int(r['product_no']) for r in page]
            require(len(set(ids)) == len(ids) <= COUNT and not seen.intersection(ids),
                    f'Category {category} page conflict')
            seen.update(ids)
            order.update(dict.fromkeys(ids))
            if len(ids) < COUNT:
                break
        else:
            raise ValueError('Incomplete category')
        require(seen, f'Empty category {category}')
        print('Category', category, 'visible items', len(seen), flush=True)

    ids = list(order)
    require(4000 <= len(ids) <= 25000, 'Unexpected number of public products')
    rows = []
    for start in range(0, len(ids), COUNT):
        group = ids[start:start+COUNT]
        products = request('products', limit=COUNT, product_no=','.join(map(str, group)),
                           embed='options', fields=FIELDS)['products']
        by_id = {int(r['product_no']): r for r in products}
        require(len(products) == len(by_id) and set(by_id) == set(group),
                'Incomplete product response')
        for number in group:
            row = to_row(by_id[number])
            if row:
                rows.append(row)
    return rows


def publish(rows):
    # 새 목록 전체가 정상인 경우에만 두 파일을 함께 커밋합니다.
    file = FOLDER/'products.txt'
    today = datetime.now(KST)
    for row in rows:
        require(isinstance(row, list) and len(row) == 4, 'Unexpected fields')
    ids = {r[0] for r in rows}
    require(len(rows) == len(ids) and 4000 <= len(ids) <= 20000, 'Invalid catalog size')
    if file.exists():
        previous = json.loads(gzip.decompress(base64.b64decode(file.read_bytes())))
        old_ids = {r[0] for r in previous['items']}
        require(len(old_ids - ids) <= .10 * len(old_ids) and len(ids - old_ids) <= .20 * len(old_ids),
                'Abnormal change. Retaining previous catalog.')
    else:
        require(4600 <= len(rows) <= 6143, 'Check first build against fallback count')
    payload = {'schema': 2, 'items': rows}
    raw = json.dumps(payload, separators=(',',':'), ensure_ascii=False).encode('utf-8')
    compact = base64.b64encode(gzip.compress(raw, mtime=0))
    require(len(compact) < MAX_BYTES and len(raw) < 5_000_000, 'Catalog too large')
    require(json.loads(gzip.decompress(base64.b64decode(compact))) == payload, 'Validation failed')
    file.write_bytes(compact + b'\n')
    meta = {'checked_at':today.isoformat(timespec='seconds'), 'count':len(rows),
            'categories':len(CATEGORIES), 'bytes':len(compact)}
    (FOLDER/'status.json').write_text(json.dumps(meta, indent=2)+'\n')
    print('Verified', meta)


if __name__ == '__main__':
    publish(retrieve())
