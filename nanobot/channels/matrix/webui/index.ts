import type { ChannelUiContribution } from "@/channel-plugins/types";

export default {
  presentation: {
    logoUrl: "https://matrix.org/favicon.ico",
    displayName: "Matrix",
    initials: "MX",
    color: "#0DBD8B",
    setup: {
      mode: "credentials",
      fields: [
        { key: "channels.matrix.homeserver", section: "connection" },
        { key: "channels.matrix.userId", section: "account" },
        { key: "channels.matrix.password", section: "credentials" },
        { key: "channels.matrix.accessToken", section: "credentials" },
        { key: "channels.matrix.deviceId", section: "credentials" },
        { key: "channels.matrix.groupPolicy", section: "behavior" },
      ],
    },
  },
} satisfies ChannelUiContribution;
