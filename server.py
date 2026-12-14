"""TWSE Pro local data gateway. Python 3.9+ stdlib only. Binds to localhost.
Data: TWSE & TPEx public market snapshots; FinMind optional OHLC, TWSE historic OHLC fallback.
Never manufactures prices. This is NOT a trading or real-time quotation service.
"""
from __future__ import annotations
import json, os, re, sys, time, threading, traceback, socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date, timedelta, timezone
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

BASE = Path(__file__).resolve().parent
HOST = os.environ.get('HOST', '0.0.0.0' if os.environ.get('PORT') else '127.0.0.1')
PORT = int(os.environ.get('PORT', os.environ.get('TWSE_PORT', '8000')))
ALLOWED_ORIGINS = {v.strip() for v in os.environ.get('ALLOWED_ORIGINS', 'https://seanlee0804.github.io,http://localhost:8000,http://127.0.0.1:8000').split(',') if v.strip()}
FINMIND_TOKEN = os.environ.get('FINMIND_TOKEN', '').strip()
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
AI_ALLOWED_EMAILS = {v.strip().lower() for v in os.environ.get('AI_ALLOWED_EMAILS', '').split(',') if v.strip()}
TEJ_ALLOWED_EMAILS = {v.strip().lower() for v in os.environ.get('TEJ_ALLOWED_EMAILS', '').split(',') if v.strip()}
AI_LOCK = threading.Lock()
AI_LAST_CALL = {}
CACHE = {}
LOCK = threading.Lock()
MAX_BYTES = 30_000_000
USER_AGENT = 'TWSE-Research-Dashboard/1.1 (personal research; https://openapi.twse.com.tw/)'
REGISTRIES = {
    '上市': 'https://openapi.twse.com.tw/v1/opendata/t187ap03_L',
    '上櫃': 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O',
}
MARKETS = {
    '上市': 'https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL',
    '上櫃': 'https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes',
}

class DataError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def fetch_json(url, headers=None, timeout=14):
    req = Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json', **(headers or {})})
    try:
        with urlopen(req, timeout=timeout) as res:
            data = res.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise DataError('資料來源回應過大')
            return json.loads(data.decode('utf-8-sig'))
    except HTTPError as e:
        try:
            details = e.read(1024).decode('utf-8', 'replace')
        except Exception:
            details = ''
        if e.code in (401, 403):
            raise DataError(f'API 權限不足：資料來源拒絕存取（HTTP {e.code}）。請確認 API 金鑰、訂閱方案及資料集授權。', 403)
        raise DataError(f'資料來源 HTTP {e.code}: {details[:110]}', 502)
    except (URLError, TimeoutError) as e:
        raise DataError(f'資料來源連線逾時或被拒：{e}', 503)
    except (ValueError, UnicodeDecodeError) as e:
        raise DataError(f'資料來源 JSON 解析錯誤：{e}', 502)


def cached(key, ttl, loader):
    now = time.time()
    with LOCK:
        old = CACHE.get(key)
        if old and now - old[0] < ttl:
            return old[1]
    value = loader()
    with LOCK:
        CACHE[key] = (time.time(), value)
    return value


def num(value):
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value or '').strip().replace(',', '').replace('＋', '+').replace('－', '-')
    if not s or s in ('--', '---', 'N/A', '除權', '除息', '－'):
        return None
    try:
        value = float(s)
        return value if value == value and abs(value) < 1e17 else None
    except ValueError:
        return None


def iso_date(value):
    s = str(value or '').strip()
    m = re.fullmatch(r'(\d{3})(\d{2})(\d{2})', s)
    if m:
        return f'{int(m[1])+1911:04d}-{m[2]}-{m[3]}'
    m = re.fullmatch(r'(\d{2,3})/(\d{1,2})/(\d{1,2})', s)
    if m:
        return f'{int(m[1])+1911:04d}-{int(m[2]):02d}-{int(m[3]):02d}'
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', s)
    return s if m else None


def symbol_ok(code):
    # 4-digit common stocks; 00-prefixed ETFs (5/6 digit). Exclude warrants and bonds.
    return bool(re.fullmatch(r'\d{4}', code) or re.fullmatch(r'00\d{3,4}', code))


def normalize_quote(row, market):
    code = str(row.get('Code') or row.get('SecuritiesCompanyCode') or row.get('code') or '').strip()
    if not symbol_ok(code):
        return None
    name = str(row.get('Name') or row.get('CompanyName') or row.get('SecuritiesCompanyName') or '').strip()
    if not name:
        return None
    close = num(row.get('ClosingPrice') if market == '上市' else row.get('Close'))
    change = num(row.get('Change'))
    if market == '上市' and change is not None:
        # TWSE daily Change is signed. Some alternative schemas also supply ChangeSign.
        # Never turn a valid signed Change into missing data merely because Sign is absent.
        sign = str(row.get('ChangeSign') or row.get('Sign') or '')
        if '－' in sign or '-' in sign: change = -abs(change)
        elif '＋' in sign or '+' in sign: change = abs(change)
    day = iso_date(row.get('Date'))
    return {
        'code': code, 'name': name, 'market': market,
        'type': 'ETF' if code.startswith('00') else '股票',
        'price': close,
        'change': change,
        'open': num(row.get('OpeningPrice') if market == '上市' else row.get('Open')),
        'high': num(row.get('HighestPrice') if market == '上市' else row.get('High')),
        'low': num(row.get('LowestPrice') if market == '上市' else row.get('Low')),
        'volume': num(row.get('TradeVolume') if market == '上市' else row.get('TradingShares')),
        'date': day,
        'source': 'TWSE 官方盤後' if market == '上市' else 'TPEx 官方盤後',
    }



# OpenAPI may continue to serve the previous trading day's snapshot after close.
# Official RWD day-specific endpoints are a backup, NEVER a fabricated quote.
def clean_official_cell(value):
    return re.sub(r'<[^>]+>', '', str(value or '')).replace('&nbsp;', ' ').strip()


