# Legal agent skills (plaudeapi-agents)

Free open-source instruction folders (`SKILL.md` files) that you load into your own AI agent for legal and intellectual property research. New skills are added in weekly batches.

Published by Peter Zhang personally. Free and open source under the MIT licence. Not a service of any law firm.

## Skills

The full list of skills is in `catalog.json` and at https://plaudeapi.com/agents/.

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

- The skill files themselves are free and require no separate account or paid legal database, though you must provide your own compatible AI agent (which may require an account or subscription with your AI provider).
- Scripts use only the Python standard library or plain shell.
- A skill contacts the internet only at hosts listed in its `SOURCES.md`, or, where its `SKILL.md` says so, official government sites reached by following links from those hosts. It only reads those pages.
- A skill does not read passwords, keys, browser data, or other credentials.
- A skill does not send your content to outside websites without asking first. Your prompts are still processed by your chosen AI agent and its model provider.

## About these skills

Every skill here deals with legal topics and carries this line:

This skill is a general software tool. It is not legal, medical or financial advice and does not replace a licensed professional.

Each skill names the jurisdiction its sources cover and lists its primary sources, with the date they were read, in `SOURCES.md`.

## Reporting a problem

Open an issue on this repository. For a security problem see `SECURITY.md`.

## Licence

MIT. See `LICENSE`.
