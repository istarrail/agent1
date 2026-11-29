"""Read-only live checks. Never prints credentials or sends email."""
import asyncio
import concurrent.futures
import json
import smtplib
import ssl
from pathlib import Path

import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV = dotenv_values(ROOT / '.env')

def emit(name, status, **details):
    print(json.dumps(dict(check=name, status=status, **details), ensure_ascii=True), flush=True)

def guarded(name, fn):
    try:
        fn()
    except Exception as exc:
        # Exception messages can contain URLs with API keys or database passwords.
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        emit(name, 'ERROR', error_type=type(exc).__name__, error_code=code)

def database():
    import aiomysql
    async def check():
        conn = await aiomysql.connect(host=ENV.get('DB_HOST', 'localhost'), port=int(ENV.get('DB_PORT', 3306)), user=ENV['DB_USER'], password=ENV['DB_PASSWORD'], db=ENV['DB_NAME'], connect_timeout=8)
        try:
            async with conn.cursor() as cur:
                await cur.execute('SELECT VERSION()')
                version = (await cur.fetchone())[0]
                await cur.execute('SHOW TABLES')
                tables = [row[0] for row in await cur.fetchall()]
                revision = None
                if 'alembic_version' in tables:
                    await cur.execute('SELECT version_num FROM alembic_version')
                    revision = [row[0] for row in await cur.fetchall()]
                emit('mysql', 'PASS', version=version, tables=tables, migration=revision)
        finally:
            conn.close()
    asyncio.run(check())

def database_ipv4():
    import aiomysql
    async def check():
        conn = await aiomysql.connect(host='127.0.0.1', port=int(ENV.get('DB_PORT', 3306)), user=ENV['DB_USER'], password=ENV['DB_PASSWORD'], db=ENV['DB_NAME'], connect_timeout=8)
        try:
            async with conn.cursor() as cur:
                await cur.execute('SELECT VERSION()')
                emit('mysql_ipv4', 'PASS', version=(await cur.fetchone())[0])
        finally:
            conn.close()
    asyncio.run(check())

def cache():
    import redis
    r = redis.Redis(host='localhost', port=6379, socket_connect_timeout=8, socket_timeout=8)
    try:
        emit('redis', 'PASS' if r.ping() else 'FAIL')
    finally:
        r.close()

def smtp():
    secure = ENV.get('MAIL_SSL', 'True').lower() == 'true'
    cls = smtplib.SMTP_SSL if secure else smtplib.SMTP
    args = dict(host=ENV['MAIL_SERVER'], port=int(ENV['MAIL_PORT']), timeout=15)
    if secure:
        args['context'] = ssl.create_default_context()
    with cls(**args) as server:
        if not secure and ENV.get('MAIL_STARTTLS', 'False').lower() == 'true':
            server.starttls(context=ssl.create_default_context())
        code, _ = server.login(ENV['MAIL_USERNAME'], ENV['MAIL_PASSWORD'])
        emit('smtp', 'PASS' if code == 235 else 'CHECK', auth_code=code, from_matches_login=ENV.get('MAIL_FROM') == ENV.get('MAIL_USERNAME'), email_sent=False)

def amap():
    r = requests.get('https://restapi.amap.com/v3/place/text', params=dict(key=ENV['AMAP_KEY'], keywords='西湖', city='杭州', offset=1), timeout=20)
    d = r.json()
    emit('amap', 'PASS' if d.get('status') == '1' and d.get('pois') else 'FAIL', http=r.status_code, api_code=d.get('infocode'), results=len(d.get('pois', [])))

def tianditu():
    for i, key in enumerate(ENV.get('TIANDITU_KEYS', '').split(','), 1):
        if not key.strip():
            continue
        r = requests.get('https://t0.tianditu.gov.cn/vec_w/wmts', params=dict(SERVICE='WMTS', REQUEST='GetTile', VERSION='1.0.0', LAYER='vec', STYLE='default', TILEMATRIXSET='w', FORMAT='tiles', TILEMATRIX=1, TILEROW=0, TILECOL=0, tk=key.strip()), timeout=20)
        valid = r.content.startswith(b'\x89PNG') or r.content.startswith(b'\xff\xd8')
        reason = None
        if not valid:
            text = r.text
            for value in ENV.values():
                if value:
                    text = text.replace(value, '[REDACTED]')
            text = text.replace(key.strip(), '[REDACTED]')
            reason = text[:600]
        emit('tianditu_' + str(i), 'PASS' if r.status_code == 200 and valid else 'FAIL', http=r.status_code, image=valid, reason=reason)

def tianditu_frontend():
    key = next((k.strip() for k in ENV.get('TIANDITU_KEYS', '').split(',') if k.strip()), '')
    url = 'https://t0.tianditu.gov.cn/DataServer'
    for label, layer in [('vector','vec_w'),('labels','cva_w')]:
        r = requests.get(url, params={'T':layer,'x':0,'y':0,'l':1,'tk':key}, headers={'User-Agent':'Mozilla/5.0','Referer':'http://localhost/'}, timeout=20)
        valid = r.content.startswith(b'\x89PNG') or r.content.startswith(b'\xff\xd8')
        reason = None if valid else r.text.replace(key, '[REDACTED]')[:300]
        emit('tianditu_frontend_' + label, 'PASS' if r.status_code == 200 and valid else 'FAIL', http=r.status_code, image=valid, reason=reason)

def rollinggo():
    r = requests.post('https://mcp.rollinggo.cn/mcp', headers={'Authorization': 'Bearer ' + ENV['ROLLINGGO_KEY'], 'Accept': 'application/json, text/event-stream'}, json={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'searchHotels','arguments':{'place':'杭州','placeType':'城市','originQuery':'杭州酒店','filterOptions':{'maxPricePerNight':500}}}}, timeout=30)
    try:
        d = r.json()
    except ValueError:
        chunks = [line[5:].strip() for line in r.text.splitlines() if line.startswith('data:')]
        d = json.loads(chunks[-1]) if chunks else {}
    result = d.get('result', {})
    content = result.get('content', [])
    hotels = 0
    for block in content:
        try:
            hotels += len(json.loads(block.get('text', '')).get('hotelInformationList', []))
        except (ValueError, AttributeError):
            pass
    emit('rollinggo', 'PASS' if r.status_code == 200 and hotels > 0 and not result.get('isError') else 'FAIL', http=r.status_code, rpc_error_code=d.get('error', {}).get('code'), tool_error=bool(result.get('isError')), hotel_count=hotels)

def jwt_check():
    import jwt
    key = ENV['JWT_SECRET_KEY']
    token = jwt.encode({'sub':'env-check'}, key, algorithm='HS256')
    emit('jwt', 'PASS' if jwt.decode(token, key, algorithms=['HS256'])['sub'] == 'env-check' else 'FAIL', secret_at_least_32_bytes=len(key.encode()) >= 32)

if __name__ == '__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
        futures = [pool.submit(guarded, name, fn) for name, fn in [('mysql',database),('mysql_ipv4',database_ipv4),('redis',cache),('smtp',smtp),('amap',amap),('tianditu',tianditu),('tianditu_frontend',tianditu_frontend),('rollinggo',rollinggo),('jwt',jwt_check)]]
        for f in futures:
            f.result()
