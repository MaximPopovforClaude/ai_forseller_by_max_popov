"""WB repricer. Drafts and browser-confirmed execution have separate routes."""
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import actions, auth, repricer as rp, repricer_apply as execution
from .api_actions import _shop
from .web import conn, current_user
from .wb import WBError, RateLimited

router=APIRouter(prefix="/api/shops/{shop}/repricer")


class Input(BaseModel):
    model_config=ConfigDict(extra="forbid", allow_inf_nan=False)


class Band(Input):
    start: float=Field(alias='from',ge=0)
    to: float=Field(gt=0)
    dir: Literal['up','down','same']
    pct: float=Field(ge=0,le=50)


class Campaign(Input):
    start: date
    end: date
    target: float=Field(default=10,ge=0,le=100)
    margin: float=Field(default=18,ge=0,lt=100)
    floor_pct: float=Field(default=15,gt=0,lt=100)
    over_days: int=Field(default=120,ge=1,le=3650)
    loco_share: float=Field(default=2,gt=0,le=100)
    loco_margin: float=Field(default=8,ge=0,lt=100)
    drr_max: float=Field(default=5,ge=0,le=100)
    curve_min: int=Field(default=100,ge=1,le=100000)
    season: list[float]=Field(default_factory=list,max_length=12)
    bands: list[Band]=Field(default_factory=list,max_length=100)
    keep_promo: bool=True
    follow: bool=False
    merge_glue: bool=False
    upload_id: int|None=Field(default=None,gt=0)
    promo_until: date|None=None

    @model_validator(mode='after')
    def ranges(self):
        if self.start>self.end or self.season and (len(self.season)!=12 or any(not 0<v<=10 for v in self.season)):
            raise ValueError("Проверьте даты и 12 положительных коэффициентов сезонности")
        edge=0
        for band in self.bands:
            if band.start!=edge or band.to<=edge or band.dir=='same' and band.pct:
                raise ValueError("Диапазоны должны идти от нуля по порядку без пропусков")
            edge=band.to
        if bool(self.upload_id)!=bool(self.promo_until):
            raise ValueError("Укажите файл акции и последний день его действия")
        return self


class Item(Input):
    strategy: Literal['growth','profit','orders']
    enabled: bool=True
    control: bool=False
    anchor: int|None=Field(default=None,gt=0,le=100000000)
    min_price: int|None=Field(default=None,gt=0,le=100000000)
    per_day: int=Field(default=1,ge=1,le=1000000)
    ff: int|None=Field(default=None,ge=0)
    inbound: int|None=Field(default=None,ge=0)
    stock_day: date|None=None


class Mark(Input):
    mark: Literal['done','own','skip']
    note: str=Field(default='',max_length=500)
    until_day: date|None=None
    own_price: int|None=Field(default=None,gt=0,le=100000000)


class ManualPrice(Input):
    price: Decimal=Field(ge=1,le=10_000_000,decimal_places=2)
    base: int=Field(gt=0,le=100_000_000)
    discount: int=Field(ge=0,lt=100)


class Consent(Input):
    quote: int=Field(gt=0)
    nonce: UUID
    confirmed: Literal[True]
    nm: int=Field(gt=0)
    base: int=Field(gt=0)
    discount: int=Field(ge=0,lt=100)
    new_base: int=Field(gt=0,le=100000000)
    ack: bool=False
    typed_price: Decimal|None=None


def human(request:Request,u=Depends(current_user)):
    if u.get('_mcp') or request.headers.get('authorization') or request.headers.get('sec-fetch-site')=='cross-site':
        raise HTTPException(403,"Действие доступно пользователю в кабинете")
    return u


def access(c,u,shop,role):
    acc=_shop(c,u,shop,role)
    if not acc or acc['marketplace']!='wb':
        raise HTTPException(404,"Репрайсер работает в магазинах WB")


def product(c,shop,nm):
    if not any(p['nm_id']==nm for p in rp.catalog(c,shop)):
        raise HTTPException(404,"Артикул отсутствует в списке товаров в работе")


