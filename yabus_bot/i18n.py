"""Traditional Chinese (default) and English strings.

Responses follow the user's Discord client language: English for ``en-*``,
Traditional Chinese otherwise. Slash commands are defined in English;
:class:`CommandTranslator` gives Discord their Chinese names, options and
descriptions, so a Chinese client shows ``/公車 路線`` for ``/bus route``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import discord
from discord import app_commands

ZH = "zh-TW"
EN = "en"


def lang(locale: discord.Locale | str | None) -> str:
    value = str(locale.value if isinstance(locale, discord.Locale) else locale or "")
    return EN if value.lower().startswith("en") else ZH


STRINGS: dict[str, dict[str, str]] = {
    # generic
    "error.generic": {ZH: "發生錯誤，請稍後再試。", EN: "Something went wrong. Please try again later."},
    "error.unreachable": {ZH: "目前無法連線到 YABus 伺服器，請稍後再試。", EN: "Cannot reach the YABus server right now. Please try again later."},
    "error.rate_limited": {ZH: "查詢太頻繁了，請稍等一下再試。", EN: "Too many requests. Please wait a moment."},
    "error.primary_unavailable": {
        ZH: "YABus 帳號服務暫時無法使用（伺服器維護或故障中）。公開的路線與到站查詢仍可使用。",
        EN: "YABus account features are temporarily unavailable. Public route and arrival lookups still work.",
    },
    "error.not_linked": {
        ZH: "你還沒有連結 YABus 帳號。使用 {/yabus link} 連結後即可使用收藏、提醒與乘車追蹤。",
        EN: "Your YABus account is not linked yet. Run {/yabus link} to use favorites, reminders and trip tracking.",
    },
    "error.account_disabled": {
        ZH: "這個 Bot 沒有設定 YABus 服務權杖，帳號功能已停用。",
        EN: "This bot has no YABus service token configured, so account features are disabled.",
    },
    "error.route_not_found": {ZH: "找不到這條路線，可能已經停駛或改號了。", EN: "Route not found. It may have been discontinued or renumbered."},
    "error.stop_not_found": {ZH: "這條路線已經沒有這個站牌了。", EN: "This route no longer has that stop."},
    "error.not_your_view": {ZH: "這不是你的查詢，請自己執行指令。", EN: "This isn't your lookup. Run the command yourself."},
    "common.open_app": {ZH: "在 YABus 開啟", EN: "Open in YABus"},
    "common.refresh": {ZH: "重新整理", EN: "Refresh"},
    "common.switch_direction": {ZH: "切換方向", EN: "Switch direction"},
    "common.page": {ZH: "第 {page}/{pages} 頁", EN: "Page {page}/{pages}"},
    "common.none": {ZH: "沒有資料", EN: "No data"},
    "common.cancel": {ZH: "取消", EN: "Cancel"},
    "common.cancelled": {ZH: "已取消。", EN: "Cancelled."},
    "common.timed_out": {ZH: "等了一段時間沒有選擇，已取消。", EN: "Nothing was chosen, so this was cancelled."},
    "common.live_off": {ZH: "自動更新", EN: "Auto-update"},
    "common.live_on": {ZH: "自動更新中", EN: "Auto-updating"},
    # looking things up
    "search.route_title": {ZH: "查路線", EN: "Find a route"},
    "search.route": {ZH: "路線號碼或名稱", EN: "Route number or name"},
    "search.route_hint": {ZH: "例如 307、藍1、1815", EN: "e.g. 307, 藍1, 1815"},
    "search.stop_title": {ZH: "查站牌", EN: "Find a stop"},
    "search.stop": {ZH: "站名", EN: "Stop name"},
    "search.stop_hint": {ZH: "例如 市政府", EN: "e.g. 市政府"},
    "search.bike": {ZH: "站名或地址", EN: "Station name or address"},
    "search.bike_hint": {ZH: "例如 市政府", EN: "e.g. 市政府"},
    "search.city": {ZH: "縣市", EN: "City"},
    "search.any_city": {ZH: "不限縣市", EN: "Any city"},
    "search.no_route": {
        ZH: "找不到「{query}」這條路線。試試只輸入號碼，或在前面加上縣市，例如「台中 300」。",
        EN: "No route matches “{query}”. Try just the number, or put the city first, such as “Taichung 300”.",
    },
    "search.no_stop": {
        ZH: "找不到「{query}」這個站牌。試試只輸入站名的一部分，或在前面加上縣市，例如「台中 市政府」。",
        EN: "No stop matches “{query}”. Try part of the name, or put the city first, such as “Taichung 市政府”.",
    },
    "search.no_stop_on_route": {ZH: "{route} 沒有停靠「{query}」。", EN: "{route} does not call at “{query}”."},
    "suggest.every": {ZH: "🚏 所有含「{query}」的站牌｜{city}", EN: "🚏 All stops with “{query}”｜{city}"},
    "suggest.in_city": {ZH: "🔎 在{city}找「{query}」", EN: "🔎 “{query}” in {city}"},
    "pick.route": {ZH: "「{query}」有好幾條路線，要查哪一條？", EN: "Several routes match “{query}”. Which one?"},
    "pick.route_hint": {ZH: "選擇路線…", EN: "Pick a route…"},
    "pick.stop": {ZH: "「{query}」有好幾個站牌，要查哪一個？", EN: "Several stops match “{query}”. Which one?"},
    "pick.stop_hint": {ZH: "選擇站牌…", EN: "Pick a stop…"},
    "pick.place": {
        ZH: "「{query}」有好幾個站牌，要查哪一個？\n沒看到的話，加上縣市再查一次，例如「台中 市政府」。",
        EN: "Several stops match “{query}”. Which one?\nIf yours is missing, search again with the city, such as “Taichung 市政府”.",
    },
    "pick.city_hint": {ZH: "選擇縣市…", EN: "Pick a city…"},
    "pick.dest": {ZH: "從 **{stop}** 上車，要在哪一站下車？", EN: "Boarding at **{stop}**. Where do you get off?"},
    # directions
    "direction.to": {ZH: "往 {name}", EN: "to {name}"},
    "direction.outbound": {ZH: "去程", EN: "Outbound"},
    "direction.return": {ZH: "返程", EN: "Return"},
    "direction.other": {ZH: "方向 {number}", EN: "Direction {number}"},
    # ETA
    "eta.arriving": {ZH: "進站中", EN: "Arriving"},
    "eta.soon": {ZH: "即將進站", EN: "Due"},
    "eta.minutes": {ZH: "{minutes} 分", EN: "{minutes} min"},
    "eta.unknown": {ZH: "—", EN: "—"},
    "eta.not_departed": {ZH: "尚未發車", EN: "Not departed"},
    "eta.not_stopping": {ZH: "交管不停靠", EN: "Not stopping"},
    "eta.last_gone": {ZH: "末班已過", EN: "Last bus gone"},
    "eta.no_service": {ZH: "今日未營運", EN: "No service"},
    # bus
    "bus.select_stop": {ZH: "選站牌：看每班車、設提醒…", EN: "Pick a stop for every bus and reminders…"},
    "bus.select_route": {ZH: "選路線：看每班車、設提醒…", EN: "Pick a route for every bus and reminders…"},
    "bus.related": {ZH: "同號的其他 {count} 條路線…", EN: "{count} more with this number…"},
    "bus.another_route": {ZH: "換路線", EN: "Another route"},
    "bus.another_stop": {ZH: "換站牌", EN: "Another stop"},
    "bus.stop_detail": {ZH: "{stop}（{route}）", EN: "{stop} ({route})"},
    "bus.nearby_stops": {ZH: "前後站", EN: "Stops around it"},
    "bus.filter": {ZH: "篩選路線", EN: "Filter routes"},
    "bus.filter_hint": {ZH: "例如 307；留空顯示全部", EN: "e.g. 307; empty for all"},
    "bus.filtered": {ZH: "篩選：{query}", EN: "Filter: {query}"},
    "bus.route_count": {ZH: "{count} 個路線方向", EN: "{count} route directions"},
    "bus.no_calls": {ZH: "沒有符合的路線。", EN: "No matching routes."},
    "bus.partial": {ZH: "可能沒有列出全部路線", EN: "Some routes may be missing"},
    "bus.no_realtime": {ZH: "目前沒有即時資料", EN: "No realtime data right now"},
    "bus.stale": {ZH: "資料可能已過時", EN: "Data may be stale"},
    # one stop of a route
    "stop.remind": {ZH: "到站提醒", EN: "Remind me"},
    "stop.now": {ZH: "現在到哪了", EN: "Where is it now"},
    "stop.track": {ZH: "乘車追蹤", EN: "Track my trip"},
    "stop.whole_route": {ZH: "整條路線", EN: "Whole route"},
    "stop.other_routes": {ZH: "本站其他路線", EN: "Other routes here"},
    # from one stop to another
    "between.origin": {ZH: "起站", EN: "From"},
    "between.origin_hint": {ZH: "例如 臺北車站", EN: "Stop name, e.g. 臺北車站"},
    "between.dest": {ZH: "迄站", EN: "To"},
    "between.dest_hint": {ZH: "例如 市政府", EN: "Stop name, e.g. 市政府"},
    "between.none": {
        ZH: "在{city}和鄰近縣市找不到從「{origin}」直達「{dest}」的公車。\n"
            "可以試試附近的其他站名、只輸入站名的一部分，或加上別的縣市，例如「台中 臺中車站」。",
        EN: "No direct bus from “{origin}” to “{dest}” in or around {city}.\n"
            "Try another stop nearby, just part of each name, or a different city, such as “Taichung 臺中車站”.",
    },
    "between.which_city": {ZH: "這兩站在哪個縣市？", EN: "Which city are these stops in?"},
    "between.direct_only": {ZH: "只列出不用轉乘的路線", EN: "Direct routes only"},
    "between.swap": {ZH: "對調起訖", EN: "Swap"},
    "between.stops": {ZH: "{stops} 站", EN: "{stops} stops"},
    "between.ride": {ZH: "{stops} 站，約 {minutes} 分", EN: "{stops} stops, ~{minutes} min"},
    "between.stops_to": {ZH: "到 **{dest}**：{stops} 站", EN: "To **{dest}**: {stops} stops"},
    "between.ride_to": {ZH: "到 **{dest}**：{stops} 站，約 {minutes} 分鐘", EN: "To **{dest}**: {stops} stops, about {minutes} min"},
    # timetable
    "schedule.button": {ZH: "時刻表", EN: "Timetable"},
    "schedule.pick_day": {ZH: "選擇日期…", EN: "Pick a day…"},
    "schedule.next": {ZH: "下一班 **{time}**", EN: "Next departure **{time}**"},
    "schedule.from": {ZH: "從 {stop} 發車：", EN: "Departures from {stop}:"},
    "schedule.headway": {ZH: "`{start}–{end}`　每 {minutes} 分鐘一班", EN: "`{start}–{end}`　every {minutes} min"},
    "schedule.undated": {ZH: "業者沒有標示行駛日，不一定每天都有這些班次。", EN: "The operator does not say on which days these run."},
    "schedule.none": {ZH: "這天沒有時刻表資料。公車不一定停駛，請以即時到站為準。", EN: "No timetable for this day. Buses may still run; go by the realtime arrivals."},
    "schedule.operators": {ZH: "客運業者", EN: "Operators"},
    "schedule.alert": {ZH: "營運公告", EN: "Service notice"},
    "schedule.holiday": {ZH: "假日", EN: "holiday"},
    "schedule.workday": {ZH: "補班日", EN: "working day"},
    # youbike
    "bike.nearby": {ZH: "附近 YouBike", EN: "YouBike nearby"},
    "bike.nearby_title": {ZH: "{stop} 附近的 YouBike", EN: "YouBike near {stop}"},
    "bike.none_nearby": {ZH: "{stop} 方圓 500 公尺內沒有 YouBike 站。", EN: "No YouBike station within 500 m of {stop}."},
    "bike.distance": {ZH: "{meters} 公尺", EN: "{meters} m"},
    "bike.map": {ZH: "地圖", EN: "Map"},
    "bike.which_city": {ZH: "要查哪個縣市的「{query}」？", EN: "“{query}” in which city?"},
    "bike.title": {ZH: "YouBike 站點：{query}", EN: "YouBike stations: {query}"},
    "bike.none": {ZH: "找不到符合「{query}」的站點。", EN: "No stations match “{query}”."},
    "bike.line": {
        ZH: "可借 **{rent}**（電輔 {electric}）・可還 **{ret}**",
        EN: "Bikes **{rent}** (e-bikes {electric}) · Docks **{ret}**",
    },
    "bike.out_of_service": {ZH: "暫停營運", EN: "Out of service"},
    # menu and help
    "menu.title": {ZH: "YABus 選單", EN: "YABus menu"},
    "menu.body": {
        ZH: "從選單挑最近看過或收藏的路線、站牌，或按按鈕開始查。結果會出現在這則訊息下面。",
        EN: "Pick a recent or favorite route or stop, or press a button to look something up. Results appear below this message.",
    },
    "menu.familiar": {ZH: "最近使用與收藏…", EN: "Recent and favorites…"},
    "menu.route": {ZH: "查路線", EN: "Route"},
    "menu.stop": {ZH: "查站牌", EN: "Stop"},
    "menu.between": {ZH: "直達路線", EN: "Direct routes"},
    "menu.forget": {ZH: "清除最近使用", EN: "Clear recent"},
    "help.title": {ZH: "YABus 指令", EN: "YABus commands"},
    "help.tips": {
        ZH: "路線和站名都可以直接打字，不用等清單跳出來；加上縣市會更準，例如「台中 300」。不想記指令就用 {/bus menu}。",
        EN: "Routes and stops can simply be typed; add the city to narrow them down, such as “Taichung 300”. {/bus menu} does it all without commands.",
    },
    "about.body": {
        ZH: "**YABus**：台灣公車即時資訊。\n這個 Bot 讀取公開的交通資料；連結帳號後，才會讀取你允許的收藏、提醒與乘車追蹤要求。"
            "Bot 不會取得你的位置，只在記憶體中暫存你最近查過的路線與站牌（重新啟動就會消失，也可以在 {/bus menu} 清除）。"
            "隨時可以在 YABus 帳戶頁或用 {/yabus unlink} 取消連結。",
        EN: "**YABus** — realtime buses for Taiwan.\nThis bot reads public transit data and, after you link your account, "
            "the favorites, reminders and trip requests you allowed. It never sees your location. The routes and stops you "
            "looked up last are kept in memory only: a restart clears them, and so does {/bus menu}. "
            "Revoke access any time on the YABus account page or with {/yabus unlink}.",
    },
    # account
    "link.start": {ZH: "連結帳號", EN: "Link account"},
    "link.title": {ZH: "連結 YABus 帳號", EN: "Link your YABus account"},
    "link.body": {
        ZH: "點下方按鈕，在 YABus 網站登入並允許連結。\n連結代碼 {expires} 失效，只能使用一次。\n\n為了確認是你本人，你的 YABus 帳號需要連結同一個 Discord 帳號（網站上會引導你）。",
        EN: "Use the button below to sign in on the YABus website and approve the link.\nThe code expires {expires} and works once.\n\nTo prove it's you, your YABus account must be connected to this same Discord account (the website will guide you).",
    },
    "link.button": {ZH: "前往 YABus 核准", EN: "Approve on YABus"},
    "link.already": {ZH: "你已經連結 YABus 帳號（{name}）。若要改連其他帳號，先使用 {/yabus unlink}。", EN: "Already linked to YABus ({name}). Use {/yabus unlink} first to switch accounts."},
    "unlink.done": {ZH: "已取消連結。Bot 不再能存取你的 YABus 帳號。", EN: "Unlinked. The bot can no longer access your YABus account."},
    "unlink.none": {ZH: "你沒有連結 YABus 帳號。", EN: "You don't have a linked YABus account."},
    "status.linked": {ZH: "已連結 YABus 帳號：**{name}**\n權限：{scopes}", EN: "Linked to YABus: **{name}**\nScopes: {scopes}"},
    "fav.title": {ZH: "我的收藏", EN: "My favorites"},
    "fav.empty": {ZH: "雲端收藏是空的。在 YABus App 登入並收藏路線或站牌後會同步到這裡。", EN: "Your cloud favorites are empty. Favorites saved in the signed-in YABus app show up here."},
    "fav.open": {ZH: "選一項開啟…", EN: "Open one…"},
    # reminders
    "remind.created": {ZH: "已建立提醒：{summary}", EN: "Reminder created: {summary}"},
    "remind.summary": {
        ZH: "{route}・{stop}・到站前 {minutes} 分鐘・{schedule}・送到 {channels}",
        EN: "{route} · {stop} · {minutes} min before · {schedule} · via {channels}",
    },
    "remind.schedule.once_until": {ZH: "單次（{until} 前）", EN: "once (until {until})"},
    "remind.schedule.once_window": {ZH: "單次（{start}–{until}）", EN: "once ({start}–{until})"},
    "remind.schedule.weekly": {ZH: "{days} {start}–{end}", EN: "{days} {start}–{end}"},
    "remind.days.daily": {ZH: "每天", EN: "Every day"},
    "remind.days.weekdays": {ZH: "平日", EN: "Weekdays"},
    "remind.days.weekends": {ZH: "週末", EN: "Weekends"},
    "remind.channel.discord": {ZH: "Discord", EN: "Discord"},
    "remind.channel.app": {ZH: "App", EN: "App"},
    "remind.need_window": {ZH: "每週提醒需要開始與結束時間（HH:MM，例如 07:30）。", EN: "Weekly reminders need a start and end time (HH:MM, e.g. 07:30)."},
    "remind.bad_time": {ZH: "時間格式要是 HH:MM，例如 07:30。", EN: "Times must look like HH:MM, e.g. 07:30."},
    "remind.list_title": {ZH: "我的到站提醒", EN: "My arrival reminders"},
    "remind.list_empty": {
        ZH: "目前沒有提醒。查到站牌後按「到站提醒」，或使用 {/remind add} 建立。",
        EN: "No reminders yet. Look up a stop and press “Remind me”, or use {/remind add}.",
    },
    "remind.not_found": {ZH: "找不到這個提醒，可能已經刪除了。", EN: "That reminder no longer exists."},
    "remind.limit": {
        ZH: "提醒已經達到 20 個的上限，請先在 {/remind list} 刪除不需要的。",
        EN: "You already have 20 reminders, the maximum. Delete some in {/remind list} first.",
    },
    "remind.bad_minutes": {ZH: "提前分鐘要是 1 到 30 的數字。", EN: "The minutes before arrival must be a number from 1 to 30."},
    "remind.once_within": {ZH: "單次，接下來 {minutes} 分鐘內", EN: "Once, within the next {minutes} min"},
    "remind.keep": {ZH: "不變：{schedule}", EN: "As it is: {schedule}"},
    "remind.form.minutes": {ZH: "到站前幾分鐘提醒（1–30）", EN: "Minutes before arrival (1–30)"},
    "remind.form.when": {ZH: "什麼時候提醒", EN: "When"},
    "remind.form.window": {ZH: "時段（每天、平日、週末需要填）", EN: "Time window (unless it is just once)"},
    "remind.form.window_hint": {ZH: "公車在這段時間內接近才會提醒，例如 07:30-09:00", EN: "Only buses coming within it count, e.g. 07:30-09:00"},
    "remind.form.deliver": {ZH: "傳送到", EN: "Deliver to"},
    "remind.choose": {ZH: "選提醒來暫停、修改或刪除…", EN: "Pick a reminder to pause, change or delete…"},
    "remind.pause": {ZH: "暫停", EN: "Pause"},
    "remind.resume": {ZH: "恢復", EN: "Resume"},
    "remind.edit": {ZH: "修改", EN: "Change"},
    "remind.delete": {ZH: "刪除", EN: "Delete"},
    "remind.deleted": {ZH: "已刪除提醒。", EN: "Reminder deleted."},
    "remind.paused": {ZH: "（已暫停）", EN: "(paused)"},
    "remind.source.mcp": {ZH: "由 AI 助理建立", EN: "Set up by an AI assistant"},
    "remind.warn.no_push_device": {
        ZH: "⚠️ 你還沒有可接收推播的 YABus App 裝置，App 通知暫時送不到。",
        EN: "⚠️ No YABus app device can receive push notifications yet, so app alerts won't arrive.",
    },
    "remind.warn.dm": {
        ZH: "💡 Discord 提醒會用私訊傳送：請確認你和 Bot 有共同的伺服器，且允許私訊。",
        EN: "💡 Discord reminders arrive by DM: make sure you share a server with the bot and allow DMs.",
    },
    "remind.status.waiting": {ZH: "等待中", EN: "waiting"},
    "remind.status.no_realtime": {ZH: "無即時資料", EN: "no realtime data"},
    "remind.status.not_operating": {ZH: "未營運", EN: "not operating"},
    "remind.status.fired": {ZH: "已提醒", EN: "sent"},
    "remind.status.expired": {ZH: "已過期", EN: "expired"},
    "remind.delivery_error": {ZH: "上次傳送失敗：{error}", EN: "Last delivery failed: {error}"},
    "remind.fired_title": {ZH: "🚌 {route} 快到 {stop} 了", EN: "🚌 {route} is almost at {stop}"},
    "remind.fired_body": {ZH: "{route}\n預計 {due}到站。", EN: "{route}\nDue {due}."},
    "remind.expired_title": {ZH: "⌛ 提醒已過期", EN: "⌛ Reminder expired"},
    "remind.expired_body": {
        ZH: "{route}・{stop}：在設定時間內沒有車輛接近，提醒已結束。",
        EN: "{route} · {stop}: no bus came close within the time window, so the reminder ended.",
    },
    # trips
    "track.no_devices": {
        ZH: "沒有可用的裝置。請在手機登入同一個 YABus 帳號，到「設定 → 使用與更新」開啟「背景乘車提醒」與「開啟 App 時詢問遠端乘車要求」，再試一次。",
        EN: "No device is available. Sign in to the same YABus account on your phone. In Settings → Usage and updates, enable Background trip alerts and Ask about remote trips when opening YABus, then retry.",
    },
    "track.device_unavailable": {
        ZH: "所選裝置目前無法開始追蹤。請在該裝置開啟 YABus，再用 {/track} 重新選擇。",
        EN: "The selected device is no longer available. Open YABus on that device, then run {/track} again.",
    },
    "track.in_app": {ZH: "開啟 App 確認", EN: "Confirm in the app"},
    "track.bad_order": {ZH: "下車站必須在上車站之後（同一方向）。", EN: "The destination must come after the boarding stop (same direction)."},
    "track.title": {ZH: "乘車追蹤：{route}", EN: "Trip tracking: {route}"},
    "track.body": {ZH: "{board} → {dest}\n裝置：{device}", EN: "{board} → {dest}\nDevice: {device}"},
    "track.status.pending": {ZH: "📨 已建立要求，等待手機確認。", EN: "📨 Request created. Waiting for your phone."},
    "track.status.delivered": {ZH: "📱 手機已收到要求，請在 YABus 確認是否開始追蹤。", EN: "📱 Request received. Confirm in YABus on your phone to start."},
    "track.status.opened": {ZH: "👆 已在手機上開啟，正在啟動追蹤…", EN: "👆 Opened on your phone, starting tracking…"},
    "track.status.started": {ZH: "✅ 已在手機上開始乘車追蹤。", EN: "✅ Trip tracking started on your phone."},
    "track.status.declined": {ZH: "🚫 手機上拒絕了這個要求。", EN: "🚫 Declined on your phone."},
    "track.status.failed": {ZH: "⚠️ 手機無法開始追蹤。", EN: "⚠️ Your phone couldn't start tracking."},
    "track.status.cancelled": {ZH: "已取消。", EN: "Cancelled."},
    "track.status.expired": {ZH: "⌛ 要求已過期（手機上沒有處理）。", EN: "⌛ The request expired before it was handled."},
    "track.status.superseded": {ZH: "已被較新的要求取代。", EN: "Replaced by a newer request."},
    "track.reason.permission_required": {ZH: "需要允許定位與通知權限", EN: "location/notification permission needed"},
    "track.reason.monitor_disabled": {ZH: "App 內的背景乘車追蹤已關閉", EN: "background trip tracking is turned off in the app"},
    "track.reason.route_unavailable": {ZH: "手機無法載入這條路線", EN: "the phone couldn't load this route"},
    "track.reason.unsupported": {ZH: "這台裝置不支援", EN: "not supported on this device"},
    "track.reason.active_trip": {ZH: "已經有進行中的行程", EN: "another trip is already active"},
    "track.reason.user_declined": {ZH: "使用者拒絕", EN: "declined"},
    "track.reason.other": {ZH: "其他原因", EN: "other reason"},
    "track.push.skipped:no_push_device": {ZH: "（這台裝置沒有推播，請在手機開啟 App 查看）", EN: "(no push on that device; open the app to see it)"},
    "track.push.skipped:push_not_configured": {ZH: "（伺服器未設定推播，請在手機開啟 App 查看）", EN: "(push isn't configured on the server; open the app to see it)"},
    "track.push.failed": {ZH: "（推播傳送失敗，請在手機開啟 App 查看）", EN: "(push failed; open the app to see it)"},
    "track.push.queued": {ZH: "（正在傳送通知）", EN: "(sending the notification)"},
    "track.push.sending": {ZH: "（正在傳送通知）", EN: "(sending the notification)"},
    "track.duplicate": {ZH: "相同的要求已經送出，沿用原本的要求。", EN: "The same request is already pending; reusing it."},
    "track.device_hint": {ZH: "{name}（最近使用 {seen}）", EN: "{name} (last seen {seen})"},
}


# "{/yabus link}" in a string becomes a link to that command.
_COMMAND = re.compile(r"\{/([a-z ]+)\}")


def t(language: str, key: str, **kwargs: Any) -> str:
    entry = STRINGS.get(key)
    if entry is None:
        return key
    template = _COMMAND.sub(lambda match: mention(language, match[1]), entry.get(language) or entry[ZH])
    return template.format(**kwargs) if kwargs else template


# --- commands ---------------------------------------------------------------------

# By qualified name. /yabus and /youbike are brand names and stay as they are.
COMMAND_NAMES: dict[str, str] = {
    "bus": "公車",
    "bus route": "路線",
    "bus stop": "站牌",
    "bus between": "直達",
    "bus schedule": "時刻表",
    "bus favorites": "收藏",
    "bus menu": "選單",
    "remind": "提醒",
    "remind add": "新增",
    "remind list": "清單",
    "remind delete": "刪除",
    "remind toggle": "開關",
    "track": "乘車追蹤",
    "yabus link": "連結",
    "yabus unlink": "取消連結",
    "yabus status": "狀態",
    "yabus help": "說明",
    "yabus about": "關於",
}

OPTION_NAMES: dict[str, str] = {
    "route": "路線",
    "direction": "方向",
    "stop": "站牌",
    "name": "站名",
    "from": "起站",
    "to": "迄站",
    "city": "縣市",
    "query": "關鍵字",
    "minutes": "提前分鐘",
    "when": "重複",
    "start": "開始時間",
    "end": "結束時間",
    "within": "有效分鐘",
    "deliver": "傳送到",
    "reminder": "提醒",
    "board": "上車站",
    "dest": "下車站",
    "device": "裝置",
}

# Descriptions and choice names, by their English text.
COMMAND_TRANSLATIONS: dict[str, str] = {
    "Bus routes, stops and realtime arrivals": "公車路線、站牌與即時到站",
    "Realtime arrivals along a route": "查詢路線的即時到站",
    "Arrivals at a stop for every route that serves it": "查詢站牌所有路線的到站時間",
    "Direct buses from one stop to another": "查詢從一站到另一站、不用轉乘的公車",
    "Scheduled departures, operators and notices of a route": "查詢路線的時刻表、客運業者與營運公告",
    "Your YABus cloud favorites with arrivals": "我的 YABus 雲端收藏與到站時間",
    "Look things up with buttons, no typing of commands": "用按鈕查公車，不用記指令",
    "Route number or name; add a city to narrow it down: 台中 300": "路線號碼或名稱，可加縣市，例如 台中 300",
    "Stop name; add a city to narrow it down: 台中 市政府": "站名，可加縣市，例如 台中 市政府",
    "Stop to highlight": "要標示的站牌",
    "Stop name, or part of it": "站名，也可以只輸入一部分",
    "Direction": "方向",
    "YouBike station availability": "查詢 YouBike 站點車輛數",
    "City": "縣市",
    "Station name or address keyword": "站名或地址關鍵字",
    "Your YABus account": "YABus 帳號",
    "Link your YABus account": "連結 YABus 帳號",
    "Unlink your YABus account": "取消連結 YABus 帳號",
    "Show the linked YABus account": "查看已連結的 YABus 帳號",
    "What this bot can do": "這個 Bot 有哪些指令",
    "Arrival reminders": "到站提醒",
    "Remind me before a bus reaches a stop": "公車到站前提醒我",
    "List your arrival reminders": "查看與管理我的到站提醒",
    "Delete an arrival reminder": "刪除到站提醒",
    "Pause or resume an arrival reminder": "暫停或恢復到站提醒",
    "Reminder": "提醒",
    "Minutes before arrival (1-30)": "到站前幾分鐘提醒（1–30）",
    "When: once, every day, weekdays or weekends": "時間：單次、每天、平日或週末",
    "Start time HH:MM (weekly reminders)": "開始時間 HH:MM（每週提醒）",
    "End time HH:MM (weekly reminders)": "結束時間 HH:MM（每週提醒）",
    "Once: watch for the next N minutes (5-180)": "單次：接下來幾分鐘內有效（5–180）",
    "Deliver via Discord, the app, or both": "提醒送到 Discord、App 或兩者",
    "Start trip tracking on your phone": "在手機上開始乘車追蹤",
    "Boarding stop": "上車站",
    "Destination stop": "下車站",
    "Phone to start tracking on": "要開始追蹤的手機",
    "About the YABus bot": "關於 YABus Bot",
    # choice names
    "Once": "單次",
    "Every day": "每天",
    "Weekdays": "平日",
    "Weekends": "週末",
    "Discord": "Discord",
    "App": "App",
    "Discord + App": "Discord + App",
    "Taipei": "台北市",
    "New Taipei": "新北市",
    "Taoyuan": "桃園市",
    "Hsinchu City": "新竹市",
    "Hsinchu County": "新竹縣",
    "Taichung": "台中市",
    "Chiayi City": "嘉義市",
    "Tainan": "台南市",
    "Kaohsiung": "高雄市",
    "Pingtung": "屏東縣",
}

_command_ids: dict[str, int] = {}


def register_commands(commands: Iterable[app_commands.AppCommand]) -> None:
    """Remember the IDs Discord gave our commands; :func:`mention` needs them."""
    _command_ids.update((command.name, command.id) for command in commands)


def command_name(language: str, command: str) -> str:
    """``bus route`` as the user's client shows it: ``公車 路線``."""
    words = command.split()
    if language == EN:
        return command
    return " ".join(COMMAND_NAMES.get(" ".join(words[: index + 1]), word) for index, word in enumerate(words))


def mention(language: str, command: str) -> str:
    """A command as a link that fills it in, or just its name while its ID is not known."""
    command_id = _command_ids.get(command.split()[0])
    # Discord resolves the link by the English name.
    return f"</{command}:{command_id}>" if command_id else f"`/{command_name(language, command)}`"


def command_description(language: str, description: str) -> str:
    return description if language == EN else COMMAND_TRANSLATIONS.get(description, description)


class CommandTranslator(app_commands.Translator):
    """Gives Discord the Chinese names, options and descriptions of the commands."""

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: app_commands.TranslationContextTypes,
    ) -> str | None:
        if locale not in (discord.Locale.taiwan_chinese, discord.Locale.chinese):
            return None
        where = app_commands.TranslationContextLocation
        if context.location in (where.command_name, where.group_name):
            return COMMAND_NAMES.get(context.data.qualified_name)  # type: ignore[union-attr]
        if context.location is where.parameter_name:
            return OPTION_NAMES.get(string.message)
        return COMMAND_TRANSLATIONS.get(string.message)
