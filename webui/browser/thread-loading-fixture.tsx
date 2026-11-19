import { ThreadShell } from "@/components/thread/ThreadShell";
import { settings } from "@/dev/gallery/settings";
import type { SettingsPayload } from "@/lib/types";

const reasoningSettings: SettingsPayload = {
  ...settings,
  model_presets: [{
    name: "default", label: "GPT-5.6 Sol", model: "openai-codex/gpt-5.6-sol", provider: "openai_codex",
    active: true, is_default: true, max_tokens: 8192, context_window_tokens: 272_000,
    temperature: 0.1, reasoning_effort: "xhigh",
    chat_reasoning: { levels: ["low", "medium", "high", "xhigh", "max", "ultra"], default_effort: null },
  }],
};

export function ThreadLoadingFixture() {
  const query = new URLSearchParams(location.search);
  const dark = query.has("dark");
  document.documentElement.classList.toggle("dark", dark);
  return <main className="thread-workspace flex min-w-0 flex-col overflow-hidden bg-background" style={{ height: "100dvh" }}>
    <ThreadShell
      session={{ key: "websocket:loading-preview", channel: "websocket", chatId: "loading-preview", createdAt: null, updatedAt: null, preview: "" }}
      title="Loading preview" onToggleSidebar={() => {}} theme={dark ? "dark" : "light"}
      settingsSnapshot={query.has("reasoning") ? reasoningSettings : settings}
    />
  </main>;
}
