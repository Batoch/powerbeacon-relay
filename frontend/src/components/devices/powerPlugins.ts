/**
 * Power methods: which agent plugin drives a device, and the form fields its
 * JSON Schema asks for. Fields marked writeOnly are secrets: they are sent
 * separately, stored encrypted and never shown again.
 */
import type { Agent, AgentPlugin, PowerAction } from "@/types";

export const WOL_PLUGIN = "wol";

const PLUGIN_LABELS: Record<string, string> = {
  wol: "Wake-on-LAN",
  redfish: "Redfish BMC (iDRAC, iLO...)",
};

export const pluginLabel = (name: string) => PLUGIN_LABELS[name] ?? name;

export const POWER_ACTION_LABELS: Record<PowerAction, string> = {
  power_on: "Power on",
  power_off: "Shut down",
  power_off_force: "Force power off",
  reboot: "Restart",
  reboot_force: "Force restart",
  status: "Check power state",
};

/** Actions that cut power without letting the operating system shut down. */
export const FORCE_ACTIONS: PowerAction[] = ["power_off_force", "reboot_force"];

export interface PluginField {
  key: string;
  title: string;
  description?: string;
  type: "string" | "integer" | "boolean";
  secret: boolean;
  required: boolean;
  defaultValue?: unknown;
}

interface JsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  format?: string;
  writeOnly?: boolean;
  default?: unknown;
}

/** The plugins the given agents have, Wake-on-LAN first. */
export const getPluginOptions = (
  agents: Agent[],
  selectedAgentIds: string[],
  currentPlugin?: string,
): AgentPlugin[] => {
  const byName = new Map<string, AgentPlugin>();
  for (const agent of agents) {
    if (!selectedAgentIds.includes(agent.id)) continue;
    for (const plugin of agent.plugins ?? []) {
      if (!byName.has(plugin.name)) byName.set(plugin.name, plugin);
    }
  }
  const names = new Set([WOL_PLUGIN, ...byName.keys()]);
  if (currentPlugin) names.add(currentPlugin);
  return [...names]
    .sort((a, b) =>
      a === WOL_PLUGIN ? -1 : b === WOL_PLUGIN ? 1 : a.localeCompare(b),
    )
    .map(
      (name) =>
        byName.get(name) ?? {
          name,
          version: "",
          description: "",
          actions: name === WOL_PLUGIN ? ["power_on"] : [],
          config_schema: null,
        },
    );
};

/** Form fields described by a plugin's config schema. */
export const getPluginFields = (plugin?: AgentPlugin | null): PluginField[] => {
  // Wake-on-LAN is configured from the device's own MAC and IP addresses.
  if (!plugin || plugin.name === WOL_PLUGIN || !plugin.config_schema) {
    return [];
  }
  const schema = plugin.config_schema as {
    properties?: Record<string, JsonSchemaProperty>;
    required?: string[];
  };
  const required = new Set(schema.required ?? []);
  return Object.entries(schema.properties ?? {})
    .filter(([, prop]) =>
      ["string", "integer", "boolean"].includes(prop.type ?? ""),
    )
    .map(([key, prop]) => ({
      key,
      title: prop.title ?? key,
      description: prop.description,
      type: prop.type as PluginField["type"],
      secret: prop.writeOnly === true || prop.format === "password",
      required: required.has(key),
      defaultValue: prop.default,
    }));
};
