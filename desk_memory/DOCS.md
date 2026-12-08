# Desk Memory

Desk Memory reads your **Microsoft Teams chats**, **Outlook email** and **Zoho Desk tickets**, and uses an AI model of your choice to file what matters as notes:

| Category | What goes here |
|---|---|
| **Process rule** | "From now on, all new Jira tasks use this format…" |
| **Opportunity** | A sales rep telling you about a new deal or pilot |
| **Task / handover** | Work someone has to do, and who is doing it |
| **Ticket follow-up** | Someone chasing progress, or a promise to come back to them |
| **FYI** | Useful facts that are none of the above |

When the AI isn't sure whether to keep something, or who owns it, the note goes to **Needs you → Check with me** with a short question, and Home Assistant sends you a notification.

## First-time setup

### 1. Choose the AI
Open Desk Memory from the sidebar → **Settings → AI model**.

- **Anthropic (Claude)**: paste an API key from console.anthropic.com, press **Load models**, choose one (e.g. `claude-sonnet-5-5`), press **Test**, then **Save**.
- **Google Gemini**: create an API key at aistudio.google.com/apikey, paste it in, press **Load models** and choose a Gemini model, then **Test** and **Save**.
- **OpenAI**: API key, then Load models.
- **Ollama**: the server address, e.g. `http://192.168.1.50:11434`, then Load models. A 14B instruct model or larger works best. Nothing leaves your network.
- **OpenAI-compatible** (LM Studio, OpenRouter, Azure OpenAI, vLLM…): the base URL ending in `/v1`, plus a key if the server needs one.

You can also set the provider, model and key on the add-on's **Configuration** tab. Changes there are copied into the app when the add-on restarts.

> Your messages are sent to the AI provider you choose. Check that your company is happy with that provider before connecting work accounts, or use Ollama to keep everything local.

### 2. Connect Microsoft 365 (Teams and Outlook)
**Connections → Sign in to Microsoft**. You'll get a short code: open `microsoft.com/devicelogin` on any device, enter the code and sign in with your work account. Desk Memory asks for read-only access (`Mail.Read`, `Chat.Read`, `User.Read`).

By default it signs in through Microsoft's own *Microsoft Graph Command Line Tools* app, so you don't need to register anything. If your organisation blocks that app or needs admin approval, ask IT to register an app in Entra ID with:
- *Allow public client flows* = Yes
- Delegated permissions: `Mail.Read`, `Chat.Read`, `User.Read`, `offline_access`

Then enter its client ID and your tenant under **Advanced** on the Connections tab.

Teams **channel** posts aren't read, because that needs an admin-approved permission. Chats (1:1 and group) are.

### 3. Connect Zoho Desk
Follow the steps on the Connections tab:
1. Go to the Zoho API Console (EU: `api-console.zoho.eu`) → **Add Client → Self Client**.
2. Copy the client ID and secret into Desk Memory and press Save.
3. **Generate Code** with scope `Desk.tickets.READ,Desk.basic.READ`, then paste the code into Desk Memory and press Connect. Codes expire after a few minutes.

Desk Memory reads tickets (number, subject, status, assignee, last activity) and, if turned on in Settings, new internal comments on recently changed tickets, so procedures agreed in ticket comments get filed too.

## Using it
- **Catch me up**: scans everything now and shows what changed since your last visit. Use it when you're back from a meeting or appointment.
- **Capture something**: paste any message or type a thought and the AI files it.
- **Opportunities**: oldest activity first, including activity on linked tickets. Anything with no activity for 14 days (you can change this) is flagged **Going stale**.
- **Who's doing what**: open work grouped by owner, plus open Zoho tickets by assignee.
- Scans run automatically every 15 minutes by default (Settings).

## Privacy and data
- Everything is stored in the add-on's `/data` folder, which is included in Home Assistant backups. Tokens for Microsoft and Zoho are stored there too.
- Desk Memory never sends, replies to or changes anything in Teams, Outlook or Zoho Desk.
- Access through the Home Assistant sidebar uses your Home Assistant login. Port 8099 is closed unless you open it on the Network section, and then it needs the `access_password`.
