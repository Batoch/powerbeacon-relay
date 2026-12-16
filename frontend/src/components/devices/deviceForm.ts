import * as z from "zod";
import type { PluginField } from "@/components/devices/powerPlugins";
import { WOL_PLUGIN } from "@/components/devices/powerPlugins";
import type { Device, DeviceCreate, DeviceUpdate } from "@/types";

const MAC_PATTERN = /^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$/;

export const deviceFormSchema = z
  .object({
    name: z.string().min(1, "Name is required").max(50, "Name too long"),
    // Required for Wake-on-LAN only (checked below).
    mac_address: z.string(),
    ip_address: z.string().optional(),
    os_type: z.enum(["linux", "windows", "macos"]),
    description: z.string().optional(),
    tags: z.string().optional(),
    cluster_id: z.string().optional(),
    agent_ids: z.array(z.string()),
    power_plugin: z.string(),
    power_config: z.record(z.string(), z.unknown()),
    power_secrets: z.record(z.string(), z.string()),
    online_check: z.enum(["ping", "power_state"]),
  })
  .superRefine((data, ctx) => {
    const mac = data.mac_address.trim();
    if (!mac && data.power_plugin === WOL_PLUGIN) {
      ctx.addIssue({
        code: "custom",
        path: ["mac_address"],
        message: "Wake-on-LAN needs the MAC address",
      });
    } else if (mac && !MAC_PATTERN.test(mac)) {
      ctx.addIssue({
        code: "custom",
        path: ["mac_address"],
        message: "Invalid MAC address format",
      });
    }
  });

export type DeviceFormData = z.infer<typeof deviceFormSchema>;

export const getDeviceFormDefaults = (
  device?: Device | null,
): DeviceFormData => ({
  name: device?.name || "",
  mac_address: device?.mac_address || "",
  ip_address: device?.ip_address || "",
  os_type: device?.os_type || "linux",
  description: device?.description || "",
  tags: device?.tags?.join(", ") || "",
  cluster_id: device?.cluster_id || "",
  agent_ids: device?.agents?.map((agent) => agent.id) || [],
  power_plugin: device?.power_plugin || WOL_PLUGIN,
  power_config: { ...(device?.power_config ?? {}) },
  // Secrets are never sent back: empty means "keep the stored value".
  power_secrets: {},
  online_check: device?.online_check || "ping",
});

/** Required plugin fields left empty, as {field key: message}. */
export const findMissingPowerFields = (
  data: DeviceFormData,
  fields: PluginField[],
  storedSecretFields: string[],
): Record<string, string> => {
  const missing: Record<string, string> = {};
  for (const field of fields) {
    if (!field.required || field.type === "boolean") continue;
    const value = field.secret
      ? data.power_secrets[field.key]
      : data.power_config[field.key];
    const stored = field.secret && storedSecretFields.includes(field.key);
    if ((value === undefined || value === "") && !stored) {
      missing[field.key] = `${field.title} is required`;
    }
  }
  return missing;
};

export const mapDeviceFormToPayload = (
  data: DeviceFormData,
): DeviceCreate | DeviceUpdate => {
  const tags = data.tags
    ? data.tags
        .split(",")
        .map((tag) => tag.trim())
        .filter(Boolean)
    : [];

  return {
    name: data.name,
    // null clears a MAC address that is no longer wanted.
    mac_address: data.mac_address.trim() || null,
    ip_address: data.ip_address || undefined,
    os_type: data.os_type,
    description: data.description || undefined,
    tags,
    cluster_id: data.cluster_id || undefined,
    agent_ids: data.agent_ids,
    ...mapPowerFields(data),
  };
};

/** The plugin settings as they are sent: empty values left out. */
const cleanPowerConfig = (config: Record<string, unknown>) =>
  Object.fromEntries(
    Object.entries(config).filter(
      ([, value]) => value !== undefined && value !== "",
    ),
  );

/**
 * Whether the form changes the device's plugin settings. The backend then
 * asks for the secrets again, so that a stored password never follows the
 * device to a new target (another BMC address, a disabled certificate check).
 */
export const powerConfigChanged = (
  formConfig: Record<string, unknown>,
  storedConfig: Record<string, unknown> | undefined,
): boolean => {
  const next = cleanPowerConfig(formConfig);
  const stored = cleanPowerConfig(storedConfig ?? {});
  const keys = new Set([...Object.keys(next), ...Object.keys(stored)]);
  return [...keys].some((key) => next[key] !== stored[key]);
};

const mapPowerFields = (data: DeviceFormData) => {
  const config = cleanPowerConfig(data.power_config);
  const secrets = Object.fromEntries(
    Object.entries(data.power_secrets).filter(([, value]) => value !== ""),
  );
  return {
    power_plugin: data.power_plugin,
    power_config: data.power_plugin === WOL_PLUGIN ? {} : config,
    online_check: data.power_plugin === WOL_PLUGIN ? "ping" : data.online_check,
    // Omitted when nothing was typed, so the stored secrets are kept.
    ...(Object.keys(secrets).length > 0 ? { power_secrets: secrets } : {}),
  };
};
