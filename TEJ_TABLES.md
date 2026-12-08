# TEJ TRAIL 七張核心資料表

此清單依使用者提供的 TEJ 試用資料庫畫面與欄位截圖整理。實際查詢前仍會向 TEJ 取得 metadata 並依 API Key 授權驗證。

| 表 | 核心欄位／用途 |
|---|---|
| `TRAIL/TAPRCD` | `coid`、`mdate`、`open_d`、`high_d`、`low_d`、`close_d`、`volume`、`amount`、`roi`、`per_tej`、`pbr_tej`、`div_yid` |
| `TRAIL/TAQFII` | `coid`、`mdate`、`ttl_stk`、`inv_pct`、`rem_stk`、`rem_pct` 等外資持股欄位 |
| `TRAIL/TATINST1` | `coid`、`mdate` 與外資、投信、自營商買賣欄位；以 metadata 中文名稱動態辨識 |
| `TRAIL/TAGIN` | `coid`、`mdate`、融資／融券餘額、買進、賣出、增減、使用率等欄位；以 metadata 動態辨識 |
| `TRAIL/TASALE` | `coid`、`mdate`、`d0001`～`d0007`、`t8107`、`t8111`、`r18`、`t8133`、`t8134`、`r25`、`r26`、`r26a` 等月營收與成長欄位 |
| `TRAIL/TAIACC` | `id`、`code`、`acseq`、`cname`、`ename`、`unit`、`cgrp`、`egrp` |
| `TRAIL/TAIM1A` | `coid`、`mdate`、`acc_code`、`acc_value` |

## 對照邏輯

`TAIM1A.acc_code` 會對照 `TAIACC.code`，把財報代碼轉成中文科目名稱、英文名稱、單位與分類。若 TAIACC 沒有授權或沒有對到科目，程式保留原始 `acc_code`，不會自行猜名稱。

`TATINST1`、`TAGIN` 等欄位較多的表不使用未驗證的硬編碼欄位清單；程式會先讀 metadata 的欄位名稱、中文名稱、說明與單位，再選取存在的欄位。資料探索頁仍可檢視完整 metadata。