def twse_rwd_for_day(iso_day):
    compact = iso_day.replace('-', '')
    url = 'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?' + urlencode({
        'date': compact, 'type': 'ALLBUT0999', 'response': 'json'})
    payload = fetch_json(url, timeout=13)
    if not isinstance(payload, dict) or str(payload.get('stat','')).upper() != 'OK':
        raise DataError('TWSE 當日逐檔行情尚未公布', 503)
    raw_date = str(payload.get('date') or '')
    if raw_date and raw_date[:8].isdigit() and raw_date[:8] != compact:
        raise DataError('TWSE 指定日期回應不一致', 503)
    tables = payload.get('tables') or []
    if not tables and payload.get('data'):
        tables=[payload]
    stocks = {}
    for table in tables:
        fields = [clean_official_cell(x).replace(' ','') for x in table.get('fields', [])]
        def col(*opts):
            for candidate in opts:
                for index, key in enumerate(fields):
                    if key == candidate:
                        return index
            return None
        code_at, name_at, close_at = col('證券代號'), col('證券名稱'), col('收盤價')
        if code_at is None or name_at is None or close_at is None:
            continue
        open_at, hi_at, lo_at = col('開盤價'), col('最高價'), col('最低價')
        volume_at = col('成交股數')
        change_at, sign_at = col('漲跌價差'), col('漲跌(+/-)', '漲跌符號')
        for record in table.get('data', []):
            if not isinstance(record, list) or max(code_at,name_at,close_at) >= len(record):
                continue
            code=clean_official_cell(record[code_at])
            if not symbol_ok(code): continue
            name=clean_official_cell(record[name_at])
            price=num(record[close_at])
            if not name or price is None or price <= 0: continue
            def get(at): return record[at] if at is not None and at<len(record) else None
            delta=num(clean_official_cell(get(change_at)))
            sign=clean_official_cell(get(sign_at))
            if delta is not None:
                if '-' in sign or '－' in sign: delta=-abs(delta)
                elif '+' in sign or '＋' in sign: delta=abs(delta)
                elif sign not in ('','X','x',''): delta=None
            stocks[code]={
                'code':code,'name':name,'market':'上市',
                'type':'ETF' if code.startswith('00') else '股票',
                'price':price,'change':delta,'open':num(get(open_at)),
                'high':num(get(hi_at)),'low':num(get(lo_at)),
                'volume':num(get(volume_at)), 'date':iso_day,
                'source':'TWSE 官網指定交易日盤後',
                'quality':'official_daily_close'}
    if len(stocks)<100:
        raise DataError('TWSE 當日行情表尚未提供足夠有效資料',503)
    return stocks


def tpex_alternate_closes():
    # TPEx has two official daily quote endpoints. Compare row dates, not retrieval times.
    url='https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes'
    data=fetch_json(url,timeout=13)
    if not isinstance(data,list):
        raise DataError('TPEx 備用每日行情格式不符',502)
    result={}
    for row in data:
        if isinstance(row,dict):
            normalized=normalize_quote(row,'上櫃')
            if normalized and normalized.get('date'):
                result[normalized['code']]=normalized
    if not result: raise DataError('TPEx 備用資料沒有有效日期',502)
    return result


def expected_exchange_session_day():
    now=datetime.now(timezone(timedelta(hours=8)))
    # Taiwan regular trading closes at 13:30. Start checking the official
    # post-close snapshot after 14:00; 15:30 delayed the daily refresh too long.
    return now.date().isoformat() if now.weekday()<5 and (now.hour>14 or (now.hour==14 and now.minute>=0)) else None

