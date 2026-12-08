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
