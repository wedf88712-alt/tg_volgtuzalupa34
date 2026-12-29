"""Volgograd scheduled departures. Network failures never stop the timetable."""
import asyncio
import json
import math
import os
import re
import time
from pathlib import Path
from datetime import date
from collections import OrderedDict, deque

from aiohttp import web, ClientSession, ClientTimeout, ClientError
from bs4 import BeautifulSoup

CITY = 'https://kudikina.ru/vlg/'
RAIL = 'https://volgograd.elektrichki.net/raspisanie/'
CLOCK = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d')
KEY = os.getenv('YANDEX_ROUTING_KEY', '').strip()


def departures(text, key):
    doc = BeautifulSoup(text, 'html.parser')
    rows = []
    if key.startswith('rail/'):
        for tr in doc.select('tr'):
            cells = [x.get_text(' ', strip=True) for x in tr.select('td')]
            col = 1 if key == 'rail/arrival' else 2
            if len(cells) == 5 and CLOCK.fullmatch(cells[col]) and '→' in cells[0]:
                if cells[4].lower() == 'ежедневно':
                    rows.append([cells[0], [cells[col]], ''])
        return rows
    for block in doc.select('.stop-times'):
        row = block.find_parent(class_='row')
        if not row:
            continue
        link = row.select_one('a[href^="/vlg/"]')
        if not link:
            continue
        path = link['href'][5:].split('?')[0]
        if '/' in key:
            name = re.sub(r'^\d+\)\s*', '', link.get_text(' ', strip=True))
        else:
            direction = link.find_next_sibling('span')
            name = link.get_text(' ', strip=True)
            if direction:
                name += ', ' + direction.get_text(' ', strip=True)
            else:
                name = link.get('title') or name
        times = sorted(set(CLOCK.findall(block.get_text(' ', strip=True))))
        if times and name:
            rows.append([name[:170], times, path])
    return rows


from datetime import datetime, timedelta
from statistics import median

WEATHER = 'https://api.open-meteo.com/v1/forecast'
CAMPUS = {'pllenina_a': 8, 'pllenina_b': 8, 'port_saida_a': 10, 'port_saida_b': 10,
          'komsomolskaya_a': 16, 'komsomolskaya_b': 16, 'ulkomsomolskaya_a': 16,
          'ulkomsomolskaya_b': 16, 'zhdv': 22, 'zh_d_vokzal_volgograd_1': 22}
LINE = re.compile(r'(?:tram|trolley|bus)/[a-z0-9_-]+/[A-Z0-9]+')
TRUNKS = ('tram/st/A','tram/st/B','trolley/9/A','trolley/9/B')


def minute(t):
    return int(t[:2])*60 + int(t[3:])


def services(times):
    return sorted(minute(t) + (1440 if minute(t) < 180 else 0) for t in times)


