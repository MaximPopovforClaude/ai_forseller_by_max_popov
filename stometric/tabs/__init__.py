"""Вкладки сервиса = листы таблицы STOMETRIC. Каждая вкладка: функция (c, shop_id, f) → {"columns": [...], "rows": [...], "chart": ...}.

f — фильтры из запроса: date_from, date_to (date), nm_ids (list[int]).
columns: [{"field","title","type": "text|int|money|pct|date"}]. Цифры считает SQL/Python, фронт только показывает.
"""

from . import basic, jam, manage, ozads, ozon, wbads, ym

from . import detmir, detmir_fbo as fbo, detmir_tables as dm

DM_TABS = [("dm_products","Товары и цены","Детский мир",detmir.products),
           ("dm_files","Загрузка файлов","Детский мир",detmir.files),
           ("dm_stock","Остатки по дням FBO","Детский мир",dm.stock_fbo),
           ("dm_stock_fbs","Остатки по дням FBS","Детский мир",dm.stock_fbs),
           ("dm_order_days","Заказы по дням","Оценка FBO",dm.orders),
           ("dm_cost","Себестоимость","Настройки",dm.costs),
           ("dm_online_price","Онлайн цена","Детский мир",dm.prices),
           ("dm_shipments","Поставки · FBO","Детский мир",detmir.shipments),
           ("dm_orders","Заказы по артикулам · FBS","Детский мир",detmir.orders),
           ("dm_fbo_units","Заказы по товарам, шт.","Оценка FBO",fbo.units),
           ("dm_fbo_amount","Заказы по товарам, ₽","Оценка FBO",fbo.rubles),
           ("dm_fbo_profit","Оперативная прибыль","Оценка FBO",fbo.profit),
           ("dm_fbo_days","Дашборд по дням","Оценка FBO",fbo.dashboard),
           ("dm_fbo_sku_days","Дашборд по дням по артикулу","Оценка FBO",fbo.sku_dashboard),
           ("dm_actions","Действия по артикулам","Оценка FBO",fbo.actions)]


