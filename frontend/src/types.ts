/**
 * Type definitions
 */

export interface Device {
  id: string;
  name: string;
  /** Only Wake-on-LAN needs it. */
  mac_address?: string | null;
  ip_address?: string;
  os_type: "linux" | "macos" | "windows";
  is_active: boolean;
  is_online: boolean;
  last_reachability_check_at?: string;
  last_online_at?: string;
  description?: string;
  tags: string[];
  cluster_id?: string;
  cluster_name?: string;
  agents: DeviceAgentSummary[];
  owner_id?: string;
  owner_name?: string;
  created_at: string;
  updated_at: string;
  /** Agent plugin that drives the device's power ("wol" by default). */
  power_plugin: string;
  /** Non-secret settings of the power plugin (e.g. the BMC address). */
  power_config: Record<string, unknown>;
  /** Names of the stored secrets; their values are never returned. */
  power_secret_fields: string[];
  /** Where the online badge comes from. */
  online_check: OnlineCheck;
}

export type OnlineCheck = "ping" | "power_state";

export type PowerAction =
  | "power_on"
  | "power_off"
  | "power_off_force"
  | "reboot"
  | "reboot_force"
  | "status";

export interface PowerActionResult {
  message: string;
  action: PowerAction;
  plugin: string;
  agents: string[];
  result?: Record<string, unknown> | null;
}

export interface DeviceAgentSummary {
  id: string;
  hostname: string;
  ip: string;
  status: "online" | "offline";
}

export interface DeviceCreate {
  name: string;
  mac_address?: string | null;
  ip_address?: string;
  os_type: "linux" | "macos" | "windows";
  description?: string;
  tags?: string[];
  cluster_id?: string;
  agent_ids?: string[];
  power_plugin?: string;
  power_config?: Record<string, unknown>;
  power_secrets?: Record<string, string>;
  online_check?: OnlineCheck;
}

export interface DeviceUpdate {
  name?: string;
  mac_address?: string | null;
  ip_address?: string;
  os_type?: "linux" | "macos" | "windows";
  description?: string;
  tags?: string[];
  cluster_id?: string;
  agent_ids?: string[];
  is_active?: boolean;
  power_plugin?: string;
  power_config?: Record<string, unknown>;
  /** Omit to keep the stored secrets. */
  power_secrets?: Record<string, string>;
  online_check?: OnlineCheck;
}

export type UserRole = "superuser" | "admin" | "user" | "viewer";

export interface User {
  id: string;
  username: string;
  email?: string;
  full_name?: string;
  role: UserRole;
  is_active: boolean;
  created_at?: string;
}

export type Permission =
  | "manage_users"
  | "manage_devices"
  | "manage_agents"
  | "wake_device"
  | "view_devices"
  | "view_users"
  | "view_agents"
  | "manage_settings";

export interface UserCreate {
  username: string;
  email?: string;
  password: string;
  full_name?: string;
  role?: UserRole;
  is_active?: boolean;
}

export interface UserUpdate {
  username?: string;
  email?: string;
  password?: string;
  full_name?: string;
  role?: UserRole;
  is_active?: boolean;
}

export interface UserUpdateMe {
  full_name?: string;
  username?: string;
}

export interface UserUpdatePassword {
  current_password: string;
  new_password: string;
}

export interface UsersPublic {
  data: User[];
  count: number;
}

export interface OIDCConfig {
  enabled: boolean;
  server_metadata_url?: string;
  client_id?: string;
  client_secret?: string;
}

export interface OIDCConfigPublic {
  enabled: boolean;
  server_metadata_url?: string;
  client_id?: string;
}

export interface Contributor {
  login?: string;
  avatar_url?: string;
  html_url?: string;
  contributions: number;
}

export interface AppMetadata {
  current_version: string;
  latest_version?: string;
  update_available: boolean;
  release_url: string;
  repo_url: string;
  checked_at: string;
  contributors: Contributor[];
}

export interface SetupStatus {
  is_setup_complete: boolean;
  user_count: number;
}

export interface SetupInitializeRequest {
  username: string;
  email?: string;
  password: string;
  full_name?: string;
  oidc?: OIDCConfig;
}

export interface Token {
  access_token: string;
  token_type: string;
}

export interface AgentPlugin {
  name: string;
  version: string;
  description: string;
  actions: string[];
  config_schema?: Record<string, unknown> | null;
}

export interface Agent {
  id: string;
  hostname: string;
  /** Address the agent last connected from (agents connect out to the backend). */
  ip: string;
  os: "linux" | "windows" | "darwin";
  version: string;
  status: "online" | "offline";
  last_seen: string;
  created_at: string;
  owner_id?: string;
  owner_name?: string;
  cluster_id?: string;
  cluster_name?: string;
  device_count: number;
  plugins: AgentPlugin[];
}

export interface EnrollmentToken {
  id: string;
  /** Shown once: the backend only stores its hash. */
  token: string;
  expires_at: string;
  /** Set when the token re-enrolls an existing agent. */
  agent_id?: string | null;
}

export interface AgentsPublic {
  agents: Agent[];
  count: number;
}

export interface DiscoveredNetworkDevice {
  ip: string;
  mac: string;
  online: boolean;
  hostname?: string;
  source_agent?: string;
}

export interface NetworkDiscoveryResult {
  cluster_id: string;
  agent_count: number;
  count: number;
  devices: DiscoveredNetworkDevice[];
}

export interface Cluster {
  id: string;
  name: string;
  description?: string;
  tags: string[];
  owner_id?: string;
  owner_name?: string;
  device_count: number;
  agent_count: number;
  created_at: string;
  updated_at: string;
}

export interface ClusterDetail extends Cluster {
  devices: Device[];
  agents: Agent[];
}

export interface ClusterCreate {
  name: string;
  description?: string;
  tags?: string[];
  device_ids?: string[];
  agent_ids?: string[];
}

export interface ClusterUpdate {
  name?: string;
  description?: string;
  tags?: string[];
  device_ids?: string[];
  agent_ids?: string[];
}

export interface ClustersPublic {
  clusters: Cluster[];
  count: number;
}

export interface ServiceConfig {
  service_name: string;
  config_data?: Record<string, string | number | boolean | null>;
}