def pairs(stops, i, j):
    # The source supplies stop times, not trip IDs. Match ordered runs,
    # allowing for missing timestamps and shortened journeys.
    start, end = services(stops[i][1]), services(stops[j][1])
    if not start or not end:
        return []
    typical = 0
    for pos in range(i, j):
        a,b = services(stops[pos][1]), services(stops[pos+1][1])
        offsets = [y-x for x,y in zip(a,b) if 0 <= y-x <= 9]
        typical += median(offsets) if offsets else 2
    typical = max(1, round(typical))
    deltas = [y-x for x,y in zip(start,end)]
    if len(start)==len(end) and all(0 <= d <= typical*2+5 for d in deltas) and abs(median(deltas)-typical)<=max(4,typical*.4):
        return [(x,y) for x,y in zip(start,end) if 0<=x<y<1440]
    # Choose the best supported offset near the sum of inter-stop intervals.
    span = min(15, max(3,typical//3))
    lookup = set(end)
    def score(d):
        return sum(t+d in lookup for t in start) - .3*abs(d-typical)
    offset = max(range(max(1,typical-span), typical+span+1),key=score)
    result=[]
    prev=-1
    for t in start:
        near=[v for v in end if v>prev and t<v<1440 and abs(v-t-offset)<=max(2,offset//7)]
        if near:
            prev=min(near,key=lambda v:abs(v-t-offset))
            result.append((t,prev))
    return result


def direct(stops, stop, path, title):
    start=next((i for i,x in enumerate(stops) if x[2]==stop),None)
    if start is None:
        return []
    choices=[]
    for j in range(start+1,len(stops)):
        dest=stops[j][2]
        if dest not in CAMPUS:
            continue
        for depart,arrive in pairs(stops,start,j):
            choices.append(dict(path=path,line=title.split(',')[0],dest=dest,depart=depart,
                                arrive=arrive,foot=CAMPUS[dest],road=arrive-depart if not path.startswith('tram/') else 0))
    return choices


def transfer(stops,stop,path,title,trunk,other,label):
    start=next((i for i,x in enumerate(stops) if x[2]==stop),None)
    if start is None or path==other:
        return []
    hubs={r[2] for r in trunk}
    for j in range(start+1,len(stops)):
        hub=stops[j][2]
        if hub not in hubs or hub in CAMPUS:
            continue
        onward=direct(trunk,hub,other,label)
        if not onward:
            continue
        choices=[]
        for depart,arrival in pairs(stops,start,j):
            options=[x for x in onward if 6<=x['depart']-arrival<=45]
            if not options:
                continue
            best=min(options,key=lambda x:x['arrive']+x['foot'])
            choices.append(dict(best,path=path,line=title.split(',')[0],depart=depart,
                                via=hub,change=best['depart'],second=best['line'],atHub=arrival,
                                road=best['road']+(arrival-depart if not path.startswith('tram/') else 0)))
        if choices:
            return choices
    return []


def rail_trips(rows,station,selected):
    result=[]
    for name,times,_ in rows:
        if selected and selected!=name:
            continue
        for other,arrivals,_ in station:
            if other.split()[0]!=name.split()[0]:
                continue
            for t in times:
                for a in arrivals:
                    if 0<minute(a)-minute(t)<=180:
                        result.append(dict(path='',line=name.split()[0],depart=minute(t),arrive=minute(a),
                                           foot=22,dest='rail/volgograd-1',road=0))
    return result


def mount(app, now, identify, token, report=lambda message: None):
    directory = json.loads(Path(__file__).with_name('transit.json').read_text(encoding='utf-8-sig'))
    payload = web.json_response(dict(entries=directory, routing=bool(KEY))).body
    cache, calls, pending = OrderedDict(), deque(), {}
    clients = deque()
    gate = asyncio.Semaphore(3)

    async def session(app):
        async with ClientSession(timeout=ClientTimeout(total=10)) as client:
            clients.append(client)
            yield
    app.cleanup_ctx.append(session)

    async def index(req):
        return web.Response(body=payload, content_type='application/json')

    async def get_board(url, key):
        async with gate:
            try:
                async with clients[0].get(url, allow_redirects=False) as resp:
                    if resp.status != 200:
                        raise ValueError()
                    raw = await resp.read()
                result = await asyncio.to_thread(departures, raw.decode('utf-8'), key)
            except (ClientError, TimeoutError, ValueError) as exc:
                report("Транспорт · прибытие · " + type(exc).__name__)
                result = []
        cache[url] = (time.monotonic() + (1800 if result else 60), result)
        if len(cache) > 160:
            cache.popitem(last=False)
        return result

    async def board(req):
        key = req.query.get('id', '')
        try:
            day = date.fromisoformat(req.query.get('date', ''))
        except ValueError:
            raise web.HTTPBadRequest(text='Проверь дату')
        if key not in directory or abs((day - now().date()).days) > 60:
            raise web.HTTPBadRequest(text='Проверь остановку и дату')
        if key.startswith('rail/'):
            url = RAIL + key[5:] + '/'
        else:
            direction = '/B' if req.query.get('dir') == 'B' else '/A'
            url = CITY + key + (direction if '/' in key else '') + '?d=' + str(day.isoweekday() % 7)
        result = await fetch(url,key)
        return web.json_response(dict(rows=result, url=url))

    async def fetch(url,key):
        if key=='rail/arrival':
            url+='#arrival'
        if cache.get(url, (0,))[0] > time.monotonic():
            result = cache[url][1]
        else:
            if url not in pending:
                stamp = time.monotonic()
                while calls and calls[0] < stamp - 60:
                    calls.popleft()
                if len(calls) >= 55 or len(pending) >= 10:
                    raise web.HTTPTooManyRequests(text='Много запросов. Повтори через минуту.')
                calls.append(stamp)
                pending[url] = asyncio.create_task(get_board(url, key))
                pending[url].add_done_callback(lambda task: pending.pop(url, None))
            result = await asyncio.shield(pending[url])
        return result

    drives = OrderedDict()
    car_lock = asyncio.Lock()
    async def drive(req):
        stop=req.query.get('id','')
        if stop not in directory or '/' in stop:
            raise web.HTTPBadRequest(text='Выбери городскую остановку')
        async with car_lock:
            if stop in drives and drives[stop][0]>time.monotonic():
                return web.json_response(drives[stop][1])
            try:
                # Locate a public stop using its published route map, never a user's GPS.
                origin=await fetch(CITY+stop+'?d='+str(now().isoweekday()%7),stop)
                routes=list(dict.fromkeys(p.rsplit('/',1)[0] for _,_,p in origin if LINE.fullmatch(p)))
                coords=None
                for route_id in routes[:2]:
                    async with clients[0].get(CITY+route_id+'/map',allow_redirects=False) as r:
                        r.raise_for_status()
                        raw=await r.text()
                    pts=json.loads(raw.split('drawMap(')[1].splitlines()[2].strip().rstrip(','))
                    match=[p for p in pts if p['name']==directory[stop]]
                    if len(match)==1:
                        coords=float(match[0]['lat']),float(match[0]['long'])
                        break
                if not coords or not (47<coords[0]<50 and 42<coords[1]<47):
                    raise ValueError()
                lat,lon=coords
                url=os.getenv('OSRM_CAR_URL','https://routing.openstreetmap.de/routed-car').rstrip('/')
                url+=f'/route/v1/driving/{lon},{lat};44.528339,48.71407?overview=false&steps=false'
                await asyncio.sleep(1.05)
                async with clients[0].get(url,headers={'User-Agent':'VolgogradCampusPlanner/1.0 (+https://github.com/wedf88712-alt/tg_volgtuzalupa34)'},timeout=ClientTimeout(total=6)) as resp:
                    resp.raise_for_status()
                    payload=await resp.json(content_type=None)
                route=payload['routes'][0]
                if max(p['distance'] for p in payload['waypoints'])>500:
                    raise ValueError()
                value=dict(minutes=max(1,math.ceil(route['duration']/60)),km=round(route['distance']/1000,1),point=coords)
                drives[stop]=(time.monotonic()+86400,value)
                if len(drives)>512:
                    drives.popitem(last=False)
                return web.json_response(value)
            except (TimeoutError,ClientError,KeyError,ValueError,TypeError,IndexError):
                raise web.HTTPServiceUnavailable(text='Не удалось построить автомаршрут. Выбери соседнюю остановку или открой карту.')
    app.router.add_get('/api/drive',drive)


    # City-wide score shown by Yandex Maps for Volgograd (region 38).
    traffic_lock = asyncio.Lock()
    traffic_cache = {}

    async def traffic_score(req):
        async with traffic_lock:
            if time.monotonic() >= traffic_cache.get('retry', 0):
                traffic_cache['retry'] = time.monotonic() + 45
                try:
                    async with clients[0].get(
                        'https://api-maps.yandex.ru/services/traffic/v1/info?format=js',
                        timeout=ClientTimeout(total=5), allow_redirects=False,
                    ) as response:
                        if response.status != 200:
                            raise ValueError()
                        data = await response.json(content_type=None)
                    item = next((r for r in data['regions'] if str(r['regionId']) == '38'), None)
                    if item and re.fullmatch(r'(?:[0-9]|10)', str(item.get('level'))):
                        observed = datetime.fromisoformat(item['isotime'])
                        age = time.time() - observed.timestamp()
                        if observed.tzinfo and -90 <= age <= 600:
                            traffic_cache.update(score=int(item['level']), timestamp=observed.timestamp(),
                                                 retry=time.monotonic()+120)
                except (ClientError, TimeoutError, KeyError, ValueError, TypeError, AttributeError) as exc:
                    report("Транспорт · прогноз · " + type(exc).__name__)
        stamp = traffic_cache.get('timestamp', 0)
        if time.time() - stamp > 600:
            raise web.HTTPServiceUnavailable(text='Нет свежего балла пробок')
        return web.json_response(dict(level=traffic_cache['score'], observed=stamp))

    app.router.add_get('/api/traffic', traffic_score)


    wx_lock = asyncio.Lock()
    wx = {}
    async def weather(req):
        async with wx_lock:
            if time.monotonic() >= wx.get('refresh',0):
                fields='temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m'
                params=dict(latitude=48.714,longitude=44.528,current=fields,hourly=fields+',visibility',
                            wind_speed_unit='ms',timezone='Europe/Volgograd',forecast_days=7)
                try:
                    async with clients[0].get(WEATHER, params=params,timeout=ClientTimeout(total=7)) as r:
                        r.raise_for_status()
                        data=await r.json()
                    current=data['current']
                    if not all(isinstance(current.get(k),(float,int)) for k in fields.split(',')):
                        raise ValueError()
                    wx.update(refresh=time.monotonic()+600,current=current,hourly=data['hourly'],stamp=now())
                except (ClientError,TimeoutError,KeyError,ValueError,TypeError) as exc:
                    report('Погода · ' + type(exc).__name__)
                    wx['refresh']=time.monotonic()+90
        if not wx.get('stamp') or now()-wx['stamp']>timedelta(minutes=45):
            raise web.HTTPServiceUnavailable(text='Погода временно недоступна')
        return web.json_response(dict(current=wx['current'],hourly=wx['hourly']))

    async def journey(req):
        stop=req.query.get('id','')
        selected=req.query.get('line','')
        if stop not in directory or ('/' in stop and not stop.startswith('rail/')):
            raise web.HTTPBadRequest(text='Выбери остановку')
        try:
            day=date.fromisoformat(req.query['date'])
            if abs((day-now().date()).days)>60:
                raise ValueError()
        except (ValueError,KeyError):
            raise web.HTTPBadRequest(text='Проверь дату')
        def city(key):
            return fetch(CITY+key+'?d='+str(day.isoweekday()%7),key)
        if stop.startswith('rail/'):
            if stop=='rail/volgograd-1':
                return web.json_response(dict(walk=22))
            rows,station=await asyncio.gather(fetch(RAIL+stop[5:]+'/',stop),fetch(RAIL+'volgograd-1/','rail/arrival'))
            return web.json_response(dict(options=rail_trips(rows,station,selected)))
        if stop in CAMPUS and not selected:
            return web.json_response(dict(walk=CAMPUS[stop]))
        origin=await city(stop)
        routes={p:n for n,_,p in origin if LINE.fullmatch(p) and (not selected or selected==n)}
        if not routes:
            return web.json_response(dict(options=[]))
        if not selected and len(routes)>3:
            central=await asyncio.gather(city('pllenina_a'),city('pllenina_b'))
            links={p for side in central for _,_,p in side}
        else:
            links=set()
        paths=sorted(routes,key=lambda p:(p not in links,p not in TRUNKS))[:4]
        lines=await asyncio.gather(*(city(p) for p in paths))
        options=[]
        for path,rows in zip(paths,lines):
            options.extend(direct(rows,stop,path,routes[path]))
        if not options:
            trunks=await asyncio.gather(*(city(p) for p in TRUNKS))
            for path,rows in zip(paths,lines):
                for other,trunk in zip(TRUNKS,trunks):
                    label='СТ' if other.startswith('tram') else 'Троллейбус 9'
                    options.extend(transfer(rows,stop,path,routes[path],trunk,other,label))
        return web.json_response(dict(options=options))

    app.router.add_get('/api/weather',weather)
    app.router.add_get('/api/journey',journey)

    async def delay(data):
        stop,path,dest=data.get('stop'),data.get('path'),data.get('dest')
        if not isinstance(path,str) or not LINE.fullmatch(path) or path.rsplit('/',1)[0] not in directory:
            raise ValueError()
        if not isinstance(stop,str) or stop not in directory or not isinstance(dest,str) or dest not in CAMPUS:
            raise ValueError()
        moment=datetime.fromisoformat(data['when']).replace(tzinfo=now().tzinfo)
        if not -600 <= (moment-now()).total_seconds() <= 7*86400:
            raise ValueError()
        async with clients[0].get(CITY+path.rsplit('/',1)[0]+'/map',allow_redirects=False) as resp:
            resp.raise_for_status()
            raw=await resp.text()
        points=json.loads(raw.split('drawMap(')[1].splitlines()[2].strip().rstrip(','))
        def point(key):
            pts=[p for p in points if p['name']==directory[key]]
            if len(pts)!=1:
                raise ValueError()
            return f"{float(pts[0]['lat'])},{float(pts[0]['long'])}"
        pair=point(stop)+'|'+point(dest)
        async def duration(empty):
            params=dict(apikey=KEY,waypoints=pair,mode='driving')
            if empty:
                params['traffic']='disabled'
            else:
                params['departure_time']=max(int(time.time()),int(moment.timestamp()))
            async with clients[0].get('https://api.routing.yandex.net/v2/route',params=params,allow_redirects=False) as r:
                r.raise_for_status()
                obj=await r.json()
            legs=obj['route']['legs']
            if not legs or any(l['status']!='OK' for l in legs):
                raise ValueError()
            return sum(step['duration'] for l in legs for step in l['steps']),obj.get('traffic_type')
        (busy,source),(free,_)=await asyncio.gather(duration(False),duration(True))
        if min(busy,free)<=0 or source not in ('realtime','forecast'):
            raise ValueError()
        return web.json_response(dict(extra=max(0,math.ceil((busy-free)/60)),source=source))

    limits = {}
    async def route(req):
        if not KEY:
            raise web.HTTPServiceUnavailable(text='Авторасчёт пока недоступен')
        data = await req.json()
        if not isinstance(data, dict) or not isinstance(data.get('auth'), str):
            raise web.HTTPBadRequest()
        uid = identify(data['auth'], token)
        stamp = time.monotonic()
        if stamp < limits.get(uid,0):
            raise web.HTTPTooManyRequests(text='Подожди минуту перед повторным расчётом')
        if data.get('mode')=='car':
            stop=data.get('stop')
            if not isinstance(stop,str) or stop not in drives:
                raise web.HTTPBadRequest()
            data['lat'],data['lon']=drives[stop][1]['point']
        if data.get('mode')=='delay':
            limits[uid]=stamp+60
            try:
                return await delay(data)
            except (ClientError,TimeoutError,KeyError,ValueError,TypeError,IndexError,OverflowError):
                raise web.HTTPBadGateway(text='Нет прогноза пробок')
        try:
            lat, lon = round(float(data['lat']), 4), round(float(data['lon']), 4)
            if not (48.2 <= lat <= 49.2 and 43.8 <= lon <= 45.2):
                raise ValueError()
        except (ValueError, KeyError, TypeError, OverflowError):
            raise web.HTTPBadRequest(text='Выбери точку в Волгограде или рядом')
        stamp = time.monotonic()
        if stamp < limits.get(uid, 0):
            raise web.HTTPTooManyRequests(text='Подожди минуту перед повторным расчётом')
        limits[uid] = stamp + 60
        params = dict(apikey=KEY, waypoints=f'{lat},{lon}|48.71407,44.528339',
                      mode='transit' if data.get('mode') == 'transit' else 'driving')
        try:
            if data.get('mode')=='car':
                when=datetime.fromisoformat(data['when']).replace(tzinfo=now().tzinfo)
                if when>now():
                    params['departure_time']=int(when.timestamp())
            async with clients[0].get('https://api.routing.yandex.net/v2/route', params=params, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError()
                value = await response.json()
            legs = value['route']['legs']
            seconds = sum(step['duration'] for leg in legs for step in leg['steps'])
            if seconds <= 0 or any(leg['status'] != 'OK' for leg in legs):
                raise ValueError()
            return web.json_response(dict(minutes=math.ceil(seconds/60), traffic=value.get('traffic_type')))
        except (TimeoutError, ClientError, KeyError, TypeError, ValueError):
            raise web.HTTPBadGateway(text='Нет прогноза. Проверь карту.')

    app.router.add_get('/api/transport', index)
    app.router.add_get('/api/board', board)
    app.router.add_post('/api/route', route)

