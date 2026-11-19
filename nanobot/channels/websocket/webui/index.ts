import type { ChannelUiContribution } from "@/channel-plugins/types";

import { WebSocketIcon } from "./WebSocketIcon";

export default {
  presentation: {
    displayName: "nanobot WebUI",
    initials: "WS",
    color: "#111827",
    icon: WebSocketIcon,
    setup: {
      mode: "webui",
    },
  },
} satisfies ChannelUiContribution;
