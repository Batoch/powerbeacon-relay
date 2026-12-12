/**
 * Agents API client
 */
import { apiClient } from "./client";
import type { Agent, AgentsPublic, EnrollmentToken } from "../types";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || window.location.origin;

export const agentsApi = {
  /**
   * Get all agents
   */
  async getAll(): Promise<Agent[]> {
    const response = await apiClient.get<AgentsPublic>("/api/agents");
    return response.data.agents;
  },

  /**
   * Get agent by ID
   */
  async getById(id: string): Promise<Agent> {
    const response = await apiClient.get<Agent>(`/api/agents/${id}`);
    return response.data;
  },

  /**
   * Create a one-time enrollment token for a new agent, or to re-enroll an
   * existing one (it keeps its cluster and devices).
   */
  async createEnrollmentToken(
    options: { agentId?: string; expiresInMinutes?: number } = {},
  ): Promise<EnrollmentToken> {
    const response = await apiClient.post<EnrollmentToken>(
      "/api/agents/enrollment-tokens",
      {
        expires_in_minutes: options.expiresInMinutes ?? 60,
        agent_id: options.agentId ?? null,
      },
    );
    return response.data;
  },

  /**
   * Delete agent
   */
  async delete(id: string): Promise<void> {
    await apiClient.delete(`/api/agents/${id}`);
  },

  /**
   * Get installation script URL
   */
  getInstallScriptUrl(platform: "linux" | "windows"): string {
    return `${API_BASE_URL}/install-agent.${platform === "linux" ? "sh" : "ps1"}`;
  },

  /**
   * Get agent binary URL
   */
  getAgentBinaryUrl(
    platform: "linux" | "windows" | "darwin",
    arch: string = "amd64",
  ): string {
    const ext = platform === "windows" ? ".exe" : "";
    return `${API_BASE_URL}/agents/${platform}-${arch}${ext}`;
  },
};
