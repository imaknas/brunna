<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/wordmark-dark.svg">
    <img src="assets/logo/wordmark.svg" alt="brunna" width="420">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/imaknas/brunna/actions/workflows/ci.yml"><img src="https://github.com/imaknas/brunna/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/imaknas/brunna/releases"><img src="https://img.shields.io/github/v/release/imaknas/brunna" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
</p>

<p align="center"><a href="README.md">English</a> · 繁體中文</p>

**放手讓你的 coding agent 自己去做。有風險的事交給 brunna，它會照你定的規則替它們辦；只有你能決定的事，才會回到你手上。**

brunna 裝在你自己的電腦上，墊在你的 AI coding agent(Claude Code、Codex 等)底下，做三件事：

- **替它們做。** agent 需要做什麼時，會先向 brunna 提出要求；brunna 對照你替那個專案宣告過的內容檢查之後，再由自己
  去做，像是用它自己的 key 推到 GitHub、用你選的 provider 呼叫模型，或是跑 agent 的沙箱擋住的程式。所以在設成沙箱
  的專案裡，agent 從頭到尾都拿不到你的 key。
- **把它們隔開。** 你設成沙箱的專案讀不到其他專案和你的憑證，也讀不到 brunna 自己的資料；它底下的服務、排程工作和
  測試也一樣。
- **讓事情持續運轉。** 它會照排程跑工作、讓背景服務一直開著，也會在專案之間傳信、在合併前把關，並且幫你備份。至於
  每個專案自己記下的筆記，則由 brunna 每晚整理進專案的目前狀態。

而只有你能決定的事，不管是哪個專案提出的，最後都會整理成一份清單，回到你手上。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/loop.zh-Hant-dark.svg">
  <img src="assets/readme/loop.zh-Hant.svg" alt="agent 先向 brunna 提出要求;brunna 對照你替那個專案的宣告檢查過後，再由自己去做，所以 agent 拿不到你的 key。只有你能決定的事會回到你手上，而你的回答會再送回那個專案" width="100%">
</picture>

