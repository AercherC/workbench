import type { ChannelUiContribution } from "@/channel-plugins/types";

export default {
  presentation: {
    logoUrl: "https://work.weixin.qq.com/favicon.ico",
    displayName: "WeCom",
    initials: "WC",
    color: "#2F7DFF",
    setup: {
      mode: "credentials",
      fields: [
        { key: "channels.wecom.botId", section: "credentials" },
        { key: "channels.wecom.secret", section: "credentials" },
        { key: "channels.wecom.allowFrom", section: "access" },
      ],
    },
  },
} satisfies ChannelUiContribution;
