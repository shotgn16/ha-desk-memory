# Home Assistant add-on: Desk Memory

[![Open your Home Assistant instance and show the add add-on repository dialog with this repository pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fshotgn16%2Fha-desk-memory)

![Version](https://img.shields.io/badge/version-1.1.0-blue.svg) ![amd64](https://img.shields.io/badge/amd64-yes-green.svg) ![aarch64](https://img.shields.io/badge/aarch64-yes-green.svg)

A support-desk memory that runs in Home Assistant. It reads your **Teams chats**, **Outlook email** and **Zoho Desk tickets**, and uses the AI of your choice to file what matters:

- **Process rules**: "all new Jira tasks must use this format", kept even when the conversation moves on.
- **Opportunities** from sales, linked to Zoho tickets, with the date anything last happened. Flagged when they go quiet.
- **Tasks and handovers**: who is doing what, so you can pick up after a meeting.
- **Ticket follow-ups**: so nobody has to chase you about a ticket you forgot.

When the AI isn't sure, it asks you first.

## Install
1. Click the button above (or in Home Assistant go to **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and add `https://github.com/shotgn16/ha-desk-memory`).
2. Install **Desk Memory**, start it, and open it from the sidebar.
3. Follow the setup on its **Settings** and **Connections** tabs. See [DOCS.md](desk_memory/DOCS.md).

## AI providers
Anthropic (Claude) · Google Gemini · OpenAI · Ollama (local) · any OpenAI-compatible server (LM Studio, OpenRouter, Azure OpenAI, vLLM). Choose and test it on the Settings page.

## Requirements
Home Assistant OS or Supervised (add-ons required), amd64 or aarch64. Very light: a Python web app with no extra packages.