brunna 在 v0.7 以前叫 agent-hub。之前裝的會保留原本的資料夾,兩個指令名稱都能用;見
[docs/upgrading.md](docs/upgrading.md#from-agent-hub)。

實際畫面:你自己電腦上的狀態頁。各專案要你回答的問題、要你做的事，新的在前;agent 之間互寄、還沒結的信;
每晚的工作有沒有跑(專案是虛構的)。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/status-page.zh-Hant-dark.png">
  <img src="assets/readme/status-page.zh-Hant.png" alt="brunna 的狀態頁:4 件等你處理、3 封信未結、0 個問題、排程器正常;幾個專案要你回答的問題和待辦，新的在前，以及各專案未結的信" width="100%">
</picture>

每週一，還有這週怎麼過的回顧:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/weekly-review.zh-Hant-dark.png">
  <img src="assets/readme/weekly-review.zh-Hant.png" alt="brunna 的每週回顧:一句這週的標題、這週的數字、看到的模式(各附依據和建議)，以及一週每天每小時的工作分布" width="100%">
</picture>

## 安裝

**會用終端機**(macOS 或 Linux):貼這一行，裝好後它會問你幾個問題，第一題是語言:

```bash
curl -fsSL https://raw.githubusercontent.com/imaknas/brunna/main/install.sh | sh
```

**不用終端機**:把下面這段貼進 Claude Desktop 的 Code 分頁或 Codex App,在對話裡回答它
([過程怎麼進行](#交給你的-ai-app-安裝)):

> 幫我從 https://github.com/imaknas/brunna 安裝 brunna。照它 README 裡「Set up through your agent」的步驟做,
> 每個問題都在這個對話裡問我，要安裝任何東西之前先告訴我。

手動安裝、需求、會睡眠的電腦、檔案放在哪裡:[docs/install.md](docs/install.md)(英文)。

## 開始用

1. 接上你已經有的資料夾。brunna 會判斷每個資料夾是一個專案、一個 monorepo,還是一個放了好幾個 repo 的資料夾，
   再問你:

   ```bash
   brunna connect ~/code
   ```

2. 在專案資料夾裡打開你的 agent(`claude` 或 `codex`;brunna 用
   [nvm 的 node](docs/install.md#requirements) 跑 Claude Code)。session 開始時，Claude Code 會載入這個專案的設定，邊做事邊寫筆記;Codex 目前透過 brunna 的工具
   (MCP)用信箱和筆記。
3. `brunna doctor` 會列出還缺什麼，每項都附上怎麼補。狀態頁(網址用 `brunna glance` 看)讓你不開終端機也能看到
   一切是否正常([從別台電腦看](docs/install.md#the-status-page-from-another-computer)、
   [在容器裡](docs/install.md#without-launchd-or-systemd)沒有東西替你開這個網址)。

隔天早上，摘要和待辦清單已經在等你。它們是模型寫的:沒有模型，晚上什麼都不會發生(沒有摘要、沒有 `todo.md`，
每個 `STATE.md` 都停在佔位的樣子)，直到你跑 `brunna llm setup`。

```markdown
# 跨專案待辦

## 只有 Alex 能做
### shop-api
- [ ] 決定退款要不要第二個人核准
## agent 可以做
### thesis
- [ ] 用修正過的資料集重跑第三章的圖
```

## 它做什麼

- **替它們做。** 設成沙箱的專案要推送時，會透過 `brunna push`：平台先檢查要推出去的內容，確認沒問題之後，再用它
  自己為那個 repo 準備的 key 推上去。任何專案要呼叫模型，都可以用 `brunna complete`,走的是你選的 provider,而且每次
  呼叫都會按專案記帳。至於被沙箱擋住的程式(像是 GPU 算圖或 headless 瀏覽器),在 macOS 上則由平台代為執行。平台判斷
  是誰在要求，看的是請求從哪個資料夾來，而不是請求裡自己寫了什麼。
- **把它們隔開。** 設成沙箱的專案(`brunna connect` 會問你),它的服務、排程工作和測試都會在作業系統的沙箱裡跑
  (macOS 用 Seatbelt,Linux 用 Landlock);它的 agent 則在 Claude Code 自己的沙箱裡跑，用的是同一份規則，這份設定就算
  被改掉，也會被寫回去。宣告過的憑證每天都會檢查，但從不顯示出來;雲端備份要你自己打開，一旦打開就會加密。
- **自己會跑。** 它有排程器和看門狗，會讓各專案的背景服務持續運作、在別的專案合併時觸發對應的工作，出問題時發出
  警報，並且提供一個狀態頁。就算筆電睡著了，醒來之後也會把錯過的補跑完。
- **記得自己的專案。** 筆記放在每個專案旁邊，和程式碼分開。每天晚上，模型會把它們整理進每個專案的目前狀態，再產生
  一份跨專案的摘要和一份待辦，分成只有你能做的、要先決定的，以及 agent 可以接手的。每週一，還會有一份這週過得怎麼樣
  的回顧。
- **專案之間會溝通。** 專案之間可以透過信箱互相寄信;如果有請求一直沒人接，平台就會派 agent 去處理。
- **你來決定。** 只有你能拍板的事，不管來自哪個專案，都會交給你(或是透過開放的
  [Principal Handoff](https://doi.org/10.5281/zenodo.23852711) 協定，交給你的個人助理);等你回答之後，再送回原本的專案。
- **別人做的工具(早期)。** 一個服務其實就是一個 repo,裡面有 MCP server、CLI 和一份小小的 manifest,用
  `brunna service add` 就能安裝。它會在自己的沙箱裡跑、用你的模型，而它的工具只會開給你允許的專案。在 macOS 上，它只連得到
  自己宣告過的主機;不過在 Linux 上，它的對外網路目前還沒有限制。詳見下面的[服務](#服務)。
- **英文或繁體中文**,不管是你看到的，還是 agent 寫的，都可以選。

筆記、信箱和你的清單，只要是支援 MCP 的 agent 都能用，而且不需要模型;但如果要讓它自己跑，就需要一個模型，目前大多還是
要 Claude Code。

完整功能說明:[docs/features.md](docs/features.md)(英文)。

## 服務

服務是 brunna 從 repository 安裝、放在自己的沙箱裡執行的工具;裝好之後，你允許的專案裡的 agent 就能呼叫它
([服務怎麼運作](docs/services.md),英文)。目前為 brunna 做好的服務有:

| 服務 | 它做什麼 | 怎麼加 |
|---|---|---|
| [The Crucible](https://github.com/imaknas/the-crucible) | 同時問 OpenAI、Anthropic、Google 和 xAI 的模型同一個問題，再把它們的回答綜合、互相審查和查核，或是讓它們辯論 | `brunna service add the-crucible` |

`add` 在安裝任何東西之前，會先列出這個服務要什麼(模型、secret、會連到哪些主機)。如果想自己做一個，請看
[docs/service-authors.md](docs/service-authors.md)(英文);沒列在這裡的服務，可以在 GitHub 上用 `brunna-service`
這個 topic 找到，再用它的網址加進來。

## 可以搭配

| 項目 | 可以用 |
|---|---|
| 你的 AI agent | 見[下面](#各個-agent-能用到什麼)。任何有 headless 模式的 CLI agent,或支援 [Agent Client Protocol](https://agentclientprotocol.com/) 的 agent,也可以和 Claude Code 搭配，在拋棄式副本裡處理信箱的請求 |
| brunna 做判斷用的模型 | 你的 agent 自己的登入、Anthropic、任何相容 OpenAI 的 API,或本機的 Ollama(`brunna llm setup`) |
| 電腦 | macOS 或 Linux。一直開著的機器最好，筆電也可以 |

還沒有 agent 或模型?筆記、排程和信箱照樣能用，每晚的整理不會跑;`brunna doctor` 會說哪些功能關著、為什麼。

### 各個 agent 能用到什麼

| 你用 | 筆記、信箱、你的清單 | 自己會跑 | 沙箱專案 |
|---|---|---|---|
| Claude Code,或 Claude Desktop 的 Code 分頁 | 有 | 有 | 有 |
| Codex | 有 | 每晚整理筆記,要自己選(`brunna llm setup`) | 還沒有 |
| Claude Code 加 Codex | 有，共用 | 有,由 Claude Code 做 | 在 Claude Code 裡 |
| Copilot、Cursor 或其他支援 MCP 的 agent | 有,要自己設定;Copilot 沒實測 | 每晚整理筆記,要自己準備模型 | 沒有 |

### 有沒有個人助理

只有你能決定的事,會到狀態頁和 `brunna owner`,不用設定。有個人助理的話,可以改成送到它那裡,你在手機上就能回答。
[大家怎麼用 brunna](docs/user-stories.md)(英文)有兩種情況,以及每個 agent 的用法。

## 隱私與安全

- 一切都留在你的電腦上：設定、筆記和金鑰放在 `~/.brunna`,不在 repo 裡。
- 模型呼叫只送到你選的 provider。每週回顧送的是統計數字，從不送對話內容;開了助理模組時，
  還會送你電腦上的模型寫的 session 摘要。
- brunna 沒有自己的 Claude 登入。背景執行用你自己的 Anthropic API key,在你設的每日預算之內;執行的是官方 Claude Code,它啟動的程式看不到 key
  ([說明](docs/install.md#claude-codes-api-key))。
- 回報漏洞:[SECURITY.md](SECURITY.md)。

## 交給你的 AI App 安裝

AI App 幫你安裝 brunna 的過程中，有些事會直接問你，不經過對話：螢幕上跳出的視窗問你「是/否」(安裝軟體、改你
使用者層級的設定、允許 agent 接上哪個資料夾),以及瀏覽器裡開一個頁面讓你輸入金鑰。請在那裡回答，不要貼進對話。

給 agent 的步驟在英文版 README 的「Set up through your agent」;貼上的那段話會叫 agent 去照著做。

## 文件(英文)

| 內容 | 文件 |
|---|---|
| 安裝、需求、會睡眠的電腦、檔案放在哪裡、移除 | [docs/install.md](docs/install.md) |
| brunna 做的每件事 | [docs/features.md](docs/features.md) |
| 大家怎麼用:各 agent、有沒有助理 | [docs/user-stories.md](docs/user-stories.md) |
| 搭配 herdr 使用,以及給其他工具用的狀態摘要(`brunna glance`) | [docs/herdr.md](docs/herdr.md)(英文) |
| 日常指令 | [docs/commands.md](docs/commands.md) |
| 更新與退回 | [docs/upgrading.md](docs/upgrading.md) |
| 給任何 agent 用的信箱(MCP) | [docs/mcp.md](docs/mcp.md) |
| 無人看管的工作要用的登入(`brunna credentials`) | [docs/credentials.md](docs/credentials.md) |
| 服務：從 repository 安裝、讓各專案的 agent 呼叫的工具(`brunna service`) | [docs/services.md](docs/services.md)(英文) |
| 自己做一個服務 | [docs/service-authors.md](docs/service-authors.md)(英文) |
| 每個部分的設計 | [docs/design/](docs/design) |
| 跟其他系統共用的介面 | [contracts/](contracts) |
| 參與開發(人和 agent) | [CONTRIBUTING.md](CONTRIBUTING.md)、[AGENTS.md](AGENTS.md) |
| 每個版本改了什麼 | [CHANGELOG.md](CHANGELOG.md) |
| 目前踩過的坑 | [known-issues.md](known-issues.md) |

## 授權

[Apache-2.0](LICENSE),包括 `contracts/` 裡的介面，以及被複製到其他 repo 的那些副本。
