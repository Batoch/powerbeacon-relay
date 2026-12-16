/**
 * Power method section of the device form: the plugin, then the fields its
 * schema asks for.
 */
import type { DeviceFormData } from "@/components/devices/deviceForm";
import {
  getPluginFields,
  pluginLabel,
  WOL_PLUGIN,
  type PluginField,
} from "@/components/devices/powerPlugins";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { AgentPlugin, OnlineCheck } from "@/types";
import type { UseFormReturn } from "react-hook-form";
import { useWatch } from "react-hook-form";

interface PowerMethodFieldsProps {
  form: UseFormReturn<DeviceFormData>;
  plugins: AgentPlugin[];
  /** Secrets already stored for the device being edited. */
  storedSecretFields: string[];
}

export const PowerMethodFields = ({
  form,
  plugins,
  storedSecretFields,
}: PowerMethodFieldsProps) => {
  const pluginName = useWatch({
    control: form.control,
    name: "power_plugin",
    defaultValue: WOL_PLUGIN,
  });
  const config = useWatch({
    control: form.control,
    name: "power_config",
    defaultValue: {},
  });
  const secrets = useWatch({
    control: form.control,
    name: "power_secrets",
    defaultValue: {},
  });
  const onlineCheck = useWatch({
    control: form.control,
    name: "online_check",
    defaultValue: "ping",
  });
  const plugin = plugins.find((item) => item.name === pluginName);
  const reportsPowerState =
    pluginName !== WOL_PLUGIN && !!plugin?.actions.includes("status");
  const fields = getPluginFields(plugin);
  const errors = form.formState.errors.power_config as
    Record<string, { message?: string }> | undefined;

  const setConfig = (key: string, value: unknown) =>
    form.setValue(
      "power_config",
      { ...config, [key]: value },
      {
        shouldDirty: true,
      },
    );
  const setSecret = (key: string, value: string) =>
    form.setValue(
      "power_secrets",
      { ...secrets, [key]: value },
      {
        shouldDirty: true,
      },
    );

  const renderField = (field: PluginField) => {
    const error = errors?.[field.key]?.message;
    if (field.type === "boolean") {
      const checked = Boolean(config[field.key] ?? field.defaultValue ?? false);
      return (
        <Field key={field.key}>
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="accent-primary h-4 w-4"
              checked={checked}
              onChange={(event) => setConfig(field.key, event.target.checked)}
            />
            {field.title}
          </label>
          {field.description && (
            <FieldDescription>{field.description}</FieldDescription>
          )}
        </Field>
      );
    }

    const isStored = field.secret && storedSecretFields.includes(field.key);
    const value = field.secret
      ? (secrets[field.key] ?? "")
      : String(config[field.key] ?? "");
    return (
      <Field key={field.key} data-invalid={!!error || undefined}>
        <FieldLabel>
          {field.title}
          {!field.required && " (Optional)"}
        </FieldLabel>
        <FieldContent>
          <Input
            type={
              field.secret
                ? "password"
                : field.type === "integer"
                  ? "number"
                  : "text"
            }
            autoComplete={field.secret ? "new-password" : "off"}
            value={value}
            placeholder={
              isStored
                ? "Stored. Leave empty to keep it"
                : field.defaultValue !== undefined
                  ? String(field.defaultValue)
                  : undefined
            }
            aria-invalid={!!error}
            onChange={(event) => {
              const raw = event.target.value;
              if (field.secret) {
                setSecret(field.key, raw);
              } else if (field.type === "integer") {
                setConfig(field.key, raw === "" ? undefined : Number(raw));
              } else {
                setConfig(field.key, raw);
              }
            }}
          />
        </FieldContent>
        {field.description && (
          <FieldDescription>{field.description}</FieldDescription>
        )}
        {error && <FieldError>{error}</FieldError>}
      </Field>
    );
  };

  return (
    <>
      <Field>
        <FieldLabel>Power Method</FieldLabel>
        <FieldContent>
          <Select
            value={pluginName}
            onValueChange={(value) => {
              form.setValue("power_plugin", value, { shouldDirty: true });
              form.setValue("power_config", {}, { shouldDirty: true });
              form.setValue("power_secrets", {}, { shouldDirty: true });
              form.setValue("online_check", "ping", { shouldDirty: true });
            }}
          >
            <SelectTrigger>
              <SelectValue placeholder="Select a power method" />
            </SelectTrigger>
            <SelectContent>
              {plugins.map((item) => (
                <SelectItem key={item.name} value={item.name}>
                  {pluginLabel(item.name)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </FieldContent>
        <FieldDescription>
          {pluginName === WOL_PLUGIN
            ? "Magic packet sent by every selected agent. It can only power the device on."
            : plugin?.description ||
              "None of the selected agents reports this plugin."}
        </FieldDescription>
      </Field>
      {fields.map(renderField)}
      {reportsPowerState && (
        <Field>
          <FieldLabel>Online Status From</FieldLabel>
          <FieldContent>
            <Select
              value={onlineCheck}
              onValueChange={(value) =>
                form.setValue("online_check", value as OnlineCheck, {
                  shouldDirty: true,
                })
              }
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ping">Ping</SelectItem>
                <SelectItem value="power_state">Power state</SelectItem>
              </SelectContent>
            </Select>
          </FieldContent>
          <FieldDescription>
            {onlineCheck === "power_state"
              ? "Online when the power method reports the machine as powered on. No IP address needed."
              : "Online when the device answers a ping from one of its agents."}
          </FieldDescription>
        </Field>
      )}
      {fields.some((field) => field.secret) && (
        <p className="text-muted-foreground text-xs">
          Secrets are stored encrypted and only sent to the agent when it runs
          an action.
        </p>
      )}
    </>
  );
};
