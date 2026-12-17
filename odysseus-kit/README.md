# Odysseus kit: work like Claude, with GitHub

These pieces set up your Odysseus to work the way you've been using Claude:

| Piece | What it does |
|---|---|
| **Claude as the model** | Odysseus already supports Anthropic's API. You add your key, and Odysseus runs on Claude. |
| `persona/claude-style.md` | A persona (system prompt): do the work, ask only when needed, keep a task list, check the work, finish briefly. |
| `skills/work-like-claude` | The detailed procedure: starting, task lists, research before claims, verifying, memory, scheduled tasks, finishing. |
| `skills/github-pull-requests` | How to change code in your repos: clone → edit → test → push a branch → pull request → watch checks → fix failures. |
| `github_mcp/` → **odysseus-github-mcp.exe** | The GitHub connector that gives Odysseus those abilities, safely. |

## How the GitHub connector keeps your code safe

- It only pushes to branches named `odysseus/...`. It refuses your main branch, never force-pushes, and has **no merge tool**: you merge pull requests yourself.
- It only touches repos on its allow list (`ODIE_GITHUB_REPOS`), and a fine-grained GitHub token limits it further.
- The token stays inside the connector. Local copies are cloned without it, with pushing and saved passwords switched off, so Odysseus's own shell can't push around these rules.
- For a second lock, protect your main branch on GitHub (step 4). Then nothing can push to main without a pull request, even if something else went wrong.

## Setup (about 20 minutes, once)

### 1. Run Odysseus on Claude
1. Create an API key at console.anthropic.com (Settings → API keys) and add a payment method. You pay per use.
2. In Odysseus: **Settings → Add Models → Add API Models**, set **Provider** to **Anthropic**, paste the key, leave **Connection mode** on **Proxy**, press **Test**, then **Add**.
3. In the chat's model picker, choose the newest Claude model listed.

### 2. Add the persona
1. Open the persona picker in the chat and create a new persona named **Claude-style**.
2. Paste everything from [`persona/claude-style.md`](persona/claude-style.md) into its **System prompt**, save, and make it your default.

### 3. Import the two skills
In Odysseus **Skills → Add Skill → Import URL**, import each of these links:
- `https://github.com/nickjcherms-debug/odysseus-companion/tree/main/odysseus-kit/skills/work-like-claude`
- `https://github.com/nickjcherms-debug/odysseus-companion/tree/main/odysseus-kit/skills/github-pull-requests`

If a skill shows as **Draft**, open it and approve or publish it.

### 4. Create a GitHub token, and protect main
1. Go to github.com → your picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Name it "Odysseus", choose an expiration, set **Repository access** to **Only select repositories**, and pick the repos Odysseus may work on.
3. Under **Repository permissions**, set **Contents: Read and write**, **Pull requests: Read and write**, **Issues: Read and write** and **Actions: Read-only** (Metadata becomes read-only automatically). Generate it and copy it.
4. In each of those repos: **Settings → Rules → Rulesets → New branch ruleset**. Target the default branch and turn on **Require a pull request before merging** and **Block force pushes**.

### 5. Add the GitHub connector to Odysseus
1. Install [Git for Windows](https://git-scm.com/download/win) if you haven't already. The connector uses it.
2. Download **odysseus-github-mcp.exe** from the [Latest build release](https://github.com/nickjcherms-debug/odysseus-companion/releases/latest) and put it in a folder such as `D:\odysseus-tools\`.
3. In Odysseus: **Settings → Integrations → Add Integration**, choose a custom **MCP server (stdio)**, and fill in:
   - **Name:** `github`
   - **Command:** `D:\odysseus-tools\odysseus-github-mcp.exe`
   - **Args:** `[]`
   - **Env:**
     ```json
     {"GITHUB_TOKEN": "paste-your-token", "ODIE_GITHUB_REPOS": "nickjcherms-debug/*", "ODIE_GITHUB_WORKDIR": "D:\\odysseus-github"}
     ```
4. Save. It should show **connected** with 11 tools (`github_clone`, `github_push_branch`, `github_open_pull_request`, …).

Keep **Settings → Agent → Tool approval** on **Always ask** while you get used to it.

### 6. Teach it about you
Paste your private memory-seed file into a new chat, as its first lines explain. That file isn't in this repo, because the repo is public.

## Try it

- "In nickjcherms-debug/odysseus-companion, read the README and suggest three improvements. Don't change anything yet."
- "Fix the typo in Command-Table's README and open a pull request."
- "Check my open pull requests and tell me which have failing checks and why."

## Scheduled tasks (examples to ask for)

- "Every weeknight at 9 PM, check my repos' open pull requests and tell me about any failing checks."
- "Every Monday at 7 AM, summarize new issues opened in my repos last week."

## Development

```bash
cd odysseus-kit/github_mcp
pip install -r requirements.txt pytest
python -m pytest -q                       # branch rules, allow list, clone → push → PR → checks → logs
python check_built_program.py python odysseus_github_mcp.py   # talks MCP over stdio
```
