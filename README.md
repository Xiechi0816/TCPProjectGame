# 拆彈連線（TCP/IP 期末專題）

## 專題成員
- 楊秉叡（第 19 組）
- 黃勁霖（第 19 組）

書面報告：[Readme.pdf](Readme.pdf) ／ [Readme.docx](Readme.docx)　｜　線上版：[https://defuse-link.onrender.com](https://defuse-link.onrender.com)

---

## 專題簡介
本專題為一個 **雙人／多人合作拆彈連線遊戲**，以課程的問答伺服器為基礎延伸，透過 TCP 網路連線讓玩家即時互動。

遊戲中有兩種主要角色：
- **拆彈手**：看得到炸彈模組，但沒有手冊
- **專家**：可以向伺服器查詢拆彈手冊，但看不到炸彈

雙方需要透過溝通，在倒數計時歸零前拆除所有炸彈模組。

---

## 功能特色

### 多房間與多角色支援
- 建立房間後會產生 4 位數配對碼，輸入代碼或掃描 QR Code 即可加入
- 支援多個房間同時進行遊戲，各房間狀態互相獨立
- 角色分為：
  - **拆彈手**：每房 1 人
  - **專家**：每房最多 4 人
  - **觀眾**：每房最多 50 人（可觀看整場進度）
- 房主可設定難度（低／中／高）、模組數量（1～3）、倒數時間（2／3／5 分鐘），也可移除大廳成員

### 資訊隔離與手冊問答
- 炸彈資料只送給拆彈手與觀眾，專家端收不到炸彈內容
- 專家透過關鍵字查詢拆彈手冊（例如「三條線」、「SSH」、「按鈕」），資訊不足時伺服器會反問
- 規則統一存放在 `data/manual.json`，手冊內容與伺服器正解由同一份規則產生

### 炸彈模組與即時同步
- **線路模組**（3～5 條線）
- **封包按鈕**（短按或長按，依燈條顏色在指定時間放開）
- **連接埠鎖**（依協定名稱查埠號並算出 4 位數密碼）
- 每次失誤倒數速度加快 1.25 倍，失誤 3 次或時間歸零即爆炸
- 支援大廳與遊戲內文字聊天

---

## 系統架構設計

本系統採用 **Client–Server 架構**：

![Client 與 Server 的關係](流程圖/Client-Server關係.png)

- **Server（`server/defuse_server.py`、`server/room.py`）**
  - 管理所有 TCP 連線、房間狀態、出題、對錯判定、倒數計時與廣播
  - 所有遊戲判斷皆在 Server 端完成
- **網頁閘道（`client/web_gateway.py`）**
  - 因瀏覽器無法直接建立 TCP socket，閘道負責提供網頁並將 WebSocket 與 TCP 訊息互相轉換
- **Client（`client/static/app.js`）**
  - 負責畫面顯示與傳送玩家操作

### 運作流程圖

| Server 流程 | Client 流程 |
|---|---|
| ![Server 流程](流程圖/server流程.png) | ![Client 流程](流程圖/Client流程.png) |
| **建立房間流程** | **開始遊戲流程** |
| ![建立房間流程](流程圖/建立房間流程.png) | ![開始遊戲流程](流程圖/開始遊戲流程.png) |
| **查手冊流程** | **拆彈流程** |
| ![查手冊流程](流程圖/查手冊流程.png) | ![拆彈流程](流程圖/拆彈流程.png) |
| **斷線處理流程** | **對話流程** |
| ![斷線流程](流程圖/斷線流程.png) | ![對話流程](流程圖/對話流程.png) |

---

## 資料傳輸與多執行緒設計

### 訊息格式與黏包處理
- 傳輸協定：TCP（IPv4），預設 Port `1060`
- 訊框格式：前 4 bytes（大端序無號整數）表示資料長度 + UTF-8 JSON 內容
- 透過長度前綴（length-prefix）解決 TCP 黏包與切包問題，單筆訊息上限 64 KB

### 多執行緒與鎖機制
- Server 為每條連線建立獨立執行緒處理收發，每局遊戲另有計時執行緒
- 使用 `threading.Lock`（保護房間表）與 `threading.Condition`（保護房間狀態與計時）避免多人同時操作造成資料錯亂

---

## 專案目錄結構

```
TCPProjectGame/
├── start.py                 一鍵啟動遊戲伺服器與網頁閘道
├── my_utils.py              共用 socket 工具（改寫自課本 zen_utils.py，★ 為新增行）
├── server/
│   ├── defuse_server.py     TCP 遊戲伺服器主程式
│   ├── room.py              房間管理、狀態機、計時與廣播
│   ├── rules.py             規則解析與答案判定
│   ├── manual.py            手冊關鍵字查詢與反問
│   └── bomb.py              炸彈模組隨機產生器
├── client/
│   ├── web_gateway.py       HTTP 靜態網頁與 WebSocket 轉 TCP 閘道
│   ├── websocket.py         WebSocket 協定實作
│   ├── qr.py                QR Code 產生器
│   └── static/              前端網頁（index.html、app.js、style.css）
├── data/
│   └── manual.json          拆彈手冊規則與埠號資料
├── 流程圖/                  系統與各功能流程圖
├── Readme.docx              期末專題書面報告
└── README.md
```

---

## 安裝與執行

線上版：[https://defuse-link.onrender.com](https://defuse-link.onrender.com)（免費方案閒置 15 分鐘會休眠，首次開啟約需等待一分鐘）

### 執行環境
- Python 3.8 以上（僅使用標準函式庫，無需額外安裝套件）
- 瀏覽器（Chrome 或 Edge）

### 啟動方式

1. 一鍵啟動（同時啟動遊戲伺服器與網頁閘道）：
```bash
python start.py
```
開啟瀏覽器前往 `http://localhost:8080/`，同區網裝置可輸入終端機顯示的 IP 或掃描大廳 QR Code 加入。

2. 分開啟動 Server 與 Client 閘道：
```bash
python server/defuse_server.py
python client/web_gateway.py 127.0.0.1
```

### 遊玩流程
1. 一人建立房間，其餘玩家輸入 4 位數房間代碼加入
2. 至少需要 1 位拆彈手與 1 位專家，由房主按下「開始拆彈」
3. 拆彈手口頭描述炸彈外觀，專家查詢手冊後指揮拆彈
4. 全部模組解除即獲勝；失誤 3 次或時間歸零則失敗

---

## 測試結果
- 多人同時連線建立與加入不同房間，各房間資料獨立不互相干擾
- 拆彈手、專家、觀眾三個畫面依角色正確顯示與隔離資訊
- 失誤時倒數正確加速 1.25 倍，失誤 3 次或歸零正確結束遊戲
- 玩家中途斷線或離開時，系統能正確處理房主交接與房間清理

---

## 未來改進方向
- 新增更多炸彈模組（例如摩斯電碼、迷宮等）
- 加入斷線重連並恢復原角色的功能
- 支援自訂拆彈手冊規則
- 加上語音通話功能方便遠端遊玩

---

## 參考資料
- Foundations of Python Network Programming (3rd ed.)
- 老師課堂講義與範例程式（`zen_utils.py`）
- Python 官方文件（`socket`、`threading`、`json`、`http.server`）
