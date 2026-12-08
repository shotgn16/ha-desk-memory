# Changelog

## 1.1.1
- Fixed the add-on restarting with "s6-overlay-suexec: fatal: can only run as pid 1": the image no longer builds on Home Assistant's s6 base image.

## 1.1.0
- Added Google Gemini as an AI provider (API key from Google AI Studio; models listed on the Settings page).

## 1.0.0
- First release: Teams chats, Outlook (Inbox and Sent Items) and Zoho Desk tickets and comments are read and filed as process rules, opportunities, tasks, ticket follow-ups and FYIs.
- Asks you to confirm notes it is unsure about, flags stale work, links opportunities to tickets and groups work by owner.
- Choose the AI: Anthropic (Claude), OpenAI, Ollama or any OpenAI-compatible server.
- Home Assistant notification when notes need checking.
