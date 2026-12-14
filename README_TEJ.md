# TWSE Pro × TEJ 完整整合版

## 整合內容

本版本以 TWSE Pro v2.5 完整專案為基礎，保留原本的：

- TWSE / TPEx 全市場股票資料與個股搜尋
- 行情診斷、K 線與原有圖表
- FinMind / 官方公開資料後端
- Google 登入、訪客唯讀及管理員權限
- Gemini AI 日報、個股診斷與後端 API
- 原本的深色介面、策略與自選股頁面

新增 TEJ 專業資料：

- TEJ API Key 狀態、授權資料表、使用額度與有效期限
- 依目前 TWSE 個股代號同步 TEJ 財報與籌碼
- TRAIL/TAPRCD 歷史日 K、PE、PB、殖利率欄位
- TAQFII 外資持股、TATINST1 法人、TAGIN 融資融券、TASALE 月營收
- TAIACC 會計科目字典與 TAIM1A 財報數值自動對照
- TEJ metadata、資料表搜尋、欄位檢視、篩選與 cursor 分頁
- 價格因子排名、均線交叉回測
- 已載入 TEJ 資料加入原本 Gemini 個股分析上下文

## 你提供的七張 TRAIL 表

| TEJ 資料表 | 用途 | 整合方式 |
|---|---|---|
| `TRAIL/TAPRCD` | 歷史股價與估值 | 日 K 使用 `open_d`、`high_d`、`low_d`、`close_d`、`volume`；估值欄位使用可用的 `per_tej`、`pbr_tej`、`div_yid` |
| `TRAIL/TAQFII` | 外資持股 | 依 metadata 選取 `ttl_stk`、`inv_pct`、`rem_stk`、`rem_pct` 等存在欄位 |
| `TRAIL/TATINST1` | 外資、投信、自營商買賣資料 | 依 metadata 的欄位名稱、中文名稱與說明動態選取，不猜測欄位 |
| `TRAIL/TAGIN` | 融資、融券、借券與餘額 | 依 metadata 動態選取實際存在欄位 |
| `TRAIL/TASALE` | 月營收 | 優先讀取 `d0001`～`d0007`、`t8107`、`t8111`、`r18`、`t8133`、`t8134`、`r25`、`r26` 等可用欄位 |
| `TRAIL/TAIACC` | 會計科目字典 | 使用 `code`、`cname`、`ename`、`unit`、`cgrp` 等欄位對照財報科目 |
| `TRAIL/TAIM1A` | 財報科目數值 | 使用 `coid`、`mdate`、`acc_code`、`acc_value`，並以 TAIACC 對照中文科目 |

欄位名稱會先以 TEJ metadata 驗證；若帳號方案缺欄位或未授權，畫面會顯示錯誤或未授權，不會假設欄位一定存在。

## API 安全

- `TEJ_API_KEY` 只由 Python 後端讀取 Render 環境變數。
- 前端不會取得 TEJ API Key。
- TEJ 路由需要 Google Bearer ID Token，後端會重新向 Google 驗證。
- 僅 `TEJ_ALLOWED_EMAILS` 清單中的 Google 帳號能讀取 TEJ 資料；此名單與 Gemini/AI 的 `AI_ALLOWED_EMAILS` 完全分開。
- 後端不記錄 TEJ API Key；API 使用狀態不回傳金鑰。
- TEJ 個股查詢必須以 `coid`、`mdate` 限定公司與日期；metadata 不支援必要條件時，後端會拒絕未篩選的大量查詢。
- 會計字典優先只查財報資料實際用到的科目代碼，降低 API rows 額度消耗。

## TEJ REST API

使用以下官方文件所述的 API 形式：

- API Key 使用資訊：`/api/apiKeyInfo/{YOURAPIKEY}`
- 資料表 metadata：`/api/datatables/{db}/{table}/metadata`
- 資料查詢：`/api/datatables/{db}/{table}.json`
- 欄位篩選：`coid`、`mdate.gte`、`mdate.lte`
- 欄位選取：`opts.columns`
- 分頁：`opts.per_page`、`opts.cursor_id`
- 排序：`opts.sort`

官方文件：<https://api.tej.com.tw/document_rest.html>

## 部署

1. 將 ZIP 根目錄全部檔案上傳至原本 `twse-ai-dashboardv1` 根目錄。
2. Render → `twse-ai-data-api` → Environment 設定 `TEJ_API_KEY`。
3. 設定 `TEJ_ALLOWED_EMAILS`，以逗號分隔允許使用 TEJ 的 Google Email，例如 `034sean0804@gmail.com,user1@gmail.com,user2@gmail.com`。此名單不會開放 Gemini 管理功能。
4. 保留既有 `GOOGLE_CLIENT_ID`、`ALLOWED_ORIGINS`、`AI_ALLOWED_EMAILS`、`GEMINI_API_KEY` 與原本 FinMind 設定。
5. 重新部署 Render，確認 `/api/health` 正常。
6. GitHub Pages 更新後，使用已列入 `TEJ_ALLOWED_EMAILS` 的 Google 帳號登入。
7. 個股頁點「TEJ 財報／籌碼」，或上方導覽列進入「TEJ 專業研究」。

## 本機測試

```powershell
py -m unittest -v test_tej_integration.py
py server.py
```

若要本機測試 TEJ API：

```powershell
$env:TEJ_API_KEY="你的 TEJ API Key"
py server.py
```

## 限制

