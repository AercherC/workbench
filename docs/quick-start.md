# Install and Quick Start

Use this guide to configure Workbench and get a first reply in the browser.

## What You Need

- Python 3.11 or newer.
- Access to one supported AI provider, company endpoint, or local model server.
- The credential, endpoint URL, and model ID required by that service. Local providers such as Ollama may not require a key.

## 1. Install Workbench

Open the Workbench checkout and create a Python environment.

```sh
python -m venv .venv
```

Activate it with `source .venv/bin/activate` on macOS/Linux or `.venv\Scripts\Activate.ps1` in Windows PowerShell, then run:

```sh
python -m pip install -e .
python -m workbench webui
```

The local launcher builds missing WebUI assets with Bun.

## 2. Configure Your Model

Wait for installation and startup to finish. The browser opens the local WebUI; go to **Settings → Models** and:

1. Choose **New preset** and give it a name. If **Convert to presets** appears, choose it first.
2. Open **Provider** and select your provider. To add one, choose **Add provider** from the same menu, then enter and save its connection details or complete sign-in.
3. Choose a model from the list or enter a model ID available to your account.
4. Choose **Save**.

The WebUI launcher creates or updates:

| Path | Purpose |
|---|---|
| `~/.nanobot/config.json` | Provider, model, WebUI, channel, tool, and runtime settings |
| `~/.nanobot/workspace/` | Memory, skills, automations, and generated files |
| `~/.nanobot/sessions/<workspace-id>/` | Recent session history stored outside the workspace; the ID remains stable across workspace moves |

To open the WebUI again, run:

```bash
workbench webui
```

SSH, headless, existing-config, and older-release installs retain the terminal setup path:

```bash
workbench onboard --wizard
```

## 3. Check the Setup

```bash
workbench status
```

You want:

- a check mark for **Config** and **Workspace**;
- the model or preset you selected;
- a configured state for the provider used by that model.

Most other providers can say `not set`. This command validates local setup but does not call the model.

## 4. Get the First Reply

If the WebUI is no longer running, run `workbench webui` again. The first-run WebUI is bound to localhost, so other devices on your network cannot reach it.

Send:

```text
Hello!
```

Any normal assistant answer is success. It proves that Workbench can load the config, reach the selected model, use the workspace, and serve the browser UI.

For a persistent gateway that keeps running after the browser or terminal closes, use `workbench webui --detach` or the gateway command below. An attached on-demand launcher must stay open; closing its last local client stops that gateway.

To start or inspect a persistent gateway:

```bash
workbench gateway --background
workbench gateway status
```

Use `workbench gateway logs`, `restart`, and `stop` to manage that background gateway.

## Terminal-Only Check

If you do not want the browser or need to isolate a WebUI problem, send one message directly:

```bash
workbench -m "Hello!"
```

Then start an interactive terminal chat with:

```bash
workbench
```

In interactive mode, `Enter` sends and `Shift+Enter` inserts a newline (`Ctrl+J` is the universal fallback). While Workbench is working, `Enter` sends immediately, `Tab` waits until the current response is finished, and `Option+Up` on macOS (`Alt+Up` on Windows/Linux) edits the latest waiting message. Exit with `exit`, `/exit`, `:q`, or `Ctrl+D`.

## Continue with Workbench

After the first reply works, describe one next goal in the same chat. With the built-in `nanobot-document` skill, Workbench can consult documentation bundled with your installation to explain features, guide configuration, and troubleshoot. Include where you are using Workbench and what already works, for example:

- "I am already using the WebUI. Help me connect Telegram and allow only my account."
- "Explain what is shared when I start a new topic or choose a different project."
- "A second model preset returns an authentication error. Help me find which setting to check."

To explicitly request the documentation skill, send:

```text
$nanobot-document Explain how sessions, workspaces, and memory relate in this installation.
```

This requires a model that supports tools and an enabled `nanobot-document` skill under **Skills → Installed**. Enter credentials in the relevant settings forms when needed. If your installed release does not include the skill, or you prefer to read the steps yourself, choose a guide below. Add one capability and test it before moving on:

| Goal | Recommended path |
|---|---|
| Learn sessions, workspaces, tools, and access modes | [WebUI guide](./webui.md) |
| Connect a chat platform | Open **Channels**, then use [Chat Apps](./chat-apps.md) for platform prerequisites |
| Change or add a model | Open **Settings → Models**; use the [Provider Cookbook](./provider-cookbook.md) for a recipe |
| Add web search, voice, or image generation | Use the matching WebUI Settings page, then consult [Configuration](./configuration.md) for advanced fields |
| Add an App or MCP integration | Open **Apps** or follow [Configure MCP Tools](./guides/configure-mcp-tools.md) |
| Schedule agent work | Read [Automations](./automations.md) |
| Run continuously or remotely | Read [Deployment](./deployment.md) |
| Integrate from code | Use the [Python SDK](./python-sdk.md) or [OpenAI-Compatible API](./openai-api.md) |

## Manual Configuration Fallback

<details>
<summary>Manual configuration</summary>

Use this only when the wizard is unavailable or you intentionally manage JSON. First run `workbench onboard`, then merge a provider and a named model preset into `~/.nanobot/config.json`.

A generic OpenAI-compatible setup has this shape:

```json
{
  "providers": {
    "custom": {
      "apiKey": "${PROVIDER_API_KEY}",
      "apiBase": "https://api.example.com/v1"
    }
  },
  "modelPresets": {
    "primary": {
      "provider": "custom",
      "model": "model-id-from-your-provider"
    }
  },
  "agents": {
    "defaults": {
      "modelPreset": "primary"
    }
  }
}
```

Replace the provider, endpoint, and model together. Do not pair a credential from one service with a model ID from another. See [Provider Cookbook](./provider-cookbook.md) for hosted, OAuth, company, and local examples, and [Configuration](./configuration.md) for exact fields.

</details>

## Updating

Update the checkout to a version you have chosen, then stop the local gateway and rebuild with the activated environment:

```sh
python -m pip install -e .
python -m workbench webui
```

Check the running version in **Settings → About** after startup.

## If the First Reply Fails

Do not change several settings at once. Start with:

```bash
workbench --version
workbench status
workbench agent -m "Hello!"
```

| Symptom | First check |
|---|---|
| `workbench: command not found` | Activate the project environment and run `python -m workbench` |
| JSON parse error | Check commas and braces; remember that docs examples are usually snippets |
| `401` or invalid API key | Verify the selected provider owns that key and remove accidental spaces |
| Model not found | Use a model ID available from the provider selected in the active preset |
| CLI works but WebUI does not open | Use port `8765`, not gateway health port `18790` |
| WebUI works but a chat app does not | Check **Channels**, then run `workbench channels status` |

Continue with the ordered [Troubleshooting guide](./troubleshooting.md) if the cause is still unclear.