@router.get("")
def board(shop:int,u=Depends(current_user),c=Depends(conn)):
    access(c,u,shop,'viewer')
    return {**rp.board(c,shop),'can_edit':not u.get('_mcp') and auth.can(auth.shop_role(c,u,shop),'editor'),
            'why_not':actions.can_write(c,shop,'prices'),'uploads':c.execute(
                'SELECT id,name FROM promo_uploads WHERE account_id=%s ORDER BY id DESC',(shop,)).fetchall()}


@router.put("/campaign")
def campaign(shop:int,body:Campaign,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    if body.upload_id and not c.execute('SELECT 1 FROM promo_uploads WHERE id=%s AND account_id=%s',(body.upload_id,shop)).fetchone():
        raise HTTPException(404,"Файл акции не найден в магазине")
    rp.save_campaign(c,shop,body.model_dump(mode='json',by_alias=True))
    c.commit()
    return {'ok':True}


@router.put("/items/{nm}")
def item(shop:int,nm:int,body:Item,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    product(c,shop,nm)
    if not c.execute("SELECT 1 FROM repricer_campaigns WHERE account_id=%s",(shop,)).fetchone():
        raise HTTPException(409,"Сначала сохраните настройки кампании")
    rp.save_item(c,shop,nm,body.model_dump(mode='json'))
    c.commit()
    return {'ok':True}


@router.post("/refresh")
def refresh(shop:int,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    rp.refresh(c,shop,force=True)
    c.commit()
    return {'ok':True}


@router.get("/items/{nm}/history")
def history(shop:int,nm:int,u=Depends(current_user),c=Depends(conn)):
    access(c,u,shop,'viewer')
    product(c,shop,nm)
    return rp.history(c,shop,nm)


@router.post("/quotes/{qid}/mark")
def mark(shop:int,qid:int,body:Mark,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    c.execute("SELECT revision FROM repricer_campaigns WHERE account_id=%s FOR UPDATE",(shop,))
    item=c.execute("""SELECT nm_id FROM repricer_items WHERE account_id=%s AND quote_id=%s""",(shop,qid)).fetchone()
    if not item: raise HTTPException(409,"Сначала обновите рекомендацию")
    product(c,shop,item['nm_id'])
    if ((body.mark=='skip' and (not body.until_day or body.until_day<=datetime.now(rp.MSK).date() or not body.note.strip()))
            or (body.mark=='own' and not body.own_price)):
        raise HTTPException(400,"Для отсрочки укажите причину и будущую дату, для своей цены укажите сумму")
    c.execute("""INSERT INTO repricer_marks(account_id,nm_id,quote_id,user_id,mark,note,until_day,own_price)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",(shop,item['nm_id'],qid,u['id'],body.mark,body.note,body.until_day,body.own_price))
    rp.invalidate(c,shop)
    c.commit()
    return {'ok':True}


def wb_call(fn,*args):
    try:
        return fn(*args)
    except actions.ActionDenied as e:
        raise HTTPException(409,str(e)) from None
    except (httpx.HTTPError,WBError,RateLimited):
        raise HTTPException(503,"WB не подтвердил данные. Проверьте историю заявки") from None


@router.post("/manual/{nm}/preview")
def manual_preview(shop:int,nm:int,body:ManualPrice,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    return wb_call(execution.manual_preview,c,shop,u['id'],nm,body.price,body.base,body.discount)


@router.post("/quotes/{qid}/preview")
def preview(shop:int,qid:int,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    return wb_call(execution.preview,c,shop,u['id'],qid)


@router.post("/submit")
def submit(shop:int,body:Consent,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    return wb_call(execution.submit,c,shop,u['id'],body)


@router.post("/quotes/{qid}/check")
def check(shop:int,qid:int,u=Depends(human),c=Depends(conn)):
    access(c,u,shop,'editor')
    return wb_call(execution.reconcile,c,shop,qid)
