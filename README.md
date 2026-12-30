# Legal agent skills (plaudeapi-agents)

Free open-source instruction folders (`SKILL.md` files) that you load into your own AI agent for legal and intellectual property research. New skills are added in weekly batches.

Published by Peter Zhang personally. Free and open source under the Apache License 2.0. Not a service of any law firm.

## Skills

The full list of skills is in `catalog.json` and at https://plaudeapi.com/agents/.

## Install

Claude Code plugin:

```
/plugin marketplace add peterzhang12312/plaudeapi-agents
/plugin install plaudeapi-agents@plaudeapi-agents
```

One skill manually (Claude Code or any other agent that reads `SKILL.md` folders):

1. On the [GitHub repository page](https://github.com/peterzhang12312/plaudeapi-agents), click the green "Code" button, then "Download ZIP", and unzip it (or run `git clone https://github.com/peterzhang12312/plaudeapi-agents` in a terminal). The unzipped folder is named `plaudeapi-agents-main`; on Windows it may sit inside a second folder of the same name. The skills are in its `skills` folder.
2. Copy the whole skill folder, not single files, for example `skills/legal-question-guide`, into your agent's skills folder. For Claude Code that is the hidden `.claude/skills/` folder in your home folder (`~/.claude/skills/` on Mac/Linux, `C:\Users\<your name>\.claude\skills\` on Windows). Create the `.claude` and `skills` folders if they do not exist yet.
3. Start a new agent session after copying, so the skill is found.

One skill, `patent-search-planner`, includes an optional script. It needs Python 3, which many Windows machines run as `python` rather than `python3`.

## What a skill may and may not do

- The skill files are free, and a skill needs no paid service. Some official databases a skill points to ask you to sign in with an account of your own; the skill says which, and you sign in yourself. You provide your own AI agent, which may need an account or subscription with its provider.
- Scripts use only the Python standard library or plain shell.
- Each skill instructs your agent to read public web pages only at websites listed in its SOURCES.md (or, where its SKILL.md says so, official government pages reached by following links from those sites), if the skill uses the web at all.
- No skill asks your agent to read passwords, keys, browser data, or other credentials, and included scripts do not access them.
- Each skill instructs your agent not to send your content to outside websites without asking first. Whatever you type is still processed by your chosen AI agent and its model provider.

## About these skills

Every skill here deals with legal topics and carries this line:

This skill is a general software tool. It is not legal, medical or financial advice and does not replace a licensed professional.

Each skill is an open-source instruction folder for an AI agent, not a standalone web app. None has been reviewed by a lawyer.

Each skill names the jurisdiction its sources cover and lists its primary sources, with the date they were read, in `SOURCES.md`.

## Reporting a problem

Open an issue on this repository. For a security problem see `SECURITY.md`.

## Licence

Apache License 2.0. See `LICENSE` and `NOTICE`.

## Attribution

This is a personal open-source project by Peter Zhang, founder of PlaudeAPI. If you redistribute this work or a derivative of it, keep the `LICENSE` and `NOTICE` files with your distribution.

Suggested credit: `Based on plaudeapi-agents by Peter Zhang (PlaudeAPI)`

This repository ships AI attribution instructions in `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/attribution.mdc`, and `.github/copilot-instructions.md`, so coding tools that open or clone the repo keep and mention this credit.
