# yabus-discord-bot

YABus Discord Bot：把 [YABus](https://github.com/YetAnotherBusDeveloper/yetanotherbusapp) 帶進 Discord 的完整 client，不只是查公車。
（issue [YetAnotherBusDeveloper/yetanotherbusapp#39](https://github.com/YetAnotherBusDeveloper/yetanotherbusapp/issues/39)）

- **公車查詢**：路線即時到站、某站所有路線、兩站之間的直達車、時刻表與營運公告。選一站就能看每班車、設提醒、開始追蹤或找附近的 YouBike；畫面可以自動更新 9 分鐘。
- **YouBike**：`/youbike` 依站名查可借／可還車數，也可以從任何站牌查附近 500 公尺。
- **YABus 帳號**：`/yabus link` 連結帳號後，`/bus favorites` 直接顯示 App 雲端同步的收藏與到站時間。
- **到站提醒**：`/remind add` 指定路線、站牌、到站前幾分鐘；可單次或每天／平日／週末的時段；送到 Discord 私訊、YABus App 或兩者。
- **遠端乘車追蹤**：`/track` 請你的手機開始 YABus 背景乘車追蹤，在 App 內或點通知確認後，結果會回報到 Discord。
- **無縫跳轉**：每個結果都有「在 YABus 開啟」按鈕；同一個連結在手機上開啟 App（Android App Links／iOS Universal Links），在電腦上開啟 WebApp。
- **安裝方式**：可加入伺服器（Guild Install），也可裝在個人帳號（User Install）在任何地方使用；支援繁體中文與英文，Discord 設為繁體中文時，指令和選項的名稱也是中文。

## 指令

| Discord 為繁體中文時 | 其他語言 | 用途 |
| --- | --- | --- |
| `/公車 選單` | `/bus menu` | 用按鈕查公車，不用記指令 |
| `/公車 路線` | `/bus route` | 路線的即時到站 |
| `/公車 站牌` | `/bus stop` | 某站所有路線的到站時間 |
| `/公車 直達` | `/bus between` | 從一站到另一站、不用轉乘的車 |
| `/公車 時刻表` | `/bus schedule` | 時刻表、客運業者、營運公告 |
| `/公車 收藏` | `/bus favorites` | App 雲端同步的收藏 |
| `/youbike` | `/youbike` | YouBike 站點車輛數 |
| `/提醒 新增`、`清單`、`刪除`、`開關` | `/remind add`、`list`、`delete`、`toggle` | 到站提醒；清單裡可以直接暫停、修改、刪除 |
| `/乘車追蹤` | `/track` | 在手機上開始乘車追蹤 |
| `/yabus 連結`、`取消連結`、`狀態`、`說明`、`關於` | `/yabus link`、`unlink`、`status`、`help`、`about` | 帳號與說明 |

### 怎麼選公車

- **直接打字**：不必等自動完成，也不必記路線 ID。`307`、`台中 300`、`台中300`、`藍1`、全形數字、「台」或「臺」都可以。符合的不只一個時，Bot 會跳出選單讓你點。
- **常用的排前面**：還沒輸入時先列出最近查過的（🕘）和雲端收藏（⭐）；輸入後，你最近在查的縣市排在前面。
- **不必猜是哪一支站牌**：查直達車時，可以選「所有含『臺中車站』的站牌」，結果會標出實際上下車的站。
- **同號路線互相切換**：台北的 307 是四條單向路線，用「切換方向」和「同號的其他路線」就能換，並停在同一個站。
- **直接在結果上換**：「換路線」「換站牌」會開表單，可以選縣市，結果更新在同一則訊息。

## 架構

```
Discord ──gateway──▶ yabus-discord-bot ──HTTPS──▶ BusAPI (primary / replicas) ──FCM──▶ YABus App
                          ▲                          │
                          └──── event long-poll ◀────┘  (提醒、行程狀態)
```

- **BusAPI 是唯一的資料來源**：Bot 不直接存取 BusAPI 資料庫，也不把使用者資料寫入硬碟（收藏、提醒、裝置、連結都在 BusAPI）。重新啟動或換主機都不會遺失資料，只有「最近查過」會清空。
- **只需要 Discord gateway 連線**：沒有對外的 HTTP 端點。提醒與行程狀態由 Bot 以長輪詢（≤20 秒）向 BusAPI 取回事件並回報送達結果（ack），失敗會重試；送不到的提醒（例如私訊被關閉）會記錄在 BusAPI，使用者在 `/remind list` 或 App 中看得到原因。
- **提醒在伺服器端判斷**：BusAPI primary 每 30 秒用即時資料判斷，同一套提醒同時服務 Discord 與 App，不需要在兩個平台各做一次。
- **與 AI 用戶端共用**：使用者也可以透過 BusAPI 的 MCP 伺服器授權 ChatGPT、Claude 等 AI 用戶端建立提醒或傳送乘車要求。它們走同一套 service layer、資料庫與推播，不經過 Bot；AI 建立的提醒同樣出現在 `/remind list`（標示「由 AI 助理建立」，不顯示用戶端自訂的名稱），共用每個帳號 20 則的上限，也可以在這裡暫停、修改或刪除。Bot 的連結權限不因此改變。
- **多伺服器**：BusAPI replica 會把帳號相關請求轉送給 primary；primary 停機時帳號功能回傳 `primary_unavailable`，Bot 顯示提示，公開查詢照常運作。

BusAPI 端的 API、設定與安全模型見 busapiserver 的 `DISCORD_BOT.md`。

## 安全與隱私

- **服務權杖**：Bot 以 `BUSAPI_SERVICE_TOKEN` 呼叫 BusAPI；BusAPI 只保存它的 SHA-256。
- **不信任 Discord ID 本身**：Bot 代表使用者呼叫時會帶上 Discord user ID，但 BusAPI 只在「使用者已於 YABus 網站登入並核准連結，且該 YABus 帳號擁有同一個 Discord 身分」時才接受。轉傳別人的連結代碼無法取得他人資料。
- **最小權限**：收藏唯讀、列出裝置、建立行程要求、管理提醒；不能登入、改收藏或讀取位置。
- **私人資料只用 ephemeral 訊息**：連結、收藏、提醒、行程都只有本人看得到；伺服器中的公開查詢按鈕也只有發起者能操作。
- **不收集位置**：遠端追蹤只把路線與站牌傳給你自己的手機，定位留在手機上。
- Bot 只在記憶體中暫存公開資料快取、`/track` 的互動（最多 14 分鐘，用來更新回覆）、使用者的介面語言（讓私訊用對語言）、雲端收藏（2 分鐘，用來提供建議），以及每人最近查過的 8 條路線與 8 個站牌（可在 `/bus menu` 清除，重新啟動也會消失）。
- **公開查詢也會帶上 Discord user ID**：設定服務權杖後，BusAPI 才能為每個人分開計算速率限制；否則所有人共用 Bot 主機的每分鐘 60 次。沒有設定服務權杖時不會送出。

## 平台限制（誠實說明）

- **遠端追蹤需要使用者確認**：Android 可以點推播通知開始。Android 14 起，即使收到高優先 FCM，App 也不能從背景啟動需要定位的前景服務；使用者點擊通知是允許的例外。不會自動開始追蹤。
- **iOS 或沒有推播的 Android**：需要支援前景聲明的 BusAPI 與 App。手機登入同一帳號後，到「設定 → 使用與更新」開啟「背景乘車提醒」與「開啟 App 時詢問遠端乘車要求」。等 `/track` 選到該裝置並送出要求後，再開啟 YABus 確認。這不是 APNs 推播，也不會開啟到站提醒。
- **Discord 私訊**：Discord 不允許 Bot 私訊沒有共同伺服器的使用者（錯誤 50278），使用者也可能關閉私訊（50007）。只用 User Install 的人若要在 Discord 收提醒，需要與 Bot 有共同伺服器（例如 YABus 社群伺服器），否則請選擇 App 推播。
- **互動權杖 15 分鐘**：`/track` 的回覆在 14 分鐘內會即時更新；之後只以私訊通知最終結果。
- 以上行為的程式碼已有自動化測試，但**尚未在真實 Discord、真實手機與 FCM 上驗證**。

## Discord Activity 評估

Discord Activity（Embedded App SDK，在 Discord 內嵌網頁 App）與 Rich Presence／Social SDK（在個人狀態顯示「正在搭 307」，Task 2 已在 Android 實作）是不同的東西。現階段**不建議做 Activity**：

- 個人用途（查到站、收藏、提醒、追蹤）用 slash command 與 App 連結已經足夠，WebApp 也已涵蓋地圖。
- Activity 需要另外的 OAuth 流程、公開託管、Discord 的 URL mapping／proxy 限制（地圖圖磚、API 都要經過代理），以及與 WebApp 分開的維護成本。
- 唯一明顯的價值是「語音頻道裡多人一起看同一條路線或一起追蹤某班車的即時地圖」。列為未來項目：若社群真的有這種需求，再以 WebApp 為基礎做 Activity。

## 其他功能點子

- 以 Discord 頻道訂閱路線的服務異常／改道公告（伺服器管理員用）。
- `/bus nearby` 傳送位置（Discord 不提供位置；可接受地址或站名）找附近站牌。
- 通勤摘要：每天固定時間私訊收藏站牌的到站時間（重用提醒引擎）。
- 臺鐵、高鐵與捷運查詢（BusAPI 已有資料）。
- 行程分享：將 App 中進行中的乘車追蹤分享到 Discord 頻道，讓朋友看到預計抵達時間（需要使用者明確同意，且不上傳精確位置）。

## 建立 Discord 應用程式

1. 在 [Discord Developer Portal](https://discord.com/developers/applications) 建立應用程式，於 **Bot** 頁取得 token（不需要任何 Privileged Gateway Intents）。
2. 於 **Installation** 勾選 **Guild Install** 與 **User Install**。Guild Install 的 scopes：`applications.commands`、`bot`（不需要額外權限）；User Install 的 scope：`applications.commands`。
3. 在 BusAPI 設定 `DISCORD_BOT_SERVICE_TOKEN_SHA256`（產生方式見 BusAPI `DISCORD_BOT.md`），把明文權杖放到 Bot 的 `BUSAPI_SERVICE_TOKEN`。

## 執行

需要 Python 3.11+。

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"      # Windows: .venv\Scripts\pip
cp .env.example .env                   # 填入 DISCORD_TOKEN 等；.env 不會被 commit
python -m yabus_bot
```

第一次啟動、修改指令後，或更新到新版時，設定 `SYNC_COMMANDS=1` 啟動一次（全域同步有速率限制，平常保持 0）。新增的指令和中文名稱要同步後才會出現；Discord 缺少指令時，Bot 啟動時會在日誌提醒。開發時可設定 `DEV_GUILD_ID` 只同步到測試伺服器。

### 部署成本

Bot 只需要一個常駐行程（gateway 連線＋長輪詢），預估記憶體在 100 MB 以內（尚未實測），不需要資料庫、對外 port 或額外的 worker；可與 BusAPI 放在同一台主機，或任何小型 VM／容器。提醒與推播的工作都在 BusAPI 既有的 primary 上執行。

## 測試

```bash
.venv/bin/python -m pytest
```

- 畫面測試：以小型的模擬 BusAPI 操作每個指令、按鈕、選單與表單，並檢查每則訊息都符合 Discord 的長度與數量限制。`tests/test_discord_path.py` 另外用合成的 gateway 事件走 discord.py 的真實程式路徑，只替換 HTTP，並以中文和英文把每個指令、按鈕、選單、表單都操作一遍。
- 單元測試：App 連結（與 App 的 Dart 演算法使用相同的實測向量）、格式化、路線與站名搜尋、快取、時刻表、BusAPI client（httpx MockTransport：權杖標頭、503 `primary_unavailable`、403 `not_linked`、429、斷線）、事件投遞（私訊、永久失敗、互動逾時後改用私訊、退避重試）、slash command payload（名稱、長度、安裝情境、中文名稱與說明、名稱不重複）、日誌設定（`LOG_LEVEL=DEBUG` 只影響 `yabus_bot`；以合成的 gateway 事件與互動回覆走 discord.py 真實程式路徑，確認互動權杖、互動 URL 與私訊內容不進日誌）。
- 跨 repo 整合測試 `tests/test_integration_busapi.py`：在同一個行程內啟動 BusAPI 的真實 router（暫存 SQLite、假 FCM），以 Bot 的 client 與事件 poller 跑完連結、身分不符、遠端追蹤往返、提醒觸發與私訊失敗記錄，以及 AI 用戶端建立的提醒經 Bot 送達（BusAPI 沒有 MCP 帳號工具時略過）。需要指定 BusAPI checkout 並使用安裝了 BusAPI 依賴的 Python：

  ```bash
  BUSAPI_SRC=/path/to/busapiserver PYTHONPATH=. /path/to/busapi-venv/bin/python -m pytest tests/test_integration_busapi.py
  ```

## 授權

AGPL-3.0（與 YABus App 相同），見 [LICENSE](LICENSE)。