def universe(force=False):
    def loader():
        stocks = {}
        errors = []
        for market, url in MARKETS.items():
            try:
                data = fetch_json(url)
                if not isinstance(data, list):
                    raise DataError('股票行情清單不是陣列')
                for row in data:
                    if not isinstance(row, dict): continue
                    s = normalize_quote(row, market)
                    if s: stocks[s['code']] = s
            except Exception as e:
                errors.append(f'{market}：{str(e)[:140]}')
        # Merge only NEWER, confirmed official closing dates, never older or guessed values.
        expected=expected_exchange_session_day()
        if expected:
            listed_max=max((v['date'] for v in stocks.values() if v['market']=='上市' and v.get('date')),default='')
            if listed_max < expected:
                try:
                    daily=cached(('twse-rwd',expected), 240, lambda:twse_rwd_for_day(expected))
                    for code,row in daily.items():
                        old=stocks.get(code)
                        if not old or (row['date'] > (old.get('date') or '')):
                            stocks[code]=row
                except Exception as e:
                    errors.append('上市當日補取：'+str(e)[:130])
            otc_max=max((v['date'] for v in stocks.values() if v['market']=='上櫃' and v.get('date')),default='')
            if otc_max < expected:
                try:
                    daily=cached(('tpex-alt',expected), 240, tpex_alternate_closes)
                    for code,row in daily.items():
                        old=stocks.get(code)
                        if not old or (row.get('date') or '') > (old.get('date') or ''):
                            stocks[code]=row
                except Exception as e:
                    errors.append('上櫃當日補取：'+str(e)[:130])
        # Fallback for the dashboard's focus names: the monthly official daily-K endpoint
        # can publish today's row before the all-market snapshot. Never use a row from
        # another date, and derive change only from the preceding official close.
        if expected:
            focus_codes=('2308','2330','2454','3017','2317','0050')
            stale=[code for code in focus_codes if code in stocks and (stocks[code].get('date') or '') < expected]
            if stale:
                def focus_history(code):
                    rows, _issues = twse_history(code, 1)
                    rows=sorted(rows,key=lambda row:row['time'])
                    today_row=next((row for row in reversed(rows) if row['time']==expected),None)
                    if not today_row: return None
                    previous=next((row for row in reversed(rows) if row['time']<expected),None)
                    return code,today_row,previous
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for future in as_completed({pool.submit(focus_history,code):code for code in stale}):
                        try:
                            found=future.result()
                            if not found: continue
                            code,today_row,previous=found
                            old=stocks.get(code,{})
                            stocks[code]={**old,'code':code,'price':today_row['close'],
                                'change':(today_row['close']-previous['close']) if previous else None,
                                'open':today_row['open'],'high':today_row['high'],'low':today_row['low'],
                                'volume':today_row.get('volume'),'date':expected,
                                'source':'TWSE 官方歷史日 K 當日補充','quality':'official_daily_close'}
                        except Exception as e:
                            errors.append('焦點股當日歷史行情補取：'+str(e)[:100])
        # Merge master company lists. Companies without trades still appear in search, with price=null.
        for market, url in REGISTRIES.items():
            try:
                data = fetch_json(url)
                if not isinstance(data, list): raise DataError('公司基本資料格式錯誤')
                for row in data:
                    code = str(row.get('公司代號') or row.get('SecuritiesCompanyCode') or '').strip()
                    name = str(row.get('公司簡稱') or row.get('CompanyAbbreviation') or row.get('公司名稱') or row.get('CompanyName') or '').strip()
                    if not symbol_ok(code) or not name: continue
                    if code not in stocks:
                        stocks[code] = {'code':code,'name':name,'market':market,'type':'股票',
                            'price':None,'change':None,'open':None,'high':None,'low':None,
                            'volume':None,'date':None,'source':'公司名冊（尚無盤後行情）'}
            except Exception as e:
                errors.append(f'{market}公司名冊：{str(e)[:130]}')
        if not stocks:
            raise DataError('上市、上櫃資料皆無法取得：' + ' / '.join(errors), 503)
        dates={market:max((s['date'] for s in stocks.values() if s['market']==market and s.get('date')),default=None)
               for market in ('上市','上櫃')}
        fresh_hint=expected_exchange_session_day()
        is_lagging=bool(fresh_hint and any(d and d<fresh_hint for d in dates.values()))
        return {'stocks': sorted(stocks.values(), key=lambda x: x['code']), 'total': len(stocks),
                'errors': errors, 'marketDates':dates, 'expectedSessionDate':fresh_hint,
                'isLagging':is_lagging, 'updatedAt':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')}
    if force:
        with LOCK: CACHE.pop('universe',None)
    return cached('universe', 180, loader)


# These official OpenAPI resources are daily closing snapshots, NOT live index or P/E.
# A missing source is intentionally null instead of a fabricated dashboard value.
def twse_recent_index_from_rwd(iso_day):
    compact=iso_day.replace('-','')
    url='https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?'+urlencode({'date':compact,'response':'json'})
    data=fetch_json(url,timeout=13)
    if not isinstance(data,dict) or str(data.get('stat','')).upper()!='OK':
        raise DataError('TWSE 指數指定交易日盤後尚未公布',503)
    fields=[clean_official_cell(field) for field in data.get('fields',[])]
    def col(term):
        return next((i for i,name in enumerate(fields) if term in name),None)
    date_i, index_i, change_i,turn_i=col('日期'),col('發行量加權股價指數'),col('漲跌點數'),col('成交金額')
    if index_i is None or date_i is None: raise DataError('TWSE 指數欄位格式變更',502)
    rows=[]
    for row in data.get('data',[]):
        if not isinstance(row,list) or max(date_i,index_i)>=len(row):continue
        day=iso_date(row[date_i]);value=num(row[index_i])
        if day and value and day<=iso_day:
            delta=num(row[change_i]) if change_i is not None and change_i<len(row) else None
            turn=num(row[turn_i]) if turn_i is not None and turn_i<len(row) else None
            rows.append({'level':value,'change':delta,
                'pct':(delta/(value-delta)*100) if delta is not None and value-delta>0 else None,
                'date':day,'turnoverHundredMillion':round(turn/1e8,2) if turn is not None else None,
                'source':'TWSE FMTQIK 指定交易日盤後','quality':'official_daily_close'})
    if not rows: raise DataError('TWSE FMTQIK 沒有有效交易日行情',503)
    return sorted(rows,key=lambda row:row['date'])[-1]

def market_summary(force=False):
    def loader():
        result = {'index': None, 'turnoverHundredMillion': None,
                  'valuation': {}, 'sources': [], 'errors': []}
        urls = {
            'index': 'https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX',
            'turnover': 'https://openapi.twse.com.tw/v1/exchangeReport/FMTQIK',
            'pe': 'https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL',
        }
        responses = {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {pool.submit(fetch_json, url, timeout=12): key for key,url in urls.items()}
            for task in as_completed(jobs):
                key = jobs[task]
                try:
                    data = task.result()
                    if not isinstance(data, list): raise ValueError('不是陣列格式')
                    responses[key] = data
                except Exception as error:
                    result['errors'].append(key + '：' + str(error)[:100])
        index_rows=[]
        for row in responses.get('index', []):
            if not isinstance(row, dict): continue
            name = str(row.get('指數') or row.get('指數/報酬指數') or '').strip()
            if name not in ('發行量加權股價指數', '發行量加權股價指數(臺灣加權指數)'): continue
            level = num(row.get('收盤指數'))
            day = iso_date(row.get('日期'))
            if level is None or level <= 0 or not day: continue
            move = num(row.get('漲跌點數'))
            sign = str(row.get('漲跌') or row.get('漲跌(+/-)') or '').strip()
            if move is not None:
                if '-' in sign or '－' in sign or '跌' in sign: move=-abs(move)
                elif '+' in sign or '＋' in sign or '漲' in sign: move=abs(move)
                elif not str(row.get('漲跌點數')).strip().startswith(('+','-','－','＋')): move=None
            index_rows.append({'level':level,'change':move,
                'pct':(move/(level-move)*100) if move is not None and level-move>0 else None,
                'date':day,'source':'TWSE 官方加權指數盤後資料','quality':'official_daily_close'})
        if index_rows:
            result['index']=max(index_rows,key=lambda row:row['date'])
            result['sources'].append('TWSE MI_INDEX')
        turnovers=[row for row in responses.get('turnover',[]) if isinstance(row,dict)]
        turnover_rows=[]
        for row in turnovers:
            day=iso_date(row.get('Date'))
            value=num(row.get('TradeValue'))
            if day and value is not None and value>=0: turnover_rows.append((day,value))
        target_day=(result['index'] or {}).get('date')
        matching=[item for item in turnover_rows if not target_day or item[0]==target_day]
        if matching:
            day,value=max(matching,key=lambda item:item[0])
            result['turnoverHundredMillion']=round(value/100_000_000,2)
            result['turnoverDate']=day
            result['sources'].append('TWSE FMTQIK')
        for row in responses.get('pe', []):
            if not isinstance(row, dict): continue
            code=str(row.get('Code') or '').strip()
            if not symbol_ok(code):continue
            val=num(row.get('PEratio'))
            if val is not None and val>0:
                result['valuation'][code] = {'pe': val, 'date': iso_date(row.get('Date')),
                                              'source': 'TWSE 官方本益比（日資料）'}
        if result['valuation']: result['sources'].append('TWSE BWIBBU_ALL')
        today=expected_exchange_session_day()
        if today and (not result['index'] or (result['index'].get('date') or '') < today):
            try:
                fresh=cached(('twse-index-rwd',today),240,lambda:twse_recent_index_from_rwd(today))
                if not result['index'] or fresh['date'] > (result['index'].get('date') or ''):
                    result['index']={k:v for k,v in fresh.items() if k != 'turnoverHundredMillion'}
                    if fresh['turnoverHundredMillion'] is not None:
                        result['turnoverHundredMillion']=fresh['turnoverHundredMillion']
                        result['turnoverDate']=fresh['date']
                    result['sources'].append('TWSE FMTQIK 指定日補取')
            except Exception as e:
                result['errors'].append('加權指數當日補取：'+str(e)[:110])
        return result
    if force:
        with LOCK:
            CACHE.pop('market-summary',None)
            for key in list(CACHE):
                if isinstance(key,tuple) and key and key[0]=='twse-index-rwd': CACHE.pop(key,None)
    return cached('market-summary', 600, loader)


def finmind_candles(code, days, token=''):
    start = (date.today() - timedelta(days=days+12)).isoformat()
    params = {'dataset':'TaiwanStockPrice', 'data_id':code, 'start_date':start}
    if token: params['token'] = token
    uri = 'https://api.finmindtrade.com/api/v4/data?' + urlencode(params)
    data = fetch_json(uri, timeout=17)
    if not isinstance(data, dict) or not isinstance(data.get('data'), list):
        raise DataError(str(data.get('msg','FinMind 回應無資料')) if isinstance(data, dict) else 'FinMind 格式錯誤')
    if data.get('status') not in (None, 200) and data.get('msg') != 'success':
        raise DataError(str(data.get('msg') or data.get('status')))
    rows = []
    for x in data['data']:
        d = iso_date(x.get('date'))
        o, h, l, c = (num(x.get(k)) for k in ('open','max','min','close'))
        if d and all(v is not None and v > 0 for v in (o,h,l,c)) and l <= min(o,c) <= max(o,c) <= h:
            rows.append({'time': d, 'open': o, 'high': h, 'low': l, 'close': c,
                         'volume': num(x.get('Trading_Volume'))})
    return rows


def twse_month(code, year, month):
    # Official TWSE month-by-month history, format in ROC year.
    uri = 'https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?' + urlencode({
        'response':'json','date':f'{year:04d}{month:02d}01','stockNo':code})
    data = fetch_json(uri)
    rows = []
    for item in (data.get('data') or []):
        if not isinstance(item, list) or len(item) < 7: continue
        d = iso_date(item[0]); o=num(item[3]); h=num(item[4]); l=num(item[5]); c=num(item[6]); v=num(item[1])
        if d and all(x is not None and x > 0 for x in (o,h,l,c)) and l<=min(o,c)<=max(o,c)<=h:
            rows.append({'time':d, 'open':o, 'high':h, 'low':l, 'close':c, 'volume':v})
    return rows


def twse_history(code, months):
    now = date.today()
    outputs = []
    errors = []
    def fetch_month(back):
        value = now.year*12 + now.month - 1 - back
        y, m = divmod(value, 12)
        return cached(('twse-month',code,y,m+1), 3600 if back == 0 else 86400*7,
                      lambda: twse_month(code,y,m+1))
    # Parallelizes monthly endpoints; requests limited to 4 concurrent.
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fetch_month,i):i for i in range(months)}
        for future in as_completed(futures):
            try: outputs.extend(future.result())
            except Exception as e: errors.append(str(e)[:130])
    return outputs, errors


