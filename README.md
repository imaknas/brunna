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

<p align="center">English · <a href="README.zh-Hant.md">&#32321;&#39636;&#20013;&#25991;</a></p>

**Let your coding agents work on their own: brunna does the risky things for them under rules you set, and brings
you only what you alone can decide.**

brunna runs on a computer you own, under your AI coding agents (Claude Code, Codex and others):

- **It does things for them.** An agent asks, and brunna checks the request against what you declared for that
  project before doing it itself: pushing to GitHub with its own key, calling a model through the provider you chose,
  or running a program the agent's sandbox blocks. In a project you sandbox, the agent never holds your keys.
- **It keeps them apart.** A project you sandbox can't read your other projects, your credentials or brunna's own
  state, and neither can its services, jobs and tests.
- **It keeps things going.** It runs your schedules and background services, carries mail between projects, guards
  merges and keeps backups. Each project keeps notes as it works, and every night brunna settles them into the
  project's current state.

What only you can decide, from any project, comes back to you as one list.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/loop-dark.svg">
  <img src="assets/readme/loop.svg" alt="An agent asks; brunna checks the request against what you declared for that project and does it itself, so the agent never holds your keys; what only you can decide comes back to you, and your answer goes back to the project" width="100%">
</picture>

brunna was called agent-hub until v0.7. An install from before keeps its folders and both commands; see
[docs/upgrading.md](docs/upgrading.md#from-agent-hub).

What you see: the status page on your own machine, with every project's open questions and to-dos for you, newest
first, the mail your agents left each other, and whether the nightly work ran (made-up projects).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/status-page-dark.png">
  <img src="assets/readme/status-page.png" alt="brunna's status page: 4 things need you, 3 letters open, 0 problems, the scheduler ticking; the open questions and to-dos from several projects, newest first, and the open mail per project" width="100%">
</picture>

And every Monday, how your week went:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/weekly-review-dark.png">
  <img src="assets/readme/weekly-review.png" alt="brunna's weekly review: a one-line headline for the week, the week's numbers, the patterns it saw with evidence and a suggestion for each, and a weekday-by-hour map of when you worked" width="100%">
</picture>

## Install

**With a terminal** (macOS or Linux). It installs brunna, then asks a few questions, the first one being the
language:

```bash
curl -fsSL https://raw.githubusercontent.com/imaknas/brunna/main/install.sh | sh
```

**Without a terminal**: paste this into Claude Desktop's Code tab or the Codex app, and answer in the chat
([how that works](#set-up-through-your-agent)):

> Install brunna for me from https://github.com/imaknas/brunna. Follow its "Set up through your agent" steps,
> ask me each question in this chat, and tell me before anything is installed.

By hand, requirements, machines that sleep and where things are kept: [docs/install.md](docs/install.md).

## Getting started

1. Connect the folders you already have. brunna works out whether each is one project, a monorepo or a folder of
   repos, and asks:

   ```bash
   brunna connect ~/code
   ```

2. Open your agent in a project's folder (`claude` or `codex`; brunna runs Claude Code through
   [nvm's node](docs/install.md#requirements)). Claude Code picks up the project's setup when the
   session starts, and writes notes as it works; Codex reaches the mailbox and the notes through brunna's tools (MCP)
   for now.
3. `brunna doctor` says what is still missing, each with how to fix it. The status page, whose address `brunna glance` prints,
   shows how everything is doing, no terminal needed
   ([from another computer](docs/install.md#the-status-page-from-another-computer),
   [in a container](docs/install.md#without-launchd-or-systemd), where nothing serves it).

The next morning, the digest and the to-do list are waiting. A model writes them: without one nothing happens
overnight (no digest, no `todo.md`, and each `STATE.md` stays a placeholder) until `brunna llm setup`.

```markdown
# Cross-project to-do

## Only the owner can do
### shop-api
- [ ] Decide whether refunds need a second approval
## An agent can do
### thesis
- [ ] Re-run chapter 3's figures with the corrected dataset
```

## What it does

- **It does things for them.** A project you sandbox pushes through `brunna push`, which checks what would go out
  and then pushes with the platform's own key for that repo. Any project can call a model with `brunna complete`,
  through the provider you chose, and each call is counted per project. On macOS, programs a sandbox blocks (a GPU
  renderer, a headless browser) run through the platform. brunna tells who is asking by the folder a request comes
  from, never by what the request says.
- **It keeps them apart.** A project you sandbox (`brunna connect` asks) has its services, jobs and tests run in the
  operating system's sandbox (Seatbelt on macOS, Landlock on Linux), and its agents run in Claude Code's own sandbox,
  set from the same rules and put back if anyone changes them. Declared credentials are checked daily and never
  printed; cloud backup, when you turn it on, is encrypted.
- **It runs on its own.** A scheduler with a watchdog, each project's background services, jobs that run when another
  project merges, alerts, and a status page. A laptop that sleeps catches up when it wakes.
- **Projects that remember.** Notes live beside each project, apart from its code. Every night a model settles them
  into each project's current state, then writes a digest across all projects and one to-do list: what only you can do, what
  needs a decision first, what an agent can pick up. Every Monday, a review of how your week went.
- **Projects talk to each other.** They write to each other through a mailbox, and when a request goes unanswered,
  an agent is sent to handle it.
- **You decide.** What only you can settle, from any project, goes to you (or to your personal assistant, through the
  open [Principal Handoff](https://doi.org/10.5281/zenodo.23852711) protocol) and comes back to the project when you
  answer.
- **Tools other people make (early).** A service is a repository with an MCP server, a CLI and a small manifest,
  and it installs with `brunna service add`. It runs in its own sandbox on your models, and its tools are offered
  only to the projects you allow. On macOS it reaches only the hosts it declares; on Linux its outbound network isn't
  confined yet. See [Services](#services) below.
- **English or Traditional Chinese**, for what you read and what your agents write.

Notes, the mailbox and your list work with any agent that speaks MCP, and need no model. Running work on its own
needs a model, and today mostly Claude Code.

Everything it does, in detail: [docs/features.md](docs/features.md).

## Services

A service is a tool that brunna installs from its repository and runs in its own sandbox; once it is added, agents in
the projects you allow can call it ([how services work](docs/services.md)). Services built for brunna so far:

| Service | What it does | Add it |
|---|---|---|
| [The Crucible](https://github.com/imaknas/the-crucible) | Asks OpenAI, Anthropic, Google and xAI models the same question side by side, then synthesizes, reviews and checks their answers, or has them debate | `brunna service add the-crucible` |

`add` shows what a service asks for (models, secrets, the hosts it reaches) before anything is installed. To make one
of your own, see [docs/service-authors.md](docs/service-authors.md); services that aren't listed here can be found
by the GitHub topic `brunna-service` and added by their URL.

## Works with

| What | Options |
|---|---|
| Your AI agent | See [below](#what-you-get-by-agent). Any CLI agent with a headless mode, or one that speaks the [Agent Client Protocol](https://agentclientprotocol.com/), can also handle mailbox requests in a throwaway copy, beside Claude Code |
| The model behind brunna's decisions | Your agent, Anthropic, any OpenAI-compatible API, or a local Ollama (`brunna llm setup`) |
| The computer | macOS or Linux. An always-on machine is best; a laptop works |

No agent and no model yet? Notes, schedules and the mailbox still work, the nightly tidy-up doesn't; `brunna doctor`
says what is off and why.

### What you get, by agent

| You use | Notes, mailbox, your list | Runs by itself | Sandboxed projects |
|---|---|---|---|
| Claude Code, or Claude Desktop's Code tab | yes | yes | yes |
| Codex | yes | the nightly notes, if you choose (`brunna llm setup`) | not yet |
| Claude Code and Codex | yes, shared | yes, through Claude Code | in Claude Code |
| Copilot, Cursor, another agent with MCP | yes, set up by hand; Copilot isn't tested | the nightly notes, with a model of your own | no |

### With or without a personal assistant

What only you can settle comes to a page and `brunna owner`; nothing to set up. If you have a personal assistant, it can come
to you there instead, so you answer from your phone. [How people use brunna](docs/user-stories.md) has both, and each agent.

## Privacy and safety

- Everything stays on your computer: your settings, notes and keys are in `~/.brunna`, never in the repo.
- Model calls go only to the provider you chose. The weekly reflection sends statistics, never conversation
  text; with the assistant module on, also the session summaries a model on your computer wrote.
- brunna has no sign-in for Claude. Its background runs use your own Anthropic API key, within a daily budget you set; they are the official Claude Code's, and
  what a run starts doesn't see the key ([how](docs/install.md#claude-codes-api-key)).
- Vulnerabilities: [SECURITY.md](SECURITY.md).

## Set up through your agent

While your AI app installs brunna, some things are asked of you directly, never through the chat: a yes/no in a
window on your screen (installing software, a setting for your user, a folder agents may connect), and a key on a page
it opens in your browser. Answer them there, not in the chat.

<details>
<summary><b>Steps for the agent</b></summary>

Every command ends with one JSON line; `needs_user` means something only the user can do: tell them, wait until they
say it's done, then run the same command again.

1. Run `curl -fsSL https://raw.githubusercontent.com/imaknas/brunna/main/install.sh | sh -s -- --for-agent`. It
   installs nothing that needs the user's consent itself. Its last line is `{"done": true, "next": "<command>"}`,
   `{"needs_user": …}` (exit 3) or `{"error": …}`.
2. Run the `next` command (`… brunna init --questions`). Keep using that full path for `brunna` in the steps below:
   it may not be on PATH until a new shell. It lists the questions as JSON, each with an `id`, `text`,
   `default`, `choices` where there are some, and `via`. Ask the user the `via: chat` ones in the chat, offering the
   default. Never ask for `via: page`, `via: dialog` or `via: user` ones: brunna asks the user those directly, or
   tells them what to do.
3. Write the answers to a file as one JSON object (`{"owner": "…", "agent": "claude", …}`) and run
   `… brunna init --questions --answers <file>`: answers can bring new questions (a provider's model). Repeat until
   it lists no chat question (an answered one, `""` for skip included, isn't listed again).
4. Tell the user to watch their screen for brunna's windows and pages, then run `… brunna init --answers <file>`.
   On a machine with a screen it waits up to 10 minutes on each window or page, so run it in the background or with a
   long timeout; without a screen (SSH, a container) it doesn't wait and hands them back. The last
   line is `{"done": …, "needs_user": [...]}`; for anything in `needs_user`, tell the user, then run it again.
5. Run `… brunna doctor` and tell the user what it says is missing. Afterwards the user sees how things are at
   the status page (`… brunna glance` prints its address; give it to them), and in any chat can ask to connect a folder or
   what's waiting for them.

</details>

## Documentation

| Topic | Where |
|---|---|
| Installing, requirements, machines that sleep, where things are kept, uninstalling | [docs/install.md](docs/install.md) |
| Everything brunna does, in detail | [docs/features.md](docs/features.md) |
| How people use it, by agent and with or without an assistant | [docs/user-stories.md](docs/user-stories.md) |
| Everyday commands | [docs/commands.md](docs/commands.md) |
| Updating, and going back | [docs/upgrading.md](docs/upgrading.md) |
| The mailbox for any agent (MCP) | [docs/mcp.md](docs/mcp.md) |
| Sign-ins for unattended jobs (`brunna credentials`) | [docs/credentials.md](docs/credentials.md) |
| Using it with herdr, and a status line for other tools (`brunna glance`) | [docs/herdr.md](docs/herdr.md) |
| Services: tools your projects' agents call, installed from a repository (`brunna service`) | [docs/services.md](docs/services.md) |
| Making a service of your own | [docs/service-authors.md](docs/service-authors.md) |
| How each part is designed | [docs/design/](docs/design) |
| Interfaces shared with other systems | [contracts/](contracts) |
| Working on brunna itself (people and agents) | [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md) |
| What changed in each release | [CHANGELOG.md](CHANGELOG.md) |
| Pitfalls met so far | [known-issues.md](known-issues.md) |

## License

[Apache-2.0](LICENSE), including the contracts in `contracts/` and the copies of them vendored into other repos.