TABS = [
                                                     
    ("home", "Главная", "Магазин", basic.home),
    ("news", "📰 Лента новостей", "Магазин", manage.news),
    ("dash5", "5#Дашборд", "Дашборды", basic.dash5),
    ("dash_nm", "6#ДашбордПоАртикулу", "Дашборды", basic.dash_nm),
    ("dash_nm_days", "6#ДашбордПоАртикулуДни", "Дашборды", basic.dash_nm_days),
    ("dash_nm_months", "ДашбордПоАртикулу Месяцы", "Дашборды", basic.dash_nm_months),
    ("dash_group", "2#ДашбордПоГруппеАртикулов", "Дашборды", basic.dash_group),
    ("by_days", "4#ДашбордПоДням", "Дашборды", basic.by_days),
    ("by_months", "Дашборд по месяцам", "Дашборды", basic.by_months),
    ("svodwb", "2#СводнаяПоАртикуламWB", "Сводные", basic.svodwb),
    ("svod", "СводнаяПоАртикулам", "Сводные", basic.svod),
    ("abc", "Сводная#ABC#ОперативныеДанные", "Сводные", basic.abc),
    ("pnl_real_w", "5#PnL#РеализацияПонедельно", "PnL", basic.pnl_real_week),
    ("pnl_real_m", "5#PnL#РеализацияПомесячно", "PnL", basic.pnl_real_month),
    ("pnl_tax_compare", "Сравнение СНО", "PnL", basic.pnl_tax_compare),
    ("pnl_month", "PnL#РасчетОперативноПомесячно", "PnL", basic.pnl_month),
    ("no_cost", "PnL#ТоварыБезСебестоимости", "PnL", basic.no_cost),
    ("pnl_week", "PnL#РасчетОперативноПонедельно", "PnL", basic.pnl_week),
    ("pnl_nm", "PnL#ПоАртикулам", "PnL", basic.pnl_nm),                                      
    ("fin_sku", "Финотчёт по SKU", "PnL", basic.fin_sku),                                
    ("opiu_wb", "ОПиУ", "PnL", basic.opiu_wb),                                
    ("pnl_alt_m", "АльтPnL#ПоМесяцам", "Альтернативный PNL", basic.pnl_alt_month),                                            
    ("pnl_alt_nm", "АльтPnL#ПоАртикулам", "Альтернативный PNL", basic.pnl_alt_nm),
    ("pnl_alt_nm_m", "АльтPnL#ПоАртикуламПоМесяцам", "Альтернативный PNL", basic.pnl_alt_nm_month),
    ("ads_kw", "Реклама: кампании и ключи", "Реклама", wbads.ads_campaigns),
    ("ads_keys", "Ключи РК", "Реклама", wbads.ads_keys),
    ("ads_assoc", "Ассоциированные конверсии РК", "Реклама", wbads.ads_assoc),
    ("ads", "1#СводнаяПоРекламе", "Реклама", basic.ads_summary),
    ("ads_conv", "РекламаКонверсииПонедельно", "Реклама", basic.ads_conv_week),
    ("jam", "Джем", "Джем", jam.jam_tab),
    ("jam_deep", "Джем глубокий", "Джем", jam.deep_tab),
    ("query_heatmap", "Тепловая карта запросов", "Джем", manage.query_heatmap),
    ("seo", "SEO за 5 минут", "Джем", manage.seo),                                                                                                           
    ("orders_daily", "ЗаказыПоДням", "Заказы", basic.orders_daily),
    ("orders_hours", "ДашбордЗаказыПоЧасамПоАртикулу", "Заказы", basic.orders_hours),
    ("spp", "СПП по предметам · дни", "Заказы", basic.spp_subject),
    ("spp_hours", "СПП по предметам · часы", "Заказы", basic.spp_hours),
    ("logistics_week", "ЛогистикаПонедельно", "Склады", basic.logistics_week),
    ("stock_plan", "3#ОстаткиРегионСклады", "Склады", basic.stock_plan),
    ("stocks_wh", "2#ОстаткиПоСкладам", "Склады", basic.stocks_by_wh),
    ("fbs", "1#FBS#ОборачиваемостьПоОкругам", "Склады", basic.fbs_turnover),
    ("stocks", "БД#ОстаткиТекущиеПоСкладам", "Склады", basic.stocks_current),
    ("mgr_actions", "ДействияПоАртикулам", "Управление", manage.actions),
    ("mgr_prices", "ОнлайнЦена", "Управление", manage.prices),
    ("item_rating", "Оценки товаров", "Управление", manage.item_rating),                                           
    ("changes", "ЖурналИзмененийКарточек", "Управление", manage.changes),
    ("competitors", "Конкуренты", "Управление", manage.competitors),
    ("comp_monitor", "МониторингКонкурентов", "Управление", manage.comp_monitor),
    ("insights", "ИИ-разбор", "Управление", manage.insights),
    ("photo_funnel", "Фотоворонка", "Управление", manage.photo_funnel),
    ("entry_points", "Точки входа", "Управление", manage.entry_points),                                                        
    ("planning", "Планирование", "Планирование", manage.planning),
    ("unit_wb", "UNIT-экономика", "Управление", basic.unit_wb),                               
    ("rnp", "РНП", "Магазин", manage.rnp),
    ("checklist", "Чек-лист", "Управление", manage.checklist),                                              
    ("checklist_svod", "Сводный чек-лист (ABC)", "Управление", manage.checklist_summary),                 
    ("hypotheses", "Гипотезы", "Управление", manage.hypotheses),                  
    ("ext_costs", "Внешние расходы и раздачи", "Управление", manage.ext_costs),
    ("promo", "Расчёт акций", "Управление", manage.promo),                                                                                                 
    ("mrc", "Контроль МРЦ", "Управление", manage.mrc),
    ("shelves", "Полки", "Управление", manage.shelves),                                                                                                                      
    ("settings", "Настройки магазина (СНО)", "Настройки", basic.settings),
    ("exclusions", "Артикулы в работе", "Настройки", manage.exclusions),
    ("staff", "Менеджеры", "Настройки", manage.staff),
    ("cost", "Себестоимость", "Настройки", basic.cost_tab),
    ("status", "СтатусОбновления", "Служебные", basic.update_status),
                                                                        
    ("nomenclature", "БД#Номенклатура", "Данные", basic.nomenclature),
    ("prices_now", "Сайт#ТекущиеЦеныОстатки", "Данные", basic.prices_now),
                                                                                                                                                         
    ("real_week", "БД#РеализацияПонедельно", "Данные", basic.real_week_tab),
]
                                                                                        
