import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import type { NanobotClient } from "@/lib/nanobot-client";
import type { ConnectionStatus } from "@/lib/types";
import { ClientProvider } from "@/providers/ClientProvider";
import { AboutSettings } from "@/components/settings/overview/OverviewSettings";
import { settingsPayload } from "@/tests/settings-test-utils";

vi.mock("@/lib/api", async (original) => ({
  ...await original<typeof api>(), readUpdateJob: vi.fn(),
}));
const id = "71c91a73-842e-42e9-aeb4-61a5bfe51135";
let connectionStatus: ConnectionStatus = "open";
const client = { get status() { return connectionStatus; } } as NanobotClient;
const job = (phase: api.UpdateJobPhase, confirmation: string | null = null): api.UpdateJob => ({
  id, installation_id: "installed-a", target_version: "0.3.6", running_version: "0.3.5",
  recorded_phase: phase, mutation_started: false, execution_confirmation_id: confirmation,
});
// 通过实际的客户端能力声明和「关于」页验证已保存任务入口。
function view(token = "gateway-a", capabilities = ["webui.update-jobs.read.v1"]) {
  return <ClientProvider client={client} token={token} webuiCapabilities={capabilities}>
    <AboutSettings settings={settingsPayload()} />
  </ClientProvider>;
}
beforeEach(() => {
  connectionStatus = "open";
  vi.resetAllMocks();
  sessionStorage.clear();
  vi.mocked(api.readUpdateJob).mockResolvedValue({ job: job("ready") });
});
afterEach(() => { cleanup(); sessionStorage.clear(); vi.useRealTimers(); });

