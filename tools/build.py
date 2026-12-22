#!/usr/bin/env python3
"""SB 코스트코 행사 웹앱 빌드: 원본 데이터를 접속 코드로 암호화해 docs/data.enc.json 으로 만든다.

사용법:
  python3 tools/build.py --private <비공개 폴더>
비공개 폴더 구성 (절대 저장소에 올리지 말 것):
  deals.json   {rows:[...]}  행사 상품 (주차별 누적)
  images.json  {rows:[{item_no,img}]}  상품 사진 (선택)
  purchases.json  tools/prep_purchases.py 로 만든 우리 매입 이력 (선택)
  catalog.json  {rows:[{item_no,name,price,category}]} 행사와 무관하게 보여줄 상품(커클랜드 전 제품·우리 매입 상품, 선택)
  mall_prices.json  {상품번호:[{d,p}]} 코스트코몰 가격 기록(선택)
  access.json  [{"name":"홍길동","code":"원하는코드"}, ...]  접속 허용 명단
코드를 빼거나 바꾸면 다음 빌드부터 그 코드로는 열리지 않는다 (매번 새 데이터 키 사용).
"""
import argparse, base64, json, os, sys, datetime
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

ITER = 250_000
b64 = lambda b: base64.b64encode(b).decode()

def kek(code, salt):
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(code.strip().encode())

PART = 15_000_000  # 사진 파일 하나당 약 15MB

def shrink(data_url, px=320, q=68):
    """사진을 320px·JPEG q68 로 줄인다 (원본 images.json 은 그대로)."""
    try:
        import io
        from PIL import Image
        raw = base64.b64decode(data_url.split(',', 1)[1])
        im = Image.open(io.BytesIO(raw)).convert('RGB')
        if max(im.size) > px: im.thumbnail((px, px))
        buf = io.BytesIO(); im.save(buf, 'JPEG', quality=q, optimize=True)
        small = 'data:image/jpeg;base64,' + b64(buf.getvalue())
        return small if len(small) < len(data_url) else data_url
    except Exception:
        return data_url

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--private', required=True)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(__file__), '..', 'docs', 'data.enc.json'))
    a = ap.parse_args()
    load = lambda n: json.load(open(os.path.join(a.private, n), encoding='utf-8'))
    deals = load('deals.json')
    images = load('images.json') if os.path.exists(os.path.join(a.private, 'images.json')) else {'rows': []}
    purchases = load('purchases.json') if os.path.exists(os.path.join(a.private, 'purchases.json')) else {'rows': []}
    catalog = load('catalog.json') if os.path.exists(os.path.join(a.private, 'catalog.json')) else {'rows': []}
    mall = load('mall_prices.json') if os.path.exists(os.path.join(a.private, 'mall_prices.json')) else {}
    access = load('access.json')
    codes = [p['code'] for p in access if p.get('code', '').strip()]
    if not codes: sys.exit('access.json 에 코드가 없습니다')
    if len(set(c.strip() for c in codes)) != len(codes): sys.exit('같은 코드가 두 번 있습니다')
    dk = AESGCM.generate_key(bit_length=256)
    img_rows = images.get('rows', images)
    # 사진은 본 파일에서 빼서 docs/img/N.bin 으로 나눠 암호화 (GitHub 파일 크기 한도 대비)
    img_dir = os.path.join(os.path.dirname(a.out), 'img'); os.makedirs(img_dir, exist_ok=True)
    for f in os.listdir(img_dir):
        if f.endswith('.bin'): os.remove(os.path.join(img_dir, f))
    latest = max((d.get('video_date', '') for d in deals.get('rows', deals)), default='')
    hot = {str(d['item_no']) for d in deals.get('rows', deals) if d.get('video_date') == latest}
    img_rows = sorted(img_rows, key=lambda r: str(r.get('item_no')) not in hot)
    img_rows = [dict(r, img=shrink(r['img'])) if r.get('img') else r for r in img_rows]
    parts, cur, size = [], [], 0
    for r in img_rows:
        cur.append(r); size += len(r.get('img', ''))
        if size >= PART: parts.append(cur); cur, size = [], 0
    if cur: parts.append(cur)
    img_parts = []
    for n, part in enumerate(parts):
        piv = os.urandom(12)
        blob = AESGCM(dk).encrypt(piv, json.dumps(part, ensure_ascii=False, separators=(',', ':')).encode(), None)
        open(os.path.join(img_dir, f'{n}.bin'), 'wb').write(blob)
        img_parts.append({'f': f'img/{n}.bin', 'iv': b64(piv)})
    payload = json.dumps({'deals': deals.get('rows', deals), 'images': [], 'img_parts': img_parts,
                          'purchases': purchases.get('rows', purchases), 'catalog': catalog.get('rows', catalog), 'mall': mall,
                          'built_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')},
                         ensure_ascii=False, separators=(',', ':')).encode()
    iv = os.urandom(12)
    ct = AESGCM(dk).encrypt(iv, payload, None)
    slots = []
    for c in codes:
        salt, kiv = os.urandom(16), os.urandom(12)
        slots.append({'s': b64(salt), 'i': b64(kiv), 'k': b64(AESGCM(kek(c, salt)).encrypt(kiv, dk, None))})
    os.urandom(1)
    import random; random.shuffle(slots)
    out = {'v': 1, 'iter': ITER, 'slots': slots, 'iv': b64(iv), 'ct': b64(ct)}
    json.dump(out, open(a.out, 'w'), separators=(',', ':'))
    print(f'완료: 상품 {len(json.loads(payload)["deals"])}행, 사진 {len(img_rows)}개({len(img_parts)}개 파일), 접속 코드 {len(slots)}개 → {os.path.normpath(a.out)}')

if __name__ == '__main__':
    main()