OZ_TABS = [
    ("home", "Главная", "Магазин", basic.home),                                                   
    ("news", "📰 Лента новостей", "Магазин", manage.news),
    ("oz_dash", "3#Дашборд", "Дашборды", ozon.dash),
    ("rnp", "РНП", "Магазин", manage.rnp),                                                                                 
    ("oz_svod", "2#СводнаяПоАртикулам", "Сводные", ozon.svod),
    ("oz_stocks", "FBO#ТекущиеОстаткиПоКластерам", "Склады", ozon.stocks),
    ("oz_ads_kw", "Реклама: кампании и фразы", "Реклама", ozads.oz_campaigns),
    ("oz_ad_items", "Товары РК", "Реклама", ozads.oz_ad_items),
    ("oz_ad_phrases", "Фразы РК с расходом", "Реклама", ozads.oz_ad_phrases),
    ("oz_ads", "Реклама#Кампании", "Реклама", ozon.ads),
    ("oz_accruals", "БД#Начисления", "Финансы", ozon.accruals),
                                                
    ("mgr_actions", "ДействияПоАртикулам", "Управление", manage.actions),
    ("mgr_prices", "ОнлайнЦена", "Управление", manage.prices),
    ("changes", "ЖурналИзмененийКарточек", "Управление", manage.changes),
    ("settings", "Настройки магазина (СНО)", "Настройки", basic.settings),
    ("oz_cost", "Себестоимость", "Настройки", ozon.cost_tab),
    ("staff", "Менеджеры", "Настройки", manage.staff),
    ("status", "СтатусОбновления", "Служебные", basic.update_status),
    ("oz_products", "БД#Номенклатура", "Данные", ozon.products),
                                                                                         
    ("v2_day", "По дням", "Управление", ozon.v2_day),
    ("v2_week", "По неделям", "Управление", ozon.v2_week),
    ("v2_month", "По месяцам", "Управление", ozon.v2_month),
    ("v2_unit", "Юнитка", "Управление", ozon.v2_unit),
    ("v2_opiu", "ОПИУ", "Управление", ozon.v2_opiu),
    ("v2_turnover", "Оборачиваемость", "Управление", ozon.v2_turnover),
    ("v2_stocks", "Остатки", "Управление", ozon.v2_stocks_days),
    ("v2_campaigns", "РК", "Управление", ozon.v2_campaigns),
    ("v2_phrases", "Фразы РК", "Управление", ozon.v2_phrases),
    ("v2_queries", "Продажи по запросам", "Управление", ozon.v2_queries),
    ("v2_check", "Чек-лист", "Управление", ozon.v2_check),
]
YM_TABS = [                                                          
    ("home", "Главная", "Магазин", basic.home),                                        
    ("ym_dash5", "5#Дашборд", "Дашборды", ym.dash5),
    ("ym_dash", "Дашборд по дням", "Дашборды", ym.dash),
    ("ym_dash_nm", "Дашборд по артикулу", "Дашборды", ym.dash_nm),
    ("rnp", "РНП", "Магазин", manage.rnp),                                                        
    ("ym_svod", "2#СводнаяПоАртикулам", "Сводные", ym.svod),
    ("ym_abc", "Сводная#ABC#ОперативныеДанные", "Сводные", ym.abc),
    ("ym_fin_sku", "Финотчёт по SKU", "PnL", ym.fin_sku),
    ("ym_ads", "Реклама (буст продаж)", "Реклама", ym.ads),
    ("ym_stocks", "Остатки по складам", "Склады", ym.stocks),
    ("settings", "Настройки магазина (СНО)", "Настройки", basic.settings),
    ("ym_cost", "Себестоимость", "Настройки", ym.cost_tab),
    ("status", "СтатусОбновления", "Служебные", basic.update_status),
    ("ym_products", "БД#Номенклатура", "Данные", ym.products),
    ("ym_orders", "БД#Заказы", "Данные", ym.orders),
]
BY_KEY = {t[0]: t for t in TABS + OZ_TABS + YM_TABS + DM_TABS}


def tabs_for(mp: str) -> list:
    if mp == "detmir":
        return DM_TABS
    return OZ_TABS if mp == "ozon" else YM_TABS if mp == "ym" else TABS
