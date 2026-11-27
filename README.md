# plaudeapi-agents

Free, open-source legal agent skills. Each skill is a folder with a `SKILL.md` that an AI agent can load. New skills are added in weekly batches.

Published by Peter Zhang personally. Free and open source under the MIT licence. Not a service of any law firm.

## Skills

The list of skills is in `catalog.json` and on https://plaudeapi.com/agents/ .

## Install

Claude Code plugin:

```
/plugin marketplace add peterzhang12312-jpg/plaudeapi-agents
/plugin install plaudeapi-agents@plaudeapi-agents
```

One skill by hand:

```
git clone https://github.com/peterzhang12312-jpg/plaudeapi-agents
```

Then copy `skills/<slug>` into your agent's skills folder (for Claude Code: `~/.claude/skills/`).

Any other agent that reads `SKILL.md` folders:

```
cp -r plaudeapi-agents/skills/<slug> <your agent's skills folder>/
```

## What a skill may and may not do

- No paid service or account is needed to use a skill.
- Scripts use only the Python standard library or plain shell.
- A skill contacts the internet only at hosts listed in its `SOURCES.md`.
- A skill never reads passwords, keys, browser data or other credentials.
- A skill tells you before it sends your content to any outside service.

## About these skills

Every skill here deals with legal topics and carries this line:

This skill is a general software tool. It is not legal, medical or financial advice and does not replace a licensed professional.

Each skill names the jurisdiction its sources cover and lists its primary sources, with the date they were read, in `SOURCES.md`.

## Reporting a problem

Open an issue on this repository. For a security problem see `SECURITY.md`.

## Licence

MIT. See `LICENSE`.
