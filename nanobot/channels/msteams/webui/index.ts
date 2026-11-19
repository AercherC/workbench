import type { ChannelUiContribution } from "@/channel-plugins/types";

export default {
  presentation: {
    logoUrl: "https://teams.public.onecdn.static.microsoft/evergreen-assets/icons/microsoft_teams_logo_refresh_v2025.ico",
    displayName: "Microsoft Teams",
    initials: "MS",
    color: "#6264A7",
    setup: {
      mode: "credentials",
      fields: [
        { key: "channels.msteams.appId", section: "credentials" },
        { key: "channels.msteams.appPassword", section: "credentials" },
        { key: "channels.msteams.tenantId", section: "account" },
        { key: "channels.msteams.path", section: "connection" },
        { key: "channels.msteams.allowFrom", section: "access" },
      ],
    },
  },
} satisfies ChannelUiContribution;
