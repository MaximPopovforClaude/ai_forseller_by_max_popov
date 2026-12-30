"""Датированные упаковки из полных архивных каталогов явно связанного WB-магазина."""
import gzip
import json
import re
import zlib
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from itertools import chain, tee
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo
from psycopg.types.json import Jsonb
from .config import DATA, RAW_ARCHIVE

LINKS = DATA / 'detmir-packages'
MOSCOW = ZoneInfo('Europe/Moscow')
WB_SNAPSHOTS = """wb_packages AS MATERIALIZED (
    SELECT * FROM jsonb_to_recordset(%(wb_packages)s)
        AS s(observed date, first_day date, last_day date, codes jsonb)
)"""


def _positive(value):
    if type(value) in (float, int) and isfinite(value) and 0 < value < 10**8:
        return value


@lru_cache(maxsize=256)
def _page(path, size, modified):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        packet = json.load(stream)
    request = packet['request']
    settings = request['body']['settings']
    if (request['path'] != '/content/v2/get/cards/list' or request['method'] != 'POST'
            or settings.get('filter') != {'withPhoto': -1}
            or set(settings) - {'filter','cursor','sort'} or settings.get('sort') != {'ascending': False}):
        return None
    cursor = settings['cursor']
    limit = cursor['limit']
    if not isinstance(limit, int) or limit < 1 or set(cursor) - {'limit','updatedAt','nmID'}:
        return None
    data = packet['response']
    cards = data['cards']
    if not isinstance(cards,list) or data['cursor']['total'] != len(cards) or len(cards) > limit:
        return None
    observed = datetime.fromisoformat(packet['fetched_at'])
    if observed.tzinfo is None:
        return None
    rows = []
    for card in cards:
        nm = int(card['nmID'])
        codes = {code.strip() for variant in card['sizes'] for code in variant.get('skus',[])
                 if isinstance(code,str) and code.strip()}
        d = card.get('dimensions') or {}
        edges = [_positive(d.get(k)) for k in ('length','width','height')]
        rows.append((nm,codes,{'id':nm,'kg':_positive(d.get('weightBrutto')),
                               'cm':edges if d.get('isValid') is not False and all(edges) else None}))
    def key(c):
        return (c.get('updatedAt'),c.get('nmID'))
    return (observed,key(cursor),key(data['cursor']),limit,len(cards)<limit,rows)


def _complete_catalog(files):
                                                                             
    collected = {}
    expected = None
    finished = None
    for path in files:
        stat = path.stat()
        page = _page(path,stat.st_size,stat.st_mtime_ns)
        if page is None:
            return None
        observed, before, after, limit, last, rows = page
        if finished is None:
            if not last:
                return None
            finished = observed
        elif last or (after,limit) != expected or observed > finished:
            return None
        for nm,codes,package in rows:
            if nm in collected:
                return None
            collected[nm] = (codes,package)
        if before == (None,None):
            return finished.astimezone(MOSCOW).date(), collected
        if None in before:
            return None
        expected = (before,limit)
    return None


def _snapshots(folder, since, start, end, wanted):
    dates = sorted((p for p in folder.glob('????-??-??')
                    if str(since-timedelta(days=1)) <= p.name <= str(end)), reverse=True)
    files = (path for dated in dates for path in sorted(dated.glob('[0-9][0-9][0-9][0-9][0-9][0-9]_*.json.gz'), reverse=True))
    result = []
    until = end
    while (path := next(files,None)) is not None:
                                                                                                      
        stamp = datetime.strptime(path.parent.name+path.name[:6],'%Y-%m-%d%H%M%S').replace(tzinfo=timezone.utc)
        if stamp.astimezone(MOSCOW).date() > until:
            continue
        try:
            files, tail = tee(files)
            snapshot = _complete_catalog(chain((path,),tail))
        except (OSError, EOFError, ValueError, KeyError, TypeError, zlib.error):
                                                                                 
            continue
        if snapshot is None:
            continue
        observed, cards = snapshot
        if observed > until:
            continue
        first = max(observed,since)
        if first > until:
            break
        codes = {}
        for barcodes,package in cards.values():
            for barcode in wanted.intersection(barcodes):
                codes[barcode] = None if barcode in codes else package
        result.append(dict(observed=str(observed),first_day=str(first),last_day=str(until),codes=codes))
        if first <= start:
            break
        until = first-timedelta(days=1)
    return result


def package_args(c, args):
    shop = int(args['shop'])
    folder = LINKS / str(shop)
    result = []
    if folder.is_dir():
        target = c.execute("SELECT workspace_id FROM accounts WHERE id=%s AND marketplace='detmir'",(shop,)).fetchone()
        link = folder / str(target['workspace_id']) / 'source.json' if target else None
        if link and link.is_file():
            spec = json.loads(link.read_text())
            source = c.execute("""SELECT name FROM accounts WHERE id=%s AND workspace_id=%s AND name=%s
                AND marketplace='wb' AND archived_at IS NULL""",
                (spec['shop'],target['workspace_id'],spec['name'])).fetchone()
            since = date.fromisoformat(spec['from'])
            if source and re.fullmatch(r'wb[0-9]+(?:_ws[0-9]+)?',source['name']) and args['end'] >= since:
                items = c.execute("""SELECT DISTINCT barcodes FROM dm_products WHERE account_id=%s
                    AND (%s::bigint[] IS NULL OR product_id=ANY(%s)) AND barcodes IS NOT NULL""",
                    (shop,args.get('ids'),args.get('ids'))).fetchall()
                wanted = {code.strip() for item in items for code in item['barcodes'].split(',') if code.strip()}
                if wanted:
                    result = _snapshots(RAW_ARCHIVE/source['name']/'content_content_v2_get_cards_list',
                                        since,max(args['start'],since),args['end'],wanted)
    return {**args,'wb_packages':Jsonb(result)}
