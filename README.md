# skill-picker

A Claude skill that matches your task to the best available skills before the work starts, and spots what is missing.

## What it does

1. Reads your task and the output it needs.
2. Checks the available skills and loads the ones that clearly help.
3. Looks for gaps that no loaded skill covers.
4. For repeating work, searches for an existing skill or plugin (if web search is on) or drafts a new one.
5. Does the task, then says in one line which skills it used and what is worth adding.

## Install

- **From the chat:** use the save button on the `skill-picker.skill` file card, if your app shows one.
- **By upload:** download `skill-picker.skill`, open [claude.ai/plugins](https://claude.ai/plugins), then choose Add › Upload plugin, where your account allows it.

## Use

It is meant to run on its own for multi-step tasks such as code, RTL, apps, documents, data and research. To make sure it runs, type `/skill-picker`, then your task.

Examples:

- `/skill-picker Debug this SystemVerilog FIFO and write a testbench`
- `/skill-picker Turn this spreadsheet into a short report`
- `Which skill should I use to build an Android app?`

It is designed to skip quick factual questions and casual chat.

## Limits

- It cannot install or enable skills. You review and add them yourself.
- Automatic triggering is not guaranteed.
- It has not been tested with sample tasks yet.

## Safety

Third-party skills can contain harmful instructions or code. Review the source of any suggested skill before adding it.

## Files

```
skill-picker/
└── SKILL.md    # name, description and instructions
```

To change how it behaves, edit `SKILL.md`. The `description` line controls when it triggers.