- 是否能讀取七張表由 TEJ API Key 的實際授權決定；不能只因表名出現在試用資料庫清單，就推定目前 Key 一定有讀取權限。
- TEJ K 線為歷史日資料，不是即時逐筆報價。
- AI 分析只使用已載入的資料，並保留資料來源與日期；資料缺漏時會明確顯示。
- 本益比相對估值是使用者假設的簡化模型，不是 TEJ 官方目標價或財報 EPS 預測。
- 均線回測未計手續費、交易稅、滑價、股利、融券成本與停牌限制。
- 本系統供研究與程式測試，不保證獲利，也不代替投資判斷。


## v2.7 更新
- TEJ HTTP 回應支援 gzip 解壓縮，並解析上游錯誤回應；不會顯示原始壓縮亂碼。
- TEJ 權限仍獨立由 `TEJ_ALLOWED_EMAILS` 控制。
- 前端加入手機、平板與桌面響應式樣式；小螢幕導覽列可橫向滑動，資料表可左右滑動。
- 注意：若 TEJ 仍回 HTTP 400/403，需依清楚顯示的上游訊息確認資料表權限、欄位或查詢參數；程式無法代替 TEJ 帳戶開通權限。


## v2.8 更新
- TEJ 上游 API 請求改為全域排隊，避免同一服務同時送出多筆請求而觸發「禁止並行處理」。個股七張表也改為依序查詢。
- 切換個股並進入個股終端後，會在頁面顯示完成後重新載入對應 K 線；舊股票的晚到回應不會覆蓋新股票。
- 盤中參考報價若沒有成交量，保留最近一筆官方盤後成交量，並在欄位標示其為最近盤後資料。
- 未取得外資／法人資料時不再顯示原本 HTML 內的示範百分比與持股數字。
- TEJ 個股資料表預設顯示一般表 30 筆、財報 60 筆，並可展開已取得的全部資料。
- 切換股票時，較晚返回的舊 TEJ 查詢不會覆蓋目前選取股票。


## v2.9 UI fixes
- Quick stock selector pills now re-render immediately after changing the selected stock.
- Detail-card three-stage calculator action now opens Strategy page, selects the current stock, and scrolls to the calculator.
- Calculator now renders explicit scenario estimates from the current available quote; stage 2/3 use illustrative -3%/+3% scenarios and are not trading signals.
- Foreign/institutional data still requires an active TEJ table entitlement and usable rows from the TEJ account. Missing values remain blank rather than being fabricated.

## v2.9 UI corrections
- The active color of the quick stock selector now updates immediately after a stock change.
- The detail page's three-stage calculator button now selects the current stock, opens the Strategy page, and scrolls to the calculator.
- Budget preset buttons now update the calculator input and recalculate.
- Foreign/institutional metrics remain blank when the TEJ account does not provide authorized data; no placeholder figures are presented as live values.

## v3.2 搜尋選單顯示修正

- 搜尋建議改為固定定位浮層，掛載於 `document.body`，不再受股票卡片、欄位或父層 stacking context 遮擋。
- 選單貼齊搜尋框下方；若畫面下方空間不足，會自動改顯示在搜尋框上方。
- 支援視窗縮放、頁面捲動與手機 Visual Viewport（含鍵盤彈出時）重新定位。
- 選單寬度會限制在目前螢幕可視範圍內。


## v3.4 雲端 Gemini 日報與法人資料同步補強

- 新增 `twse_shared_ai_reports`：管理員產生的全市場 Gemini 日報會寫入 Supabase，其他已登入使用者讀取同一份報告；前端每 30 秒檢查更新。
- 新增 `/api/chips`：由 Render 後端使用 `FINMIND_TOKEN` 取得個股外資持股比例與外資／投信／自營商買賣超，回傳資料日期及來源；快取 15 分鐘。
- `all_stocks.js` 不再以股票名單載入覆蓋掉原本籌碼同步流程；同步按鈕會同時更新官方行情及法人資料。
- 加權指數摘要快取與自動刷新間隔調整，避免切換頁籤時強制重抓整組官方 API。

部署前請在 Supabase SQL Editor 重新執行更新後的 `SUPABASE_SETUP.sql`，並確認 Render 已設定 `FINMIND_TOKEN`、`SUPABASE_URL`、`SUPABASE_SERVICE_ROLE_KEY`。FinMind 個股法人買賣超與外資持股比例各有自己的資料日期；法人資料通常晚於收盤更新，畫面應以回傳資料日期為準。此版本不會把投信買賣超誤稱為投信持股比例；若要投信持股比例，需再接 TEJ 對應欄位並核對授權。


## 資料真實性與 API 錯誤顯示（v3.5）

- 未取得的價格、法人、持股與估值欄位維持空值，不以 0 當作真實數字。
- API 回覆 401/403 或明確的 permission/unauthorized 訊息時，畫面顯示「API 權限不足」，不以「尚未同步」混淆。
- Supabase 回覆 PGRST205 時，顯示「資料表不存在或尚未加入 schema cache」，不誤判為權限不足。請先執行 `SUPABASE_SETUP.sql`。
- `SUPABASE_URL` 請填專案根網址，例如 `https://<project-ref>.supabase.co`。程式也會自動移除誤貼的 `/rest/v1` 尾綴。
- 預設股票代號只是搜尋／快速切換捷徑，不代表行情資料；價格只會由成功取得的官方或授權 API 更新。
- 沒有實際 API 金鑰與帳戶授權時，不宣稱已完成線上資料驗證。
