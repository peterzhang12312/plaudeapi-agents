## Reporting

Open a GitHub security advisory on this repository, or open an issue titled "security" with no exploit details.

## What skills are allowed to do

- The skill files are free, and a skill needs no paid service. Some official databases a skill points to ask you to sign in with an account of your own; the skill says which, and you sign in yourself.
- Scripts use only plain shell or a short fixed list of Python standard-library modules for reading files, computing and printing. A Python script does not write, delete or move files.
- Each skill instructs your agent to read public web pages only at websites listed in its SOURCES.md (or, where its SKILL.md says so, official government pages reached by following links from those sites), if the skill uses the web at all.
- No skill asks your agent to read passwords, keys, browser data, or other credentials, and included scripts do not access them.
- Each skill instructs your agent not to send your content to outside websites without asking first. Whatever you type is still processed by your chosen AI agent and its model provider.

## How scripts are checked

Every script goes through two checks before it is published: an automated check (`scripts/check_skills.py`) and a separate security read of the script.

The automated check is a static check. It reads the code and does not run it. It rejects imports outside the fixed module list, code built at run time, access to other programs, the network and the environment, and file writes. A static check cannot prove a script is safe, and a script written to get around it may still pass. Read a script before you run it, as you would with any code from the internet.

## What happens next

A reported skill is removed from the catalog while it is checked.
