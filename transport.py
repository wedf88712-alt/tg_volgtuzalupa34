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
            if len(cells) == 5 and CLOCK.fullmatch(cells[2]) and '→' in cells[0]:
                if cells[4].lower() == 'ежедневно':
                    rows.append([cells[0], [cells[2]], ''])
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


def mount(app, now, identify, token):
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
            except (ClientError, TimeoutError, ValueError):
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
        return web.json_response(dict(rows=result, url=url))

    limits = {}
    async def route(req):
        if not KEY:
            raise web.HTTPServiceUnavailable(text='Авторасчёт пока недоступен')
        data = await req.json()
        if not isinstance(data, dict) or not isinstance(data.get('auth'), str):
            raise web.HTTPBadRequest()
        uid = identify(data['auth'], token)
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
            raise web.HTTPBadGateway(text='Нет прогноза. Укажи время в пути вручную.')

    app.router.add_get('/api/transport', index)
    app.router.add_get('/api/board', board)
    app.router.add_post('/api/route', route)

