TWSE Pro v3.5 部署步驟

1. 將 ZIP 內完整檔案覆蓋 GitHub 專案根目錄，提交並推送。
2. Supabase -> SQL Editor：執行 SUPABASE_SETUP.sql（若已建立相同資料表可重複執行）。
3. Render Environment 確認：
   SUPABASE_URL=https://<project-ref>.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=你的 Supabase service_role secret
   FINMIND_TOKEN=你的 FinMind token
   GEMINI_API_KEY=你的 Gemini API key
   GOOGLE_CLIENT_ID=你的 Google OAuth Client ID
   AI_ALLOWED_EMAILS=管理員 Google Email
   TEJ_API_KEY=你的 TEJ API Key（若使用 TEJ）
4. SUPABASE_URL 請使用專案根網址；程式也會自動去除誤貼的 /rest/v1 尾綴。
5. Render 儲存並重新部署，等待 Live。
6. 網站重新整理後，先登入 Google，再測試雲端自選股、AI 日報與法人資料。
7. 若畫面顯示「API 權限不足」，請檢查該帳號的 API 金鑰、訂閱方案與資料集授權；不要用其他數字替代。
8. 若顯示「Supabase 資料表不存在或尚未加入 schema cache」，請確認已執行 SUPABASE_SETUP.sql。這不是 API 權限不足。

安全：不要將任何 API Key 或 Service Role Key 放進前端檔案、GitHub 或傳送給他人。

注意：本版通過自動化測試，但真實 API 授權仍須由部署後的帳戶環境驗證。
