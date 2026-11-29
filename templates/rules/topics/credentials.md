<!-- about: before adding, moving or removing a credential (API key, token, password) this project uses -->
## Credentials (API keys, tokens, passwords)

- **Values live only where version control doesn't reach**: the service's runtime directory (`.env`, `secrets/`,
  `data/secrets/` in `~/services/<project>/`) or the workspace's `.env*`, `chmod 600`. Before a commit, check
  `git diff --cached` for anything that slipped in; scan a public repo with a tool such as gitleaks.
- **Code reads only environment variables or configured paths**: the repo holds only templates such as `.env.example`
  and explanations, never default values. When a value is missing or no longer works, fail visibly and notify someone;
  **never degrade silently** (switching to other credentials, another model or service): that is an invisible failure.
- **Which credentials this project uses is declared in the platform's project registry** (this project's entry;
  `brunna manifest` shows it, run in this project's folder), under `secrets:` (name, location and expiry only, **never the value**); the
  platform checks every day that each one exists, is backed up and is not about to expire, and alerts on problems.
  The platform's confined agent runs of this project (agent jobs with `allow:`, mail handlers) can't read or write the
  declared ones (or a copy of one at the same path anywhere in the project) with their file tools; a script a
  `Bash(...)` rule starts, or a tool server the job names, still runs as the user and can. To add, remove or move one,
  send a manifest.update (`brunna rules registry` says how).
- **Machine-level credentials belong to the platform** (claude's login/token, the platform's Discord, backups): don't
  keep a copy of them in the project, and don't read the credential files under `~/.claude` yourself; if you need one,
  write to brunna.
- **Only {{owner}} can issue new ones at an external service, revoke or replace them**: write it as a {{tag_owner}}
  to-do, saying which service and why.
- **Open source**: any credential that has ever been in git history counts as leaked; revoke it before going public
  (rewriting history is not enough, others may have cloned it); deployment settings that point at this machine go in a
  settings file that is not in the repo.