describe("Saved update status and recovery", () => {
  it.each([
    { capabilities: [], hasSavedJob: true },
    { capabilities: ["webui.update-jobs.read.v1"], hasSavedJob: false },
  ])("requires both a saved job and the gateway capability ($hasSavedJob)", ({ capabilities, hasSavedJob }) => {
    if (hasSavedJob) sessionStorage.setItem("nanobot.pending-update.v1", id);
    render(view("gateway-a", capabilities));
    expect(screen.queryByRole("button", { name: "View details" })).toBeNull();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(api.readUpdateJob).not.toHaveBeenCalled();
  });
  it("does not send a managed-install user to the terminal during a long reconnect", async () => {
    vi.useFakeTimers();
    connectionStatus = "closed";
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    sessionStorage.setItem("nanobot.pending-update-recovery.v1", JSON.stringify({
      id, command: "private recovery command", automatic: true,
    }));
    render(view());
    await act(async () => { await vi.advanceTimersByTimeAsync(123_000); });
    expect(screen.getByText(/nanobot will try to restore service/)).toBeVisible();
    expect(screen.queryByDisplayValue("private recovery command")).not.toBeInTheDocument();
    expect(api.readUpdateJob).not.toHaveBeenCalled();
  });
  it("reports a restored service without claiming the update succeeded or asking for terminal repair", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("failed", "confirmed"), previous_version: "0.3.5", service_restored: true,
      mutation_started: true, recovery_command: "private recovery command",
    } });
    render(view());
    await screen.findByText("Previous version restored");
    expect(screen.getByText(/v0.3.5 is running again/)).toBeInTheDocument();
    expect(screen.queryByText("Update complete")).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue("private recovery command")).not.toBeInTheDocument();
  });
  it("keeps polling a failed attempt while its independent recovery owner is active", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockResolvedValueOnce({ job: {
      ...job("failed", "confirmed"), recovery_active: true, mutation_started: true,
    } }).mockResolvedValue({ job: {
      ...job("failed", "confirmed"), previous_version: "0.3.5", service_restored: true,
    } });
    render(view());
    await screen.findByText("Previous version restored", {}, { timeout: 4000 });
    expect(api.readUpdateJob).toHaveBeenCalledTimes(2);
  });
  it("does not report completion until the actual running version matches", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: job("succeeded", "confirmed") });
    const mounted = render(view());
    await screen.findByText("Reconnecting…");
    expect(screen.queryByText("Update complete")).toBeNull();
    mounted.unmount();
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: { ...job("succeeded", "confirmed"), running_version: "0.3.6" } });
    render(view());
    expect(await screen.findByText("Update complete")).toBeVisible();
    expect(screen.getByText("Now running v0.3.6.")).toBeVisible();
    expect(screen.getAllByRole("button").filter(button => button.textContent === "Done")).toHaveLength(1);
  });
  it("waits for authenticated reconnect when a restart invalidates an in-flight journal read", async () => {
    vi.useFakeTimers();
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    let rejectRead!: (reason: unknown) => void;
    vi.mocked(api.readUpdateJob).mockImplementationOnce(() => new Promise((_, reject) => { rejectRead = reject; }));
    const mounted = render(view());
    await act(async () => {
      connectionStatus = "reconnecting";
      rejectRead(new api.ApiError(401, "Unauthorized"));
    });
    expect(screen.getByText("Reconnecting…")).toBeVisible();
    expect(screen.queryByText(/Could not read the saved update/)).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(api.readUpdateJob).toHaveBeenCalledTimes(1);

    // Bootstrap renews the API token before the socket finishes reconnecting.
    mounted.rerender(view("renewed-gateway-a"));
    expect(api.readUpdateJob).toHaveBeenCalledTimes(1);
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("succeeded", "confirmed"), mutation_started: true, running_version: "0.3.6",
    } });
    connectionStatus = "open";
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(api.readUpdateJob).toHaveBeenLastCalledWith("renewed-gateway-a", id);
    expect(screen.getByText("Update complete")).toBeVisible();
  });
  it("still reports rejected journal access on an authenticated connection", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockRejectedValue(new api.ApiError(401, "Unauthorized"));
    render(view());
    expect(await screen.findByText(/Could not read the saved update/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Check again" })).toBeEnabled();
  });
  it("replaces a prolonged reconnect with the actual journal error and allows a read-only retry", async () => {
    vi.useFakeTimers();
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    connectionStatus = "reconnecting";
    render(view());
    await act(async () => { await vi.advanceTimersByTimeAsync(123_000); });
    expect(screen.getByText("Reconnecting…")).toBeVisible();
    connectionStatus = "open";
    vi.mocked(api.readUpdateJob).mockRejectedValue(new api.ApiError(403, "Forbidden"));
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(screen.getByText(/Could not read the saved update/)).toBeVisible();
    expect(screen.queryByText("Reconnecting…")).toBeNull();
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("succeeded", "confirmed"), running_version: "0.3.6",
    } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Check again" })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(screen.getByText("Update complete")).toBeVisible();
  });
  it("acknowledges a read-only retry even when the same failure returns immediately", async () => {
    vi.useFakeTimers();
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("restart_failed", "confirmed"), mutation_started: true,
    } });
    render(view());
    await act(async () => {});
    const retry = screen.getByRole("button", { name: "Check again" });
    fireEvent.click(retry);
    fireEvent.click(retry);
    await act(async () => { await vi.advanceTimersByTimeAsync(599); });
    expect(screen.getByRole("button", { name: "Checking..." })).toBeDisabled();
    expect(api.readUpdateJob).toHaveBeenCalledTimes(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(screen.getByRole("button", { name: "Check again" })).toBeEnabled();
    expect(screen.getByText("Update did not finish")).toBeVisible();
  });
  it("can reopen a hidden saved update from About even after the new version is installed", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("restart_failed", "confirmed"), mutation_started: true, running_version: "0.3.6",
    } });
    render(<ClientProvider client={client} token="gateway-a" webuiCapabilities={["webui.update-flow.v1", "webui.update-jobs.read.v1"]}>
      <AboutSettings settings={settingsPayload()} />
    </ClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Close" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByText("v0.2.2")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "View details" }));
    expect(screen.getByRole("alertdialog", { name: "Update did not finish" })).toBeVisible();
  });
  it("reads a saved job from a source gateway without offering a new update or consent", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    render(<ClientProvider client={client} token="gateway-a" webuiCapabilities={["webui.update-jobs.read.v1"]}>
      <AboutSettings settings={settingsPayload()} />
    </ClientProvider>);
    expect(await screen.findByText(/rebuild it from the local checkout/i)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Update & restart" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(api.readUpdateJob).toHaveBeenCalledTimes(2));
  });
  it("shows the saved host recovery command after mutation failure without executing it", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    const command = `python3 -I -S ~/.nanobot/updates/recover.py ${id} --repair`;
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("failed", "confirmed"), mutation_started: true, recovery_command: command,
    } });
    render(view());
    expect(await screen.findByDisplayValue(command)).toBeVisible();
    expect(screen.getByRole("button", { name: "Check again" })).toBeEnabled();
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("succeeded", "confirmed"), running_version: "0.3.6", mutation_started: true,
    } });
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByText("Update complete")).toBeVisible();
    expect(JSON.parse(sessionStorage.getItem("nanobot.pending-update-recovery.v1") || "{}").command).toBe(command);
  });
  it("shows recovery after an admitted job fails during backup before package mutation", async () => {
    sessionStorage.setItem("nanobot.pending-update.v1", id);
    const command = `python3 -I -S /private/update/recover.py ${id} --repair`;
    vi.mocked(api.readUpdateJob).mockResolvedValue({ job: {
      ...job("failed", "confirmed"), recovery_command: command,
    } });
    render(view());
    expect(await screen.findByDisplayValue(command)).toBeVisible();
    expect(screen.getByText(/The update stopped before installation. No package files were changed/)).toBeVisible();
    expect(screen.getAllByText(/Run this command in a terminal/)).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(api.readUpdateJob).toHaveBeenCalledTimes(2));
  });
});