def candles(code, window, token=''):
    if not symbol_ok(code): raise DataError('股票代號格式不正確', 400)
    spans = {'5D': 12, '1M': 40, '3M': 108, '6M': 205, '1Y': 390}
    if window not in spans: raise DataError('不支援的時間範圍', 400)
    days = spans[window]
    key = ('candles',code,window, bool(token))
    def loader():
        issues = []
        result = []
        source = None
        market_item = next((x for x in universe()['stocks'] if x['code'] == code), None)
        # Listed history is officially available from TWSE without a FinMind account.
        if market_item and market_item['market'] == '上市':
            result, problems = twse_history(code, min(13, max(1, (days+31)//28)))
            issues.extend(problems[:2])
            if result: source = 'TWSE 官方歷史日 K'
        if not source:
            try:
                result = finmind_candles(code, days, token or FINMIND_TOKEN)
                if len(result) >= 2:
                    source = 'FinMind 日成交歷史'
            except Exception as e:
                issues.append('FinMind：' + str(e)[:130])
        if not source:
            return {'code':code, 'candles':[], 'source':None, 'errors':issues,
                    'message':'無法取得歷史 K 線；上櫃歷史資料可能需要 FinMind 有效存取權限。'}
        unique = {r['time']:r for r in result}
        ordered = sorted(unique.values(),key=lambda x:x['time'])
        ordered = ordered[-({'5D':5,'1M':25,'3M':70,'6M':135,'1Y':265}[window]):]
        return {'code':code,'candles':ordered,'source':source,'errors':issues,
                'asOf':ordered[-1]['time'] if ordered else None}
    return cached(key, 1800, loader)


TAIPEI_TZ = timezone(timedelta(hours=8))

def market_clock():
    now = datetime.now(TAIPEI_TZ)
    mins = now.hour * 60 + now.minute
    return now, now.weekday() < 5 and 540 <= mins <= 810

def intraday_quotes(codes):
    # This endpoint provides a best-effort MIS reference. It is NOT licensed tick-by-tick data.
    codes = list(dict.fromkeys(codes))
    if not 1 <= len(codes) <= 12 or not all(symbol_ok(c) for c in codes):
        raise DataError('僅支援每次 1～12 檔有效股票代號', 400)
    now, is_session = market_clock()
    base = {'quotes': [], 'requested': codes, 'checkedAt': now.isoformat(),
            'status': 'market_closed' if not is_session else 'unavailable',
            'source': 'TWSE MIS 盤中參考（非保證即時）', 'pollIntervalSeconds': 15}
    if not is_session:
        return {**base, 'message': '非平日一般交易時段，使用官方盤後資料'}

    def loader():
        try:
            lookup = {x['code']: x for x in universe()['stocks']}
            channels = [('otc_' if lookup[c]['market'] == '上櫃' else 'tse_') + c + '.tw'
                        for c in codes if c in lookup]
            if not channels:
                return {**base, 'message': '沒有符合條件的股票'}
            url = 'https://mis.twse.com.tw/stock/api/getStockInfo.jsp?' + urlencode({
                'ex_ch': '|'.join(channels), 'json': '1', 'delay': '0'})
            payload = fetch_json(url, timeout=10)
            result = []
            for raw in (payload.get('msgArray') or []):
                code = str(raw.get('c') or '')
                if code not in codes:
                    continue
                try:
                    dt = datetime.strptime(str(raw.get('d')) + ' ' + str(raw.get('t')),
                                           '%Y%m%d %H:%M:%S').replace(tzinfo=TAIPEI_TZ)
                except (ValueError, TypeError):
                    continue
                age = (now - dt).total_seconds()
                value, prev = num(raw.get('z')), num(raw.get('y'))
                if value is None or value <= 0 or age < -10 or age > 120:
                    continue
                result.append({'code': code, 'price': value, 'prevClose': prev,
                               'change': value-prev if prev and prev > 0 else None,
                               'open': num(raw.get('o')), 'high': num(raw.get('h')),
                               'low': num(raw.get('l')), 'asOf': dt.isoformat(),
                               'date': dt.date().isoformat(), 'source': 'TWSE MIS 盤中參考',
                               'quality': 'intraday_reference', 'ageSeconds': round(age)})
            return {**base, 'quotes': result, 'status': 'intraday_reference' if result else 'unavailable',
                    'message': '盤中參考行情' if result else '無足夠新的成交資料，保留官方盤後價格'}
        except (DataError, OSError, KeyError, ValueError):
            return {**base, 'message': '盤中來源暫不可用，保留官方盤後資料'}
    return cached(('intraday', tuple(codes)), 12, loader)

def verify_google_id_token(token):
    if not GOOGLE_CLIENT_ID:
        raise DataError('伺服器未設定 GOOGLE_CLIENT_ID', 503)
    if not token or len(token) > 8192:
        raise DataError('請先使用 Google 帳號登入', 401)
    # For low-volume deployments, validate with Google's tokeninfo endpoint.
    # Production should verify signatures locally using Google's official libraries.
    try:
        info = fetch_json('https://oauth2.googleapis.com/tokeninfo?' + urlencode({'id_token': token}), timeout=10)
    except DataError:
        raise DataError('Google 身分驗證失敗或逾時，請重新登入', 401)
    if (info.get('aud') != GOOGLE_CLIENT_ID or
        str(info.get('email_verified')).lower() != 'true' or
        info.get('iss') not in ('accounts.google.com','https://accounts.google.com') or
        int(info.get('exp',0)) <= time.time()):
        raise DataError('Google 憑證無效或已過期', 401)
    return info

def _supabase_config():
    base = os.environ.get('SUPABASE_URL', '').strip().rstrip('/')
    key = os.environ.get('SUPABASE_SERVICE_ROLE_KEY', '').strip()
    if not base or not key:
        raise DataError('雲端自選股尚未設定資料庫：請在 Render 設定 SUPABASE_URL 與 SUPABASE_SERVICE_ROLE_KEY', 503)
    # Accept either the project root URL or a pasted /rest/v1 URL; avoid /rest/v1/rest/v1.
    base = re.sub(r'/rest/v1/?$', '', base, flags=re.I).rstrip('/')
    if not re.match(r'^https://[a-zA-Z0-9.-]+$', base):
        raise DataError('SUPABASE_URL 格式錯誤：請填 https://<project-ref>.supabase.co，不要附加其他路徑', 503)
    return base, key

def _supabase_request(method, path, payload=None, prefer=None):
    base, key = _supabase_config()
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {
        'apikey': key,
        'Authorization': 'Bearer ' + key,
        'Accept': 'application/json',
    }
    if body is not None:
        headers['Content-Type'] = 'application/json'
    if prefer:
        headers['Prefer'] = prefer
    req = Request(base + '/rest/v1/' + path, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=12) as response:
            raw = response.read(256_000).decode('utf-8', 'replace')
            return json.loads(raw) if raw.strip() else None
    except HTTPError as exc:
        detail = exc.read(1200).decode('utf-8', 'replace')
        # Never return or log the service-role key.
        try:
            parsed = json.loads(detail) if detail else {}
        except ValueError:
            parsed = {}
        code = str(parsed.get('code', '')) if isinstance(parsed, dict) else ''
        if exc.code in (401, 403):
            raise DataError(f'API 權限不足：Supabase 拒絕存取（HTTP {exc.code}）。請檢查 Service Role Key 與資料表權限。', 403)
        if exc.code == 404 and code == 'PGRST205':
            raise DataError('Supabase 資料表不存在或尚未加入 schema cache：請先執行專案內 SUPABASE_SETUP.sql。這不是 API 權限錯誤。', 503)
        if code in ('42501', 'PGRST301'):
            raise DataError('API 權限不足：Supabase Row Level Security 或資料表授權拒絕存取。', 403)
        raise DataError('Supabase 資料庫錯誤：HTTP %s %s' % (exc.code, detail[:350]), 502)
    except (URLError, TimeoutError) as exc:
        raise DataError('雲端自選股資料庫連線失敗：' + str(exc), 503)

def get_cloud_watchlist(google_sub):
    google_sub = str(google_sub or '').strip()
    if not google_sub:
        raise DataError('Google 身分資料缺少 subject，請重新登入', 401)
    query = 'twse_user_watchlists?google_sub=eq.' + quote(google_sub, safe='') + '&select=codes,updated_at'
    rows = _supabase_request('GET', query) or []
    if not rows:
        return {'found': False, 'codes': [], 'updatedAt': None}
    row = rows[0]
    codes = row.get('codes', [])
    if not isinstance(codes, list):
        codes = []
    return {'found': True, 'codes': codes, 'updatedAt': row.get('updated_at')}

def save_cloud_watchlist(user, codes):
    google_sub = str(user.get('sub', '')).strip()
    email = str(user.get('email', '')).strip().lower()
    if not google_sub or not email:
        raise DataError('Google 身分資料不完整，請重新登入', 401)
    cleaned = list(dict.fromkeys(c.strip() for c in codes if isinstance(c, str) and re.fullmatch(r'\d{4,6}', c.strip())))[:200]
    payload = {'google_sub': google_sub, 'email': email, 'codes': cleaned, 'updated_at': datetime.now(timezone.utc).isoformat()}
    _supabase_request('POST', 'twse_user_watchlists?on_conflict=google_sub', payload, 'resolution=merge-duplicates,return=minimal')
    return {'ok': True, 'count': len(cleaned), 'updatedAt': payload['updated_at']}

def finmind_rows(dataset, code, start_days=35):
    if not FINMIND_TOKEN:
        raise DataError('Render 尚未設定 FINMIND_TOKEN，無法同步法人與外資資料', 503)
    start=(date.today()-timedelta(days=start_days)).isoformat()
    params={'dataset':dataset,'start_date':start,'end_date':date.today().isoformat()}
    if code: params['data_id']=code
    uri='https://api.finmindtrade.com/api/v4/data?'+urlencode(params)
    payload=fetch_json(uri, headers={'Authorization':'Bearer '+FINMIND_TOKEN}, timeout=18)
    if not isinstance(payload,dict) or payload.get('msg')!='success' or not isinstance(payload.get('data'),list):
        detail = str(payload.get('msg','FinMind 回傳格式錯誤')) if isinstance(payload,dict) else 'FinMind 回傳格式錯誤'
        lower = detail.lower()
        if any(term in lower for term in ('permission', 'unauthorized', 'forbidden', 'invalid token', 'token invalid', '無權限', '權限不足', '未授權', '訂閱')):
            raise DataError('API 權限不足：FinMind 拒絕此資料集存取。請確認 FINMIND_TOKEN、方案與資料集授權。',403)
        if any(term in lower for term in ('token', 'api key', 'apikey')) and any(term in lower for term in ('invalid','expired','error','錯誤','無效')):
            raise DataError('API 金鑰無效或已到期：請檢查 Render 的 FINMIND_TOKEN。',401)
        raise DataError('FinMind 資料取得失敗：' + detail[:180],502)
    return payload['data']


def _net_for_names(rows, names):
    return sum((num(row.get('buy')) or 0)-(num(row.get('sell')) or 0)
               for row in rows if str(row.get('name') or '') in names)


def stock_chip_snapshot(code):
    code=str(code).strip()
    if not symbol_ok(code): raise DataError('股票代號格式錯誤',400)
    inst=finmind_rows('TaiwanStockInstitutionalInvestorsBuySell',code,45)
    shares=finmind_rows('TaiwanStockShareholding',code,45)
    inst=sorted((r for r in inst if isinstance(r,dict) and iso_date(r.get('date'))),key=lambda r:r['date'])
    shares=sorted((r for r in shares if isinstance(r,dict) and iso_date(r.get('date'))),key=lambda r:r['date'])
    dates=sorted({iso_date(r.get('date')) for r in inst if iso_date(r.get('date'))},reverse=True)
    latest_date=dates[0] if dates else None
    latest=[r for r in inst if iso_date(r.get('date'))==latest_date] if latest_date else []
    foreign_names={'Foreign_Investor'}
    trust_names={'Investment_Trust'}
    dealer_names={'Dealer_self','Dealer_Hedging','Dealer_Self','Dealer_Hedging'}
    def total_for_last_days(names, n):
        selected=set(dates[:n])
        return round(sum(_net_for_names([r for r in inst if iso_date(r.get('date'))==d],names) for d in selected)/1000) if selected else None
    share=shares[-1] if shares else {}
    ratio=num(share.get('ForeignInvestmentSharesRatio'))
    foreign_shares=num(share.get('ForeignInvestmentShares'))
    return {
      'code':code,
      'foreignPct':round(ratio,2) if ratio is not None else None,
      'foreignShares':round(foreign_shares) if foreign_shares is not None else None,
      'foreignDate':iso_date(share.get('date')) if share else None,
      'foreignNetToday':round(_net_for_names(latest,foreign_names)/1000) if latest else None,
      'trustNetToday':round(_net_for_names(latest,trust_names)/1000) if latest else None,
      'dealerNetToday':round(_net_for_names(latest,dealer_names)/1000) if latest else None,
      'foreignNet5d':total_for_last_days(foreign_names,5),
      'foreignNet20d':total_for_last_days(foreign_names,20),
      'trustNet5d':total_for_last_days(trust_names,5),
      'trustNet20d':total_for_last_days(trust_names,20),
      'institutionalDate':latest_date,
      'source':'FinMind TaiwanStockInstitutionalInvestorsBuySell / TaiwanStockShareholding'
    }


def chips_snapshot(codes, force=False):
    clean=list(dict.fromkeys(c for c in codes if symbol_ok(c)))[:12]
    if not clean: raise DataError('請提供有效股票代號',400)
    key=('chips',tuple(sorted(clean)))
    if force:
        with LOCK: CACHE.pop(key,None)
    def loader():
        results={}; errors={}
        with ThreadPoolExecutor(max_workers=min(6,len(clean))) as pool:
            jobs={pool.submit(stock_chip_snapshot,c):c for c in clean}
            for task in as_completed(jobs):
                code=jobs[task]
                try: results[code]=task.result()
                except Exception as exc:
                    message = str(exc)[:220]
                    errors[code] = {'message': message, 'status': getattr(exc, 'status', 502),
                                    'kind': 'permission' if 'API 權限不足' in message else 'unavailable'}
        return {'stocks':results,'errors':errors,'updatedAt':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')}
    return cached(key,900,loader)


def get_cloud_market_report():
    rows=_supabase_request('GET','twse_shared_ai_reports?report_key=eq.market_daily&select=report,generated_at,generated_by') or []
    if not rows: return {'found':False,'report':None,'updatedAt':None}
    row=rows[0]
    report=row.get('report')
    if not isinstance(report,dict): return {'found':False,'report':None,'updatedAt':None}
    return {'found':True,'report':report,'updatedAt':row.get('generated_at'),'generatedBy':row.get('generated_by')}


def save_cloud_market_report(user, report):
    email=str(user.get('email','')).strip().lower()
    if email not in AI_ALLOWED_EMAILS:
        raise DataError('只有已授權管理員可以發布全站 AI 日報',403)
    if not isinstance(report,dict) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(report.get('date',''))):
        raise DataError('AI 日報格式或日期不正確',400)
    encoded=json.dumps(report,ensure_ascii=False,separators=(',',':'))
    if len(encoded)>18000: raise DataError('AI 日報內容過長',400)
    payload={'report_key':'market_daily','report_date':report['date'],'report':report,
             'generated_by':email,'generated_at':datetime.now(timezone.utc).isoformat()}
    _supabase_request('POST','twse_shared_ai_reports?on_conflict=report_key',payload,'resolution=merge-duplicates,return=minimal')
    return {'ok':True,'updatedAt':payload['generated_at'],'date':report['date']}


def ask_gemini_json(prompt, system_prompt):
    if not GEMINI_API_KEY:
        raise DataError('伺服器未設定 GEMINI_API_KEY', 503)
    model = os.environ.get('GEMINI_MODEL','gemini-3.8-flash').strip()
    if not re.fullmatch(r'gemini-[a-z0-9.\-]+', model):
        raise DataError('GEMINI_MODEL 格式錯誤', 500)
    body = json.dumps({'contents':[{'role':'user','parts':[{'text':prompt}]}],
                       'systemInstruction':{'parts':[{'text':system_prompt}]},
                       'generationConfig':{'temperature':0.25,'responseMimeType':'application/json'}},
                      ensure_ascii=False).encode('utf-8')
    last_error = None
    for attempt in range(2):
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
        request = Request(url, data=body, method='POST', headers={
            'Content-Type':'application/json','x-goog-api-key':GEMINI_API_KEY})
        try:
            with urlopen(request, timeout=(48 if attempt == 0 else 30)) as response:
                data = json.loads(response.read(2_000_000).decode('utf-8'))
            candidates = data.get('candidates', [])
            parts = candidates[0].get('content',{}).get('parts',[]) if candidates else []
            content = '\n'.join(str(x.get('text','')) for x in parts).strip()
            if not content:
                raise DataError('AI 未回傳內容，請縮小分析範圍', 502)
            content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content, flags=re.I).strip()
            result = json.loads(content)
            if not isinstance(result, dict):
                raise DataError('AI 回傳格式不是 JSON 物件',502)
            return result
        except HTTPError as e:
            try:
                detail = json.loads(e.read(4096).decode('utf-8','replace')).get('error',{}).get('message','API 拒絕請求')
            except (ValueError, KeyError, AttributeError):
                detail = 'API 拒絕請求'
            last_error = DataError(f'Gemini HTTP {e.code}：{str(detail)[:170]}', 429 if e.code==429 else 502)
            if e.code in (429,500,502,503,504) and attempt==0:
                time.sleep(1.5)
                continue
            raise last_error
        except (TimeoutError, URLError, socket.timeout, OSError):
            last_error = DataError('Gemini API 連線逾時，請重試或選用回應較快的模型', 504)
            if attempt == 0:
                time.sleep(1)
                continue
            raise last_error
        except (ValueError, UnicodeError):
            raise DataError('Gemini 回傳不是有效 JSON，請重試',502)
    raise last_error or DataError('Gemini 生成失敗', 502)

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(BASE), **kw)

    def log_message(self, format, *args):
        # Do not log secrets. URLs contain only code/window; token is POST/body or header.
        print('%s - %s' % (self.address_string(), (format % args).split('?')[0]), flush=True)

    def _cors(self):
        origin = self.headers.get('Origin','').rstrip('/')
        if origin in ALLOWED_ORIGINS:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')

    def do_OPTIONS(self):
        allowed = self.headers.get('Origin','').rstrip('/') in ALLOWED_ORIGINS
        self.send_response(204 if allowed else 403)
        self._cors()
        self.send_header('Content-Length','0')
        self.end_headers()

    def json_reply(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == '/api/quotes':
            args = parse_qs(parsed.query)
            codes = [c.strip() for c in (args.get('codes') or [''])[0].split(',') if c.strip()]
            try: return self.json_reply(200, intraday_quotes(codes))
            except DataError as e: return self.json_reply(e.status, {'error':str(e)})
        if parsed.path == '/api/summary':
            try: return self.json_reply(200, market_summary(force=parse_qs(parsed.query).get('refresh') == ['1']))
            except DataError as error: return self.json_reply(error.status, {'error': str(error)})
            except Exception: return self.json_reply(502, {'error': '大盤統計資料暫不可用'})
        if parsed.path == '/api/diagnostics':
            # Public diagnostic endpoint: date/provenance only, never credentials.
            try:
                market=universe()
                index=market_summary().get('index') or {}
                watches={code:{'date':row.get('date'),'price':row.get('price'),'source':row.get('source')}
                         for row in market['stocks'] for code in ('2330','2308') if row['code']==code}
                return self.json_reply(200, {
                    'marketDates':market['marketDates'],
                    'expectedSessionDate':market.get('expectedSessionDate'),
                    'isLagging':market.get('isLagging'),
                    'index':{'date':index.get('date'),'level':index.get('level'),'source':index.get('source')},
                    'focusStocks':watches,'errors':market.get('errors',[]),
                    'checkedAt':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')})
            except DataError as exc:
                return self.json_reply(exc.status, {'error':str(exc)})
            except Exception:
                return self.json_reply(502, {'error':'行情來源驗證暫不可用'})
        if parsed.path == '/api/chips':
            args=parse_qs(parsed.query)
            codes=[c.strip() for c in (args.get('codes') or [''])[0].split(',') if c.strip()]
            try: return self.json_reply(200,chips_snapshot(codes,force=args.get('refresh')==['1']))
            except DataError as e: return self.json_reply(e.status,{'error':str(e)})
            except Exception: return self.json_reply(502,{'error':'法人與外資資料暫不可用'})
        if parsed.path == '/api/ai/report':
            try:
                credential=self.headers.get('Authorization','')
                if not credential.startswith('Bearer '): return self.json_reply(401,{'error':'請先使用 Google 登入'})
                verify_google_id_token(credential[7:].strip())
                return self.json_reply(200,get_cloud_market_report())
            except DataError as e: return self.json_reply(e.status,{'error':str(e)})
            except Exception: return self.json_reply(502,{'error':'雲端 AI 日報讀取失敗'})
        if parsed.path == '/api/watchlist':
            try:
                credential = self.headers.get('Authorization', '')
                if not credential.startswith('Bearer '):
                    return self.json_reply(401, {'error':'請先使用 Google 登入'})
                user = verify_google_id_token(credential[7:].strip())
                return self.json_reply(200, get_cloud_watchlist(str(user.get('sub', '')).strip()))
            except DataError as e:
                return self.json_reply(e.status, {'error':str(e)})
            except Exception:
                return self.json_reply(502, {'error':'雲端自選股讀取失敗'})
        if parsed.path == '/api/health':
            return self.json_reply(200, {'ok':True, 'backend':'TWSE Pro', 'time':datetime.now().isoformat(timespec='seconds')})
        if parsed.path == '/api/stocks':
            try:
                force=parse_qs(parsed.query).get('refresh') == ['1']
                return self.json_reply(200, universe(force=force))
            except DataError as e: return self.json_reply(e.status, {'error':str(e)})
            except Exception as e: return self.json_reply(502, {'error':str(e)})
        if parsed.path == '/api/candles':
            args = parse_qs(parsed.query)
            code = (args.get('code') or [''])[0].strip()
            window = (args.get('range') or ['3M'])[0]
            try: return self.json_reply(200, candles(code, window))
            except DataError as e: return self.json_reply(e.status, {'error':str(e)})
            except Exception as e: return self.json_reply(502, {'error':str(e)})
        if parsed.path == '/':
            self.path = '/index.html'
        return super().do_GET()

    def do_POST(self):
        parsed = urlsplit(self.path)
        if parsed.path == '/api/watchlist':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if size < 2 or size > 12000:
                    return self.json_reply(400, {'error':'自選股資料格式錯誤'})
                credential = self.headers.get('Authorization', '')
                if not credential.startswith('Bearer '):
                    return self.json_reply(401, {'error':'請先使用 Google 登入'})
                user = verify_google_id_token(credential[7:].strip())
                payload = json.loads(self.rfile.read(size))
                codes = payload.get('codes') if isinstance(payload, dict) else None
                if not isinstance(codes, list) or len(codes) > 200:
                    return self.json_reply(400, {'error':'自選股清單格式錯誤（最多 200 檔）'})
                return self.json_reply(200, save_cloud_watchlist(user, codes))
            except DataError as e:
                return self.json_reply(e.status, {'error':str(e)})
            except (ValueError, TypeError):
                return self.json_reply(400, {'error':'自選股 JSON 格式錯誤'})
            except Exception:
                return self.json_reply(502, {'error':'雲端自選股儲存失敗'})
        if parsed.path == '/api/ai/report':
            try:
                size=int(self.headers.get('Content-Length','0'))
                if size<2 or size>22000: return self.json_reply(400,{'error':'AI 日報內容過長或格式錯誤'})
                credential=self.headers.get('Authorization','')
                if not credential.startswith('Bearer '): return self.json_reply(401,{'error':'請先使用 Google 登入'})
                user=verify_google_id_token(credential[7:].strip())
                payload=json.loads(self.rfile.read(size))
                report=payload.get('report') if isinstance(payload,dict) else None
                return self.json_reply(200,save_cloud_market_report(user,report))
            except DataError as e: return self.json_reply(e.status,{'error':str(e)})
            except (ValueError,TypeError): return self.json_reply(400,{'error':'AI 日報 JSON 格式錯誤'})
            except Exception: return self.json_reply(502,{'error':'雲端 AI 日報儲存失敗'})
        if parsed.path == '/api/ai/generate':
            try:
                size = int(self.headers.get('Content-Length','0'))
                if size < 2 or size > 16000: return self.json_reply(400, {'error':'AI 內容過長或格式錯誤'})
                credential = self.headers.get('Authorization','')
                if not credential.startswith('Bearer '): return self.json_reply(401, {'error':'請先使用 Google 登入'})
                user = verify_google_id_token(credential[7:].strip())
                email = str(user.get('email','')).lower()
                if email not in AI_ALLOWED_EMAILS: return self.json_reply(403, {'error':'AI 生成目前僅開放管理員'})
                with AI_LOCK:
                    now = time.time()
                    if now - AI_LAST_CALL.get(email,0) < 20:
                        return self.json_reply(429, {'error':'AI 請求過於頻繁，請稍候再試'})
                    AI_LAST_CALL[email] = now
                payload = json.loads(self.rfile.read(size))
                prompt, system = payload.get('prompt',''), payload.get('systemPrompt','')
                if not isinstance(prompt,str) or not isinstance(system,str) or not (0<len(prompt)<=11000) or not (0<len(system)<=4000):
                    return self.json_reply(400,{'error':'AI 提示文字格式錯誤'})
                return self.json_reply(200,{'result':ask_gemini_json(prompt,system)})
            except DataError as e: return self.json_reply(e.status, {'error':str(e)})
            except (ValueError,TypeError): return self.json_reply(400,{'error':'JSON 格式錯誤'})
            except Exception: return self.json_reply(502,{'error':'AI 後端發生未預期的錯誤'})
        if parsed.path != '/api/candles':
            return self.json_reply(404, {'error':'未知端點'})
        try:
            size = int(self.headers.get('Content-Length','0'))
            if size <= 0 or size > 8192: return self.json_reply(400, {'error':'請求格式錯誤'})
            payload = json.loads(self.rfile.read(size))
            code = str(payload.get('code','')).strip()
            window = str(payload.get('range','3M'))
            token = ''  # Secret must be read from Render env, never from the public client.
            if len(token) > 2048: return self.json_reply(400, {'error':'Token 過長'})
            # Token is never logged or persisted; cache only by presence, so don't cache authenticated results.
            if token:
                obj = candles_no_cache(code, window, token)
            else:
                obj = candles(code, window)
            return self.json_reply(200, obj)
        except DataError as e: return self.json_reply(e.status, {'error':str(e)})
        except Exception as e: return self.json_reply(502, {'error':str(e)})

def candles_no_cache(code, window, token):
    if not symbol_ok(code) or window not in ('5D','1M','3M','6M','1Y'):
        raise DataError('代號或時間範圍錯誤',400)
    spans = {'5D':12, '1M':40, '3M':108, '6M':205, '1Y':390}
    try:
        rows = finmind_candles(code,spans[window],token)
        if rows:
            rows = sorted({r['time']:r for r in rows}.values(),key=lambda r:r['time'])
            return {'code':code,'candles':rows[-({'5D':5,'1M':25,'3M':70,'6M':135,'1Y':265}[window]):], 'source':'FinMind 日成交歷史', 'asOf':rows[-1]['time']}
    except Exception:
        pass
    return candles(code,window)

# TWSE Pro × TEJ integration: keep TEJ keys server-side and preserve existing routes.
import tej_integration as _twse_tej_integration
_twse_tej_integration.install(globals())

if __name__ == '__main__':
    print(f'\nTWSE Pro 資料服務：http://{HOST}:{PORT}/')
    print('資料來源：TWSE / TPEx / FinMind；TEJ 專業研究需設定 TEJ_API_KEY，並由 TEJ_ALLOWED_EMAILS 控制 Google 帳號授權。')
    print('停止：Ctrl + C\n')
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
