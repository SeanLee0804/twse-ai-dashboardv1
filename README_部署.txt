TWSE Pro × TEJ 完整整合版
========================

本包是完整可部署專案，不是補丁。保留 TWSE Pro v2.5 的原有前端、全市場資料、TWSE/TPEx 後端、FinMind、Google 登入與 Gemini AI，再加入 TEJ 專業資料模組。

一、GitHub Pages 前端
-------------------
1. 解壓縮本 ZIP。
2. 將根目錄全部檔案上傳到原本 Repository：SeanLee0804/twse-ai-dashboardv1 的根目錄。
3. 以本包中的檔案覆蓋同名檔案，並新增 tej-addon.js、tej_integration.py、test_tej_integration.py、README_TEJ.md、TEJ_TABLES.md。
4. GitHub Pages 會自動更新。網址維持：
   https://seanlee0804.github.io/twse-ai-dashboardv1/

二、Render 後端
--------------
Render 服務維持：twse-ai-data-api
後端網址維持：https://twse-ai-data-api.onrender.com/

在 Render → twse-ai-data-api → Environment 確認以下變數：

必須保留既有設定：
- GOOGLE_CLIENT_ID
- ALLOWED_ORIGINS
- AI_ALLOWED_EMAILS
- GEMINI_API_KEY
- FINMIND_TOKEN（若原本有使用）

新增：
- Key：TEJ_API_KEY
- Value：你的 TEJ REST API Key

不要把 TEJ_API_KEY 或 GEMINI_API_KEY 寫進 api-config.js、HTML、JavaScript、GitHub 或任何公開檔案。

本包 render.yaml 已加入 TEJ_API_KEY（sync: false），可供 Render Blueprint 使用。若 Render 已有現存環境變數，請確認舊值保留，不要因重新套用設定而清空。

三、驗證
--------
1. 後端健康檢查：
   https://twse-ai-data-api.onrender.com/api/health
2. 行情來源診斷：
   https://twse-ai-data-api.onrender.com/api/diagnostics
3. 前端使用原本的管理員 Google 帳號登入。
4. 個股頁的 AI 診斷按鈕旁會出現「TEJ 財報／籌碼」。點擊後會帶入目前股票並載入 TEJ 資料。
5. 上方導覽列會新增「TEJ 專業研究」頁，可檢查 API Key、授權資料表、額度、查詢欄位、歷史 K 線、估值、因子及回測。

TEJ 頁面只開放 AI_ALLOWED_EMAILS 中的管理員帳號；訪客與一般使用者不會取得 TEJ API 資料。

四、Windows 本機測試
-------------------
在專案根目錄開啟 PowerShell：

  py -m unittest -v test_tej_integration.py
  py server.py

如需本機 TEJ 測試，可在目前 PowerShell 工作階段設定：

  $env:TEJ_API_KEY="你的 TEJ API Key"
  py server.py

本機測試結束後關閉該 PowerShell 工作階段即可；不要把金鑰寫入檔案。

五、注意事項
------------
- TEJ K 線使用你提供的 TRAIL/TAPRCD，不是範例文件常見的 TWN/APRCD。
- 七張核心表為 TRAIL/TAPRCD、TAQFII、TATINST1、TAGIN、TASALE、TAIACC、TAIM1A。
- 每張表是否能查詢仍以 TEJ API Key 實際授權清單為準；未授權資料會顯示狀態，不會用假資料補齊。
- TEJ 歷史日資料不是盤中逐筆即時行情。
- 回測模型未計交易成本、稅費、滑價與股利，僅供研究測試。
- TEJ API 使用量依你的方案計算；個股快照有快取，避免每次重複撈取。
- Gemini 只會收到已成功載入的 TEJ 資料，不會將缺失值當成真實數字。


v3.1 更新：已登入 Google 的會員，頁面上方橫向行情列會改為顯示該帳號的星號自選股；訪客仍顯示預設焦點股。點擊橫列任一股票可直接開啟該股分析。自選資料沿用現有瀏覽器本機帳號設定，不代表跨裝置雲端同步。
