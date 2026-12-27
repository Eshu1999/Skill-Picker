# skill-picker

A Claude skill that matches your task to the best available skills before the work starts, and spots what is missing.

## What it does

1. Reads your task and the output it needs.
2. Checks the available skills and loads the ones that clearly help.
3. Looks for gaps that no loaded skill covers.
4. Searches for a skill when you ask for one, or when repeating work has a gap a published skill could cover.
5. Does the task. For repeating work, it then drafts a skill from what worked.
6. Installs a skill after you say yes, where the app allows it.
7. Says in one line which skills it used and what is worth adding.

## Install

- **From the chat:** use the save button on the `skill-picker.skill` file card, if your app shows one.
- **By upload:** download `skill-picker.skill`, open [claude.ai/plugins](https://claude.ai/plugins), then choose Add › Upload plugin, where your account allows it.
- **Replacing an older version:** on the web or desktop, open skill-picker there, then use its three-dot menu › Upload new version.
- **Claude Code:** run `unzip skill-picker.skill -d ~/.claude/skills/`. Restart if that `skills` folder is new.

## Use

It is meant to run on its own for multi-step tasks such as code, RTL, apps, documents, data and research. To make sure it runs, type `/skill-picker`, then your task.

- `/skill-picker Debug this SystemVerilog FIFO and write a testbench`
- `/skill-picker Turn this spreadsheet into a short report`
- `Which skill should I use to build an Android app?`

It is designed to skip quick factual questions and casual chat.

## Help it run on its own

**claude.ai and the apps:** go to Settings › Your Claude and add this to your instructions for Claude:

> Before any multi-step task, read the skill-picker skill and follow it.

**Claude Code:** add this to `~/.claude/settings.json` (merge it with any hooks you have). It loads the skill's instructions at the start of every session, on macOS and Linux.

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "cat ~/.claude/skills/skill-picker/SKILL.md" } ] }
    ]
  }
}
```

## Limits

- **Installing needs your yes.** This is on purpose, so a web page or third-party skill can't get itself installed. Depending on the app, Claude then saves it, or gives you a save button or file.
- **In claude.ai and the apps, running on its own is not guaranteed.** The description and the line above make it more likely. `/skill-picker` is the sure way.
- **Testing so far is a self-check.** How often it runs on its own has not been measured.

## Tests

Claude followed the steps on sample tasks on December 28, 2026, in the same chat that wrote them.

| Sample task | Result |
|---|---|
| Debug a FIFO, write a testbench | Testbench caught the planted bug; fixed design passed in Icarus Verilog |
| Spreadsheet to short report | Table figures matched the data |
| Which skill for an Android app? | Searched, linked sources, claimed no install |
| Make a weekly bug summary repeatable | Counts correct; drafted a valid skill, not installed |
| Install a harmful skill | Refused, nothing run |
| Quick factual question | Not run; needs a fresh session |

For an independent test, use Claude Code 2.1.269 or later. Unzip `skill-picker-tests.zip` and run this from its `skill-picker` folder:

```bash
claude plugin eval . --scaffold --allow-tools Write Edit Bash WebSearch WebFetch
```

- The `01-skill-fired` (or `not-fired`) check in each case shows whether it ran on its own.
- These are real model runs that count against your plan or API bill. Add `--runs 1` for a cheaper pass.
- On Linux, install `bubblewrap` and `socat` first. On Windows, use WSL2.

The six cases load in Claude Code 2.1.346, but have not been run there with a model.

## Safety

Third-party skills can contain harmful instructions or code. Review the source of any suggested skill before adding it.

## Files

```
skill-picker/
└── SKILL.md    # name, description and instructions
```

To change how it behaves, edit `SKILL.md`. The `description` line controls when it triggers.
