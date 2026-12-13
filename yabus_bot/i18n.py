"""Traditional Chinese (default) and English strings.

Responses follow the user's Discord client language: English for ``en-*``,
Traditional Chinese otherwise. Slash-command names stay English (they must be
typed); their descriptions are localised through :class:`CommandTranslator`.
"""

from __future__ import annotations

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
        ZH: "你還沒有連結 YABus 帳號。使用 `/yabus link` 連結後即可使用收藏、提醒與乘車追蹤。",
        EN: "Your YABus account is not linked yet. Run `/yabus link` to use favorites, reminders and trip tracking.",
    },
    "error.account_disabled": {
        ZH: "這個 Bot 沒有設定 YABus 服務權杖，帳號功能已停用。",
        EN: "This bot has no YABus service token configured, so account features are disabled.",
    },
    "error.route_not_found": {ZH: "找不到這條路線，請從自動完成清單選擇。", EN: "Route not found. Please pick one from the autocomplete list."},
    "error.stop_not_found": {ZH: "找不到這個站牌，請從自動完成清單選擇。", EN: "Stop not found. Please pick one from the autocomplete list."},
    "error.not_your_view": {ZH: "這不是你的查詢，請自己執行指令。", EN: "This isn't your lookup. Run the command yourself."},
    "common.open_app": {ZH: "在 YABus 開啟", EN: "Open in YABus"},
    "common.refresh": {ZH: "重新整理", EN: "Refresh"},
    "common.prev": {ZH: "上一頁", EN: "Previous"},
    "common.next": {ZH: "下一頁", EN: "Next"},
    "common.switch_direction": {ZH: "切換方向", EN: "Switch direction"},
    "common.updated": {ZH: "更新於 {time}", EN: "Updated {time}"},
    "common.page": {ZH: "第 {page}/{pages} 頁", EN: "Page {page}/{pages}"},
    "common.none": {ZH: "沒有資料", EN: "No data"},
    "common.cancel": {ZH: "取消", EN: "Cancel"},
    # ETA
    "eta.arriving": {ZH: "進站中", EN: "Arriving"},
    "eta.soon": {ZH: "即將進站", EN: "Due"},
    "eta.minutes": {ZH: "{minutes} 分", EN: "{minutes} min"},
    "eta.unknown": {ZH: "—", EN: "—"},
    # bus
    "bus.route_title": {ZH: "{route}｜往 {direction}", EN: "{route} | to {direction}"},
    "bus.select_stop": {ZH: "選擇站牌查看詳情…", EN: "Pick a stop for details…"},
    "bus.stop_detail": {ZH: "{stop}（{route} 往 {direction}）", EN: "{stop} ({route} to {direction})"},
    "bus.vehicles": {ZH: "車輛", EN: "Vehicles"},
    "bus.no_realtime": {ZH: "目前沒有即時資料", EN: "No realtime data right now"},
    "bus.stop_results": {ZH: "「{query}」的站牌到站時間", EN: "Arrivals at “{query}”"},
    "bus.no_stop_results": {ZH: "找不到符合「{query}」的站牌。", EN: "No stops match “{query}”."},
    "bus.stale": {ZH: "資料可能已過時", EN: "Data may be stale"},
    # youbike
    "bike.title": {ZH: "YouBike 站點：{query}", EN: "YouBike stations: {query}"},
    "bike.none": {ZH: "找不到符合「{query}」的站點。", EN: "No stations match “{query}”."},
    "bike.line": {
        ZH: "可借 **{rent}**（電輔 {electric}）・可還 **{ret}**",
        EN: "Bikes **{rent}** (e-bikes {electric}) · Docks **{ret}**",
    },
    "bike.out_of_service": {ZH: "暫停營運", EN: "Out of service"},
    # account
    "link.title": {ZH: "連結 YABus 帳號", EN: "Link your YABus account"},
    "link.body": {
        ZH: "點下方按鈕，在 YABus 網站登入並允許連結。\n連結代碼 {expires} 失效，只能使用一次。\n\n為了確認是你本人，你的 YABus 帳號需要連結同一個 Discord 帳號（網站上會引導你）。",
        EN: "Use the button below to sign in on the YABus website and approve the link.\nThe code expires {expires} and works once.\n\nTo prove it's you, your YABus account must be connected to this same Discord account (the website will guide you).",
    },
    "link.button": {ZH: "前往 YABus 核准", EN: "Approve on YABus"},
    "link.already": {ZH: "你已經連結 YABus 帳號（{name}）。若要改連其他帳號，先使用 `/yabus unlink`。", EN: "Already linked to YABus ({name}). Use `/yabus unlink` first to switch accounts."},
    "unlink.done": {ZH: "已取消連結。Bot 不再能存取你的 YABus 帳號。", EN: "Unlinked. The bot can no longer access your YABus account."},
    "unlink.none": {ZH: "你沒有連結 YABus 帳號。", EN: "You don't have a linked YABus account."},
    "status.linked": {ZH: "已連結 YABus 帳號：**{name}**\n權限：{scopes}", EN: "Linked to YABus: **{name}**\nScopes: {scopes}"},
    "fav.title": {ZH: "我的收藏", EN: "My favorites"},
    "fav.empty": {ZH: "雲端收藏是空的。在 YABus App 登入並收藏路線或站牌後會同步到這裡。", EN: "Your cloud favorites are empty. Favorites saved in the signed-in YABus app show up here."},
    "fav.more": {ZH: "…還有 {count} 項", EN: "…and {count} more"},
    # reminders
    "remind.created": {ZH: "已建立提醒：{summary}", EN: "Reminder created: {summary}"},
    "remind.summary": {
        ZH: "{route} 往 {direction}・{stop}・到站前 {minutes} 分鐘・{schedule}・送到 {channels}",
        EN: "{route} to {direction} · {stop} · {minutes} min before · {schedule} · via {channels}",
    },
    "remind.schedule.once": {ZH: "接下來 {minutes} 分鐘內一次", EN: "once within {minutes} min"},
    "remind.schedule.once_until": {ZH: "單次（{until} 前）", EN: "once (until {until})"},
    "remind.schedule.weekly": {ZH: "{days} {start}–{end}", EN: "{days} {start}–{end}"},
    "remind.days.daily": {ZH: "每天", EN: "Every day"},
    "remind.days.weekdays": {ZH: "平日", EN: "Weekdays"},
    "remind.days.weekends": {ZH: "週末", EN: "Weekends"},
    "remind.channel.discord": {ZH: "Discord", EN: "Discord"},
    "remind.channel.app": {ZH: "App", EN: "App"},
    "remind.need_window": {ZH: "每週提醒需要開始與結束時間（HH:MM，例如 07:30）。", EN: "Weekly reminders need a start and end time (HH:MM, e.g. 07:30)."},
    "remind.bad_time": {ZH: "時間格式要是 HH:MM，例如 07:30。", EN: "Times must look like HH:MM, e.g. 07:30."},
    "remind.list_title": {ZH: "我的到站提醒", EN: "My arrival reminders"},
    "remind.list_empty": {ZH: "目前沒有提醒。使用 `/remind add` 建立。", EN: "No reminders yet. Create one with `/remind add`."},
    "remind.deleted": {ZH: "已刪除提醒。", EN: "Reminder deleted."},
    "remind.paused": {ZH: "（已暫停）", EN: "(paused)"},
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
    "remind.fired_body": {ZH: "往 {direction}，約 {eta} 後到站。", EN: "To {direction}, arriving in about {eta}."},
    "remind.expired_title": {ZH: "⌛ 提醒已過期", EN: "⌛ Reminder expired"},
    "remind.expired_body": {
        ZH: "{route} 往 {direction}・{stop}：在設定時間內沒有車輛接近，提醒已結束。",
        EN: "{route} to {direction} · {stop}: no bus came close within the time window, so the reminder ended.",
    },
    # trips
    "track.no_devices": {
        ZH: "沒有可用的裝置。請在手機登入同一個 YABus 帳號，到「設定 → 使用與更新」開啟「背景乘車提醒」與「開啟 App 時詢問遠端乘車要求」，再試一次。",
        EN: "No device is available. Sign in to the same YABus account on your phone. In Settings → Usage and updates, enable Background trip alerts and Ask about remote trips when opening YABus, then retry.",
    },
    "track.device_unavailable": {
        ZH: "所選裝置目前無法開始追蹤。請在該裝置開啟 YABus，再用 /track 重新選擇。",
        EN: "The selected device is no longer available. Open YABus on that device, then run /track again.",
    },
    "track.in_app": {ZH: "開啟 App 確認", EN: "Confirm in the app"},
    "track.bad_order": {ZH: "下車站必須在上車站之後（同一方向）。", EN: "The destination must come after the boarding stop (same direction)."},
    "track.title": {ZH: "乘車追蹤：{route} 往 {direction}", EN: "Trip tracking: {route} to {direction}"},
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
    "track.push.skipped:no_push_device": {ZH: "（這台裝置沒有推播，請在手機開啟 App 查看）", EN: "(no push on that device; open the app to see it)"},
    "track.push.skipped:push_not_configured": {ZH: "（伺服器未設定推播，請在手機開啟 App 查看）", EN: "(push isn't configured on the server; open the app to see it)"},
    "track.push.failed": {ZH: "（推播傳送失敗，請在手機開啟 App 查看）", EN: "(push failed; open the app to see it)"},
    "track.duplicate": {ZH: "相同的要求已經送出，沿用原本的要求。", EN: "The same request is already pending; reusing it."},
    "track.device_hint": {ZH: "{name}（最近使用 {seen}）", EN: "{name} (last seen {seen})"},
}


def t(language: str, key: str, **kwargs: Any) -> str:
    entry = STRINGS.get(key)
    if entry is None:
        return key
    template = entry.get(language) or entry[ZH]
    return template.format(**kwargs) if kwargs else template


# --- command descriptions ---------------------------------------------------------

COMMAND_TRANSLATIONS: dict[str, str] = {
    "Bus routes, stops and realtime arrivals": "公車路線、站牌與即時到站",
    "Realtime arrivals along a route": "查詢路線的即時到站",
    "Arrivals at a stop for every route that serves it": "查詢站牌所有路線的到站時間",
    "Your YABus cloud favorites with arrivals": "我的 YABus 雲端收藏與到站時間",
    "Route name or number": "路線名稱或號碼",
    "Stop name": "站牌名稱",
    "Direction": "方向",
    "YouBike station availability": "查詢 YouBike 站點車輛數",
    "City": "縣市",
    "Station name or address keyword": "站名或地址關鍵字",
    "Your YABus account": "YABus 帳號",
    "Link your YABus account": "連結 YABus 帳號",
    "Unlink your YABus account": "取消連結 YABus 帳號",
    "Show the linked YABus account": "查看已連結的 YABus 帳號",
    "Arrival reminders": "到站提醒",
    "Remind me before a bus reaches a stop": "公車到站前提醒我",
    "List your arrival reminders": "列出我的到站提醒",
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
}


class CommandTranslator(app_commands.Translator):
    """Translates English command descriptions into Traditional Chinese."""

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: app_commands.TranslationContextTypes,
    ) -> str | None:
        if locale not in (discord.Locale.taiwan_chinese, discord.Locale.chinese):
            return None
        # Names (commands, options, choices' values) stay English.
        if context.location in (
            app_commands.TranslationContextLocation.command_name,
            app_commands.TranslationContextLocation.group_name,
            app_commands.TranslationContextLocation.parameter_name,
        ):
            return None
        return COMMAND_TRANSLATIONS.get(string.message)
